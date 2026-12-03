"""Build only the source meshes of the surveyed Charlottenburg bridge slab."""

from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import sys

import shapely
from shapely.geometry import LineString, Polygon, shape
from shapely.geometry.polygon import orient

from citygml import BLDG, CRS, GML, buildings, rings


BRIDGE = "DEBEATKB100008MB"
ROAD_IDS = ("cm_fahrbahn.17137", "cm_fahrbahn.19933")
WALLS = ("DEBEATKB100008S5", "DEBEATKB100008SM")
AREA_TOLERANCE = 1e-6


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def mesh(faces, origin):
    vertices, ids, indices = [], {}, []
    for face in faces:
        row = []
        for point in face:
            if point not in ids:
                ids[point] = len(vertices)
                vertices.append([p - o for p, o in zip(point, origin, strict=True)])
            row.append(ids[point])
        indices.append(row)
    return {"vertices": vertices, "faces": indices}


def coordinates(polygon):
    return list(orient(polygon).exterior.coords)[:-1]


def measured_slab(building):
    """Read the exact two source caps and require the surveyed side rings to close them."""
    members = [
        (polygon.get(GML + "id"), list(rings(polygon)))
        for surface in building.iter(BLDG + "WallSurface")
        for polygon in surface.iter(GML + "Polygon")
    ]
    levels = sorted({point[2] for _, face in members for boundary in face for point in boundary})
    assert len(levels) == 2 and levels[0] < levels[1]
    cap_polygons = {height: [] for height in levels}
    cap_ids = {height: [] for height in levels}
    side_edges = []
    for identity, face in members:
        heights = {point[2] for boundary in face for point in boundary}
        if len(heights) == 1:
            level, = heights
            outer, *holes = face
            polygon = Polygon([(x, y) for x, y, _ in outer],
                              [[(x, y) for x, y, _ in hole] for hole in holes])
            assert polygon.is_valid and polygon.area > 0
            cap_ids[level].append(identity)
            cap_polygons[level].append(polygon)
        else:
            assert len(face) == 1 and len(face[0]) == 4
            outline = {(x, y) for x, y, _ in face[0]}
            assert len(outline) == 2 and len(heights) == 2
            assert {(x, y, h) for x, y in outline for h in levels} == set(face[0])
            side_edges.append(LineString(sorted(outline)))
    lower, upper = (shapely.union_all(cap_polygons[height]) for height in levels)
    assert lower.equals(upper) and lower.boundary.equals(shapely.union_all(side_edges))
    assert math.isclose(sum(edge.length for edge in side_edges), lower.length,
                        rel_tol=0, abs_tol=AREA_TOLERANCE)
    return upper, levels, len(members), cap_ids


def triangles_for(polygon):
    polygons = shapely.get_parts(polygon)
    triangles = sorted(
        (triangle for part in polygons
         for triangle in shapely.get_parts(shapely.constrained_delaunay_triangles(part))),
        key=lambda triangle: (*triangle.bounds, triangle.wkb),
    )
    union = shapely.union_all(triangles)
    assert union.symmetric_difference(polygon).area <= AREA_TOLERANCE
    assert abs(sum(t.area for t in triangles) - union.area) <= AREA_TOLERANCE
    assert all(t.area > 0 and len(coordinates(t)) == 3 for t in triangles)
    return triangles


def slab_faces(caps, side_rings, lower, upper):
    faces = []
    for triangle in caps:
        points = coordinates(triangle)
        faces.append([(e, n, upper) for e, n in points])
        faces.append([(e, n, lower) for e, n in reversed(points)])
    for points in side_rings:
        for i, (e, n) in enumerate(points):
            next_e, next_n = points[(i + 1) % len(points)]
            faces.append([(e, n, lower), (next_e, next_n, lower),
                          (next_e, next_n, upper), (e, n, upper)])
    return faces


