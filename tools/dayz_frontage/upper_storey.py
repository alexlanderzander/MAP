"""A geometry-checked two-flight staircase inside the reference building.

All room positions are a design choice, not a measured floor plan. The
staircase and its collision/roadway are real meshes, not a textured proxy.
"""
import math
import numpy as np
from shapely import constrained_delaunay_triangles, union_all
from shapely.geometry import Polygon, Point, LineString, box
from shapely.geometry.polygon import orient

GROUND=.04
UPPER=3.84
LANDING=(GROUND+UPPER)/2
WIDTH=1.44
DIVIDER=.22
U=3.60
D=3.45
RUN=(LANDING-GROUND)/.27
BACK=D+RUN+1.40
PLAYER_RADIUS=.42
UPPER_CEILING=7.35


def parts(polygon):
    return list(constrained_delaunay_triangles(polygon).geoms)


def plate_side_quads(poly,lo,hi):
    # Triangulated caps already have fixed winding; normalize boundary rings
    # independently because GEOS difference/union may return clockwise shells.
    poly=orient(poly,sign=1)
    for ring in [poly.exterior,*poly.interiors]:
        for a,b in zip(ring.coords[:-1],ring.coords[1:]):
            yield [(*a,lo),(*b,lo),(*b,hi),(*a,hi)]


def test_plate_side_winding():
    shape=box(0,0,6,4).difference(box(1,1,2,2))
    for poly in (orient(shape,sign=1),orient(shape,sign=-1),shape):
        quads=list(plate_side_quads(poly,3.64,3.84))
        if len(quads)!=8:
            raise AssertionError("Plate side count changed")
        for quad in quads:
            a,b,c=np.asarray(quad[:3]); normal=np.cross(b-a,c-a)[:2]
            normal/=np.linalg.norm(normal)
            middle=(a[:2]+b[:2])/2
            if poly.covers(Point(middle+normal*.01)) or not poly.covers(Point(middle-normal*.01)):
                raise AssertionError("Plate side normal does not face outside the solid")
    print("Plate side winding regression: 24 outward-facing quads passed")


def validate_upper_floor_finish(maker, floor):
    # Check the emitted visual faces, not just the selected material name.
    # The upper cap is a walkable floor; the lower cap and slab edges remain plaster.
    for mat,height,sign in (("floor",UPPER,1),("plaster",3.64,-1)):
        group=maker.groups[("interior_ceiling",mat)]
        vertices=np.asarray(group["vertices"])
        total=0.
        for face in group["faces"]:
            tri=vertices[face]
            if not np.allclose(tri[:,2],height,rtol=0,atol=1e-8):
                if mat=="floor":
                    raise ValueError("Floor finish applied to a non-walkable slab face")
                if np.allclose(tri[:,2],UPPER,rtol=0,atol=1e-8):
                    raise ValueError("Plaster still covers the upper floor")
                continue
            normal=np.cross(tri[1]-tri[0],tri[2]-tri[0])
            if sign*normal[2]<=0:
                raise ValueError("Upper slab cap winding changed")
            total+=abs(normal[2])*.5
        if abs(total-floor.area)>.001:
            raise ValueError(f"{mat} cap coverage differs from the slab footprint")
    print("Upper floor finish regression: floor top and plaster underside preserve slab area")


