#!/usr/bin/env python3
"""Synthetic log checks for the signed route verifier. These fixtures never evidence an engine run."""

from copy import deepcopy
import json
import unittest

from verify_signed_path_rpt import PLAN_FORMAT, RECEIPT_FORMAT, digest, planned_route, review, ROUTES


def encode(value):
    return json.dumps(value, sort_keys=True).encode()


def capture_coord(point):
    return tuple(int(axis // 50) for axis in (point[0], point[2]))


def create_case(ident, x, same_floor):
    inside = [x, 35., 22500.]
    return {
        "id": ident,
        "exteriorApproachDayzXYZ": [x-1.6, 34.8, 22500.],
        "doorThresholdDayzXYZ": [x-0.8, 34.9, 22500.],
        "nearFloorDayzXYZ": inside,
        "referenceFloorDayzXYZ": inside if same_floor else [x + 2.0, 35., 22500.05],
    }


def format_vector(value):
    return "<" + ",".join(str(n) for n in value) + ">"


class Fixture:
    def __init__(self):
        self.batch = "navroute11"
        self.mission = b"// synthetic model: this is not an engine mission\n"
        self.cases = [create_case("HOUSE_A", 20620., False), create_case("HOUSE_B", 20652., True)]
        for case in self.cases:
            case["pointTilesXZ"] = sorted({capture_coord(value) for key, value in case.items() if key.endswith("DayzXYZ")})
        coordinates = [(x,z) for x in range(411,415) for z in range(449,452)]
        archives = {"berlinfull.pbo": "a"*64, "berlin_city_lod2_388_5818.pbo": "b"*64, "berlin_roads.pbo": "c"*64}
        self.plan = {
            "format": PLAN_FORMAT, "engineRun": False, "navigationCaptureRun": False, "releaseApproval": False,
            "nativeMeshAlreadyInTerrainInventory": False, "terrainPboSha256": archives["berlinfull.pbo"],
            "compiledWrpSha256": "d"*64, "signedArchiveDigests": archives,
            "testedRouteGeometryCount": 2, "rangeCount": 1, "cases": self.cases,
            "captureGroups": [{"group": self.batch, "ids": [case["id"] for case in self.cases],
                               "initSha256": digest(self.mission), "coordinates": coordinates, "captureTiles": len(coordinates),
                               "inclusiveRangeX0Z0X1Z1": [411, 449, 414, 451]}],
            "grid": {"tileWidthM": 50, "tileLengthM": 50, "columns": 983, "rows": 983},
            "limits": {"snapHorizontalM": .5, "snapVerticalM": .35, "targetHorizontalM": .5,
                       "targetVerticalM": .35, "portalVerticalM": .35, "requiredWaypointCount": 2, "maxTilesPerCapture": 48},
        }
        self.mesh = {"version": 9, "tileCount": len(coordinates), "tileWidth": 50, "tileHeight": 50,
                     "tilesX": 983, "tilesZ": 983, "tiles": [{"x":x, "z":z, "polys":10} for x,z in coordinates]}
        self.receipt = {
            "format": RECEIPT_FORMAT, "evidenceKind": "synthetic_fixture", "batch": self.batch,
            "missionTemplate": self.batch + ".berlinfull", "world": "berlinfull", "worldSizeM": 49152,
            "baseTerrainPboSha256": archives["berlinfull.pbo"], "loadedTerrainPboSha256": "e"*64,
            "loadedWrpSha256": self.plan["compiledWrpSha256"], "loadedNavmeshSha256": "f"*64,
            "dayzServerSha256": "1"*64, "dayzVersion": "1.30.164423.89", "addonRoot": "/isolated/test/@berlinfull",
            "loadedModelArchivesSha256": {name: sha for name,sha in archives.items() if name != "berlinfull.pbo"},
        }
        self.prefix = "12:04:30  SCRIPT       : [Berlin Signed Nav] "
        self.lines = ["== DayZServer", "== ./DayZServer -config=route.cfg -mod=@berlinfull", "Version 1.30.164423.89"]
        self.lines.extend(
            f"12:04:21  ENGINE       : PBO Load '/isolated/test/@berlinfull/addons\\{name[:-4]}'" for name in archives
        )
        self.lines.append(self.prefix + f"batch={self.batch} cases=2 base_terrain_pbo={self.plan['terrainPboSha256']} wrp={self.plan['compiledWrpSha256']}")
        for case in self.cases:
            for route in ROUTES:
                start, end, same = planned_route(case, route)
                result = ("SAME_SOURCE_FLOOR" if same else
                          f"PASS points=2 from={format_vector(start)} to={format_vector(end)}")
                self.lines.append(self.prefix + f"id={case['id']} route={route} result={result}")
        self.lines.append(self.prefix + "result=PROBE_DONE")

    def inputs(self):
        plan = encode(self.plan)
        mesh = encode(self.mesh)
        rpt = ("\n".join(self.lines) + "\n").encode()
        receipt = self.receipt | {"routePlanSha256": digest(plan), "missionInitSha256": digest(self.mission),
                                  "navmeshInfoSha256": digest(mesh), "rptSha256": digest(rpt)}
        return plan, self.batch, self.mission, encode(receipt), rpt, mesh

    def review(self):
        return review(*self.inputs(), fixture=True)

    def add_survivors(self):
        self.receipt["survivorsArchiveSha256"] = "2" * 64
        self.lines[1] += ";@riffysurvivors"
        self.lines.insert(6, "12:04:22 ENGINE       : PBO Load '/isolated/test/@riffysurvivors/addons\\riffy_survivors'")


class SignedPathRPTTests(unittest.TestCase):
    def test_combined_mission_checks_all_sections_in_original_order(self):
        fixture = Fixture()
        original = fixture.plan['captureGroups'][0]
        fixture.plan['captureGroups'] = [original | {'ids': ['HOUSE_A']},
                                         original | {'group': 'navroute12', 'ids': ['HOUSE_B']}]
        fixture.plan['rangeCount'] = 2
        fixture.batch = 'navrouteall'
        fixture.plan['combinedProbe'] = {
            'group': fixture.batch, 'groupOrder': ['navroute11', 'navroute12'],
            'initSha256': digest(fixture.mission), 'sourcePlanSha256': '3'*64,
        }
        fixture.receipt.update(batch=fixture.batch, missionTemplate='navrouteall.berlinfull')
        fixture.lines[6] = fixture.lines[6].replace('batch=navroute11', 'batch=navrouteall')
        report = fixture.review()
        self.assertEqual((report['plannedRouteGroupCount'], report['casesReported'], report['truePathPasses']), (2, 2, 5))
        fixture.plan['combinedProbe']['groupOrder'].reverse()
        with self.assertRaisesRegex(ValueError, 'changed original route group order'):
            fixture.review()

    def test_sealed_console_completes_only_matching_rpt_prefix(self):
        fixture = Fixture()
        plan, batch, mission, receipt, full_rpt, mesh = fixture.inputs()
        console = b'\n'.join(full_rpt.splitlines()[3:]) + b'\n'
        cut = full_rpt.index(b'result=PASS', full_rpt.index(b'route=egress'))
        buffered_rpt = full_rpt[:cut] + b'result=PA'
        bound = json.loads(receipt) | {'rptSha256': digest(buffered_rpt), 'engineConsoleSha256': digest(console)}
        report = review(plan, batch, mission, encode(bound), buffered_rpt, mesh, fixture=True, console=console)
        self.assertEqual(report['truePathPasses'], 5)
        self.assertFalse(report['engineNavigationBatchAccepted'])
        with self.assertRaisesRegex(ValueError, 'Console transcript differs'):
            review(plan, batch, mission, encode(bound), buffered_rpt, mesh, fixture=True, console=console + b' ')
        with self.assertRaisesRegex(ValueError, 'buffered RPT tail disagrees'):
            changed = buffered_rpt[:-2] + b'NO'
            review(plan, batch, mission, encode(bound | {'rptSha256': digest(changed)}), changed, mesh,
                   fixture=True, console=console)

    def test_synthetic_passes_count_paths_separately_and_never_approve_engine(self):
        fixture = Fixture()
        report = fixture.review()
        self.assertEqual((report["truePathPasses"], report["sameSourceFloorSkips"]), (5, 1))
        self.assertTrue(report["allPlannedRoutesPassed"])
        self.assertFalse(report["engineGameplayObserved"])
        self.assertFalse(report["engineNavigationBatchAccepted"])
        self.assertEqual(report["confirmedArchiveLoadCount"], 3)
        self.assertNotIn("survivorsArchiveSha256", report)
        with self.assertRaisesRegex(ValueError, "evidence kind"):
            review(*fixture.inputs())

    def test_requires_exact_receipt_and_mission_mesh_rpt_hashes(self):
        fixture = Fixture()
        args = fixture.inputs()
        for index in (0, 2, 4, 5):
            with self.subTest(index=index):
                changed = list(args)
                changed[index] += b" "
                with self.assertRaisesRegex(ValueError, "digest differs"):
                    review(*changed, fixture=True)

    def test_rejects_mismatched_runtime_loadout(self):
        changes = {
            "loadedWrpSha256": "0"*64,
            "loadedTerrainPboSha256": "a"*64,
            "dayzVersion": "1.31.0",
            "loadedModelArchivesSha256": {"berlin_city_lod2_388_5818.pbo": "9"*64},
            "world": "chernarusplus",
            "worldSizeM": 512,
            "missionTemplate": "navroute12.berlinfull",
            "addonRoot": "/foreign/@berlinfull",
        }
        for key, value in changes.items():
            with self.subTest(field=key):
                fixture = Fixture()
                fixture.receipt[key] = value
                with self.assertRaises(ValueError):
                    fixture.review()

    def test_rejects_missing_duplicated_or_wrong_batch_entries(self):
        mutations = (
            lambda f: f.lines.pop(),
            lambda f: f.lines.pop(8),
            lambda f: f.lines.insert(9, f.lines[8]),
            lambda f: f.lines.insert(-1, f.lines[6]),
            lambda f: f.lines.insert(-1, f.prefix + "result=WRONG_WORLD"),
            lambda f: f.lines.__setitem__(6, f.lines[6].replace("navroute11", "navroute12")),
        )
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                fixture = Fixture()
                mutate(fixture)
                with self.assertRaises(ValueError):
                    fixture.review()

    def test_rejects_missing_extra_and_duplicate_loaded_pbos_or_capture_mode(self):
        mutations = (
            lambda f: f.lines.pop(4),
            lambda f: f.lines.insert(5, f.lines[4]),
            lambda f: f.lines.insert(5, f.lines[4].replace("388_5818", "390_5818")),
            lambda f: f.lines.insert(5, f.lines[4].replace("/test/", "/foreign/")),
            lambda f: f.lines.__setitem__(1, f.lines[1] + " -startNavmeshDataServer"),
            lambda f: f.lines.insert(3, "12:04:33   AI        (F): Unable to load navmesh for 'berlinfull'."),
        )
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                fixture = Fixture()
                mutate(fixture)
                with self.assertRaises(ValueError):
                    fixture.review()

    def test_signed_survivors_companion_accepts_relative_and_quoted_sibling_paths(self):
        options = ('@berlinfull;@riffysurvivors',
                   '"/isolated/test/@BerlinFull;/isolated/test/@RiffySurvivors"')
        for option in options:
            with self.subTest(option=option):
                fixture = Fixture()
                fixture.add_survivors()
                fixture.lines[1] = f"== ./DayZServer ./DayZServer -config=route.cfg -mod={option} -dologs "
                fixture.lines.insert(6, "12:04:23 ENGINE       : PBO Load '/isolated/test/nasdara/addons\\worlds_nasdara'")
                report = fixture.review()
                self.assertEqual(report["survivorsArchiveSha256"], fixture.receipt["survivorsArchiveSha256"])
                self.assertEqual(report["confirmedArchiveLoadCount"], 4)
                self.assertTrue(report["allPlannedRoutesPassed"])

    def test_companion_rejects_wrong_command_loadout(self):
        options = ("@berlinfull", "@riffysurvivors;@berlinfull", "@berlinfull;@unknown",
                   "@berlinfull;/other/test/@riffysurvivors", "@berlinfull;@riffysurvivors;@unknown",
                   "@berlinfull;@riffysurvivors -mod=@unknown")
        for option in options:
            with self.subTest(option=option):
                fixture = Fixture()
                fixture.add_survivors()
                fixture.lines[1] = f"== ./DayZServer -config=route.cfg -mod={option}"
                with self.assertRaisesRegex(ValueError, "isolated addon argument|intended signed addons"):
                    fixture.review()

    def test_companion_rejects_unbound_unknown_missing_duplicate_and_late_pbos(self):
        mutations = (
            lambda f: f.receipt.pop("survivorsArchiveSha256"),
            lambda f: f.receipt.__setitem__("survivorsArchiveSha256", "wrong-digest"),
            lambda f: f.lines.pop(6),
            lambda f: f.lines.insert(6, f.lines[6]),
            lambda f: f.lines.append(f.lines.pop(6)),
            lambda f: f.lines.__setitem__(6, f.lines[6].replace("/isolated/test/", "/other/test/")),
            lambda f: f.lines.insert(6, f.lines[6].replace("\\riffy_survivors'", "\\unknown'")),
            lambda f: f.lines.insert(6, "12:04:22 ENGINE : PBO Load '/isolated/test/@unknown/addons\\other'"),
        )
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                fixture = Fixture()
                fixture.add_survivors()
                mutate(fixture)
                with self.assertRaises(ValueError):
                    fixture.review()

    def test_legacy_rejects_unpinned_survivors_archive(self):
        fixture = Fixture()
        fixture.add_survivors()
        fixture.receipt.pop("survivorsArchiveSha256")
        fixture.lines[1] = fixture.lines[1].removesuffix(";@riffysurvivors")
        with self.assertRaisesRegex(ValueError, "wrong-root signed PBO load"):
            fixture.review()

    def test_rejects_false_path_or_same_floor_positives(self):
        mutations = (
            (7, "points=2", "points=1"),
            (7, "to=<20620.0,35.0,22500.0>", "to=<20620.0,36.0,22500.0>"),
            (7, "to=<20620.0,35.0,22500.0>", "to=<20621.0,35.0,22500.0>"),
            (9, "PASS points=2 from=<20620.0,35.0,22500.0> to=<20622.0,35.0,22500.05>", "SAME_SOURCE_FLOOR"),
            (12, "SAME_SOURCE_FLOOR", "PASS points=2 from=<20652.0,35.0,22500.0> to=<20652.0,35.0,22500.0>"),
        )
        for index, before, after in mutations:
            with self.subTest(index=index, after=after):
                fixture = Fixture()
                self.assertIn(before, fixture.lines[index])
                fixture.lines[index] = fixture.lines[index].replace(before, after)
                with self.assertRaises(ValueError):
                    fixture.review()

    def test_rejects_missing_mesh_tile_or_bad_grid(self):
        for mutation in ("wrong-width", "wrong-version", "empty-tile", "duplicate-tile"):
            with self.subTest(mutation=mutation):
                fixture = Fixture()
                if mutation == "wrong-width":
                    fixture.mesh["tileWidth"] = 60
                elif mutation == "wrong-version":
                    fixture.mesh["version"] = 4
                elif mutation == "empty-tile":
                    next(tile for tile in fixture.mesh["tiles"] if (tile["x"], tile["z"]) == (412, 450))["polys"] = 0
                else:
                    fixture.mesh["tiles"].append(deepcopy(fixture.mesh["tiles"][0]))
                    fixture.mesh["tileCount"] += 1
                with self.assertRaises(ValueError):
                    fixture.review()

    def test_records_truthful_failed_routes_as_nonpassing(self):
        for status in ("NO_MATCHING_POLYGON", "NO_COMPLETE_PATH", "INCOMPLETE"):
            with self.subTest(status=status):
                fixture = Fixture()
                if status == "INCOMPLETE":
                    fixture.lines[7] = fixture.prefix + "id=HOUSE_A route=ingress result=INCOMPLETE reached=1 portal=0 endpoint=<20620,35,22500>"
                else:
                    fixture.lines[7] = fixture.lines[7].replace("PASS points=2", status)
                report = fixture.review()
                self.assertEqual(report["failedRoutes"], 1)
                self.assertFalse(report["allPlannedRoutesPassed"])


if __name__ == "__main__":
    unittest.main()
