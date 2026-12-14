"""Survey-anchored ground-floor fitout; inferred game layout, not a real floor plan."""
from __future__ import annotations

import numpy as np
from shapely import constrained_delaunay_triangles, union_all
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.polygon import orient
import upper_storey

FLOOR=.04
CEILING=3.64
CEILING_TOP=3.84
RADIUS=.42


def polygon_parts(shape):
    return list(shape.geoms) if hasattr(shape,"geoms") else [shape]


def ground_slab_sides(footprint):
    # Both caps have fixed winding; GEOS union rings need the same
    # orientation normalization as the upper-storey plates.
    for kind,lo,hi,mat in (("interior_ground_floor",-.12,FLOOR,"floor"),
                           ("interior_ceiling",CEILING,CEILING_TOP,"plaster")):
        for quad in upper_storey.plate_side_quads(footprint,lo,hi):
            yield quad,kind,mat


def test_ground_slab_side_winding():
    shape=box(0,0,6,4).difference(box(1,1,2,2))
    for poly in (orient(shape,sign=-1),orient(shape,sign=1)):
        sides=list(ground_slab_sides(poly))
        for kind,lo,hi,mat in (("interior_ground_floor",-.12,FLOOR,"floor"),
                               ("interior_ceiling",CEILING,CEILING_TOP,"plaster")):
            quads=[q for q,k,m in sides if k==kind and m==mat]
            if len(quads)!=8:
                raise AssertionError("Ground slab side count changed")
            for quad in quads:
                if [p[2] for p in quad]!=[lo,lo,hi,hi]:
                    raise AssertionError("Ground slab side height changed")
                a,b,c=np.asarray(quad[:3]); normal=np.cross(b-a,c-a)[:2]
                normal/=np.linalg.norm(normal)
                middle=(a[:2]+b[:2])/2
                if poly.covers(Point(middle+normal*.01)) or not poly.covers(Point(middle-normal*.01)):
                    raise AssertionError("Ground slab side normal does not face outside the solid")
    print("Ground slab side winding regression: 32 outward-facing quads passed")



def lintel_depth_caps_covered(collision, pts, lo, hi):
    """Both depth end faces must be fully covered by existing partitions."""
    walls=union_all([Polygon(c["plan"]) for c in collision
                     if c["kind"]=="interior_partition"
                     and c["limits"][0]<=lo and c["limits"][1]>=hi])
    # Require coverage on the far side of each end, not just a wall
    # touching the same plane from inside the lintel.
    depth=np.asarray(pts[3][:2])-np.asarray(pts[0][:2])
    depth/=np.linalg.norm(depth)
    for a,b,sign in ((0,1,-1),(3,2,1)):
        edge=LineString([pts[a][:2],pts[b][:2]])
        sample=LineString([np.asarray(p)+sign*.001*depth for p in edge.coords])
        if not walls.buffer(1e-8).covers(edge) or not walls.buffer(1e-8).covers(sample):
            return False
    return True


def part_face_indices(omit_depth_caps=False):
    faces=((0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7))
    return tuple(f for i,f in enumerate(faces) if not omit_depth_caps or i not in (2,4))


def test_covered_lintel_caps():
    pts=[np.array(p,dtype=float) for p in ((0,1,2.3),(.15,1,2.3),(.15,2,2.3),(0,2,2.3))]
    walls=[{"kind":"interior_partition","plan":list(box(0,a,.15,b).exterior.coords)[:-1],
            "limits":[FLOOR,CEILING]} for a,b in ((0,1),(2,3))]
    if not lintel_depth_caps_covered(walls,pts,2.3,CEILING):
        raise AssertionError("Covered lintel ends not detected")
    for candidate in (walls[:1], [{**walls[0],"limits":[FLOOR,3.]},walls[1]],
                      [{**walls[0],"plan":list(box(0,0,.07,1).exterior.coords)[:-1]},walls[1]],
                      [{**walls[0],"plan":list(box(0,1,.15,1.5).exterior.coords)[:-1]},walls[1]]):
        if lintel_depth_caps_covered(candidate,pts,2.3,CEILING):
            raise AssertionError("Uncovered lintel end incorrectly removed")
    faces=part_face_indices()
    if part_face_indices(True)!=(faces[0],faces[1],faces[3],faces[5]):
        raise AssertionError("Removal changed an exposed lintel face")
    print("Covered lintel end cap regression: four rejection cases and exposed faces preserved")


