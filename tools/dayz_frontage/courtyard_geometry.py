"""Evidence-gated non-street facade reconstruction.

Only complete, exposed, surveyed wall polygons are opened. Exact outer
envelope/roof planes are retained. Architectural details are inferred and
not promoted to observations. Other walls remain the source geometry.
"""
from collections import defaultdict
import math

import numpy as np
from shapely import constrained_delaunay_triangles, union_all
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.polygon import orient

THICKNESS=.27
MAX_WALLS=2


def select(source,report,front,origin):
    context=report.get("neighbor_ground_context",report["frontage_candidates"])
    own=union_all([Polygon(np.array(row["ground_utm"])-origin[:2])
                   for row in context if row["citygml_id"] in report["selected_lo_d2_ids"]])
    other=union_all([Polygon(np.array(row["ground_utm"])-origin[:2])
                     for row in context if row["citygml_id"] not in report["selected_lo_d2_ids"]])
    if own.is_empty or not own.is_valid:
        raise ValueError("Missing complete same-building ground context")
    street=LineString(front-origin[:2])
    groups=defaultdict(list)
    for i,tri in enumerate(source.triangles):
        if abs(source.face_normals[i,2])>=.08 or np.ptp(tri[:,2])<=1:
            continue
        xy=np.unique(np.round(tri[:,:2],4),axis=0)
        if len(xy)!=2 or max(street.distance(Point(p)) for p in xy)<.018:
            continue
        groups[tuple(xy.ravel())].append(i)
    choices=[]
    own_guard=own.buffer(.003)
    other_guard=other.buffer(.035)
    for key,indices in groups.items():
        a,b=np.asarray(key).reshape(2,2)
        length=float(np.linalg.norm(b-a))
        if length<5.5:continue
        axis=(b-a)/length; n=np.array([-axis[1],axis[0]])
        # Require a full surveyed exterior boundary, interior on one side,
        # and a clear corridor beyond it. Don't add windows through party walls.
        samples=[a+t*axis for t in np.linspace(.25,length-.25,21)]
        directions=[]
        for sign in (-1,1):
            normal=sign*n
            if (all(own_guard.covers(Point(p-.15*normal)) for p in samples)
                    and all(not own_guard.covers(Point(p+d*normal))
                            and not other_guard.covers(Point(p+d*normal))
                            for p in samples for d in (.10,.30,.70))):
                directions.append(sign)
        if len(directions)!=1:continue
        if directions[0]<0:
            a,b=b,a;axis=-axis;n=-n
        polys=[Polygon(np.c_[(source.triangles[i][:,:2]-a)@axis,source.triangles[i][:,2]])
               for i in indices]
        surface=union_all(polys,grid_size=.000001)
        if surface.geom_type!="Polygon" or not surface.is_valid or surface.interiors:
            continue
        if abs(surface.area-sum(p.area for p in polys))>.003:
            continue
        # Limit openings to the complete rectangular portion of each wall.
        guard=surface.buffer(.00002)
        if not guard.covers(box(.001,.001,length-.001,20.02)):continue
        bays=[length*.29,length*.71]
        holes=[box(u-.50,z,u+.50,z+1.57) for u in bays
               for z in (1.15,4.55,7.95,11.35,14.75,18.15)]
        if not all(surface.buffer(-.15).covers(hole) for hole in holes):
            continue
        choices.append({"a":a,"b":b,"axis":axis,"normal":n,"length":length,
                        "source_faces":indices,"polygon":surface,"holes":holes})
    choices.sort(key=lambda c:(-c["length"],tuple(c["a"])))
    return choices[:MAX_WALLS]


def _polys(geometry):
    return list(geometry.geoms) if hasattr(geometry,"geoms") else [geometry]


def _window_prisms(bounds):
    """Keep the original inner joinery edges, with distinct cap planes."""
    u,v,w,z=bounds
    c=(u+w)*.5
    for l,r in ((u,u+.075),(w-.075,w)):
        yield l,r,-.25,.04,v,z,"courtyard_jamb","stone"
    # Move the outer rail caps and lateral ends by 3 mm to separate
    # their planes from the jambs and stiles. Keep the inner rail edges
    # and projection unchanged; retain positive seating.
    for lo,hi in ((v-.003,v+.075),(z-.075,z+.003)):
        yield u+.067,w-.067,-.24,.035,lo,hi,"courtyard_sash_rail","wood"
    for l,r in ((u+.070,u+.13),(c-.035,c+.035),(w-.13,w-.070)):
        yield l,r,-.22,.025,v+.070,z-.070,"courtyard_sash","wood"
    # Extend the pane caps into the timber rails, rather than sharing
    # horizontal cap planes with the stiles.
    for l,r in ((u+.125,c-.030),(c+.030,w-.125)):
        yield l,r,-.218,-.207,v+.067,z-.067,"courtyard_glass","glass"
    yield u-.09,w+.09,-.09,.135,v-.12,v+.012,"courtyard_sill","stone"
    yield u-.06,w+.06,-.035,.065,z+.015,z+.09,"courtyard_lintel","trim"


