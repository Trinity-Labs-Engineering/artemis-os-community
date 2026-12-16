#!/usr/bin/env python3
"""Check each repository-owned shell script, including package builders."""

from pathlib import Path
import subprocess
import unittest


REPO_ROOT = Path(__file__).resolve().parents[2]


class ShellSyntaxTests(unittest.TestCase):
    def test_tracked_shell_scripts_parse(self):
        paths = subprocess.check_output(
            ["git", "ls-files", "-z", "--", "*.sh"], cwd=REPO_ROOT
        ).decode().split("\0")
        self.assertIn("build/scripts/build_labwc_package.sh", paths)
        for relative in filter(None, paths):
            with self.subTest(script=relative):
                result = subprocess.run(
                    ["bash", "-n", str(REPO_ROOT / relative)],
                    capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