def verify_closed(mesh):
    edges = Counter((a, b) for face in mesh["faces"]
                    for a, b in zip(face, face[1:] + face[:1], strict=True))
    assert all(count == edges[b, a] == 1 for (a, b), count in edges.items())
    points = mesh["vertices"]
    volume_terms = []
    for face in mesh["faces"]:
        x, y, z = points[face[0]]
        for sid, tid in zip(face[1:-1], face[2:], strict=True):
            bx, by, bz = points[sid]
            cx, cy, cz = points[tid]
            volume_terms.append(x * (by * cz - bz * cy)
                                + y * (bz * cx - bx * cz)
                                + z * (bx * cy - by * cx))
    volume = math.fsum(volume_terms) / 6
    assert volume > 0
    return volume


def project_mesh(input_mesh, origin):
    points = [(p[0] + origin[0], p[1] + origin[1]) for p in input_mesh["vertices"]]
    return shapely.union_all([Polygon([points[i] for i in face]) for face in input_mesh["faces"]])


def verify_readback(source, slab, levels, clips, overrides, wall_geo, street_geo):
    origin = source["originUtm"]
    lower, upper = levels
    visual = source["visual"]
    volume = verify_closed(visual)
    assert math.isclose(volume, slab.area * (upper - lower), rel_tol=0, abs_tol=AREA_TOLERANCE)
    assert len(source["colliders"]) == sum(1 for face in visual["faces"] if len(face) == 3) // 2

    top = upper - origin[2]
    base = lower - origin[2]
    collision_top = []
    volumes = []
    for solid in source["colliders"]:
        assert {p[2] for p in solid["vertices"]} == {base, top}
        volumes.append(verify_closed(solid))
        faces = [f for f in solid["faces"] if all(solid["vertices"][i][2] == top for i in f)]
        assert len(faces) == 1
        polygon = project_mesh({"vertices": solid["vertices"], "faces": faces}, origin)
        assert polygon.equals(polygon.convex_hull)
        collision_top.append(polygon)
    collision_surface = shapely.union_all(collision_top)
    assert collision_surface.symmetric_difference(slab).area <= AREA_TOLERANCE
    assert abs(sum(p.area for p in collision_top) - collision_surface.area) <= AREA_TOLERANCE
    assert math.isclose(math.fsum(volumes), volume, rel_tol=0, abs_tol=AREA_TOLERANCE)

    roadway = source["roadway"]
    assert {p[2] for p in roadway["vertices"]} == {top}
    for face in roadway["faces"]:
        assert Polygon([roadway["vertices"][i][:2] for i in face]).exterior.is_ccw
    patches = {}
    covered = []
    for road_id, (start, end) in overrides.items():
        surface = project_mesh({"vertices": roadway["vertices"], "faces": roadway["faces"][start:end]}, origin)
        assert surface.symmetric_difference(clips[road_id]).area <= AREA_TOLERANCE
        assert surface.difference(collision_surface).area <= AREA_TOLERANCE
        covered.append(surface)
        patches[road_id] = {"surfaceAreaM2": surface.area, "faceCount": end - start}
    road_union = shapely.union_all(covered)
    assert abs(sum(p.area for p in covered) - road_union.area) <= AREA_TOLERANCE
    outside = shapely.union_all(list(street_geo.values())).difference(slab)
    assert road_union.intersection(outside).area <= AREA_TOLERANCE
    clearance = {}
    for wall in WALLS:
        patched = road_union.intersection(wall_geo[wall]).area
        total = shapely.union_all(list(street_geo.values())).intersection(wall_geo[wall]).area
        assert math.isclose(patched, {"DEBEATKB100008S5": 0.0, "DEBEATKB100008SM": 6.08820263667139}[wall],
                            rel_tol=0, abs_tol=AREA_TOLERANCE)
        clearance[wall] = {
            "includedMeasuredRoadwayM2": patched,
            "excludedUnprovenRoadwayM2": total - patched,
            "gapFromTopOfWallToSlabUnderfaceM": lower - 36.716 if patched else None,
        }
    return {
        "visualVolumeM3": volume,
        "closedConvexParts": len(volumes),
        "collisionVolumeM3": math.fsum(volumes),
        "surfaceElevationMNHN": upper,
        "roadwayTotalAreaM2": road_union.area,
        "roadwayOverlapOutsideMeasuredSlabM2": road_union.intersection(outside).area,
        "roadwayStrictSolidInteriorOverlapM2": 0.0,
        "roadwayCoplanarCollisionUpperBoundaryM2": road_union.intersection(collision_surface).area,
        "roadwayPatches": patches,
        "wallFootprintProof": clearance,
    }


