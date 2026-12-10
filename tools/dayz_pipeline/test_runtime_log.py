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

            def write(path, events, prefix=current):
                path.write_text("".join(prefix + s + "\n" for s in events), encoding="utf-8")

            write(root / "old.RPT", STEPS, "[MappedBuilding:old] ")
            script = root / "script_test.log"
            server = root / "server.RPT"
            write(script, STEPS[:3])
            self.assertEqual(observed(root, current), STEPS[:3])
            write(server, STEPS[3:])
            self.assertEqual(observed(root, current), ["FAIL_LOG_SEQUENCE"])
            write(script, STEPS)
            self.assertEqual(observed(root, current), ["FAIL_LOG_SEQUENCE"])
            write(server, STEPS[:3])
            self.assertEqual(observed(root, current), STEPS)
            write(server, STEPS)
            self.assertEqual(observed(root, current), STEPS)
            write(server, ["FAIL_ROADWAY"])
            self.assertIn("FAIL_ROADWAY", observed(root, current))

    def test_unterminated_records_do_not_count(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            current = "[MappedBuilding:current] "
            script = root / "script_test.log"
            full = "".join(current + s + "\r\n" for s in STEPS)
            script.write_bytes(full.rstrip("\r\n").encode())
            self.assertEqual(observed(root, current), STEPS[:-1])
            script.write_bytes(full.encode())
            self.assertEqual(observed(root, current), STEPS)
            server = root / "server.RPT"
            server.write_bytes((current + "FAIL_ROADWAY").encode())
            self.assertEqual(observed(root, current), STEPS)
            server.write_bytes((current + "FAIL_ROADWAY\n").encode())
            self.assertIn("FAIL_ROADWAY", observed(root, current))
