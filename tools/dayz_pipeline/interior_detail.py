"""Fit a fictional occupied apartment to the walkable portion of a surveyed shell."""

import math

import shapely
from shapely import affinity
from shapely.geometry import Point, Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

if __package__:
    from .finishes import finish_textures
else:
    from finishes import finish_textures


PAINT = (.80, .76, .68, 1)
WOOD = (.47, .31, .20, 1)
FABRIC = (.32, .40, .36, 1)
IRON = (.23, .25, .23, 1)
CREAM = (.83, .79, .66, 1)
NAVY = (.13, .21, .25, 1)
TERRA = (.56, .31, .20, 1)


class Apartment:
    def __init__(self, model, footprint):
        self.model = model
        entry = model['interior']['entrance']
        self.ex, self.ey, self.z = entry['localXYZ']
        self.nx, self.ny = entry['inwardXY']
        self.ux, self.uy = self.ny, -self.nx
        self.groups = {}
        self.items = []
        self.obstacles = []
        self.partition_shapes = []
        road = model['roadway']
        available = unary_union([Polygon([road['vertices'][i][:2] for i in tri]) for tri in road['faces']])
        self.room = self.local(available.intersection(footprint.buffer(-.25, join_style=2)))
        self.left, _, self.right, self.depth = self.room.bounds
        self.divider = self.depth * .515
        self.passage = box(-.73, .25, .73, self.depth-.55)
        self.door_sweep = box(-.98, -.12, .98, 1.72)
        self.ceiling = min((min(p[2] for p in s['vertices'])-self.z for s in model['visualSurfaces']
                            if 'kind' not in s and min(p[2] for p in s['vertices']) > self.z+1.85), default=2.58)

    def local(self, geom):
        return affinity.affine_transform(geom, [self.ux,self.uy,self.nx,self.ny,
                    -self.ux*self.ex-self.uy*self.ey, -self.nx*self.ex-self.ny*self.ey])

    def world(self, geom):
        return affinity.affine_transform(geom, [self.ux,self.nx,self.uy,self.ny,self.ex,self.ey])

    def surface(self, kind, color, finish):
        key = kind, color, finish
        if key not in self.groups:
            row = {'kind': kind, 'color': list(color), 'interiorDetail': True, 'vertices': [], 'faces': []}
            if finish:
                row['detailFinish'] = finish
            self.groups[key] = row
        return self.groups[key]

    def prism(self, kind, polygon, lo, hi, color, finish=None):
        """All callers supply convex polygons, so each cap admits a triangle fan."""
        ring = list(orient(self.world(polygon), sign=1).exterior.coords)[:-1]
        surf = self.surface(kind,color,finish)
        offset, n = len(surf['vertices']), len(ring)
        surf['vertices'].extend([x,y,self.z+h] for h in (lo,hi) for x,y in ring)
        for i in range(n):
            j = (i+1)%n
            surf['faces'].extend(([offset+i,offset+j,offset+n+j], [offset+i,offset+n+j,offset+n+i]))
        for i in range(1,n-1):
            surf['faces'].extend(([offset,offset+i+1,offset+i], [offset+n,offset+n+i,offset+n+i+1]))

    def block(self, kind, bounds, lo, hi, color, finish=None, bevel=0.):
        x,y,X,Y = bounds
        if bevel:
            b = min(bevel,(X-x)*.3,(Y-y)*.3)
            polygon = Polygon([(x+b,y),(X-b,y),(X,y+b),(X,Y-b),(X-b,Y),(x+b,Y),(x,Y-b),(x,y+b)])
        else:
            polygon = box(x,y,X,Y)
        self.prism(kind,polygon,lo,hi,color,finish)

    def cushion(self, kind, bounds, lo, hi, color, finish=None, lean=0.):
        # Fold the visible edge over several rings, giving the padded top and sides their own normals.
        x0,y0,x1,y1 = bounds
        radius = min(.095,(x1-x0)*.22,(y1-y0)*.22)
        rounding = min(radius*.75,(hi-lo)*.30)
        surf = self.surface(kind,color,finish)
        rings = []
        for inset,z in ((rounding,lo),(.28*rounding,lo+.24*rounding),(0,lo+rounding),
                        (0,hi-rounding),(.22*rounding,hi-.30*rounding),(.82*rounding,hi-.05*rounding),
                        (1.24*rounding,hi)):
            x,X,y,Y=x0+inset,x1-inset,y0+inset,y1-inset
            r=min(max(radius-inset*.40,.01),(X-x)*.42,(Y-y)*.42)
            start=len(surf['vertices'])
            for cx,cy,angle in ((X-r,y+r,-90),(X-r,Y-r,0),(x+r,Y-r,90),(x+r,y+r,180)):
                for n in range(5):
                    a=math.radians(angle+n*22.5)
                    u=cx+r*math.cos(a); d=cy+r*math.sin(a)+lean*(z-lo)/(hi-lo)
                    surf['vertices'].append([self.ex+u*self.ux+d*self.nx,self.ey+u*self.uy+d*self.ny,self.z+z])
            rings.append(start)
        for lower,upper in zip(rings,rings[1:]):
            for n in range(20):
                k=(n+1)%20
                surf['faces'].extend(([lower+n,lower+k,upper+k],[lower+n,upper+k,upper+n]))
        for n in range(1,19):
            surf['faces'].extend(([rings[0],rings[0]+n+1,rings[0]+n], [rings[-1],rings[-1]+n,rings[-1]+n+1]))

    def cylinder(self, kind, x, y, radius, lo, hi, color):
        self.prism(kind,Point(x,y).buffer(radius,quad_segs=4),lo,hi,color)

    def collision(self, polygon, lo, hi):
        self.model['collisionComponents'].append(list(orient(self.world(polygon),sign=1).exterior.coords)[:-1])
        self.model['collisionLimits'].append([self.z+lo,self.z+hi])

    def reserve(self, name, bounds):
        envelope = box(*bounds)
        if (not self.room.buffer(-.035).covers(envelope) or self.door_sweep.intersects(envelope)
                or self.passage.intersects(envelope) or any(s.intersects(envelope) for s in self.obstacles)):
            return False
        self.items.append(name)
        self.obstacles.append(envelope)
        return True

    def partition(self):
        panels = 0
        for low, high in ((self.left-.5,-.78),(.78,self.right+.5)):
            panel = self.room.intersection(box(low,self.divider,high,self.divider+.12))
            if panel.geom_type != 'Polygon' or panel.area < .10:
                continue
            self.partition_shapes.append(panel)
            parts = [panel] if panel.equals(panel.convex_hull) else shapely.constrained_delaunay_triangles(panel).geoms
            for p in parts:
                self.prism('partition',p,0,self.ceiling,PAINT,'paint')
                self.prism('partition skirting',p.buffer(.017,join_style=2),0,.115,CREAM)
                self.collision(p,0,self.ceiling)
            panels += 1
        head = box(-.78,self.divider,.78,self.divider+.12)
        if panels == 2 and self.room.covers(head):
            self.prism('partition lintel',head,2.15,self.ceiling,PAINT,'paint')
            self.collision(head,2.15,self.ceiling)
            for x in (-.78,.74):
                self.block('door casing',(x,self.divider-.027,x+.04,self.divider+.145),0,2.18,CREAM)
            self.block('door casing',(-.80,self.divider-.027,.80,self.divider+.145),2.15,2.205,CREAM)
        return panels

    def living(self,x,d):
        if not self.reserve('sofa, coffee table and woven rug',(x-1.23,d-2.36,x+1.23,d+.05)):
            return
        b=self.block
        for u in (-.91,.91):
            for v in (-.71,-.12):
                self.cylinder('sofa foot',x+u,d+v,.045,0,.115,WOOD)
        self.cushion('upholstered base',(x-1.075,d-.81,x+1.075,d-.045),.105,.36,FABRIC,'fabric')
        self.cushion('sofa back',(x-1.06,d-.21,x+1.06,d-.04),.29,.86,FABRIC,'fabric',.016)
        for side in (-1,1):
            a=x+side*.995
            self.cushion('sofa arm',(a-.10,d-.83,a+.10,d-.09),.29,.615,FABRIC,'fabric')
            c=x+side*.442
            self.cushion('sofa seat',(c-.436,d-.805,c+.436,d-.265),.33,.49,FABRIC,'fabric')
            self.cushion('sofa back cushion',(c-.418,d-.41,c+.418,d-.245),.46,.82,FABRIC,'fabric',.078)
        self.cushion('loose cushion',(x-.82,d-.56,x-.39,d-.39),.49,.82,TERRA,lean=.07)
        self.collision(box(x-1.1,d-.82,x+1.1,d-.02),0,.75)
        b('rug',(x-1.19,d-2.36,x+1.19,d-.56),.003,.011,(.40,.29,.22,1),'rug')
        for u in (-1.12,1.10):
            b('rug border',(x+u,d-2.31,x+u+.022,d-.70),.011,.013,CREAM)
        for v in (-2.25,-2.18,-.70):
            b('rug border',(x-1.145,d+v,x+1.145,d+v+.018),.011,.013,CREAM)
        self.table(x,d-1.54,1.12,.58,.42,'coffee table')
        b('closed notebook',(x-.28,d-1.7,x-.04,d-1.49),.423,.45,NAVY)
        self.cylinder('stoneware cup',x+.26,d-1.47,.046,.42,.51,CREAM)
        self.cylinder('coffee',x+.26,d-1.47,.035,.51,.513,(.14,.09,.05,1))

    def table(self,x,y,w,h,top,name):
        self.block(name,(x-w/2,y-h/2,x+w/2,y+h/2),top-.055,top,WOOD,'wood',.027)
        self.collision(box(x-w/2,y-h/2,x+w/2,y+h/2),top-.065,top)
        for dx in (-w/2+.08,w/2-.08):
            for dy in (-h/2+.08,h/2-.08):
                leg = (x+dx-.035,y+dy-.035,x+dx+.035,y+dy+.035)
                self.block(name+' leg',leg,.012,top-.055,WOOD,'wood')
                self.collision(box(*leg),.012,top-.055)

    def framed_prints(self,x):
        # Original geometric prints, attached to the partition above the sofa back.
        y = self.divider
        for index, offset in enumerate((-.43, .43)):
            u = x + offset
            self.block('walnut picture frame',(u-.315,y-.047,u+.315,y-.007),1.24,2.03,WOOD,'wood')
            self.block('paper mount',(u-.292,y-.052,u+.292,y-.048),1.263,2.007,CREAM)
            self.block('print ground',(u-.246,y-.055,u+.246,y-.052),1.322,1.949,(.51,.57,.53,1) if index else (.72,.63,.46,1))
            # Paint flat silhouettes in the vertical picture plane, preserving the light mount.
            for cx,cz,r,color in ((u-.087,1.78,.084,TERRA), (u+.078,1.61,.105,NAVY)):
                surf=self.surface('print ink',color,None)
                first=len(surf['vertices'])
                for k in range(24):
                    theta=k*2*math.pi/24
                    a=cx+r*math.cos(theta); depth=y-.057
                    surf['vertices'].append([self.ex+a*self.ux+depth*self.nx,self.ey+a*self.uy+depth*self.ny,self.z+cz+r*math.sin(theta)])
                surf['faces'].extend([first,first+i,first+i+1] for i in range(1,23))

    def ceiling_lamp(self,x,d):
        if not self.room.covers(Point(x,d)) or self.ceiling < 2.32:
            return
        top=self.ceiling-.008
        self.cylinder('pendant canopy',x,d,.086,top-.045,top,CREAM)
        self.cylinder('pendant flex',x,d,.009,top-.255,top-.04,IRON)
        self.cylinder('opal glass pendant',x,d,.128,top-.393,top-.237,CREAM)
        self.cylinder('pendant rim',x,d,.133,top-.399,top-.386,IRON)

    def kitchen(self,x,d):
        if not self.reserve('kitchen cabinets, sink and hob',(x-1.34,d-.68,x+1.34,d+.01)):
            return
        b=self.block
        b('kitchen plinth',(x-1.27,d-.48,x+1.27,d-.02),0,.10,IRON)
        b('kitchen carcass',(x-1.30,d-.57,x+1.30,d-.03),.10,.865,CREAM)
        b('worktop',(x-1.33,d-.64,x+1.33,d+.005),.865,.915,(.42,.39,.34,1),'stone')
        self.collision(box(x-1.31,d-.62,x+1.31,d),0,.915)
        for i in range(4):
            u=x-1.30+i*.65
            b('cabinet door',(u+.014,d-.601,u+.636,d-.574),.115,.85,(.56,.61,.53,1))
            b('cabinet handle',(u+.23,d-.627,u+.42,d-.595),.75,.776,IRON)
        b('kitchen backsplash',(x-1.30,d-.04,x+1.30,d-.012),.92,1.56,CREAM,'tile')
        b('oven fascia',(x+.685,d-.611,x+1.284,d-.606),.21,.73,IRON)
        b('oven glass',(x+.726,d-.615,x+1.244,d-.611),.282,.608,(.085,.105,.103,1))
        b('hob',(x+.64,d-.56,x+1.24,d-.075),.915,.929,IRON)
        for dx,dy,r in ((.79,-.42,.085),(1.08,-.22,.098)):
            self.cylinder('hob ring',x+dx,d+dy,r,.93,.933,(.56,.52,.46,1))
            self.cylinder('hob plate',x+dx,d+dy,r-.012,.933,.935,(.16,.16,.16,1))
        b('sink rim',(x-1.19,d-.55,x-.53,d-.1),.916,.929,(.6,.62,.60,1),None,.035)
        b('sink bowl',(x-1.14,d-.51,x-.58,d-.15),.93,.933,(.31,.36,.35,1),None,.05)
        self.cylinder('sink drain',x-.85,d-.33,.028,.933,.935,IRON)
        self.cylinder('tap',x-.83,d-.085,.018,.915,1.145,IRON)
        b('tap spout',(x-.85,d-.225,x-.81,d-.07),1.125,1.156,IRON)
        for i in (0,1):
            u=x-.60+i*.62
            b('wall cupboard',(u,d-.30,u+.60,d-.018),1.61,2.20,CREAM)
            b('wall cupboard face',(u+.018,d-.318,u+.584,d-.299),1.63,2.18,(.59,.63,.54,1))
            b('cupboard pull',(u+.21,d-.336,u+.39,d-.316),1.69,1.714,IRON)
        self.collision(box(x-.60,d-.32,x+.62,d-.018),1.61,2.20)

    def bedroom(self,x,d):
        if not self.reserve('double bed, duvet and bedside lamp',(x-1.1,d-2.16,x+1.52,d+.02)):
            return
        b=self.block
        b('bed frame',(x-.87,d-2.12,x+.87,d-.045),.145,.31,WOOD,'wood',.025)
        b('headboard',(x-.9,d-.115,x+.9,d-.015),.12,1.07,WOOD,'wood',.035)
        self.cushion('mattress',(x-.83,d-2.06,x+.83,d-.12),.30,.54,CREAM)
        self.cushion('linen duvet',(x-.845,d-2.08,x+.845,d-.67),.49,.595,(.62,.65,.59,1))
        b('folded blanket',(x-.85,d-2.01,x+.85,d-1.68),.594,.634,FABRIC,'fabric',.04)
        for c in (x-.41,x+.41):
            self.cushion('pillow',(c-.34,d-.56,c+.34,d-.17),.53,.67,(.87,.84,.73,1))
        self.collision(box(x-.87,d-2.1,x+.87,d-.04),0,.6)
        b('bedside cabinet',(x+.98,d-.49,x+1.47,d-.042),.02,.59,WOOD,'wood')
        b('drawer pull',(x+1.17,d-.51,x+1.30,d-.484),.40,.42,IRON)
        self.collision(box(x+.98,d-.49,x+1.47,d-.04),0,.59)
        self.lamp(x+1.23,d-.27,.59)

    def lamp(self,x,d,bottom):
        self.cylinder('lamp base',x,d,.114,bottom,bottom+.028,IRON)
        self.cylinder('lamp stem',x,d,.018,bottom+.028,bottom+.27,IRON)
        self.cylinder('lamp shade',x,d,.135,bottom+.25,bottom+.43,CREAM)

    def study(self,x,d):
        if not self.reserve('writing desk, chair and books',(x-.79,d-1.58,x+.79,d+.015)):
            return
        self.table(x,d-.385,1.52,.70,.75,'writing desk')
        self.lamp(x+.49,d-.32,.75)
        for i,color in enumerate((NAVY,TERRA,CREAM)):
            self.block('books',(x-.59+i*.015,d-.54,x-.29+i*.015,d-.26),.75+i*.037,.784+i*.037,color)
        self.chair(x,d-1.10)

    def chair(self,x,d):
        b=self.block
        b('chair seat',(x-.22,d-.22,x+.22,d+.22),.41,.46,WOOD,'wood',.035)
        b('chair back',(x-.215,d-.235,x+.215,d-.20),.53,.81,WOOD,'wood')
        for dx in (-.175,.175):
            for dy in (-.175,.175):
                b('chair legs',(x+dx-.021,d+dy-.021,x+dx+.021,d+dy+.021),0,.76 if dy<0 else .41,IRON)
        self.collision(box(x-.225,d-.23,x+.225,d+.22),0,.75)

    def dining(self,x,d):
        if not self.reserve('breakfast table, chair and bench',(x-.61,d-.97,x+.61,d+.97)):
            return
        self.table(x,d,1.16,.76,.745,'breakfast table')
        self.chair(x-.18,d-.72)
        # A fixed bench at the opposite side faces the dining table.
        self.block('bench',(x-.48,d+.55,x+.49,d+.90),.41,.47,WOOD,'wood',.025)
        for dx in (-.35,.35):
            self.block('bench leg',(x+dx-.032,d+.57,x+dx+.032,d+.89),.015,.41,WOOD,'wood')
        self.collision(box(x-.48,d+.55,x+.49,d+.90),0,.47)
        self.cylinder('stoneware bowl',x+.13,d,.115,.746,.824,TERRA)