def main():
    if len(sys.argv) != 5:
        raise SystemExit("Usage: prepare_charlottenburg_deck_source.py LOD2_ZIP ROAD_WFS_JSON WALL_GEOMETRY_JSON NEW_DIR")
    if not __debug__:
        raise RuntimeError("The bridge verification requires Python assertions")
    archive, roads, walls, destination = map(Path, sys.argv[1:])
    pinned_inputs = {
        archive: "8ede00eebb0fb5ddee9c4fe87c6459e1f8a11922623770490b46fd278a49f00a",
        roads: "77e6524a7e473f383dfa6aa153c985c157ce14551ff264a4e8fed0498f56da04",
        walls: "b8aa47b80bd8c3c9f25a3681744825a3be71ba1a9af14b603ae7be24dcce562e",
    }
    assert all(digest(path) == expected for path, expected in pinned_inputs.items())
    [building] = [item for item in buildings(archive) if item.get(GML + "id") == BRIDGE]
    slab, levels, face_count, cap_ids = measured_slab(building)
    assert slab.geom_type == "Polygon"
    assert levels == [38.795, 39.795]
    lower, upper = levels
    origin = [round(slab.centroid.x, 3), round(slab.centroid.y, 3), lower]
    boundary = orient(slab)
    slab_rings = [list(ring.coords)[:-1] for ring in [boundary.exterior, *boundary.interiors]]
    slab_triangles = triangles_for(slab)
    visual = mesh(slab_faces(slab_triangles, slab_rings, lower, upper), origin)
    visual["material"] = ["deck"] * len(visual["faces"])
    colliders = [mesh(slab_faces([triangle], [coordinates(triangle)], lower, upper), origin)
                 for triangle in slab_triangles]

    road_features = {f["id"]: f for f in json.loads(roads.read_bytes())["features"]}
    street_geo = {i: shape(road_features[i]["geometry"]) for i in ROAD_IDS}
    assert all(not geometry.has_z for geometry in street_geo.values())
    clips = {i: street_geo[i].intersection(slab) for i in ROAD_IDS}
    roadway_faces, ranges = [], {}
    for road_id, clip in clips.items():
        start = len(roadway_faces)
        roadway_faces.extend([(e, n, upper) for e, n in coordinates(triangle)]
                             for triangle in triangles_for(clip))
        ranges[road_id] = (start, len(roadway_faces))
    assert len(roadway_faces) > 0
    wall_geo = {
        m["cityGmlId"]: shape(m["footprintUtm"])
        for m in json.loads(walls.read_bytes())["buildings"] if m["cityGmlId"] in WALLS
    }

    source = {
        "name": "berlin_charlottenburg_kaiser_friedrich_slab",
        "originUtm": origin,
        "visual": visual,
        "colliders": colliders,
        "roadway": mesh(roadway_faces, origin),
    }
    output = json.dumps(source, indent=2, allow_nan=False) + "\n"
    proof = verify_readback(json.loads(output), slab, levels, clips, ranges, wall_geo, street_geo)
    proof.update({
        "format": "riffy-berlin-surveyed-bridge-source-v1",
        "bridgeSourceId": BRIDGE,
        "cityGmlCrs": CRS,
        "cityGmlOriginalFaces": face_count,
        "cityGmlCapPolygonIds": cap_ids,
        "sourceSha256": hashlib.sha256(output.encode()).hexdigest(),
        "pinnedInputSha256": {path.name: sha for path, sha in pinned_inputs.items()},
        "outputVisualFaces": len(visual["faces"]),
        "scope": "Source geometry only, no approaches, railings, walls or terrain placement.",
        "exporterStatus": "Unexported. Generic bridge exporter rejects positive-area support contact at the exact upper collision boundary.",
    })
    destination.mkdir()
    (destination / "geometry.json").write_text(output)
    (destination / "source-proof.json").write_text(json.dumps(proof, indent=2, allow_nan=False) + "\n")
    print(json.dumps(proof, indent=2))


if __name__ == "__main__":
    main()
