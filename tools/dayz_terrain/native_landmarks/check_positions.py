#!/usr/bin/env python3
"""Check the landmark collision outlines against the Riffy arena placements."""

import argparse
import json
from pathlib import Path
import sys

from osgeo import ogr

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
from check_placements import COVER_RADIUS, nearby_clearance, point, polygon, rectangle


def check(terrain, geometry, existing):
    if (terrain["crs"] != geometry["crs"] or terrain["world"] != "berlinfull"
            or existing.get("passed") is not True):
        raise ValueError("Expected the Berlin frame and successful arena placement check")
    west, south, _, _ = terrain["bbox"]
    footprints = {}
    coverage = set()
    for model in geometry["buildings"]:
        east, north, _ = model["originUtm"]
        footprints[model["name"]] = [
            polygon([[(east + x, north + y) for x, y in outline]])
            for outline in model["collisionComponents"]
        ]
        if not all(shape.IsValid() for shape in footprints[model["name"]]):
            raise ValueError(f"{model['name']} has invalid footprint geometry")
        if "landmark" in model:
            coverage.add(model["name"])
    if not coverage:
        raise ValueError("No landmark footprints found")
    landmark_shapes = [shape for name in sorted(coverage) for shape in footprints[name]]
    rows = []
    for record in existing["placements"]:
        x, z = record["dayzXZ"]
        east, north = west + x, south + z
        kind = record["kind"]
        if kind == "spawn":
            probe = rectangle(east, north, 8)
        elif kind == "sector":
            probe = point(east, north).Buffer(2, 12)
        elif kind == "cover":
            model = record["name"].rsplit(" / ", 1)[-1]
            probe = point(east, north).Buffer(COVER_RADIUS[model], 12)
        else:
            raise ValueError(f"Unknown Riffy placement: {kind}")
        distance = nearby_clearance(probe, landmark_shapes)
        rows.append({"kind": kind, "name": record["name"], "dayzXZ": record["dayzXZ"],
                     "clearanceMetresCappedAt80": round(distance, 3)})
        if distance < 1:
            raise ValueError(f"Landmark building intersects the Riffy placement: {record['name']}")

    # The preceding pilot remains in the same project. Report real overlap with
    # a distinct landmark, ignoring tiny quantization slivers at shared edges.
    for new_name in sorted(coverage):
        for old_name in sorted(footprints.keys() - coverage):
            area = sum(a.Intersection(b).GetArea() for a in footprints[new_name]
                       for b in footprints[old_name] if a.Intersects(b))
            if area > 0.15:
                raise ValueError(f"{new_name} overlaps earlier pilot {old_name}: {area:.2f} square metres")
    return {"landmarks": len(geometry["landmarks"]), "landmarkModels": len(coverage),
            "totalPilotModels": len(footprints), "placements": rows,
            "minimumClearanceMetres": min(r["clearanceMetresCappedAt80"] for r in rows),
            "notes": "Horizontal collision outlines only. DayZ collision and spawn still require game validation."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("terrain", "geometry", "placement-check", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    ogr.UseExceptions()
    try:
        terrain, geometry, existing = (json.loads(path.read_text(encoding="utf-8"))
                                       for path in (args.terrain, args.geometry, args.placement_check))
        result = check(terrain, geometry, existing)
        args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except (OSError, KeyError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Could not validate landmark placements: {error}\n")
    print(f"{result['landmarkModels']} landmark models maintain at least "
          f"{result['minimumClearanceMetres']:.2f} m clearance from {len(result['placements'])} checked Riffy locations")


if __name__ == "__main__":
    main()