def finish_walls(apt, footprint):
    """Reverse the actual cut wall faces onto the interior lining, including real openings."""
    model = apt.model
    meshes = list(model['visualSurfaces'])
    outline = list(orient(footprint,sign=1).exterior.coords)
    for a,b in zip(outline,outline[1:]):
        dx,dy=b[0]-a[0],b[1]-a[1]; length=math.hypot(dx,dy)
        axis=(dx/length,dy/length); inward=(-axis[1],axis[0]); shapes=[]
        for surf in meshes:
            if surf.get('kind')!='wall': continue
            verts=surf['vertices']
            for face in surf['faces']:
                pts=[verts[i] for i in face]
                if any(abs((x-a[0])*inward[0]+(y-a[1])*inward[1])>.008 for x,y,z in pts): continue
                triangle=Polygon([((x-a[0])*axis[0]+(y-a[1])*axis[1],z) for x,y,z in pts])
                if triangle.area>1.e-8: shapes.append(triangle)
        if not shapes: continue
        wall=unary_union(shapes)
        for low,high,inset,kind,color,finish in ((apt.z,apt.z+.11,.255,'wall skirting',CREAM,None),
                    (apt.z+.11,apt.z+apt.ceiling,.242,'interior lining',PAINT,'paint')):
            area=wall.intersection(box(0,low,length,high))
            mesh=apt.surface(kind,color,finish)
            for tri in shapely.constrained_delaunay_triangles(area).geoms:
                if tri.area<2.e-7:continue
                points=list(orient(tri,sign=-1).exterior.coords)[:-1]
                start=len(mesh['vertices']);mesh['vertices'].extend([a[0]+u*axis[0]+inset*inward[0],
                      a[1]+u*axis[1]+inset*inward[1],z] for u,z in points)
                mesh['faces'].append([start,start+1,start+2])