def build(maker, source, report, origin, entry_xyz, inward):
    if "neighbor_ground_context" not in report:
        raise ValueError("A complete multi-part LoD2 ground context is needed for interior fitting")
    rows=[row for row in report["neighbor_ground_context"]
          if row["citygml_id"] in report["selected_lo_d2_ids"]]
    footprint=union_all([Polygon(np.asarray(r["ground_utm"])-origin[:2]) for r in rows])
    if footprint.geom_type!="Polygon" or not footprint.is_valid:
        raise ValueError("The surveyed ground footprint is not connected")
    # Cross-check actual source ground polygons, including all three LoD2 pieces.
    ground=union_all([Polygon(t[:,:2]) for t in source.triangles
                      if np.max(np.abs(t[:,2]))<.005])
    difference=footprint.symmetric_difference(ground).area
    if difference>.005:
        raise ValueError(f"Ground coverage differs from complete surveyed footprint: {difference:.5f}m2")
    triangles=polygon_parts(constrained_delaunay_triangles(footprint))
    if abs(sum(t.area for t in triangles)-footprint.area)>.001:
        raise ValueError("Floor triangulation changed the surveyed area")
    slabs=[]
    vertices=[];faces=[]
    for triangle in triangles:
        xy=list(orient(triangle,sign=1).exterior.coords)[:3]
        for kind,bottom,top,mat in (("interior_ground_floor",-.12,FLOOR,"floor"),
                                    ("interior_ceiling",CEILING,CEILING_TOP,"plaster")):
            upper=[[float(x),float(y),top] for x,y in xy]
            lower=[[float(x),float(y),bottom] for x,y in xy]
            maker.tri(*upper,kind,mat)
            maker.tri(*lower[::-1],kind,mat)
            slabs.append({"top":upper,"thickness":top-bottom,"kind":kind})
            if kind=="interior_ground_floor":
                start=len(vertices);vertices.extend(upper)
                faces.append([start,start+1,start+2])
    test_ground_slab_side_winding()
    test_covered_lintel_caps()
    for quad,kind,mat in ground_slab_sides(footprint):
        maker.quad(quad,kind,mat)
    roadway={"surface":r"dz\surfaces\data\roadway\concrete_ext.paa",
             "vertices":vertices,"faces":faces}

    entry=np.asarray(entry_xyz[:2],dtype=float)
    inward=np.asarray(inward,dtype=float)
    tangent=np.array([inward[1],-inward[0]])
    if abs(np.linalg.norm(inward)-1)>.00001:
        raise ValueError("Invalid entrance basis")
    front_row,=[r for r in report["frontage_candidates"] if r["frontage_candidate"]]
    front=Polygon(np.asarray(front_row["ground_utm"])-origin[:2])
    P=lambda u,d,z: np.r_[entry+tangent*u+inward*d,z]
    rect=lambda u,v,d,e:Polygon([P(u,d,0)[:2],P(v,d,0)[:2],P(v,e,0)[:2],P(u,e,0)[:2]])
    old=list(maker.collision)
    old_walls=union_all([Polygon(c["plan"]) for c in old if c["limits"][0]<1.9 and c["limits"][1]>.08])
    fitted=[]

    def part(u,v,d,e,lo,hi,kind,mat,collision=False,require_clear=False):
        if not (u<v and d<e and lo<hi):
            raise ValueError("Degenerate interior detail")
        outline=rect(u,v,d,e)
        if not front.buffer(-.10).covers(outline):
            raise ValueError(f"{kind} extends beyond the street-side surveyed ground part")
        if require_clear and old_walls.intersection(outline).area>.000001:
            raise ValueError(f"{kind} intersects the original boundary collision")
        pts=[P(u,d,lo),P(v,d,lo),P(v,e,lo),P(u,e,lo),
             P(u,d,hi),P(v,d,hi),P(v,e,hi),P(u,e,hi)]
        omit_depth_caps=kind=="interior_door_lintel" and lintel_depth_caps_covered(maker.collision,pts,lo,hi)
        for indices in part_face_indices(omit_depth_caps):
            maker.quad([pts[i] for i in indices],kind,mat)
        if omit_depth_caps:
            maker.proofs["covered_lintel_end_triangles_removed"]+=4
        if collision:
            maker.collision.append({"plan":[list(map(float,p)) for p in list(outline.exterior.coords)[:-1]],
                                    "limits":[float(lo),float(hi)],"kind":kind})
            fitted.append(kind)

    # A continuous 2.55 m corridor with two opening pairs to the shop areas.
    # Do not place furniture in the animated door's sweep or the player route.
    for sign in (-1,1):
        u,v=sign*1.35-.075,sign*1.35+.075
        for d,e in ((.42,2.4),(3.8,7.8),(9.05,10.8)):
            part(u,v,d,e,FLOOR,CEILING,"interior_partition","plaster",True,True)
            for x,y in ((u-.02,u),(v,v+.02)):
                part(x,y,d,e,FLOOR,.16,"interior_baseboard","wood")
        for d,e in ((2.4,3.8),(7.8,9.05)):
            part(u,v,d,e,2.30,CEILING,"interior_door_lintel","plaster",True,True)
            for y,w in ((d,d+.045),(e-.045,e)):
                part(u-.035,v+.035,y,w,FLOOR,2.27,"interior_door_frame","wood",True,True)
            # Project the wooden header 3 cm below the masonry lintel, so
            # their undersides are never coplanar in either visible LOD.
            part(u-.035,v+.035,d,e,2.27,2.39,"interior_door_frame","wood",True,True)
    for u,v in ((-6.25,-3.65),(3.65,6.05)):
        part(u,v,1.8,2.48,FLOOR,.97,"shop_counter_body","wood",True,True)
        part(u-.025,v+.025,1.775,2.505,.97,1.04,"shop_counter_top","stone",True,True)
        part(u+.10,v-.10,1.77,1.8,.14,.22,"shop_counter_trim","metal")
    # The right-hand shelf is replaced with the measured-fit stairwell.
    for u,v,d,e in ((-5.3,-4.8,4.90,7.5),):
        part(u,v,d,d+.035,FLOOR,1.95,"interior_shelf_side","wood",True,True)
        part(u,v,e-.035,e,FLOOR,1.95,"interior_shelf_side","wood",True,True)
        part(u,u+.035,d+.035,e-.035,FLOOR,1.95,"interior_shelf_back","wood",True,True)
        for z in (.25,.74,1.23,1.72):
            part(u+.035,v,d+.035,e-.035,z,z+.045,"interior_shelf_board","wood",True,True)
    # A wood bench with three metal legs at the end of the entry corridor.
    part(-.9,1.0,10.30,10.72,.44,.51,"interior_bench_seat","wood",True,True)
    for u in (-.80,0.,.85):
        part(u,u+.055,10.35,10.67,FLOOR,.44,"interior_bench_support","metal",True,True)

    obstacles=union_all([Polygon(c["plan"]) for c in maker.collision
                         if c["limits"][0]<1.9 and c["limits"][1]>.08])
    free=front.difference(obstacles).buffer(-RADIUS)
    routes=[
        [(0.,.54),(0.,3.10),(0.,8.42),(0.,9.65)],
        [(0.,3.10),(-3.0,3.10)],
        [(0.,3.10),(3.0,3.10)],
        [(0.,8.42),(-2.6,8.42)],
        [(0.,8.42),(2.6,8.42)]
    ]
    for route in routes:
        line=LineString([P(u,d,FLOOR)[:2] for u,d in route])
        if not free.buffer(.00001).covers(line):
            raise ValueError(f"Designed corridor/room access lacks {RADIUS:.2f}m player-radius clearance: {route}")
    start=Point(P(0,.54,FLOOR)[:2])
    connected=[p for p in polygon_parts(free) if p.buffer(.00001).covers(start)]
    if len(connected)!=1:
        raise ValueError("The entry is not in a unique connected traversable area")
    receipt={
        "status":"INFERRED_GROUND_FLOOR_FITOUT_SOURCE_ONLY",
        "ground_part_count":len(rows),
        "surveyed_ground_area_m2":round(footprint.area,5),
        "ground_support_area_m2":round(sum(t.area for t in triangles),5),
        "source_footprint_difference_m2":round(difference,8),
        "floor_top_m":FLOOR,"ceiling_bottom_m":CEILING,
        "floor_slab_triangles":len(triangles),"ceiling_slab_triangles":len(triangles),
        "clearance_radius_m":RADIUS,
        "connected_clear_centre_area_m2":round(connected[0].area,3),
        "corridor_clear_width_m":2.55,
        "open_internal_doorways":4,
        "verified_ground_routes":[[P(u,d,FLOOR).tolist() for u,d in r] for r in routes],
        "walkableProbeXYZ":P(0.,5.5,FLOOR).tolist(),
        "interior_collision_parts":len(fitted),
        "fitted_rooms":"Front section: entrance corridor, adjoining open shop areas, counters and shelves. Rear rooms and upper storeys not furnished.",
        "evidence":"Designed gameplay layout within the measured footprint, no survey of actual interior.",
    }
    receipt=upper_storey.extend(maker,source,footprint,front,P,roadway,slabs,receipt)
    receipt["interior_collision_parts"]=len(maker.collision)-len(old)
    return roadway,slabs,receipt
