#!/usr/bin/env python3
"""Recover exact walled solids from official LoD2 infrastructure surfaces."""

import argparse
from collections import Counter
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import shapely
from shapely import affinity, union_all
from shapely.geometry import LineString, Polygon, shape

from citygml import BLDG, GML, buildings, rings
from city_shards import digest
from extract_city import IDENTIFIER, model_for
from native_ground import NativeGround
from package_catalog import BuildError, read_json, require_new, write_json


WALL = "51009_1700"
BRIDGE = "53001_1800"
FRAME = (368000., 5796000., 417152., 5845152.)
CLASSIFICATION_SOURCE = "https://www.adv-online.de/sites/default/files/documents/2026-07/Objektartenkatalog__ALKIS_.html"


def wall_shape(building):
    faces = [list(rings(polygon)) for surface in building.iter(BLDG + "WallSurface")
             for polygon in surface.iter(GML + "Polygon")]
    levels = sorted({point[2] for face in faces for ring in face for point in ring})
    if len(levels) != 2 or levels[0] == levels[1]:
        return None
    caps, edges = {height: [] for height in levels}, []
    for face in faces:
        elevations = {point[2] for ring in face for point in ring}
        if len(elevations) == 1:
            cap = Polygon([p[:2] for p in face[0]], [[p[:2] for p in ring] for ring in face[1:]])
            if not cap.is_valid or cap.area == 0:
                return None
            caps[next(iter(elevations))].append(cap)
        else:
            if len(face) != 1:
                return None
            corners = {point[:2] for point in face[0]}
            rectangle = {(x, y, level) for x, y in corners for level in levels}
            if len(face[0]) != 4 or len(corners) != 2 or set(face[0]) != rectangle:
                return None
            edges.append(LineString(sorted(corners)))
    lower, upper = [union_all(caps[level]) for level in levels]
    if lower.is_empty or not lower.equals(upper) or not lower.boundary.equals(union_all(edges)):
        return None
    return lower, levels, len(faces)


def terrain_window(geometry, position, ground):
    east, north, bottom = position
    local = affinity.translate(geometry, xoff=-east, yoff=-north)
    heights = []
    for patch in ground.floor_parts(local, position):
        for polygon in shapely.get_parts(patch):
            if polygon.geom_type == "Polygon":
                heights.extend(ground.height(x + east, y + north) for x, y in polygon.exterior.coords)
    if not heights or not all(map(math.isfinite, heights)):
        raise BuildError("No valid native terrain sample below the measured wall")
    return {"terrainProbeCount": len(heights), "minimumNativeTerrainMNHN": min(heights),
            "maximumNativeTerrainMNHN": max(heights), "maximumFoundationGapM": max(0, bottom - min(heights))}


def prepare(args):
    require_new(args.output)
    checkpoint_path = args.checkpoint / "tile-state.json"
    state = read_json(checkpoint_path)
    tile = state["tile"]["tile"]
    coverage_path = args.checkpoint / "coverage.json"
    geometry_path = args.checkpoint / "geometry.json"
    coverage = read_json(coverage_path)
    if (args.checkpoint.name != tile or coverage["tile"] != tile
            or state["sha256"][coverage_path.name] != digest(coverage_path)
            or state["sha256"][geometry_path.name] != digest(geometry_path)
            or coverage["sourceSha256"] != digest(args.archive)):
        raise BuildError("The official inputs differ from their sealed LoD2 checkpoint")
    unplaced = {row["id"] for row in coverage["issues"] if row["reason"] == "missing_surveyed_ground_polygon"}
    geometry = read_json(geometry_path)
    assigned = {model["name"] for model in geometry["buildings"]}
    built_footprints = [shape(model["footprintUtm"]) for model in geometry["buildings"]]
    neighborhood = shapely.STRtree(built_footprints)
    models, records = [], {}
    with NativeGround(args.world, FRAME) as ground:
        for building in buildings(args.archive):
            identifier = building.get(GML + "id")
            if identifier not in unplaced:
                continue
            if identifier in records or not IDENTIFIER.fullmatch(identifier):
                raise BuildError(f"Invalid or repeated official ID: {identifier}")
            codes = {field: [row.text for row in building.findall(BLDG + field)]
                     for field in ("class", "function", "usage")}
            recognized = {code for values in codes.values() for code in values} & {WALL, BRIDGE}
            record = {"sourceCodes": {field: values for field, values in codes.items() if values},
                      "status": "wall_solids_unavailable"}
            records[identifier] = record
            if recognized == {BRIDGE}:
                record["status"] = "bridge_deck_and_roadway_survey_required"
                continue
            if recognized != {WALL}:
                record["status"] = "classification_requires_separate_review"
                continue
            solid = wall_shape(building)
            if solid is None:
                continue
            footprint, (bottom, top), faces = solid
            name = "berlin_" + identifier.lower().replace("-", "_")
            if name in assigned:
                raise BuildError(f"Measured wall collides with an established native model name: {name}")
            model, reason = model_for(building, name, tile, footprint, "citygml_measured_wall_solid", FRAME,
                                      None, None, ground)
            if reason or model["originUtm"][2] != bottom or model["collisionTop"] != round(top - bottom, 4):
                raise BuildError(f"Wall export differs from the measured native height: {identifier}, {reason}")
            model["collisionBottom"] = 0.
            model["interior"] = {"status": "exterior_only", "reason": "measured_wall_solid"}
            assigned.add(name)
            intersections = [footprint.intersection(built_footprints[i]).area
                             for i in neighborhood.query(footprint, predicate="intersects")]
            models.append(model)
            record.update({"status": "measured_closed_wall_model", "nativeModelPath": model["nativeModelPath"],
                           "footprintAreaM2": footprint.area, "sourceFaces": faces, "bottomMNHN": bottom, "topMNHN": top,
                           "maximumOfficialBuildingFootprintOverlapM2": max(intersections, default=0),
                           **terrain_window(footprint, model["originUtm"], ground)})
    if records.keys() != unplaced:
        raise BuildError("The official archive did not cover all recorded IDs")
    with TemporaryDirectory(prefix="berlin-lod2-wall-", dir=args.output.parent) as temp:
        staged = Path(temp, "output")
        staged.mkdir()
        write_json(staged / "geometry.json", {**geometry, "buildings": models})
        write_json(staged / "source-proof.json", {
            "format": "berlin-lod2-wall-solids-source-1", "tile": tile, "classificationCatalog": CLASSIFICATION_SOURCE,
            "archiveSha256": coverage["sourceSha256"], "tileStateSha256": digest(checkpoint_path),
            "editableWrpSha256": digest(args.world), "modelGeometrySha256": digest(staged / "geometry.json"),
            "counts": dict(Counter(row["status"] for row in records.values())), "records": records,
            "scope": "Derived from closed measured CityGML caps and sides. Terrain and neighbor probes are evidence for later placement review.",
        })
        require_new(args.output)
        staged.rename(args.output)
    print(f"Prepared {len(models)} measured wall solids and traced {len(records)} LoD2 records.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("checkpoint", "archive", "world", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    try:
        prepare(parser.parse_args())
    except (BuildError, KeyError, OSError, TypeError, ValueError, shapely.GEOSException) as error:
        parser.exit(1, f"Measured LoD2 wall source: {error}\n")


if __name__ == "__main__":
    main()
