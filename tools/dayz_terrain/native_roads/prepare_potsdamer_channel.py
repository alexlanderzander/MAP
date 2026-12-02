#!/usr/bin/env python3
"""Screen a small Landwehrkanal cut against the stock bridge and dry landings."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

import shapefile
from shapely.affinity import translate
from shapely.geometry import Point, box, shape
from shapely.ops import substring, unary_union

from build_routes import read


WORLD_EAST, WORLD_NORTH = 368000, 5796000
TB_EAST = 200000
GRID, STEP = 4096, 12
STAGE = 32.03
STAGE_SOURCE = "https://www.berlin.de/sen/uvk/_assets/umwelt/wasser-und-geologie/oberflaechengewaesser/berlin_hauptwerte_wasserstaende.pdf#page=1"
MAX_GRADE = 0.12
OFFICIAL_ID = "e_gew_gewaesser_fl.140"
OSM_LINE = "4492320"
POND_MODEL = r"dz\water\ponds\lake_50x50.p3d"
POND_SHA = "83fdabb338ab006016581ce2f05f4facfc12721de73e10e420cace2eb44dc4f4"


def grid_heights(asc, bounds):
    west, south, east, north = bounds
    columns = range(math.floor(west / STEP) - 1, math.ceil(east / STEP) + 2)
    rows = range(math.floor(south / STEP) - 1, math.ceil(north / STEP) + 2)
    heights = {}
    with asc.open("rb") as stream:
        hashed = hashlib.sha256()
        header = {}
        for _ in range(6):
            line = next(stream)
            hashed.update(line)
            key, value = line.split()
            header[key.lower()] = float(value)
        if [header[key] for key in (b"ncols", b"nrows", b"xllcorner", b"yllcorner", b"cellsize")] != [
            GRID, GRID, TB_EAST, 0, STEP,
        ]:
            raise ValueError("Potsdamer channel inputs use the wrong terrain frame")
        for row, line in enumerate(stream):
            hashed.update(line)
            z_index = GRID - 1 - row
            if z_index not in rows:
                continue
            heights.update({(x_index, z_index): float(value)
                            for x_index, value in zip(columns, line.split()[columns.start:columns.stop])})
    return heights, hashed.hexdigest()


def heights_at(grid, x, z):
    i, j = math.floor(x / STEP), math.floor(z / STEP)
    u, v = x / STEP - i, z / STEP - j
    a, b, c, d = (grid[key] for key in ((i, j), (i + 1, j), (i, j + 1), (i + 1, j + 1)))
    descending_diagonal = (a * (1 - u - v) + b * u + c * v if u + v <= 1
                           else d * (u + v - 1) + b * (1 - v) + c * (1 - u))
    ascending_diagonal = (a * (1 - u) + b * (u - v) + d * v if u >= v
                          else a * (1 - v) + c * (v - u) + d * u)
    return min(descending_diagonal, ascending_diagonal), max(descending_diagonal, ascending_diagonal)


def canal_geometry(official, water_lines, center):
    source = next(feature for feature in official["features"] if feature["id"] == OFFICIAL_ID)
    polygon = translate(shape(source["geometry"]), xoff=-WORLD_EAST, yoff=-WORLD_NORTH)
    with shapefile.Reader(str(water_lines)) as file:
        line = next(translate(shape(row.shape.__geo_interface__), xoff=-TB_EAST)
                    for row in file.iterShapeRecords(fields=["OSM_ID"]) if row.record["OSM_ID"] == OSM_LINE)
    station = line.project(Point(center))
    pilot = substring(line, station - 30, station + 30)
    if not polygon.intersects(pilot):
        raise ValueError("The Potsdamer bridge does not cross the official canal area")
    return polygon, pilot


def tiles(footprint):
    west, south, east, north = footprint.bounds
    step = 3.25
    result = []
    covered = box(0, 0, 0, 0)
    for scale in (0.25, 0.125):
        radius = scale * 26
        for i in range(math.ceil(west / step), math.floor(east / step) + 1):
            for j in range(math.ceil(south / step), math.floor(north / step) + 1):
                x, z = i * step, j * step
                tile = box(x - radius, z - radius, x + radius, z + radius)
                if footprint.covers(tile) and tile.difference(covered).area >= 4:
                    result.append((x, z, scale, tile))
                    covered = tile if covered.area == 0 else covered.union(tile)
    return result, covered


def edge_samples(bridge, ground, cut, water):
    start, end = bridge["deckStartDayz"], bridge["deckEndDayz"]
    length = math.dist(start, end)
    dx, dz = (end[0] - start[0]) / length, (end[1] - start[1]) / length
    reports = []
    for direction, endpoint, label in ((-1, start, "entry"), (1, end, "exit")):
        for lane in (-1.2, 0., 1.2):
            measured = []
            for distance in range(11):
                x = endpoint[0] + lane * dz + distance * direction * dx
                z = endpoint[1] - lane * dx + distance * direction * dz
                before, after = heights_at(ground, x, z), heights_at(cut, x, z)
                measured.append({"metersFromDeck": distance, "dayz": [x, z], "sourceGround": before,
                                 "cutGround": after, "wetFootprint": water.covers(Point(x, z))})
            reference = [bridge["deckYTarget"], *(item["cutGround"][0] for item in measured[1:])]
            grade = max(abs(a - b) for a, b in zip(reference, reference[1:]))
            drop = max(abs(bridge["deckYTarget"] - v) for v in measured[0]["cutGround"])
            reports.append({"landing": label, "laneOffsetM": lane, "maxGrade": grade,
                            "deckTransitionHeightM": drop, "samples": measured,
                            "passes": grade <= MAX_GRADE and drop <= 0.12
                            and not any(item["wetFootprint"] for item in measured)})
    return reports


def extend_deck(bridge):
    a, b = bridge["deckStartDayz"], bridge["deckEndDayz"]
    midpoint = [(left + right) / 2 for left, right in zip(a, b)]
    axis = [(right - left) / math.dist(a, b) for left, right in zip(a, b)]
    return bridge | {
        "deckStartDayz": [center - direction * 20 for center, direction in zip(midpoint, axis)],
        "deckEndDayz": [center + direction * 20 for center, direction in zip(midpoint, axis)],
        "originalDeckLengthM": 40.0,
    }


def original_geometry(bridge):
    a, b = bridge["deckStartDayz"], bridge["deckEndDayz"]
    midpoint = [(left + right) / 2 for left, right in zip(a, b)]
    dx, dz = ((right - left) / 40 for left, right in zip(a, b))

    def quad(start, end, left, right, y):
        return [[along * dx + side * dz, along * dz - side * dx, y]
                for along, side in ((start, right), (end, right), (end, left), (start, left))]

    faces = [[0, 1, 2, 3], [7, 6, 5, 4], [4, 5, 1, 0],
             [5, 6, 2, 1], [6, 7, 3, 2], [7, 4, 0, 3]]
    visual = {"vertices": [], "faces": [], "material": []}
    colliders = []

    def solid(start, end, left, right, top, base, material, clearance=0.):
        top_face = quad(start, end, left, right, top)
        base_face = quad(start, end, left, right, base)
        offset = len(visual["vertices"])
        visual["vertices"].extend(top_face + base_face)
        visual["faces"].extend([[index + offset for index in face] for face in faces])
        visual["material"].extend([material] * len(faces))
        colliders.append({
            "vertices": quad(start, end, left, right, top - clearance) + base_face, "faces": faces,
        })

    solid(-20, 20, -5, 5, 0, -0.75, "deck", 0.08)
    for left, right in ((-5, -4.7), (4.7, 5)):
        solid(-20, 20, left, right, 1.05, 0.025, "rail")
    for start, end in ((-20, -18), (18, 20)):
        solid(start, end, -4.95, 4.95, -0.75, -3.2, "stone")
    return {
        "name": "berlin_potsdamer_channel_pilot",
        "originUtm": [midpoint[0] + WORLD_EAST, midpoint[1] + WORLD_NORTH, bridge["deckYTarget"]],
        "visual": visual, "roadway": {"vertices": quad(-20, 20, -4.6, 4.6, 0), "faces": [[0, 1, 2, 3]]},
        "colliders": colliders,
    }


def build(asc, bridge, official, water_lines, longer_deck=False):
    center = tuple((start + end) / 2 for start, end in zip(bridge["deckStartDayz"], bridge["deckEndDayz"]))
    polygon, axis = canal_geometry(official, water_lines, center)
    footprint = polygon.intersection(axis.buffer(17, cap_style="flat"))
    placements, water = tiles(footprint)
    if not placements:
        raise ValueError("No measured pond tile fits inside the official Potsdamer water polygon")
    window = axis.buffer(49)
    source, source_sha = grid_heights(asc, window.bounds)
    patch = {}
    extra_cut = 2.5 if longer_deck else 0
    for key, height in source.items():
        point = Point(key[0] * STEP, key[1] * STEP)
        if water.covers(point):
            shore_distance = polygon.boundary.distance(point)
            target = round(STAGE - min(2, 0.75 + shore_distance * 0.3) - extra_cut, 3)
            if target < height:
                patch[key] = target
    supports = [Point(i * STEP, j * STEP) for i, j in patch]
    placements = [item for item in placements if any(item[3].covers(point) for point in supports)]
    water = unary_union([item[3] for item in placements])
    trial = source | patch
    channel = []
    for station in range(10, 51):
        point = axis.interpolate(station)
        x, z = point.coords[0]
        old, new = heights_at(source, x, z), heights_at(trial, x, z)
        wet = water.covers(point)
        channel.append({"canalStationM": station - 30, "dayz": [x, z], "groundBefore": old,
                        "patchedGround": new, "minimumDepthM": round(STAGE - new[1], 3),
                        "pondFootprintCoversPoint": wet, "targetPass": wet and STAGE - new[1] >= 0.9})
    approaches = edge_samples(bridge, source, trial, water)
    spill = water.difference(polygon).area
    if spill > 0.001:
        raise ValueError("Proposed water extends across the official river banks")
    accepted = bool(patch and all(p["targetPass"] for p in channel) and all(row["passes"] for row in approaches))
    return {
        "world": "berlinfull", "sourceHeightSha256": source_sha, "terrainGrid": GRID,
        "cellMeters": STEP, "terrainBuilderOrigin": [TB_EAST, 0], "officialFeatureId": OFFICIAL_ID,
        "surfaceHeight": STAGE, "stageSource": STAGE_SOURCE, "stageBasis": "Zoo Landwehrkanal mean 2011–2020",
        "stockModelPath": POND_MODEL, "stockModelSha256": POND_SHA, "drySpillM2": round(spill, 4),
        "heightPatchCount": len(patch), "waterObjectCount": len(placements),
        "bridgeDeckYTarget": bridge["deckYTarget"], "approachGradeLimit": MAX_GRADE,
        "originalDeckLengthM": bridge.get("originalDeckLengthM"), "authoredMaxBedDepthM": round(2 + extra_cut, 2),
        "underDeckClearanceM": round(bridge["deckYTarget"] - 0.75 - STAGE, 2) if longer_deck else None,
        "status": "scoped_candidate_native_test_required" if accepted else "blocked_current_bridge_landings_or_water_continuity",
        "probePass": accepted, "channel": channel, "approaches": approaches,
    }, placements, patch, source


def write_json(path, content):
    path.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")


def write_native_trials(out, bridge, report, placements):
    water_objects = [{"name": POND_MODEL, "pos": [x, STAGE, z], "ypr": [0, 0, 0], "scale": scale}
                     for x, z, scale, _ in placements]
    write_json(out / "water-runtime-overlays.json", {"Objects": water_objects})
    a, b = bridge["deckStartDayz"], bridge["deckEndDayz"]
    midpoint = [(left + right) / 2 for left, right in zip(a, b)]
    label = "Potsdamer Brücke"
    write_json(out / "bridge-runtime-placements.json", {"Objects": [{
        "name": r"riffy\berlinfull\models\bridge\berlin_potsdamer_channel_pilot.p3d",
        "pos": [midpoint[0], bridge["deckYTarget"], midpoint[1]], "ypr": [0, 0, 0], "scale": 1,
    }]})
    length = math.dist(a, b)
    dx, dz = ((right - left) / length for left, right in zip(a, b))
    routes = []
    for lane, offset in (("center", 0), ("left_wheel", -1.2), ("right_wheel", 1.2)):
        runway = [[x + dz * offset, z - dx * offset] for x, z in
                  ([a[0] + dx * 0.1, a[1] + dz * 0.1], [b[0] - dx * 0.1, b[1] - dz * 0.1])]
        routes.append({"id": f"potsdamer_deck_{lane}", "label": label, "mode": "drive",
                       "dayzPoints": runway, "expectation": "native_roadway", "roadwayType": "concrete_ext"})
    for entry in ("entry", "exit"):
        row = next(item for item in report["approaches"] if item["landing"] == entry and item["laneOffsetM"] == 0)
        routes.append({"id": f"potsdamer_dry_{entry}", "label": label, "mode": "drive",
                       "dayzPoints": [sample["dayz"] for sample in row["samples"]],
                       "expectation": "dry_ground"})
    write_json(out / "traversal.json", {"world": "berlinfull", "routes": routes})
    channel_rows = report["channel"]
    dry = [sample["dayz"] for item in report["approaches"] for sample in item["samples"]
           if sample["metersFromDeck"] in (1, 5, 10)]
    water = [row["dayz"] for row in channel_rows]
    spots = [{"id": f"landwehrkanal_m{row['canalStationM']:+d}", "expectedLevel": STAGE,
              "position": row["dayz"]} for row in channel_rows]
    write_json(out / "water-depth-probes.json", {
        "lakes": [{"id": "landwehrkanal_potsdamer_bridge", "centers": water, "edges": dry}],
        "entries": [], "spots": spots, "minimumDepthMeters": 0.9,
        "readFrom": "GetWaterDepth at SurfaceY + 0.05, including under deck",
        "dryControlsDayz": dry,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original-40m-deck", action="store_true")
    for key in ("asc", "bridge", "official-water", "water-lines", "out"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    bridge = read(args.bridge)
    if args.original_40m_deck:
        bridge = extend_deck(bridge)
    report, placements, patch, source = build(args.asc, bridge, read(args.official_water), args.water_lines,
                                              args.original_40m_deck)
    args.out.mkdir(parents=True, exist_ok=False)
    write_json(args.out / "channel-screen.json", report)
    if args.original_40m_deck:
        geometry = original_geometry(bridge)
        write_json(args.out / "original-bridge-geometry.json", geometry)
    prefix = "" if report["probePass"] else "candidate-"
    with (args.out / f"{prefix}height-patches.csv").open("w", newline="", encoding="ascii") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["row", "column", "sourceHeight", "targetHeight"])
        for (i, j), target in sorted(patch.items(), key=lambda row: (-row[0][1], row[0][0])):
            writer.writerow([GRID - 1 - j, i, f"{source[i, j]:.3f}", f"{target:.3f}"])
    shapes = unary_union([tile for _, _, _, tile in placements])
    geojson = {"type": "Feature", "properties": {"status": report["status"]}, "geometry": shapes.__geo_interface__}
    write_json(args.out / "candidate-water-footprint-dayz.json", geojson)
    with (args.out / f"{prefix}objects-water.txt").open("w", encoding="ascii") as file:
        for x, z, scale, _ in placements:
            file.write(f'"PotsdamerKanalPilot";{x + TB_EAST:.3f};{z:.3f};0;0;0;{scale:.3f};{STAGE:.3f}\n')
    if report["probePass"]:
        (args.out / "template-names.csv").write_text(
            f"template,work_drive_model\nPotsdamerKanalPilot,{POND_MODEL}\n", encoding="ascii")
        manifest = {key: value for key, value in report.items() if key not in ("channel", "approaches")}
        write_json(args.out / "manifest.json", {"schemaVersion": 1} | manifest)
        write_native_trials(args.out, bridge, report, placements)
    print(f"Potsdamer canal: {report['status']}, {len(patch)} height cells, {len(placements)} pond tiles, "
          f"{sum(row['targetPass'] for row in report['channel'])}/{len(report['channel'])} positive depth checks.")


if __name__ == "__main__":
    main()
