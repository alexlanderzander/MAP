"""Model inferred Berlin courtyard joinery, drainage and a stone-and-render base in metres."""

from collections import defaultdict
import math

from shapely import union_all
from shapely.affinity import rotate
from shapely.geometry import LineString, Point, Polygon, box

import city_interiors as rooms
from prepare_haus_huth_window import cut_collision, cut_wall, solid

LIMESTONE = [.65, .62, .54, 1]
SANDSTONE = [.56, .51, .43, 1]
SASH = [.80, .77, .66, 1]
ZINC = [.30, .33, .31, 1]
SOOT = [.17, .18, .17, 1]
BRASS = [.57,.47,.26,1]


class WallDetails:
    """Deduplicate vertices by material while working in facade-aligned coordinates."""

    def __init__(self, start, axis):
        self.start = start
        self.axis = axis
        self.inward = -axis[1], axis[0]
        self.meshes = {}
        self.indices = defaultdict(dict)

    def local(self, p):
        u, d, h = p
        return (round(self.start[0] + self.axis[0]*u + self.inward[0]*d, 5),
                round(self.start[1] + self.axis[1]*u + self.inward[1]*d, 5), round(h, 5))

    def face(self, kind, color, points, finish=None):
        key = kind, tuple(color), finish
        if key not in self.meshes:
            self.meshes[key] = {"kind":kind, "vertices":[], "faces":[], "color":color}
            if finish:
                self.meshes[key]["detailFinish"] = finish
        mesh = self.meshes[key]
        indices = []
        for point in points:
            xyz = self.local(point)
            if xyz not in self.indices[key]:
                self.indices[key][xyz] = len(mesh["vertices"])
                mesh["vertices"].append(xyz)
            indices.append(self.indices[key][xyz])
        mesh["faces"].extend([[indices[0],indices[i],indices[i+1]] for i in range(1,len(indices)-1)])

    def mould(self, kind, color, left, right, profile, finish=None):
        """Extrude an ordered (depth, height) cross-section parallel to a facade."""
        if right-left < .015:
            return
        # Orient caps and perimeter in local (right, inward, up) coordinates.
        p = Polygon(profile)
        if not p.exterior.is_ccw:
            profile = list(reversed(profile))
        a = [(left,d,h) for d,h in profile]
        b = [(right,d,h) for d,h in profile]
        for k,j in [(i,(i+1)%len(a)) for i in range(len(a))]:
            self.face(kind,color,[a[k],a[j],b[j],b[k]],finish)
        self.face(kind,color,list(reversed(a)),finish)
        self.face(kind,color,b,finish)

    def block(self, kind, color, left, right, front, back, low, high, finish=None):
        self.mould(kind,color,left,right,[(front,low),(back,low),(back,high),(front,high)],finish)

    def pipe(self, u, depth, low, high, radius, kind, color):
        n = 8
        curve = [(u+radius*math.cos(i*2*math.pi/n), depth+radius*math.sin(i*2*math.pi/n))
                 for i in range(n)]
        for i in range(n):
            a,b = curve[i],curve[(i+1)%n]
            self.face(kind,color,[(*a,low),(*b,low),(*b,high),(*a,high)])


def visible_spans(wall, length, neighbors):
    # Clip bands and drainage to free facade lengths. An entire shared wall receives no detailing.
    start = wall.local((0.,-.10,0))[:2]
    end = wall.local((length,-.10,0))[:2]
    line = LineString([start,end])
    free = line.difference(neighbors.buffer(.15))
    spans = []
    for segment in getattr(free,"geoms",[free]):
        if segment.geom_type != "LineString" or segment.length < 1.:
            continue
        us = [line.project(Point(x,y)) for x,y in segment.coords]
        spans.append((max(.025,min(us)),min(length-.025,max(us))))
    return sorted(spans)


