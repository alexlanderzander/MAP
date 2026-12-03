#!/usr/bin/env python3
"""Check surveyed sidewalk trims against building footprints and DayZ terrain triangles."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import shapely
from shapely.geometry import Polygon, mapping, shape

from prepare_street_surfaces import NativeGround, digest, tessellate, write_mesh
from street_index import FRAME, StreetIndex


AREA_TOLERANCE = 0.00001
CLEARANCE_RADII = (0.25, 0.35, 0.45, 0.60)


def components(geometry):
    return [part for part in shapely.get_parts(geometry) if part.geom_type == "Polygon" and part.area > AREA_TOLERANCE]


def route_check(before, after):
    rows = []
    for radius in CLEARANCE_RADII:
        original = components(before.buffer(-radius))
        clipped = components(after.buffer(-radius))
        counts = [sum(a.intersection(b).area > AREA_TOLERANCE for b in clipped) for a in original]
        if not original or len(original) != len(clipped) or any(count != 1 for count in counts):
            raise ValueError(f"Clipping removes or divides a sidewalk component at {radius} m clearance")
        rows.append({"radiusM": radius, "connectedComponents": len(original)})
    return rows


def native_mesh(trimmed, building, ground):
    tiles, omitted = tessellate(trimmed, ground, "sidewalk")
    faces = []
    for tile in tiles:
        east, north, _ = tile["originUtm"]
        vertices = [(east + e, north + n) for e, n, _ in tile["vertices"]]
        faces.extend(Polygon([vertices[index] for index in face]) for face in tile["faces"])
    coverage = shapely.union_all(faces)
    if (not tiles or coverage.intersection(building).area > AREA_TOLERANCE
            or abs(trimmed.area - coverage.area - omitted) > AREA_TOLERANCE):
        raise ValueError("The trimmed sidewalk mesh intersects the building or lost coverage")
    return {"tiles": len(tiles), "faces": len(faces), "meshedAreaM2": coverage.area, "omittedAreaM2": omitted,
            "maxTerrainOffsetErrorM": max(tile["maxTerrainOffsetErrorM"] for tile in tiles)}


def check_feature(item, building, index, ground):
    candidates = dict(index.features("road_sidewalks", building.bounds))
    sidewalk = candidates[item["roadFeature"]]
    if (item["kind"] != "sidewalk" or any(geom.intersection(building).area > AREA_TOLERANCE
            for _, geom in index.features("road_carriageways", building.bounds))):
        raise ValueError(f"A carriageway or non-sidewalk conflict needs a separate route review: {item['id']}")
    sources = {key for key, geom in candidates.items() if geom.intersection(building).area > AREA_TOLERANCE}
    if sources != {item["roadFeature"]}:
        raise ValueError(f"Additional sidewalk conflicts require review: {item['id']}")
    overlap = sidewalk.intersection(building).area
    trimmed = sidewalk.difference(building)
    if abs(overlap - item["intersectionAreaM2"]) > AREA_TOLERANCE or not trimmed.is_valid:
        raise ValueError(f"The surveyed intersection differs from its preflight: {item['id']}")
    proof = {"id": item["id"], "roadFeature": item["roadFeature"], "trimmedAreaM2": overlap,
             "originalAreaM2": sidewalk.area, "retainedAreaM2": trimmed.area,
             "clearanceBeforeAndAfter": route_check(sidewalk, trimmed), "nativeMesh": native_mesh(trimmed, building, ground)}
    return proof, {"type": "Feature", "geometry": mapping(trimmed),
                   "properties": {"buildingId": item["id"], "roadFeature": item["roadFeature"]}}


def review(args):
    if args.output.exists() or args.output.is_symlink():
        raise FileExistsError(args.output)
    preflight = json.loads(args.preflight.read_text())
    source = json.loads(args.placements.read_text())
    world_sha = digest(args.terrain)
    placements_sha = digest(args.placements)
    if (preflight["format"] != "berlin-repaired-city-havel-24-source-preflight-1"
            or preflight["tile"] != source["tile"] or preflight["baseWrpSha256"] != world_sha
            or preflight["placementManifestSha256"] != placements_sha):
        raise ValueError("The surveyed building placements or editable world differ from those reviewed")
    cases = preflight["officialFutureRoadOverlap"]
    if not cases or len({row["roadFeature"] for row in cases}) != len(cases):
        raise ValueError("Expected distinct documented sidewalk overlaps")
    buildings = {row["id"]: shape(row["footprintUtm"]) for row in source["buildings"]}
    with StreetIndex(args.street_index) as index, NativeGround(args.terrain, FRAME) as ground:
        if index.metadata != preflight["officialStreetIndexMetadata"]:
            raise ValueError("The street index differs from the preflight")
        results, features = zip(*(check_feature(case, buildings[case["id"]], index, ground) for case in cases), strict=True)
        metadata_sha = index.receipt_sha256
    with TemporaryDirectory(prefix="berlin-sidewalk-review-", dir=args.output.parent) as temp:
        staged = Path(temp) / "review"
        staged.mkdir()
        candidate = staged / "reviewed-sidewalks-epsg25833.geojson"
        write_mesh(candidate, {"type": "FeatureCollection", "features": features,
                              "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::25833"}}})
        write_mesh(staged / "proof.json", {
            "format": "berlin-city-sidewalk-trim-review-1", "preflightSha256": digest(args.preflight),
            "placementsSha256": placements_sha, "editableWrpSha256": world_sha,
            "streetIndexReceiptSha256": metadata_sha, "reviewedTrimGeojsonSha256": digest(candidate), "checks": results,
            "scope": "Offline per-feature clearance and surface tessellation. Placements and the game world are untouched.",
        })
        if args.output.exists() or args.output.is_symlink():
            raise FileExistsError(args.output)
        staged.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("preflight", "placements", "street-index", "terrain", "output"):
        parser.add_argument("--" + argument, type=Path, required=True)
    args = parser.parse_args()
    try:
        review(args)
    except (OSError, KeyError, ValueError, shapely.GEOSException) as error:
        parser.exit(1, f"Review sidewalk trim: {error}\n")


if __name__ == "__main__":
    main()
