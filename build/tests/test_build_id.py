#!/usr/bin/env python3
"""Image and public metadata must describe the same build, independent of names."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src/launchpad"))
from webkiosk.online_updates import parse_manifest  # noqa: E402
from webkiosk.release_notes import load_release_notes  # noqa: E402


class BuildIdTests(unittest.TestCase):
    def test_image_and_manifest_preserve_identical_build_id(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "release.raucb"
            bundle.write_bytes(b"test bundle")
            output = root / "manifest.json"
            build_id = "2026-10-01T18:50:46Z"
            environment = dict(os.environ, ARTEMIS_REPO_ROOT=str(REPO_ROOT),
                               ARTEMIS_RELEASE_NOTES_VERSION="artemis_os_standard_V1.1.2",
                               ARTEMIS_BUILD_ID=build_id)
            subprocess.run([sys.executable, str(REPO_ROOT / "build/scripts/configure_release_notes.py"), str(root)],
                           env=environment, check=True, capture_output=True, text=True)
            notes = json.loads((root / "usr/share/artemis/release-notes.json").read_text())
            lines = (REPO_ROOT / "RELEASE_NOTES.md").read_text().splitlines()
            self.assertIn(notes["title"], lines)
            self.assertIn("Houston " + notes["houstonVersion"], lines)
            self.assertIn("Launchpad " + notes["launchpadVersion"], lines)
            self.assertEqual(notes["changes"], [change for page in notes["pages"] for change in page["changes"]])
            for page in notes["pages"]:
                self.assertTrue(page["title"])
                if "image" in page:
                    self.assertTrue((REPO_ROOT / "release-note-images" / page["image"]["file"]).is_file())
            with patch.dict(os.environ, LAUNCHPAD_RELEASE_NOTES_FILE=str(root / "usr/share/artemis/release-notes.json")):
                displayed = load_release_notes()
            for field in ("version", "title", "houstonVersion", "launchpadVersion", "build_id", "changes", "pages"):
                self.assertEqual(displayed[field], notes[field], field)
            command = [sys.executable, str(REPO_ROOT / "build/scripts/generate_release_manifest.py"),
                       "--bundle", str(bundle), "--output", str(output),
                       "--compatible", "artemis-cm5", "--version", notes["version"],
                       "--repo-root", str(root)]
            # A standalone generator must not invent a different ID for an existing bundle.
            missing = subprocess.run(command, capture_output=True, text=True)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("--build-id", missing.stderr)
            subprocess.run([*command, "--build-id", build_id], check=True, capture_output=True, text=True)
            manifest = json.loads(output.read_text())
            self.assertEqual(notes["build_id"], build_id)
            self.assertEqual(manifest["build_id"], notes["build_id"])
            with patch("webkiosk.online_updates.installed_profile", return_value="standard"):
                self.assertEqual(parse_manifest(manifest)["buildId"], build_id)

    def test_text_page_and_optional_screenshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            template = root / "notes.md"
            command = [sys.executable, str(REPO_ROOT / "build/scripts/configure_release_notes.py"), directory]
            environment = dict(os.environ, ARTEMIS_REPO_ROOT=str(REPO_ROOT),
                               ARTEMIS_RELEASE_NOTES_TEMPLATE=str(template),
                               ARTEMIS_RELEASE_NOTES_VERSION="test", ARTEMIS_BUILD_ID="example")
            header = "# Version Number\nArtemis-OS 1.1.2\nHouston Armstrong 1.2\nLaunchpad 1.1\n# Changes\n"
            content = header + "## First\n- Text only\n## Second\n![Jam](release-note-images/jam.png)\n- Illustrated\n"
            template.write_text(content)
            subprocess.run(command, env=environment, check=True, capture_output=True)
            installed = root / "usr/share/artemis/release-notes.json"
            pages = json.loads(installed.read_text())["pages"]
            self.assertNotIn("image", pages[0])
            self.assertEqual(pages[1]["image"], {"file": "jam.png", "alt": "Jam"})
            installed.unlink()
            template.write_text(content.replace("jam.png", "missing-screenshot.png"))
            result = subprocess.run(command, env=environment, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("screenshot not found", result.stderr)
            self.assertFalse(installed.exists())

    def test_image_metadata_rejects_missing_build_id(self):
        with tempfile.TemporaryDirectory() as directory:
            environment = dict(os.environ, ARTEMIS_REPO_ROOT=str(REPO_ROOT),
                               ARTEMIS_RELEASE_NOTES_VERSION="release", ARTEMIS_BUILD_ID="")
            result = subprocess.run([sys.executable, str(REPO_ROOT / "build/scripts/configure_release_notes.py"), directory],
                                    env=environment, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("ARTEMIS_BUILD_ID", result.stderr)
            self.assertFalse((Path(directory) / "usr/share/artemis/release-notes.json").exists())


if __name__ == "__main__":
    unittest.main()