def opening_detail(wall, u, bottom, top, half, floor, index):
    """Reveal, recessed box frame, inner glazing bars and profiled drip sill."""
    left,right = u-half,u+half
    wall.face("reveal",SANDSTONE,[(left,0,bottom),(left,.26,bottom),(left,.26,top),(left,0,top)])
    wall.face("reveal",SANDSTONE,[(right,0,top),(right,.26,top),(right,.26,bottom),(right,0,bottom)])
    wall.face("reveal",SANDSTONE,[(left,0,top),(left,.26,top),(right,.26,top),(right,0,top)])
    front,back = .105,.188
    width = .080
    for lo,hi in ((left,left+width),(right-width,right)):
        wall.block("sash",SASH,lo,hi,front,back,bottom,top)
    for low,high in ((bottom,bottom+width),(top-width,top)):
        wall.block("sash",SASH,left+width,right-width,front,back,low,high)
    # Sill slope, overhang, underside drip edge and shadow line are modeled separately from plaster.
    wall.mould("sill",LIMESTONE,left-.092,right+.092,
               [(-.147,bottom-.052),(-.122,bottom-.080),(.22,bottom-.052),(.22,bottom+.016),(-.147,bottom-.016)],"stone")
    # Small roughcast return on either side plus the projecting lintel; the middle floors
    # use a modest head moulding, while upper courtyard windows have simpler casings.
    casing = .092 if floor in (1,2) else .062
    for lo,hi in ((left-casing,left),(right,right+casing)):
        wall.block("window_surround",LIMESTONE,lo,hi,-.033,.006,bottom+.004,top+.065)
    wall.mould("lintel",LIMESTONE,left-casing,right+casing,
               [(-.048,top+.002),(.005,top+.002),(.005,top+.130),(-.075,top+.113)],"stone")
    if floor in (1,2):
        wall.mould("lintel_cap",LIMESTONE,left-.118,right+.118,
                   [(-.13,top+.14),(-.077,top+.101),(.004,top+.101),(.004,top+.176),(-.13,top+.167)])
    if not floor:
        # Courtyard hopper transom and a fixed side light surround an open central sash.
        # The narrow opaque-glass pieces get matching convex collision in decorate().
        rail = top - .34
        divider = left + half*.67
        wall.block("sash", SASH, left+width,right-width,.115,.190,rail-.035,rail+.035)
        wall.block("sash", SASH, divider-.033,divider+.033,.118,.190,bottom+width,rail-.035)
        for x0,x1,h0,h1 in ((left+width,right-width,rail+.035,top-width),
                             (left+width,divider-.033,bottom+width,rail-.035)):
            wall.face("pane", [.27,.34,.335,1],
                      [(x0,.195,h0),(x1,.195,h0),(x1,.195,h1),(x0,.195,h1)], "glass")
        return
    # Both sash leaves and their transom sit forward of individually colored pane fields.
    transit = top-.46
    wall.block("sash",SASH,u-.030,u+.030,.125,.178,bottom+width,top-width)
    wall.block("sash",SASH,left+width,right-width,.120,.181,transit-.032,transit+.032)
    # An unobserved apartment's shutter/curtain position is a deterministic design choice.
    # The opaque upper floor remains sealed; these shallow surfaces are visible behind its sash.
    salt = int(round(wall.start[0]*17 + wall.start[1]*31))
    state = (salt + 3*index + 5*floor) % 9
    glass = ([.17,.25,.28,1], [.25,.33,.35,1], [.34,.38,.35,1],
             [.21,.27,.28,1], [.31,.37,.39,1], [.30,.29,.25,1])
    tone = (salt + floor*7 + index*13) % len(glass)
    for side,(lo,hi) in enumerate(((left+width,u-.030),(u+.030,right-width))):
        for row,(low,high) in enumerate(((bottom+width,transit-.032),(transit+.032,top-width))):
            color = glass[(tone + row + (side if floor%3 == 0 else 0)) % len(glass)]
            wall.face("pane",color,[(lo,.225,low),(hi,.225,low),(hi,.225,high),(lo,.225,high)])
        if state == 0:
            stop = bottom + .63 + .16*((floor+side)%3)
            shade = [.62,.56,.43,1] if index%2 else [.65,.65,.57,1]
            wall.face("roller_blind",shade,[(lo,.206,stop),(hi,.206,stop),
                                           (hi,.206,top-width),(lo,.206,top-width)])
            wall.block("blind_rail",[.37,.36,.32,1],lo,hi,.185,.207,stop,stop+.032)
        elif state == 1:
            # Alternating slat angle catches a shadow line even from the courtyard.
            for n in range(8):
                h = top-width-.016-n*.085
                wall.face("venetian_blind",[.56,.56,.51,1],[(lo,.185,h-.061),(hi,.185,h-.061),
                                                          (hi,.208,h),(lo,.208,h)])
        elif state in (2,3):
            # Pleated side curtains gather at mid height and widen at the hem.
            width_top = (hi-lo)*(.48 if state == 2 else .78)
            anchor, sign = (lo,1) if not side else (hi,-1)
            def curtain_point(t, width_scale, h):
                depth = .198 + .015*math.cos(t*4*math.pi)
                return anchor+sign*t*width_top*width_scale,depth,h
            heights = ((top-width,1.),(transit-.12,.72),(bottom+.59,.47),(bottom+width+.06,.85))
            for (h0,w0),(h1,w1) in zip(heights,heights[1:]):
                for k in range(8):
                    t0,t1 = k/8,(k+1)/8
                    panel = [curtain_point(t0,w1,h1),curtain_point(t1,w1,h1),
                             curtain_point(t1,w0,h0),curtain_point(t0,w0,h0)]
                    shade = .91 if k%4 in (0,3) else 1.
                    linen = [.64*shade,.59*shade,.51*shade,1]
                    wall.face("curtain",linen,panel)
    return ("roller_shade" if state == 0 else "slatted_blind" if state == 1
            else "pleated_curtains" if state in (2,3) else "clear_glazing")


