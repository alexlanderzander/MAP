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


def block_quads(P,u,v,d,e,lo,hi,adjacent_d=(None,None),omit_bottom=False,front_spans=None,omit_top=False):
    """Visual boundary of a box, clipped only at known adjoining tread faces."""
    points=[P(u,d,lo),P(v,d,lo),P(v,e,lo),P(u,e,lo),
            P(u,d,hi),P(v,d,hi),P(v,e,hi),P(u,e,hi)]
    faces=((0,3,2,1),(4,5,6,7),(1,2,6,5),(3,0,4,7))
    for i,f in enumerate(faces):
        if (i==0 and omit_bottom) or (i==1 and omit_top):
            continue
        yield [points[i] for i in f]
    for depth,neighbor,reverse in ((d,adjacent_d[0],False),(e,adjacent_d[1],True)):
        spans=front_spans if not reverse and front_spans is not None else [(u,v,neighbor)]
        for a,b,neighbor_top in spans:
            bottom=lo if neighbor_top is None else max(lo,neighbor_top)
            if bottom>=hi:
                continue
            quad=[P(a,depth,bottom),P(b,depth,bottom),P(b,depth,hi),P(a,depth,hi)]
            yield quad[::-1] if reverse else quad


def bottom_embedded_in_ground(slabs,shape,z,upper=None):
    """Prove ground slab coverage of a visual face or an entire solid."""
    if not math.isfinite(z) or (upper is not None and (not math.isfinite(upper) or upper<=z)):
        raise ValueError("Invalid stair height interval")
    support=[]
    for slab in slabs:
        if slab["kind"]!="interior_ground_floor":
            continue
        top=np.asarray(slab["top"],dtype=float)
        thickness=float(slab["thickness"])
        if top.shape!=(3,3) or not np.isfinite(top).all() or not math.isfinite(thickness):
            raise ValueError("Invalid ground slab data")
        if not np.allclose(top[:,2],top[0,2],rtol=0,atol=1e-8) or thickness<=0:
            raise ValueError("Invalid ground slab height")
        ceiling=float(top[:,2].min())
        if top[:,2].max()-thickness+1e-6<z and (z<ceiling-1e-6 if upper is None else upper<=ceiling):
            support.append(Polygon(top[:,:2]))
    return bool(support) and union_all(support).covers(shape)


def trim_ground_covered_stair_sides(slabs,shape,lo,hi,quads):
    """Remove residual sides only when the entire tread is strictly inside the slab footprint."""
    if bottom_embedded_in_ground(slabs,shape.buffer(.00001),lo,hi):
        return []
    return quads


def test_ground_covered_stair_sides():
    slabs=[{"kind":"interior_ground_floor","top":tri,"thickness":.16}
           for tri in ([[0,0,.04],[2,0,.04],[2,2,.04]],
                       [[0,0,.04],[2,2,.04],[0,2,.04]])]
    shape=box(.2,.2,1.8,1.8)
    P=lambda u,d,z: np.array([u,d,z])
    quads=list(block_quads(P,.2,1.8,.2,1.8,.02,GROUND,omit_bottom=True,omit_top=True))
    if len(quads)!=4 or trim_ground_covered_stair_sides(slabs,shape,.02,GROUND,quads):
        raise AssertionError("Buried tread retained redundant side faces")
    for support,candidate,lo,hi in (
            (slabs,box(0,.2,1.8,1.8),.02,.04),
            (slabs,box(.000001,.2,1.8,1.8),.02,.04),
            (slabs[:1],shape,.02,.04),
            (slabs,shape,-.121,.04),
            (slabs,shape,.02,.041)):
        if trim_ground_covered_stair_sides(support,candidate,lo,hi,quads) is not quads:
            raise AssertionError("Exposed or boundary-adjacent tread sides removed")
    print("Buried stair side regression: 6 coverage cases passed")


