"""Extract nearby surveyed ground rings for the door approach and window placement."""
import argparse
import hashlib
import json
from pathlib import Path

from shapely.geometry import Polygon

from source import DEFAULT_SOURCE, load_building
from citygml import GML, buildings, ground_polygons, rings


def extract_context(building, archive):
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != building["source"]["archive_sha256"]:
        raise ValueError("Neighbour context must come from the same surveyed tile")
    e, n, _ = building["origin_utm"]
    target = Polygon(building["footprint"])
    extent = target.buffer(3)
    tile_e, tile_n = [int(part) * 1000 for part in building["source"]["tile"].split("_")[1:]]
    local_bounds = extent.bounds
    if (local_bounds[0]+e < tile_e or local_bounds[1]+n < tile_n or
        local_bounds[2]+e > tile_e+1000 or local_bounds[3]+n > tile_n+1000):
        raise ValueError("Neighbour context crosses a tile boundary; include the adjacent official tile first")
    neighbors = []
    for feature in buildings(archive):
        feature_id = feature.get(GML + "id")
        if feature_id == building["id"]:
            continue
        for ground in ground_polygons(feature):
            polygons = [[[round(x-e, 4), round(y-n, 4)] for x, y, _ in loop] for loop in rings(ground)]
            if polygons and extent.intersects(Polygon(polygons[0], polygons[1:])):
                neighbors.append({"id": feature_id, "rings": polygons})
    return {"building_id": building["id"], "origin_utm": building["origin_utm"],
            "source_sha256": digest, "radius_m": 3, "neighbors": neighbors}


def read_context(building, path):
    context = json.loads(path.read_text(encoding="utf-8"))
    if (context["building_id"] != building["id"] or context["origin_utm"] != building["origin_utm"]
            or context["source_sha256"] != building["source"]["archive_sha256"]):
        raise ValueError("Neighbour context does not belong to this surveyed building")
    return context


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    building = load_building(args.source, include_roof=False)
    result = extract_context(building, args.archive)
    output = args.source.with_name(building["id"] + "-neighbors.json")
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(f"{len(result['neighbors'])} nearby surveyed ground polygons")
