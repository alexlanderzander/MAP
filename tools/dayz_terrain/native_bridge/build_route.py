#!/usr/bin/env python3
"""Build a checked Monbijou walking plan from the two native bridge source decks."""

import argparse
import json
import math
from pathlib import Path
import sys

from osgeo import gdal, ogr

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
from check_placements import Terrain, point, polygon


ORIGIN = (368000, 5796000)
ISLAND_START = 12.0
ISLAND_END_OFFSET = 8.0


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def roadway(geometry):
    east, north, _ = geometry["originUtm"]
    mesh = geometry["roadway"]
    vertices = [(east + x, north + y) for x, y, _ in mesh["vertices"]]
    shapes = ogr.Geometry(ogr.wkbMultiPolygon)
    for face in mesh["faces"]:
        shapes.AddGeometry(polygon([[vertices[index] for index in face]]))
    surface = shapes.UnionCascaded()
    if surface.GetGeometryName() != "POLYGON" or not surface.IsValid():
        raise ValueError(f"{geometry['name']}: disconnected Roadway")
    return surface


def bridge_points(name, plan):
    if (plan["schema"], plan["bridge"], plan["world"]) != (1, name, "berlinfull"):
        raise ValueError(f"Wrong single-span probe plan for {name}")
    points = {p["id"]: p for p in plan["points"]}
    return points


def dry_middle(evidence, terrain):
    if evidence["crs"] != "EPSG:25833" or tuple(evidence["terrainOriginEN"]) != ORIGIN:
        raise ValueError("The island walk must be in the BerlinFull terrain frame")
    record = evidence["routes"]["island"]
    line = ogr.Geometry(ogr.wkbLineString)
    for x, y in record["verticesEN"]:
        line.AddPoint_2D(x, y)
    end = line.Length() - ISLAND_END_OFFSET
    middle = line.Value((ISLAND_START + end) / 2)
    x, y = middle.GetPoint_2D()
    result = {"id": "museumsinsel", "kind": "ground", "x": round(x - ORIGIN[0], 4),
              "z": round(y - ORIGIN[1], 4), "y": round(terrain.height(x, y), 4),
              "radius": 1.15, "tolerance": 0.55}
    return result, end - ISLAND_START


def check(plan, models):
    for checkpoint in plan:
        xy = (checkpoint["x"] + ORIGIN[0], checkpoint["z"] + ORIGIN[1])
        area = point(*xy).Buffer(checkpoint["radius"], 12)
        if checkpoint["kind"] == "deck":
            if not models[checkpoint["model"]].Contains(area):
                raise ValueError(f"Checkpoint outside its assigned model: {checkpoint['id']}")
        elif any(area.Intersects(deck) for deck in models.values()):
            raise ValueError(f"Ground checkpoint overlaps the modeled Roadway: {checkpoint['id']}")


def build(south, south_plan, north, north_plan, evidence, terrain):
    try:
        surfaces = {geometry["name"]: roadway(geometry) for geometry in (south, north)}
        south_area, north_area = surfaces[south["name"]], surfaces[north["name"]]
    except (AttributeError, RuntimeError) as error:
        raise ValueError(f"Could not validate bridge polygons: {error}") from error
    if len(surfaces) != 2 or south_area.Intersects(north_area):
        raise ValueError("The two bridge Roadways must be independent across Museumsinsel")
    points_south = bridge_points(south["name"], south_plan)
    points_north = bridge_points(north["name"], north_plan)
    island, gap = dry_middle(evidence, terrain)
    if gap <= island["radius"] * 2:
        raise ValueError("The Museumsinsel land connection has no room for a distinct ground checkpoint")

    def node(identifier, p, radius, model=None):
        keys = {key: p[key] for key in ("x", "z", "y")}
        result = {"id": identifier, "kind": "deck" if model else "ground",
                  **keys, "radius": radius, "tolerance": 0.5}
        if model:
            result["model"] = model
        return result

    start = node("suedufer", points_south["south_approach"], 0.7)
    finish = node("monbijoupark", points_north["north_approach"], 1.25)
    checkpoints = [start]
    for label, model, series in (("sued", south["name"], points_south), ("nord", north["name"], points_north)):
        for phase, key in (("anfang", "south_deck"), ("mitte", "center_deck"), ("ende", "north_deck")):
            checkpoints.append(node(f"{label}_{phase}", series[key], 1.25, model))
        if model == south["name"]:
            checkpoints.append(island)
    checkpoints.append(finish)

    check(checkpoints, surfaces)
    direct_length = sum(math.dist((a["x"], a["z"]), (b["x"], b["z"]))
                        for a, b in zip(checkpoints, checkpoints[1:]))
    return {"schema": 1, "world": "berlinfull", "route": "monbijou_roundtrip", "checkpoints": checkpoints,
            "source": {"dryGroundAlongIslandMetres": round(gap, 3),
                       "minimumRoadwaySeparationMetres": round(south_area.Distance(north_area), 3),
                       "directCheckpointDistanceMetres": round(direct_length, 2),
                       "islandOsmWay": evidence["routes"]["island"]["osmWays"][0]}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("south-geometry", "south-probe", "north-geometry", "north-probe", "evidence", "terrain", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    arg = parser.parse_args()
    ogr.UseExceptions()
    gdal.UseExceptions()
    try:
        inputs = (read(path) for path in (arg.south_geometry, arg.south_probe, arg.north_geometry,
                                          arg.north_probe, arg.evidence))
        result = build(*inputs, Terrain(arg.terrain))
        arg.out.parent.mkdir(parents=True, exist_ok=True)
        arg.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
        parser.exit(1, f"Could not verify the Monbijou walking route: {error}\n")
    print(f"{len(result['checkpoints'])} verified route checkpoints with {result['source']['dryGroundAlongIslandMetres']} m of island ground.")


if __name__ == "__main__":
    main()