def test_embedded_stair_bottom():
    # A rectangle supported across a triangulation seam is fully buried.
    P=lambda u,d,z: np.array([u,d,z])
    slabs=[{"kind":"interior_ground_floor","top":tri,"thickness":.16}
           for tri in ([[0,0,.04],[2,0,.04],[2,2,.04]],
                       [[0,0,.04],[2,2,.04],[0,2,.04]])]
    shape=box(.2,.2,1.8,1.8)
    if not bottom_embedded_in_ground(slabs,shape,.02):
        raise AssertionError("Buried stair bottom was not identified")
    for candidate,z in ((shape,.04),(shape,-.12),(shape,.05),(shape,-.13),
                        (box(-.1,.2,1.8,1.8),.02)):
        if bottom_embedded_in_ground(slabs,candidate,z):
            raise AssertionError("An exposed or partially supported bottom would be removed")
    if bottom_embedded_in_ground(slabs[:1],shape,.02):
        raise AssertionError("A gap in ground support would be ignored")
    baseline=list(block_quads(P,.2,1.8,.2,1.8,.02,1.0))
    reduced=list(block_quads(P,.2,1.8,.2,1.8,.02,1.0,omit_bottom=True))
    if len(reduced)!=5 or any(not np.array_equal(a,b) for a,b in zip(reduced,baseline[1:])):
        raise AssertionError("Removing the bottom changed an exposed face")
    print("Embedded stair bottom regression: 8 cases passed")


def test_ground_covered_stair_collision():
    slabs=[{"kind":"interior_ground_floor","top":tri,"thickness":.16}
           for tri in ([[0,0,.04],[2,0,.04],[2,2,.04]],
                       [[0,0,.04],[2,2,.04],[0,2,.04]])]
    shape=box(.2,.2,1.8,1.8)
    if not bottom_embedded_in_ground(slabs,shape,.02,.04):
        raise AssertionError("Ground slabs must cover the entire first tread volume")
    for support,candidate,lo,hi in (
            (slabs,shape,.02,.040000001),
            (slabs,shape,-.121,.04),
            (slabs[:1],shape,.02,.04),
            (slabs,box(-.1,.2,1.8,1.8),.02,.04)):
        if bottom_embedded_in_ground(support,candidate,lo,hi):
            raise AssertionError("Partially exposed stair collision would be removed")
    for hi in (.02,float("nan")):
        try:
            bottom_embedded_in_ground(slabs,shape,.02,hi)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid collision height accepted")
    print("Ground-covered stair collision regression: 7 cases passed")


def test_flush_stair_top():
    # The first tread is flush with the already emitted floor cap. A second
    # coplanar top with another material would create Z-fighting.
    P=lambda u,d,z: np.array([u,d,z])
    baseline=list(block_quads(P,.2,1.8,.2,1.8,.02,GROUND,omit_bottom=True))
    clipped=list(block_quads(P,.2,1.8,.2,1.8,.02,GROUND,omit_bottom=True,omit_top=True))
    if len(baseline)!=5 or len(clipped)!=4:
        raise AssertionError("Unexpected flush stair cap count")
    if not all(p[2]==GROUND for p in baseline[0]):
        raise AssertionError("Expected the first face to be the tread cap")
    if any(not np.array_equal(a,b) for a,b in zip(clipped,baseline[1:])):
        raise AssertionError("Removing the flush cap changed a side face")
    print("Flush stair cap regression: coplanar top removed, four side faces preserved")