def base_courses(wall, spans, length, eaves, storey, door_u, threshold):
    for lo,hi in spans:
        segments = [(lo,hi)]
        if door_u is not None:
            segments = [(lo,min(hi,door_u-.68)),(max(lo,door_u+.68),hi)]
        for a,b in segments:
            if b-a < .1:
                continue
            wall.block("foundation", [.37,.34,.30,1],a,b,-.042,.002,0,.52,"stone")
            wall.mould("plinth_cap",LIMESTONE,a,b,[(-.096,.52),(-.074,.49),(.002,.49),(.002,.595),(-.096,.575)])
        for name, datum, depth, height in (("floor_band", storey-.22,.115,.15),
                                          ("eaves",eaves-.27,.205,.21)):
            wall.mould(name,SANDSTONE,lo,hi,[(-.04,datum),(.003,datum),(.003,datum+height),
                                           (-depth,datum+height),(-depth,datum+height*.65),
                                           (-.06,datum+height*.37)])
        # Galvanized conductor, three raised collars and wall brackets. Keep away from the opening.
        u = hi-.255
        if hi-lo > 6 and (door_u is None or abs(u-door_u)>1.35):
            wall.pipe(u,-.120,.21,eaves-.072,.057,"rainwater_pipe",ZINC)
            for h in (1.12,storey+.27,eaves-1.15):
                wall.pipe(u,-.120,h,h+.055,.068,"pipe_collar",SOOT)
                wall.block("pipe_bracket",SOOT,u-.07,u+.07,-.07,-.011,h+.014,h+.044)
    if door_u is None:
        return
    # Jambs are entirely outside the 1.35-m clear opening. The threshold is visually flush.
    u = door_u
    top = threshold+2.18
    for a,b in ((u-.831,u-.684),(u+.684,u+.831)):
        wall.block("door_jamb",SANDSTONE,a,b,-.084,.005,threshold,top+.14,"stone")
    wall.mould("door_header",LIMESTONE,u-.88,u+.88,
               [(-.125,top+.022),(-.05,top+.006),(.004,top+.006),(.004,top+.23),(-.14,top+.193)],"stone")
    wall.mould("threshold",LIMESTONE,u-.675,u+.675,[(-.15,threshold-.032),(.09,threshold-.032),
                                                     (.09,threshold+.003),(-.15,threshold-.010)],"stone")
    # Wall-mounted courtyard buzzer, six separate pushbuttons and label inserts.
    wall.block("intercom_plate",SOOT,u+.898,u+1.063,-.049,-.002,1.075,1.37)
    for row in range(6):
        y = 1.099+row*.039
        wall.block("buzzer_label",[.73,.70,.60,1],u+.911,u+.998,-.056,-.049,y,y+.022)
        wall.block("buzzer_button",BRASS,u+1.012,u+1.045,-.068,-.049,y,y+.019)