def extend(maker, source, footprint, front, P, roadway, slabs, receipt):
    test_plate_side_winding()
    # This design must remain inside the measured front building part. The
    # right-side shelf is intentionally omitted upstream to make room.
    hole=Polygon([P(U,D,0)[:2],P(U+2*WIDTH+DIVIDER,D,0)[:2],
                  P(U+2*WIDTH+DIVIDER,BACK,0)[:2],P(U,BACK,0)[:2]])
    if not front.buffer(-.10).covers(hole):
        raise ValueError("Stairwell does not fit the surveyed building")
    ground_obstacles=union_all([Polygon(c["plan"]) for c in maker.collision
                                if c["limits"][0]<GROUND+1.86 and c["limits"][1]>.08])
    old_obstacles=union_all([Polygon(c["plan"]) for c in maker.collision
                             if c["limits"][0]<UPPER and c["limits"][1]>.08])
    if old_obstacles.intersection(hole).area>.000001:
        raise ValueError("Stairwell overlaps existing collision")
    # Roof-height check on every overlapping surveyed roof face. A small
    # tolerance covers rounded shared XY vertices at the roof boundary.
    roof=[]
    for tri,n in zip(source.triangles,source.face_normals):
        if n[2]>.19 and tri[:,2].min()>6:
            poly=Polygon(tri[:,:2])
            if poly.area>1e-8:
                if tri[:,2].min()<UPPER_CEILING+.20 and poly.intersection(front).area>.0001:
                    raise ValueError("Upper storey would intersect a measured roof")
                roof.append(poly)
    if front.difference(union_all(roof).buffer(.002)).area>.005:
        raise ValueError("Upper floor lacks surveyed roof coverage")

    def add_road(tri):
        if Polygon([p[:2] for p in tri]).area<=1e-9:
            raise ValueError("Degenerate Roadway")
        tri=np.asarray(tri)
        if np.cross(tri[1]-tri[0],tri[2]-tri[0])[2]<0:tri=tri[::-1]
        i=len(roadway["vertices"])
        roadway["vertices"].extend(tri.tolist())
        roadway["faces"].append([i,i+1,i+2])

    def plate(poly,lo,hi,kind,mat,road=False,top_mat=None):
        triangles=parts(poly)
        if abs(sum(t.area for t in triangles)-poly.area)>.001:
            raise ValueError("Plate triangulation failed area conservation")
        for t in triangles:
            xy=list(orient(t,sign=1).exterior.coords)[:3]
            high=[[float(x),float(y),hi] for x,y in xy]
            low=[[float(x),float(y),lo] for x,y in xy]
            maker.tri(*high,kind,top_mat or mat)
            maker.tri(*low[::-1],kind,mat)
            slabs.append({"top":high,"thickness":hi-lo,"kind":kind})
            if road:add_road(high)
        for quad in plate_side_quads(poly,lo,hi):
            maker.quad(quad,kind,mat)
        return len(triangles)

    # Replace the previously solid ceiling, not just hide its visual mesh.
    maker.groups.pop(("interior_ceiling","plaster"))
    slabs[:]=[s for s in slabs if s["kind"]!="interior_ceiling"]
    floor=footprint.difference(hole)
    if floor.geom_type!="Polygon" or abs(floor.area+hole.area-footprint.area)>.001:
        raise ValueError("Stair opening changes the measured footprint")
    receipt["ceiling_slab_triangles"]=plate(floor,3.64,UPPER,"interior_ceiling","plaster",top_mat="floor")
    validate_upper_floor_finish(maker,floor)
    # The upper floor's top is already the upper face of that slab.
    # Restrict its Roadway to the front section; block side passages
    # into the as-yet unfurnished rear building parts.
    upper_area=front.difference(hole)
    if upper_area.geom_type!="Polygon":
        raise ValueError("Upper floor is not connected")
    for t in parts(upper_area):
        add_road([[x,y,UPPER] for x,y in list(orient(t,sign=1).exterior.coords)[:3]])
    ceiling_n=plate(front,UPPER_CEILING,UPPER_CEILING+.16,"upper_room_ceiling","plaster")

    def block(u,v,d,e,lo,hi,kind,mat,coll=True):
        if hi-lo<.005: return
        points=[P(u,d,lo),P(v,d,lo),P(v,e,lo),P(u,e,lo),
                P(u,d,hi),P(v,d,hi),P(v,e,hi),P(u,e,hi)]
        shape=Polygon([p[:2] for p in points[:4]])
        if not front.buffer(-.001).covers(shape):
            raise ValueError(f"{kind} crosses surveyed footprint")
        for f in ((0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)):
            maker.quad([points[i] for i in f],kind,mat)
        if coll:
            maker.collision.append({"plan":[p[:2].tolist() for p in points[:4]],
                                    "limits":[float(lo),float(hi)],"kind":kind})

    steps=math.ceil((LANDING-GROUND)/.15)
    dz=(LANDING-GROUND)/steps
    dd=RUN/steps
    for flight in (0,1):
        a=U+flight*(WIDTH+DIVIDER);b=a+WIDTH
        z0=GROUND if flight==0 else LANDING
        for i in range(steps):
            if flight==0:d,e=D+i*dd,D+(i+1)*dd
            else:d,e=D+RUN-(i+1)*dd,D+RUN-i*dd
            # The continuous Roadway passes over the leading edge of each
            # tread, with at most one riser of visual/physics difference.
            z=z0+i*dz
            block(a,b,d,e,GROUND-.02,z,"stair_tread","stone")
        za,zb=(GROUND,LANDING) if flight==0 else (UPPER,LANDING)
        q=[P(a,D,za),P(b,D,za),P(b,D+RUN,zb),P(a,D+RUN,zb)]
        add_road([q[0],q[1],q[2]])
        add_road([q[0],q[2],q[3]])
    block(U,U+2*WIDTH+DIVIDER,D+RUN,BACK,GROUND-.02,LANDING,
          "stair_mid_landing","stone")
    q=[P(U,D+RUN,LANDING),P(U+2*WIDTH+DIVIDER,D+RUN,LANDING),
       P(U+2*WIDTH+DIVIDER,BACK,LANDING),P(U,BACK,LANDING)]
    add_road([q[0],q[1],q[2]])
    add_road([q[0],q[2],q[3]])
    # Solid low-detail stairwell walls protect the open edges and provide
    # robust Geometry/View/Fire collision. The landing remains open between
    # both flights; the upper flight exit is never covered by the guard.
    end_u=U+2*WIDTH+DIVIDER
    for a,b in ((U-.065,U),(end_u,end_u+.065)):
        block(a,b,D,BACK,GROUND,UPPER+1.05,"stair_guard_wall","plaster")
    block(U+WIDTH,U+WIDTH+DIVIDER,D,D+RUN,GROUND,UPPER+1.05,"stair_divider","plaster")
    block(U-.065,end_u+.065,BACK,BACK+.065,GROUND,UPPER+1.05,"stair_back_guard","plaster")
    block(U,U+WIDTH+DIVIDER,D-.065,D,UPPER,UPPER+1.05,"stair_upper_guard","wood")

    # Enclose the upper storey along shared boundaries of the front and rear
    # building parts. No artificial external wall is added.
    shared=front.boundary.intersection(footprint.boundary.buffer(.00001))
    # Identify edges of the front part which are NOT on the full outer shell.
    for a,b in zip(front.exterior.coords[:-1],front.exterior.coords[1:]):
        edge=LineString([a,b])
        if edge.length<.05 or shared.buffer(.002).covers(edge):continue
        middle=edge.interpolate(.5,normalized=True)
        if middle.distance(footprint.boundary)<.005:continue
        points=np.asarray([a,b]);axis=points[1]-points[0];axis/=np.linalg.norm(axis)
        n=np.array([-axis[1],axis[0]])
        # The wall lies inside the measured total footprint on this seam.
        xy=[points[0]-.06*n,points[1]-.06*n,points[1]+.06*n,points[0]+.06*n]
        poly=Polygon(xy)
        if not footprint.buffer(.07).covers(poly):
            raise ValueError("Upper partition exceeds surveyed shared edge")
        pts=[np.r_[p,z] for z in (UPPER,UPPER_CEILING) for p in xy]
        for face in ((0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)):
            maker.quad([pts[i] for i in face],"upper_shared_partition","plaster")
        maker.collision.append({"plan":[p.tolist() for p in xy],
                                "limits":[UPPER,UPPER_CEILING],"kind":"upper_shared_partition"})

    # Prove a safe lower approach and upper exit from the planned stairs.
    # The actual ramp and treads are excluded only for this route-to-ramp
    # test (their physical collision is present in the exported model).
    # Door lintels above player height do not obstruct a ground approach.
    base_obstacles=ground_obstacles
    approach=[(0.,3.10),(3.,3.10),(3.10,2.99),(U+WIDTH/2,2.99),(U+WIDTH/2,D)]
    approach_line=LineString([P(u,d,GROUND)[:2] for u,d in approach])
    if not front.difference(base_obstacles).buffer(-PLAYER_RADIUS).buffer(.00001).covers(approach_line):
        raise ValueError("Stair approach intersects a ground-floor obstacle")
    # The approach may touch the stair opening only at the actual entry.
    if approach_line.buffer(PLAYER_RADIUS,cap_style="flat").intersection(
            hole.difference(Polygon([P(U,D,0)[:2],P(U+WIDTH,D,0)[:2],
                P(U+WIDTH,D+PLAYER_RADIUS,0)[:2],P(U,D+PLAYER_RADIUS,0)[:2]]))).area>.0001:
        raise ValueError("Stair approach crosses another flight")
    exit_u=U+WIDTH+DIVIDER+WIDTH/2
    exit_point=P(exit_u,D-1.10,UPPER)
    if not upper_area.buffer(-PLAYER_RADIUS).covers(Point(exit_point[:2])):
        raise ValueError("Upper landing has insufficient clearance")
    # Source Roadway adjacency is exact at all three junctions.
    route=[P(U+WIDTH/2,D,GROUND),P(U+WIDTH/2,D+RUN,LANDING),
           P(U+WIDTH/2,D+RUN+.70,LANDING),P(exit_u,D+RUN+.70,LANDING),
           P(exit_u,D+RUN,LANDING),P(exit_u,D,UPPER),exit_point]
    for a,b in zip(route,route[1:]):
        if abs(b[2]-a[2])/np.linalg.norm(b[:2]-a[:2])>.280001:
            raise ValueError("Roadway exceeds the conservative walking grade")
    receipt["upper_storey"]={
        "status":"SOURCE_GEOMETRY_CHECKED_NATIVE_TEST_PENDING",
        "floor_top_m":UPPER,"ceiling_bottom_m":UPPER_CEILING,
        "stair_flights":2,"visual_treads":2*steps,"stair_width_m":WIDTH,
        "riser_m":round(dz,5),"tread_depth_m":round(dd,5),
        "flight_run_m":round(RUN,5),"roadway_grade":.27,
        "opening_area_m2":round(hole.area,5),"upper_floor_area_m2":round(upper_area.area,5),
        "upper_ceiling_triangles":ceiling_n,
        "stair_opening_local_xy":[list(x) for x in hole.exterior.coords[:-1]],
        "route_local_xyz":[p.tolist() for p in route],
        "ground_approach_local_xyz":[P(u,d,GROUND).tolist() for u,d in approach],
        "upper_probe_local_xyz":exit_point.tolist(),
        "evidence":"Designed staircase and first upper storey within surveyed shell; not an original floor plan."
    }
    receipt["fitted_rooms"]+=" Right-hand shop shelf replaced by a two-flight stairwell; first upper storey fitted with structural floor and ceiling."
    return receipt