def test_stair_tread_seams():
    # For both ascent directions, the union boundary has one exposed riser
    # per internal seam. End faces and the four other box faces stay intact.
    P=lambda u,d,z: np.array([u,d,z])
    steps=math.ceil((LANDING-GROUND)/.15)
    dz=(LANDING-GROUND)/steps
    lo=GROUND-.02
    for start in (GROUND,LANDING):
        heights=[start+i*dz for i in range(steps)]
        for row in (heights,heights[::-1]):
            quads=[]
            for i,hi in enumerate(row):
                adjacent=(row[i-1] if i else None,row[i+1] if i+1<steps else None)
                emitted=list(block_quads(P,0,WIDTH,i,i+1,lo,hi,adjacent))
                baseline=list(block_quads(P,0,WIDTH,i,i+1,lo,hi))
                if any(not np.array_equal(a,b) for a,b in zip(emitted[:4],baseline[:4])):
                    raise AssertionError("Tread non-seam faces changed")
                quads.extend(emitted)
            if len(quads)!=6*steps-(steps-1):
                raise AssertionError("Unexpected tread seam face count")
            for i in range(1,steps):
                seam=[np.asarray(q) for q in quads if all(p[1]==i for p in q)]
                if len(seam)!=1:
                    raise AssertionError("Tread seam has hidden or missing faces")
                q=seam[0]
                normal=np.cross(q[1]-q[0],q[2]-q[0])
                if (not np.isclose(q[:,2].min(),min(row[i-1],row[i])) or
                    not np.isclose(q[:,2].max(),max(row[i-1],row[i])) or
                    not np.isclose(normal[1],WIDTH*(row[i-1]-row[i]))):
                    raise AssertionError("Exposed stair riser extent or winding changed")
            for depth,hi in ((0,row[0]),(steps,row[-1])):
                end=[np.asarray(q) for q in quads if all(p[1]==depth for p in q)]
                if len(end)!=1 or end[0][:,2].min()!=lo or end[0][:,2].max()!=hi:
                    raise AssertionError("Tread end face changed")
    print("Stair seam regression: 48 internal risers checked in both directions")


def test_landing_seam():
    P=lambda u,d,z: np.array([u,d,z])
    lo=GROUND-.02
    steps=math.ceil((LANDING-GROUND)/.15)
    dz=(LANDING-GROUND)/steps
    last=GROUND+(steps-1)*dz
    u=U; v=u+2*WIDTH+DIVIDER; d=10.; e=11.4
    spans=[(u,u+WIDTH,last),(u+WIDTH,u+WIDTH+DIVIDER,None),(u+WIDTH+DIVIDER,v,LANDING)]
    baseline=list(block_quads(P,u,v,d,e,lo,LANDING))
    landing=list(block_quads(P,u,v,d,e,lo,LANDING,front_spans=spans))
    lower=list(block_quads(P,u,u+WIDTH,d-1,d,lo,last,(None,LANDING)))
    upper=list(block_quads(P,u+WIDTH+DIVIDER,v,d-1,d,lo,LANDING,(None,LANDING)))
    if not all(np.array_equal(a,b) for a,b in zip(baseline[:4],landing[:4])) or not np.array_equal(baseline[-1],landing[-1]):
        raise AssertionError("Non-seam landing face changed")
    seam=[np.asarray(q) for q in landing+lower+upper if all(p[1]==d for p in q)]
    if len(seam)!=2:
        raise AssertionError("Hidden or missing landing seam faces")
    for q,(a,b,top) in zip(seam,spans[:2]):
        bottom=lo if top is None else top
        if not (np.isclose(q[:,0].min(),a) and np.isclose(q[:,0].max(),b)
                and np.isclose(q[:,2].min(),bottom) and np.isclose(q[:,2].max(),LANDING)
                and np.isclose(np.cross(q[1]-q[0],q[2]-q[0])[1],-(b-a)*(LANDING-bottom))):
            raise AssertionError("Landing seam extent or winding changed")
    if len(landing)+len(lower)+len(upper)!=3*6-1:
        raise AssertionError("Landing seam face budget changed")
    print("Landing seam regression: one net quad removed; exposed riser preserved")