def validate_courtyard_joinery(bounds, parts):
    # CI 159: 0.132 m² jamb/rail horizontal, 0.1176 m²
    # rail/stile lateral and 0.01056 m² pane/stile horizontal overlaps.
    # Validate every surveyed opening before emitting any window prisms.
    u,v,w,z=bounds
    boxes=[(np.array(p[:6:2]),np.array(p[1:6:2])) for p in parts]
    jambs=boxes[:2]
    rails=boxes[2:4]
    stiles=boxes[4:7]
    panes=boxes[7:9]
    pairs=[(j,r) for j in jambs for r in rails]
    pairs += [(r,s) for r in rails for s in stiles]
    pairs += [(panes[0],stiles[0]),(panes[0],stiles[1]),
              (panes[1],stiles[1]),(panes[1],stiles[2])]
    for a,b in pairs:
        overlap=np.minimum(a[1],b[1])-np.maximum(a[0],b[0])
        if not np.all(overlap>.003):
            raise ValueError(f"Courtyard joint lost positive seating: {overlap}")
        for axis in range(3):
            if abs(a[0][axis]-b[0][axis])<=1e-6 or abs(a[1][axis]-b[1][axis])<=1e-6:
                raise ValueError("Courtyard joint has coincident same-facing caps")
    for p in panes:
        for r in rails:
            if not np.all(np.minimum(p[1],r[1])-np.maximum(p[0],r[0])>.003):
                raise ValueError("Courtyard pane lost rail seating")
    np.testing.assert_allclose([rails[0][1][2],rails[1][0][2]],
                               [v+.075,z-.075],atol=1e-8,rtol=0)
    np.testing.assert_allclose([p[1][1]-p[0][1] for p in panes],
                               [.011,.011],atol=1e-8,rtol=0)


def build(maker, plans, origin):
    receipts=[]
    wall_slabs=[]
    for plan in plans:
        a,axis,n,L=plan["a"],plan["axis"],plan["normal"],plan["length"]
        wall=plan["polygon"]
        holes=plan["holes"]
        solid=wall.difference(union_all(holes))
        P=lambda u,d,z: np.r_[a+u*axis+n*d,z]
        triangles=_polys(constrained_delaunay_triangles(solid))
        if abs(sum(t.area for t in triangles)-solid.area)>.001:
            raise ValueError("Courtyard surface triangulation lost area")
        # Replace the actual original faces, rather than put a second wall
        # in front of them. Back face and aperture reveals give genuine depth.
        for triangle in triangles:
            xy=list(orient(triangle,sign=1).exterior.coords)[:3]
            front=[P(u,0,z) for u,z in xy]
            back=[P(u,-THICKNESS,z) for u,z in xy]
            maker.tri(front[0],front[2],front[1],"courtyard_masonry","plaster")
            maker.tri(*back,"courtyard_inner_wall","plaster")
        for poly in _polys(solid):
            poly=orient(poly,sign=1)
            for loop in [poly.exterior,*poly.interiors]:
                points=list(loop.coords)
                for (u,z),(v,w) in zip(points[:-1],points[1:]):
                    maker.quad([P(u,0,z),P(v,0,w),P(v,-THICKNESS,w),P(u,-THICKNESS,z)],
                               "courtyard_reveal","plaster")
        # The complete lower rectangle is proven during selection. Keep the
        # inexpensive convex strips for the window-bearing lower 20m, and
        # add exact extruded triangular collision wedges along the roofline.
        common_top=20.0
        cuts=sorted(set([0.,L]+[v for h in holes for v in (h.bounds[0],h.bounds[2])]))
        covered=[]
        for u,v in zip(cuts[:-1],cuts[1:]):
            if v-u<.008:continue
            z=0.
            spans=sorted((h.bounds[1],h.bounds[3]) for h in holes
                         if h.bounds[0]<(u+v)*.5<h.bounds[2])
            for lo,hi in spans+[(common_top,common_top)]:
                if lo-z>.008:
                    corners=[P(u,-THICKNESS,z),P(v,-THICKNESS,z),P(v,0,z),P(u,0,z)]
                    maker.collision.append({"plan":[p[:2].tolist() for p in corners],
                                            "limits":[float(z),float(lo)],"kind":"courtyard_masonry"})
                    covered.append(box(u,z,v,lo))
                z=hi
        top=wall.intersection(box(0.,common_top,L,wall.bounds[3]+.001))
        top_tris=[]
        if not top.is_empty and top.area>.00001:
            for t in _polys(constrained_delaunay_triangles(top)):
                if t.area<.000001:continue
                xy=list(orient(t,sign=1).exterior.coords)[:3]
                wall_slabs.append({"front":[P(u,0,z).tolist() for u,z in xy],
                                   "inward":(-n).tolist(),"thickness":THICKNESS})
                top_tris.append(t)
        cover=union_all(covered+top_tris)
        collision_delta=cover.symmetric_difference(solid).area
        if collision_delta>.005:
            raise ValueError(f"Courtyard collision misses or exceeds actual wall by {collision_delta:.5f}m2")
        # Reuse the established wall-aligned geometry writer. Each opening
        # receives recessed jambs, sash, separate glass and projected stone sill.
        original=maker.facade
        maker.facade=type(original)(np.stack([plan["a"],plan["b"]])+origin[:2])
        try:
            for h in holes:
                prisms=list(_window_prisms(h.bounds))
                validate_courtyard_joinery(h.bounds,prisms)
                for prism in prisms:
                    maker.prism(*prism)
            maker.prism(.20,L-.20,-.018,.06,.12,.46,"courtyard_base","stone")
        finally:
            maker.facade=original
        receipts.append({
            "source_faces":plan["source_faces"],"exposed_length_m":round(L,4),
            "wall_outer_edge_local_m":[plan["a"].tolist(),plan["b"].tolist()],
            "outward_local_xy":n.tolist(),"inferred_windows":len(holes),
            "opening_boxes_local_uz":[list(h.bounds) for h in holes],
            "wall_area_m2":round(wall.area,5),
            "masonry_area_m2":round(solid.area,5),
            "opening_area_m2":round(sum(h.area for h in holes),5),
            "collision_top_underfill_upper_bound_m":0.0,
            "collision_cross_section_error_m2":round(collision_delta,7),
            "exact_roofline_collision_triangles":len(top_tris),
            "evidence":"surveyed wall and free ground corridor; all window placement and joinery inferred"})
    return receipts,wall_slabs
