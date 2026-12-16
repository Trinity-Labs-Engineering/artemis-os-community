"""Check the developer fingerprint against actual and uninitialized worktrees."""
import csv
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class FingerprintTest(unittest.TestCase):
    def test_partial_checkout_and_detached_module(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            repo = base / "renamed checkout"
            upstream = base / "upstream"

            def git(path, *args):
                return subprocess.check_output(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                     "-c", "protocol.file.allow=always", "-C", path, *args], text=True
                ).strip()

            for path in (repo, upstream):
                path.mkdir()
                git(path, "init", "-q", "-b", "demo")
                git(path, "commit", "-qm", "initial", "--allow-empty")
            git(repo, "submodule", "add", "-q", str(upstream), "src/a module")
            git(repo, "config", "-f", ".gitmodules", "submodule.src/a module.url",
                "git@github.com:Trinity-Labs-Engineering/test.git")
            git(repo, "add", ".gitmodules")
            git(repo, "commit", "-qm", "pin")
            module = repo / "src/a module"
            pin = git(module, "rev-parse", "HEAD")[:7]
            git(module, "switch", "--quiet", "--detach")
            git(module, "commit", "-qm", "local revision", "--allow-empty")

            runner = repo / "scripts/runners/source.py"
            runner.parent.mkdir(parents=True)
            shutil.copy2(ROOT / "scripts/runners/source.py", runner)
            shutil.copy2(ROOT / "main.sh", repo)
            output = repo / "DOCS/FINGERPRINT.tsv"

            def snapshot():
                subprocess.run([repo / "main.sh", "source"], cwd=base, check=True, capture_output=True)
                with output.open(newline="") as stream:
                    return list(csv.DictReader(stream, delimiter="\t"))

            root, child = snapshot()
            self.assertEqual((root["name"], root["branch"], root["commit"]),
                             ("artemis-os-community", "demo", git(repo, "rev-parse", "HEAD")[:7]))
            self.assertEqual((child["group"], child["path"], child["branch"], child["commit"]),
                             ("Trinity Labs", "src/a module", "DETACHED", git(module, "rev-parse", "HEAD")[:7]))
            self.assertNotEqual(pin, child["commit"])
            previous = output.read_bytes()
            snapshot()
            self.assertEqual(output.read_bytes(), previous)
            git(repo, "submodule", "deinit", "--force", "--", "src/a module")
            child = snapshot()[1]
            self.assertEqual((child["branch"], child["commit"]), ("NOT_CHECKED_OUT", pin))


if __name__ == "__main__":
    unittest.main()