def decorate(model, footprint, eaves, bay_width, neighbors):
    entry = model["interior"]["entrance"]["localXYZ"]
    edges = list(footprint.exterior.coords)
    ground = upper = facades = upper_glazed = 0
    treatments = {}
    floors = max(1,min(12,round(eaves/3.20)))
    storey = eaves/floors
    for start,end in zip(edges,edges[1:]):
        length = math.dist(start,end)
        if length < 3:
            continue
        axis = ((end[0]-start[0])/length,(end[1]-start[1])/length)
        wall = WallDetails(start,axis)
        spans = visible_spans(wall,length,neighbors)
        if not spans:
            continue
        facades += 1
        delta = (entry[0]-start[0],entry[1]-start[1])
        door_u = delta[0]*axis[0] + delta[1]*axis[1]
        if abs(delta[0]*wall.inward[0]+delta[1]*wall.inward[1]) > .02 or not 0 <= door_u <= length:
            door_u = None
        bays = max(1,min(6,int(length/bay_width)))
        for index in range(bays):
            u = length*(index+.5)/bays
            half = min(.72, length/bays*.26)
            if not any(lo+.25 <= u-half and u+half <= hi-.25 for lo,hi in spans):
                continue
            center = wall.local((u,0,0))[:2]
            for floor in range(floors):
                if floor == 0 and math.dist(entry[:2],center) < half+.99:
                    continue
                bottom = (0.90 if floor == 0 else .73) + floor*storey
                top = min(bottom+(1.49 if not floor else 1.86), (floor+1)*storey-.40)
                aperture = box(u-half,bottom,u+half,top)
                for i,mesh in enumerate(model["visualSurfaces"]):
                    if mesh.get("kind") != "wall":
                        continue
                    try:
                        clipped,_ = cut_wall(mesh,start,axis,wall.inward,aperture)
                    except ValueError:
                        continue
                    model["visualSurfaces"][i] = clipped
                    break
                else:
                    continue
                treatment = opening_detail(wall,u,bottom,top,half,floor,index)
                if not floor:
                    pocket = rooms.rectangle(center,axis,wall.inward,half,-.05,.54)
                    parts,limits = cut_collision(model,pocket,bottom,top)
                    probe = wall.local((u,.12,(bottom+top)/2))
                    if solid(parts,limits,probe):
                        raise ValueError("Ground-floor window center remains obstructed")
                    left,right = u-half,u+half
                    for x0,x1,h0,h1 in ((left,right,top-.375,top),
                                         (left,left+half*.67+.033,bottom,top-.375)):
                        pane = [wall.local((x,d,0))[:2] for x,d in
                                ((x0,.105),(x1,.105),(x1,.205),(x0,.205))]
                        parts.append(pane)
                        limits.append((h0,h1))
                    model.update(collisionComponents=parts,collisionLimits=limits)
                    ground += 1
                else:
                    upper += 1
                    upper_glazed += 4
                    treatments[treatment] = treatments.get(treatment,0) + 1
        base_courses(wall,spans,length,eaves,storey,door_u,entry[2])
        model["visualSurfaces"].extend(wall.meshes.values())
    return {"ground_window_openings":ground,"upper_window_recesses":upper,
            "inferred_storeys":floors,"inferred_window_treatments":treatments,"inferred_glazed_panes":upper_glazed,"detailed_exposed_facades":facades}


