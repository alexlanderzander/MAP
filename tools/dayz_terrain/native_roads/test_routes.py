#!/usr/bin/env python3
"""Verify exact topology, road fit and source-only labeling without DayZ."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from shapely import STRtree
from shapely.geometry import LineString, box

from build_connected_route import Way, allowed, direction, shortest_path, spans, structure_kind
from build_crossing_profiles import native_probe, samples, stations, terrain_heights
from build_road_calibration import build as build_calibration
from build_road_water_inventory import conflicts
from build_routes import ASPHALT_P3D, ASPHALT_SHA, build, polyline, road_poses
from prepare_potsdamer_channel import extend_deck, heights_at, original_geometry


def must_fail(operation, fragment):
    try:
        operation()
    except ValueError as error:
        assert fragment in str(error), error
    else:
        raise AssertionError(f"Expected validation failure: {fragment}")


def test_connected():
    road = Way("101", "Ground", "residential", "asphalt", "surface")
    bridge = Way("412", "Bridge", "tertiary", "asphalt", "bridge")
    edges = {
        1: [(2, 5, road)],
        2: [(3, 5, road), (4, 25, bridge)],
        4: [(5, 5, bridge)],
    }
    nodes, ways = shortest_path(edges, {1: 0}, {5: 0})
    assert nodes == [1, 2, 4, 5]
    assert [turn["reason"] for turn in spans(ways)] == ["surface", "bridge"]
    assert spans(ways)[1]["endIndex"] == 3
    must_fail(lambda: shortest_path(edges, {1: 0}, {7: 0}), "No accessible connected")
    assert direction({"oneway": "-1"}, "drive") == -1
    assert direction({"oneway": "-1"}, "walk") == 0
    assert direction({"junction": "roundabout", "oneway": "no"}, "drive") == 0
    assert structure_kind({"layer": "-1"}) == "other_level"
    assert structure_kind({"tunnel": "building_passage", "covered": "yes"}) == "tunnel"
    assert allowed({"highway": "path"}, "walk")
    assert not allowed({"highway": "path"}, "drive")
    assert not allowed({"highway": "motorway"}, "walk")
    assert not allowed({"highway": "construction"}, "walk")
    assert not allowed({"highway": "service", "access": "private"}, "drive")
    assert allowed({"highway": "service", "access": "private", "motor_vehicle": "yes"}, "drive")
    must_fail(lambda: polyline([[7000, 13000], [-1, 50]]), "Outside the Berlin")


def test_poses():
    path = r"dz\structures\roads\parts\asf3_12.p3d"
    pilot = {
        "roadModelPath": path,
        "terrainBuilderOrigin": [200000, 0],
        "roadBeginDayz": [23800, 24000],
        "roadEndDayz": [23800, 24036],
        "count": 3,
        "roadwayHeight": 35.42,
    }
    with TemporaryDirectory(prefix="berlin-road-tests-") as temp:
        root = Path(temp)
        templates = root / "templates.csv"
        templates.write_text("template,work_drive_model\nAsphalt," + path + "\n", encoding="utf-8")
        poses = root / "poses.txt"
        rows = [f'"Asphalt";223800;{north};0;0;0;1;35.42\n' for north in (24006, 24018, 24030)]
        poses.write_text("".join(rows), encoding="utf-8")
        native = road_poses(pilot, poses, templates)
        decoded = json.loads(json.dumps({"Objects": native}))
        assert decoded["Objects"][0]["pos"] == [23800, 35.42, 24006]
        assert decoded["Objects"][0]["name"].count(chr(92)) == 4
        assert decoded["Objects"][0]["name"] == path
        poses.write_text("".join(rows).replace(";24018;", ";24017;"), encoding="utf-8")
        must_fail(lambda: road_poses(pilot, poses, templates), "outside the measured pilot fit")


def test_manifest():
    rows = []
    for index in range(1, 98):
        rows.append({
            "id": f"locality{index}", "districtId": f"{1 + index % 12:02d}", "name": f"Borough {index}",
            "route": {"dayzPoints": [[23800, 24000], [23800, 24036]], "osmWayId": str(index),
                      "osmWalkingComponent": "fixture"},
        })
    coverage = {"world": "berlinfull", "neighborhoods": rows, "wannsee": rows[0], "osmSha256": "fixture",
                "osmAttribution": "fixture", "osmLicense": "fixture"}
    shore = {"world": "berlinfull", "probes": [
        {"id": f"{key}_{kind}", "expected": expected, "position": [7800, 13414 + index * 6]}
        for key in ("grosser", "kleiner") for index, (kind, expected) in enumerate((
            ("road", "dry"), ("shore_dry", "dry"), ("shore_edge", "review"), ("shore_wet", "pond"),
        ))
    ]}
    bridge = {"world": "berlinfull", "checkpoints": [
        {"x": 23800, "z": 24000 + index * 5, "model": model}
        for index, model in enumerate(([None] + ["berlin_monbijou_sued"] * 3 +
                                       [None] + ["berlin_monbijou_nord"] * 3 + [None]))
    ]}
    pilot = {
        "world": "berlinfull", "street": "Road", "roadBeginDayz": [23800, 24000], "roadEndDayz": [23800, 24036],
        "roadModelPath": r"dz\structures\roads\parts\asf3_12.p3d", "roadModelSha256": "fixture",
        "roadwayHeight": 35.42, "count": 3, "osmWayId": "123",
    }
    connected = {"world": "berlinfull", "osmSha256": "fixture", "route": {
        "id": "test_connection", "mode": "drive", "expectation": "source_only",
        "dayzPoints": [[7500, 13000], [23800, 24000]], "criticalCrossings": [{"startIndex": 0, "endIndex": 1}],
    }}
    manifest = build(coverage, shore, bridge, pilot, "terrain", connected_routes=[connected])
    assert sum(manifest["sourceWalksPerDistrict"].values()) == 97
    assert len(manifest["routes"]) == 103
    joined = next(row for row in manifest["routes"] if row["id"] == "test_connection")
    assert joined["expectation"] == "source_only"
    connected["route"]["expectation"] = "native_roadway"
    must_fail(lambda: build(coverage, shore, bridge, pilot, "terrain", connected_routes=[connected]),
              "does not establish a native DayZ")


def test_road_calibration():
    pilot = {
        "world": "berlinfull", "roadModelPath": ASPHALT_P3D, "roadModelSha256": ASPHALT_SHA,
        "roadBeginDayz": [23800, 24000], "roadEndDayz": [23836, 24000], "roadwayHeight": 35.42,
    }
    objects = [
        {"name": ASPHALT_P3D, "pos": [x, 35.42, 24000], "ypr": [90, 0, 0], "scale": 1}
        for x in (23806, 23818, 23830)
    ]
    trials = build_calibration(pilot, objects, ASPHALT_SHA)
    aligned, plan = trials["raised_aligned"]
    assert aligned[1]["pos"] == [23818, 35.62, 24000]
    assert trials["raised_mirrored_yaw"][0][1]["ypr"] == [270, 0, 0]
    assert trials["raised_north_control"][0][0]["ypr"] == [0, 0, 0]
    corrected = trials["corrected_runtime"][0][1]
    assert corrected["pos"] == [23818, 35.62, 23993.75]
    assert corrected["ypr"] == [1.5707963267948966, 0, 0]
    assert [row["expectMaterialOnEverySample"] for row in plan["routes"]] == [True] * 3 + [False] * 2
    assert plan["routes"][2]["dayzPoints"] == [[23800, 23997.6], [23836, 23997.6]]
    assert all(row["fixedRoadwayHeight"] and row["roadwayHeight"] == 35.62 for row in plan["routes"])
    must_fail(lambda: build_calibration(pilot, objects, "different"), "requires the measured DayZ")


def test_crossing_samples():
    points = [[100, 100], [140, 100], [140, 112], [190, 112]]
    chainage = stations(points)
    assert chainage == [0, 40, 52, 102]
    sample = samples(points, chainage, 1, 2)
    assert sample[0] == (15, "approach", (115, 100))
    assert sample[4] == (44, "structure", (140, 104))
    assert sample[-1] == (77, "departure", (165, 112))
    plan = native_probe({"crossings": [{
        "osmWayId": "123", "label": "Bridge", "sourceTags": {"bridge": "yes"},
        "approachAndGround": [{"role": role, "dayzPoint": point} for _, role, point in sample],
    }]})
    assert plan["routes"][0]["dayzPoints"][0] == (140, 100)
    assert plan["routes"][1]["lengthMeters"] == 62
    assert all(row["expectation"] == "source_only" for row in plan["routes"])
    with TemporaryDirectory(prefix="berlin-crossing-tests-") as temp:
        grid = Path(temp) / "terrain.asc"
        grid.write_text("ncols 2\nnrows 2\nxllcorner 200000\nyllcorner 0\n"
                        "cellsize 24576\nNODATA_value -9999\n0 4\n2 6\n", encoding="ascii")
        ground, sha256 = terrain_heights(grid, {(24576, 24576), (12288, 36864)})
        assert ground == {(24576, 24576): 3, (12288, 36864): 0}
        assert len(sha256) == 64


def test_road_water_intersections():
    road = LineString([(10, 5), (30, 5)])
    canal = (STRtree([box(15, 0, 25, 10), box(30, 5, 35, 10)]), [{"osmId": "15"}, {"osmId": "99"}])
    centerline = (STRtree([LineString([(20, 0), (20, 10)])]), [{"osmId": "25"}])
    districts = (STRtree([box(0, 0, 17, 15), box(17, 0, 40, 15)]), ["01", "02"])
    area, line = conflicts(road, canal, centerline, districts, (10, 0))
    assert area["osmId"] == "15" and area["inWaterCenterlineMeters"] == 10
    assert area["districtIds"] == ["01", "02"] and area["intersectionDayz"] == [10, 5]
    assert line["layer"] == "line" and line["districtIds"] == ["02"]


def test_bridge_source_design():
    original = {"deckStartDayz": [9000, 14000], "deckEndDayz": [9000, 14025], "deckYTarget": 37.18}
    bridge = extend_deck(original)
    assert bridge["deckStartDayz"] == [9000, 13992.5]
    assert bridge["deckEndDayz"] == [9000, 14032.5]
    geometry = original_geometry(bridge)
    assert geometry["originUtm"] == [377000, 5810012.5, 37.18]
    assert len(geometry["colliders"]) == 5
    boundary = geometry["roadway"]["vertices"]
    a, b, c = boundary[:3]
    assert (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) > 0
    grid = {(0, 0): 36, (1, 0): 36, (0, 1): 36, (1, 1): 28}
    assert heights_at(grid, 6, 6) == (32, 36)


if __name__ == "__main__":
    test_connected()
    test_poses()
    test_manifest()
    test_road_calibration()
    test_crossing_samples()
    test_road_water_intersections()
    test_bridge_source_design()
    print("Berlin route fixtures passed: topology, grade levels, stock poses, water crossings and original bridge geometry.")
