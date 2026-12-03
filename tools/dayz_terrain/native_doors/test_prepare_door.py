import copy
import json
import os
from pathlib import Path
import unittest

from prepare_door import SOURCE_ID, elevation, plan_for


class PrepareDoorTest(unittest.TestCase):
    def test_sloped_floor_interpolation(self):
        self.assertAlmostEqual(elevation([(0, 0, 1), (2, 0, 3), (0, 2, 2)], 1, 0.5), 2.25)

    @unittest.skipUnless(os.environ.get("BERLIN_TEST_DOOR_GEOMETRY"), "needs the verified Berlin house geometry")
    def test_verified_sweep_clears_floor_and_rejects_new_obstructions(self):
        path = Path(os.environ["BERLIN_TEST_DOOR_GEOMETRY"])
        buildings = json.loads(path.read_text(encoding="utf-8"))["buildings"]
        row, = [building for building in buildings if building["cityGmlId"] == SOURCE_ID]
        result = plan_for(row)
        proof = result["proof"]
        self.assertGreaterEqual(proof["floorMinClearanceM"], 0.030)
        self.assertGreater(proof["sweptWallClearanceM"], 0.008)
        self.assertEqual(result["dayzXYZ"], row["dayzXYZ"])

        blocked = copy.deepcopy(row)
        x, z = result["hinge"][0][:2]
        blocked["collisionComponents"].append([(x - 0.03, z), (x, z + 0.03), (x + 0.03, z)])
        blocked["collisionLimits"].append([result["bounds"][0], result["bounds"][1]])
        with self.assertRaisesRegex(ValueError, "intersects original collision"):
            plan_for(blocked)

        high_floor = copy.deepcopy(row)
        for point in high_floor["roadway"]["vertices"]:
            point[2] += 0.4
        with self.assertRaisesRegex(ValueError, "insufficient clear door height"):
            plan_for(high_floor)


if __name__ == "__main__":
    unittest.main()
