"""DayZ may mirror, truncate or leave stale log output during an engine probe."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from runtime.accept import STEPS, observed


class RuntimeObservations(unittest.TestCase):
    def test_complete_ordered_sequence_from_one_current_log(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            current = "[MappedBuilding:current] "
            (root / "old.RPT").write_text("\n".join("[MappedBuilding:old] " + s for s in STEPS))
            script = root / "script_test.log"
            script.write_text("\n".join(current + s for s in STEPS[:3]))
            self.assertEqual(observed(root, current), STEPS[:3])
            (root / "server.RPT").write_text("\n".join(current + s for s in STEPS[3:]))
            self.assertNotEqual(observed(root, current), STEPS)
            script.write_text("\n".join(current + s for s in STEPS))
            self.assertEqual(observed(root, current), STEPS)
            (root / "server.RPT").write_text(current + "FAIL_ROADWAY")
            self.assertIn("FAIL_ROADWAY", observed(root, current))
