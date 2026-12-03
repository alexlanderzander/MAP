#!/usr/bin/env python3
"""Remove surveyed sidewalk triangles from verified building ground footprints."""

import argparse
from mmap import ACCESS_READ, mmap
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from shapely import union_all
from shapely.affinity import translate
from shapely.geometry import Polygon, shape

from prepare_potsdamer_survey import triangle_height
from prepare_street_surfaces import FRAME, TILE, digest, json_file, triangulated, write_mesh

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_build"))
from package_catalog import model_reference, require_new
from verify_city_wrp import IDENTITY, objects, prefix_end


ROAD_PREFIX = "riffy/berlinfull/models/streets/"
AREA_TOLERANCE = 0.00001


def matching_origins(wrp, plan):
    expected = {entry["wrpId"]: model for model, entry in plan.items()}
    if len(expected) != len(plan):
        raise ValueError("Duplicate sidewalk placement ID")
    found = {}
    with wrp.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as data:
        for identifier, model, transform, _ in objects(data, prefix_end(data)):
            if identifier not in expected and model not in plan:
                continue
            if identifier in found or expected.get(identifier) != model or transform[:9] != IDENTITY:
                raise ValueError(f"Changed sidewalk model or rotation: {identifier} {model}")
            found[identifier] = transform[9:]
    if found.keys() != expected.keys():
        raise ValueError("Missing surveyed sidewalk placement")
    return found


def cut(tile, mask):
    vertices = tile["vertices"]
    original, kept, indices, points, faces = [], [], {}, [], []
    unchanged, changed = 0, 0
    for face in tile["faces"]:
        source = [tuple(vertices[i]) for i in face]
        corners = [(x, y) for x, y, _ in source]
        triangle = Polygon(corners)
        original.append(triangle)
        if triangle.intersection(mask).area > 0:
            elevations = [z for _, _, z in source]
            fragments = [[(x, y, triangle_height(corners, elevations, x, y)) for x, y in piece]
                         for piece in triangulated(triangle.difference(mask))]
            changed += 1
        else:
            fragments = [source]
            unchanged += 1
        for fragment in fragments:
            geometry = Polygon([point[:2] for point in fragment])
            kept.append(geometry)
            face_indices = []
            for point in fragment:
                if point not in indices:
                    indices[point] = len(points)
                    points.append(point)
                face_indices.append(indices[point])
            faces.append(face_indices)

    before, after = union_all(original), union_all(kept)
    removed = before.intersection(mask).area
    residual = before.difference(mask).symmetric_difference(after).area
    spill = after.intersection(mask).area
    if (not changed or not faces or removed <= 0 or residual > AREA_TOLERANCE or spill > AREA_TOLERANCE
            or abs(sum(triangle.area for triangle in kept) - after.area) > AREA_TOLERANCE):
        raise ValueError(f"Sidewalk trim changed the surveyed surface outside its footprint: {tile['name']}")
    corrected = {**tile, "vertices": points, "faces": faces,
                 "sourceAreaM2": tile["sourceAreaM2"] - removed, "meshedAreaM2": after.area}
    return corrected, {"removedAreaM2": removed, "retainedAreaM2": after.area, "residualAreaM2": residual,
                       "remainingOverlapM2": spill, "untouchedTriangles": unchanged, "cutTriangles": changed}


def build(args):
    receipt = json_file(args.plan)
    wrp_sha = digest(args.wrp)
    if receipt["editableWrpSha256"] != wrp_sha or receipt["placementManifestSha256"] != digest(args.placements):
        raise ValueError("Sidewalk plan belongs to a different world or building set")
    plan = receipt["sidewalks"]
    authored = json_file(args.placements)["buildings"]
    buildings = {item["id"]: item for item in authored}
    if not plan or len(buildings) != len(authored):
        raise ValueError("Missing sidewalk work or repeated official building ID")
    origins = matching_origins(args.wrp, plan)
    source_files, fixed, reports = {}, [], {}
    for key, row in sorted(plan.items()):
        model = model_reference(key)
        if model != key or not model.startswith(ROAD_PREFIX + "berlin_road_sidewalk_"):
            raise ValueError(f"Unexpected source surface for footprint trimming: {key}")
        source_file = Path(row["meshPath"])
        if source_file not in source_files:
            source_files[source_file] = json_file(source_file), digest(source_file)
        mesh, source_sha = source_files[source_file]
        if source_sha != row["meshSha256"] or mesh["format"] != "berlin-terrain-street-meshes-1":
            raise ValueError(f"Changed surveyed sidewalk source: {source_file}")
        name = Path(model).stem
        (tile,) = [tile for tile in mesh["tiles"] if tile["name"] == name and tile["kind"] == "sidewalk"]
        east, north, vertical = tile["originUtm"]
        origin = (east - FRAME[0], vertical, north - FRAME[1])
        if max(abs(a - b) for a, b in zip(origin, origins[row["wrpId"]], strict=True)) > 0.003:
            raise ValueError(f"Surveyed sidewalk anchor moved: {name}")
        footprints = [buildings[identifier] for identifier in row["buildingIds"]]
        if not footprints or any(item["footprintBasis"] != "citygml_ground_surface" for item in footprints):
            raise ValueError(f"Sidewalk trim requires surveyed ground footprints: {name}")
        shapes = [shape(item["footprintUtm"]) for item in footprints]
        if any(not polygon.is_valid or polygon.is_empty for polygon in shapes):
            raise ValueError(f"Invalid surveyed ground footprint: {name}")
        mask = translate(union_all(shapes), -east, -north)
        revised, metrics = cut(tile, mask)
        fixed.append(revised)
        reports[model] = {**metrics, "wrpId": row["wrpId"], "buildingIds": row["buildingIds"],
                          "sourceMeshSha256": source_sha}

    template = next(iter(source_files.values()))[0]
    east, north, _ = zip(*(tile["originUtm"] for tile in fixed), strict=True)
    bounds = [min(east) - TILE / 2, min(north) - TILE / 2, max(east) + TILE / 2, max(north) + TILE / 2]
    mesh = {key: template[key] for key in ("format", "world", "horizontalCrs", "verticalCrs", "surfaceOffsetM", "sourceSurvey")}
    mesh.update(tiles=fixed, terrainSha256=wrp_sha, boundsUtm=bounds, sourceStatus="native_validation_pending",
                layers={"sidewalk": {"nativeTileCount": len(fixed), "meshedAreaM2": sum(row["meshedAreaM2"] for row in fixed)}})
    output = args.output.resolve()
    require_new(output)
    with TemporaryDirectory(prefix="berlin-sidewalk-", dir=output.parent) as temp:
        stage = Path(temp) / "result"
        stage.mkdir()
        write_mesh(stage / "mesh.json", mesh)
        write_mesh(stage / "proof.json", {"format": "berlin-sidewalk-footprint-source-repair-1", "editableWrpSha256": wrp_sha,
                                        "sourcePlanSha256": digest(args.plan), "meshSha256": digest(stage / "mesh.json"),
                                        "roads": reports})
        require_new(output)
        stage.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("wrp", "placements", "plan", "output"):
        parser.add_argument("--" + field, type=Path, required=True)
    args = parser.parse_args()
    try:
        build(args)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(1, f"Sidewalk footprint repair: {error}\n")


if __name__ == "__main__":
    main()
