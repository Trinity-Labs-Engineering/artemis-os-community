from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from remote import ArtemisRemote


class RemoteTimingTests(unittest.TestCase):
    def test_cursor_follows_time_across_restart_and_rotated_logs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def row(activation, time, slot=2):
                return dict(event="prepared_scene.activation", activationId=activation,
                            timestamp=f"2026-11-08T16:00:{time:02d}.000+00:00",
                            songId="song", slot=slot)
            (root / "uart-command-history.jsonl.1").write_text(json.dumps(row(900, 1)) + "\n")
            (root / "uart-command-history.jsonl").write_text("\n".join(
                json.dumps(r) for r in [row(1, 2), row(2, 3), row(3, 4, slot=3)]) + "\n")
            def query(after, slot):
                return json.loads(subprocess.check_output(
                    [sys.executable, "-c", ArtemisRemote._activation_after_script(),
                     directory, after, "song", str(slot)], text=True))
            result = query("2026-11-08T16:00:01.000000+00:00", 2)
            self.assertEqual(result["record"]["activationId"], 1)
            self.assertEqual(result["latestActivationCursor"], "2026-11-08T16:00:04.000000+00:00")
            self.assertIsNone(query(result["latestActivationCursor"], 2)["record"])


if __name__ == "__main__":
    unittest.main()