def door_joinery(model, plan):
    """Add leaf skins, raised moulding, latch and pulls to the animated visual selection."""
    a,b,c,_ = plan["slabCornersHorizontal"]
    width = math.dist(b,c)
    axis = ((c[0]-b[0])/width,(c[1]-b[1])/width)
    center = ((a[0]+b[0])/2,(a[1]+b[1])/2)
    wall = WallDetails(center,axis)
    # orient wall depth toward the interior, independent of the footprint winding
    thickness = math.dist(a,b)
    wall.inward = (b[0]-a[0])/thickness,(b[1]-a[1])/thickness
    lo,hi = plan["bounds"]
    wood = [.35,.22,.13,1]
    footprints = []
    for direction in (-1,1):
        def skin(kind, finish, x0,x1,h0,h1, d0,d1, color=wood):
            if x0 < .37:
                # A recessed hinge jamb passes close to the open leaf. Keep hinge-side
                # bead at 7 mm projection; the latch-side panels can have deeper moulding.
                d0, d1 = min(d0,.003), min(d1,.007)
            d = [direction*(thickness/2+v) for v in (d0,d1)]
            footprints.append(Polygon([wall.local((u,v,0))[:2]
                                        for u,v in ((x0,d[0]),(x1,d[0]),(x1,d[1]),(x0,d[1]))]))
            wall.block("door_"+kind,color,x0,x1,min(d),max(d),h0,h1,finish)
        skin("skin","wood",.008,width-.008,lo+.008,hi-.008,.001,.003)
        for x0,x1 in ((.085,width*.5-.035),(width*.5+.035,width-.085)):
            for h0,h1 in ((lo+.15,lo+.73),(lo+.88,hi-.14)):
                skin("raised_panel","wood",x0+.041,x1-.041,h0+.043,h1-.043,.003,.016)
                for left,right in ((x0,x0+.039),(x1-.039,x1)):
                    skin("bead","wood",left,right,h0,h1,.003,.027)
                for low,high in ((h0,h0+.039),(h1-.039,h1)):
                    skin("bead","wood",x0+.039,x1-.039,low,high,.003,.027)
        x = width-.13
        skin("escutcheon","metal",x-.023,x+.023,lo+.89,lo+1.09,.003,.015)
        skin("handle_boss","metal",x-.021,x+.021,lo+1.026,lo+1.066,.013,.052)
        skin("lever","metal",x-.115,x+.018,lo+1.028,lo+1.060,.048,.071)
        skin("kickplate","metal",.04,width-.04,lo+.024,lo+.112,.003,.010)
    obstacles = union_all([Polygon(r) for r,(low,high) in
                           zip(model["collisionComponents"],model["collisionLimits"],strict=True)
                           if low < hi and high > lo])
    clearance = math.inf
    for shape in footprints:
        padding = max(math.dist(center,p) for p in shape.exterior.coords)*math.radians(.25)/math.cos(math.pi/64)
        # The Lipschitz padding bounds the unsampled motion between two consecutive angles.
        clearance = min(clearance, min(obstacles.distance(rotate(shape,-i*.5,origin=center))
                                        for i in range(181)) - padding)
    if not math.isfinite(clearance) or clearance <= 0:
        raise ValueError(f"Insufficient angular sweep clearance for moving door joinery: {clearance:.5f} m")
    for mesh in wall.meshes.values():
        mesh["doorPart"] = True
        model["visualSurfaces"].append(mesh)
    return {"moving_door_detail_triangles":sum(len(s["faces"]) for s in wall.meshes.values()),
            "moving_hardware_clearance_m":round(clearance,6)}