def furnish(model,footprint):
    apt=Apartment(model,footprint)
    for s in model['visualSurfaces']:
        if s.get('kind')=='interior_wall':
            s.update(detailFinish='paint', interiorDetail=True)
        if 'kind' in s: continue
        ground=max(p[2] for p in s['vertices'])<apt.z+.20
        s.update(kind='floor' if ground else 'ceiling', detailFinish='parquet' if ground else 'paint', interiorDetail=True)
    finish_walls(apt,footprint)
    count=apt.partition() if apt.depth>6.4 and apt.room.area>45 else 0
    left=(apt.left-.73)/2; right=(apt.right+.73)/2
    apt.living(left,apt.divider-.05)
    if count and apt.items:
        apt.framed_prints(left)
    apt.ceiling_lamp(left,apt.divider*.66)
    apt.kitchen(right,apt.divider-.045)
    apt.dining(right,apt.divider*.40)
    apt.bedroom(left,apt.depth-.44)
    apt.study(right,apt.depth-.44)
    apt.ceiling_lamp(0,apt.depth*.77)
    model['visualSurfaces'].extend(row for row in apt.groups.values() if row['faces'])
    # Partitions/furniture must preserve the central route and standing loot spawn sites.
    obstacles=unary_union(apt.obstacles)
    if obstacles.intersects(apt.passage) or obstacles.intersects(apt.door_sweep):
        raise ValueError('Furnishings block the route or the entrance swing')
    def clear_slot(slot):
        point=apt.local(Point(*slot['localXYZ'][:2]))
        return obstacles.distance(point)>.35 and (not count or abs(point.y-apt.divider)>.42 or abs(point.x)<.42)
    model['interior']['lootSlots']=[s for s in model['interior']['lootSlots'] if clear_slot(s)]
    free = apt.room.difference(unary_union([obstacles, *apt.partition_shapes]))
    route = box(-.73, 1.72, .73, apt.depth*.82)
    return {'partitions':count,'furniture':apt.items,'interior_finish_sets':9,
            'unreserved_floor_m2':round(free.area,3),
            'central_passage_m':1.46 if count and free.covers(route) else None}