def extend(maker, source, footprint, front, P, roadway, slabs, receipt):
    test_plate_side_winding()
    test_stair_tread_seams()
    test_embedded_stair_bottom()
    test_landing_seam()
    test_ground_covered_stair_collision()
    test_flush_stair_top()
    test_ground_covered_stair_sides()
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

    buried_bottoms=0
    covered_collision=0
    covered_visual_tops=0
    covered_visual_side_quads=0

    def block(u,v,d,e,lo,hi,kind,mat,coll=True,adjacent_d=(None,None),front_spans=None):
        nonlocal buried_bottoms, covered_collision, covered_visual_tops, covered_visual_side_quads
        if hi-lo<.005: return
        points=[P(u,d,lo),P(v,d,lo),P(v,e,lo),P(u,e,lo),
                P(u,d,hi),P(v,d,hi),P(v,e,hi),P(u,e,hi)]
        shape=Polygon([p[:2] for p in points[:4]])
        if not front.buffer(-.001).covers(shape):
            raise ValueError(f"{kind} crosses surveyed footprint")
        omit_bottom=kind in ("stair_tread","stair_mid_landing") and bottom_embedded_in_ground(slabs,shape,lo)
        # The ground floor already emits the top at GROUND. Only suppress a
        # tread cap after proving its whole footprint and height are covered.
        covered_tread=(kind=="stair_tread" and hi<=GROUND and
                       bottom_embedded_in_ground(slabs,shape,lo,hi))
        buried_bottoms+=int(omit_bottom)
        covered_visual_tops+=int(covered_tread)
        quads=list(block_quads(P,u,v,d,e,lo,hi,adjacent_d,omit_bottom=omit_bottom,
                              front_spans=front_spans,omit_top=covered_tread))
        if covered_tread and omit_bottom:
            trimmed=trim_ground_covered_stair_sides(slabs,shape,lo,hi,quads)
            covered_visual_side_quads+=len(quads)-len(trimmed)
            quads=trimmed
        for quad in quads:
            maker.quad(quad,kind,mat)
        # The first tread can be entirely inside the already exported
        # solid ground slabs. Preserve Roadway and any unproven visual sides,
        # but avoid a duplicate collision component after full volume coverage.
        if coll and covered_tread:
            covered_collision+=1
        elif coll:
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
            prev=z0+(i-1)*dz if i else None
            nxt=z0+(i+1)*dz if i+1<steps else None
            adjacent=(prev,nxt) if flight==0 else (nxt,prev)
            if (flight==0 and i==steps-1) or (flight==1 and i==0):
                adjacent=(adjacent[0],LANDING)
            block(a,b,d,e,GROUND-.02,z,"stair_tread","stone",adjacent_d=adjacent)
        za,zb=(GROUND,LANDING) if flight==0 else (UPPER,LANDING)
        q=[P(a,D,za),P(b,D,za),P(b,D+RUN,zb),P(a,D+RUN,zb)]
        add_road([q[0],q[1],q[2]])
        add_road([q[0],q[2],q[3]])
    # The landing shares its front face with both flights. Keep the exposed
    # last riser and conservatively retain the central divider span.
    landing_front=[(U,U+WIDTH,GROUND+(steps-1)*dz),
                   (U+WIDTH,U+WIDTH+DIVIDER,None),
                   (U+WIDTH+DIVIDER,U+2*WIDTH+DIVIDER,LANDING)]
    block(U,U+2*WIDTH+DIVIDER,D+RUN,BACK,GROUND-.02,LANDING,
          "stair_mid_landing","stone",front_spans=landing_front)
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
        "internal_tread_triangles_removed":4*(steps-1),
        "buried_stair_bottom_triangles_removed":2*buried_bottoms,
        "landing_seam_triangles_removed":2,
        "ground_covered_stair_collision_components_removed":covered_collision,
        "ground_covered_stair_top_triangles_removed":2*covered_visual_tops,
        "ground_covered_stair_side_triangles_removed":2*covered_visual_side_quads,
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
