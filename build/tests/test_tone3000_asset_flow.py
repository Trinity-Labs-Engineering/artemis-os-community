#!/usr/bin/env python3
"""Exercise the real Launchpad download routes through Houston's asset RPCs.

Run with python3 build/tests/test_tone3000_asset_flow.py. The native plugin's
export test can also supply a retained Imports tree using
T3K_HOUSTON_EXPORT_FIXTURE to test its actual exported bytes and sidecars.
"""
from __future__ import annotations

import io
import json
import os
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src/houston"), str(ROOT / "src/launchpad")]

from backend.rpc import BackendContext, dispatch
from webkiosk.download_routing import normalize_downloads_once
from webkiosk.file_manager import RestrictedFileManager


class Tone3000AssetFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.data = self.root / "houston"
        self.user = self.root / "user-files"
        self.imports = self.user / "Imports"
        environment = {
            "LAUNCHPAD_HOUSTON_DATA_DIR": str(self.data),
            "HOUSTON_DATA_DIR": str(self.data),
            "LAUNCHPAD_USER_FILES_ROOT": str(self.user),
            "ARTEMIS_USER_FILES_ROOT": str(self.user),
            "LAUNCHPAD_USER_IMPORTS_DIR": str(self.imports),
            "HOUSTON_AMP_IMPORTS_DIR": str(self.imports),
            "LAUNCHPAD_USER_DOWNLOADS_DIR": str(self.user / "Downloads"),
            "LAUNCHPAD_HOUSTON_DOWNLOADS_DIR": str(self.data / "Downloads"),
        }
        env = patch.dict(os.environ, environment)
        env.start()
        self.addCleanup(env.stop)
        self.context = BackendContext(data_root=self.data)

    def download(self, name: str, content: bytes, **urls: str) -> Path:
        # Run the extension itself with Chromium's event API stubbed. This
        # catches routing/normalizer disagreements, including CDN referrals.
        script = """
const fs = require('node:fs');
const vm = require('node:vm');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
let route;
const noop = { addListener() {} };
const context = {
  URL,
  fetch: async () => ({ ok: true, json: async () => ({ok:true}) }),
  chrome: {
    runtime: { onMessage: noop, getManifest: () => ({version:'test'}) },
    downloads: { onCreated: noop, onChanged: noop,
      onDeterminingFilename: { addListener(fn) { route = fn; } } },
  },
};
vm.runInNewContext(fs.readFileSync(input.extension, 'utf8'), context);
route(input.item, result => process.stdout.write(JSON.stringify(result)));
"""
        result = subprocess.run(
            ["node", "-e", script], input=json.dumps({
                "extension": str(ROOT / "src/launchpad/webkiosk/dismiss_extension/background.js"),
                "item": {"filename": name, **urls},
            }), capture_output=True, text=True, check=True,
        )
        destination = self.user / json.loads(result.stdout)["filename"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        return destination

    def catalog(self) -> dict:
        return dispatch("catalog.ampAssets", context=self.context)

    def assert_manifest(self, kind: str, path: Path, source: str, origin: str | None = None) -> None:
        library = self.data / kind
        manifest = json.loads((library / "manifest.json").read_text())
        relative = path.relative_to(library).as_posix()
        collection = next(c for c in manifest["collections"] if relative in c["files"])
        self.assertEqual(collection.get("source", "other"), source)
        if origin:
            self.assertEqual(collection.get("origin"), origin)

    def test_tone3000_cdn_and_blob_downloads_survive_import_and_library_rename(self) -> None:
        model = b'{"metadata":{"gear_type":"amp"},"architecture":"WaveNet"}'
        self.download("capture.nam", model, url="https://cdn.example.net/opaque", referrer="https://www.tone3000.com/tone/123")
        self.download("cab.wav", b"RIFF-fixture-WAVE", url="blob:https://tone3000.com/123")
        self.assertEqual(normalize_downloads_once(min_age_seconds=0), 2)
        catalog = self.catalog()
        for kind, entries in (("NAM", catalog["namFiles"]), ("IR", catalog["irFiles"])):
            asset = next(a for a in entries if a["source"] == "file")
            path = Path(asset["path"])
            self.assertEqual(asset["assetSource"], "t3k")
            self.assertEqual(asset["importOrigin"], "webkiosk")
            self.assert_manifest(kind, path, "t3k", "webkiosk")
        nam = next(a for a in catalog["namFiles"] if a["source"] == "file")
        self.assertEqual(Path(nam["path"]).read_bytes(), model)
        manager = RestrictedFileManager()
        manager.rename("data", Path(nam["path"]).relative_to(self.data).as_posix(), "renamed.nam")
        renamed = next(a for a in self.catalog()["namFiles"] if a["name"] == "renamed")
        self.assertEqual(renamed["assetSource"], "t3k")
        self.assert_manifest("NAM", Path(renamed["path"]), "t3k", "webkiosk")

    def test_tone3000_zip_waits_for_classification_and_keeps_all_provenance(self) -> None:
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as archive:
            archive.writestr("pack/mystery.nam", b'{"architecture":"WaveNet"}')
            archive.writestr("pack/cab.flac", b"fLaC-fixture")
        self.download("collection.zip", packed.getvalue(), url="https://cdn.example.net/collection.zip", referrer="https://tone3000.com/tone/456")
        self.assertEqual(normalize_downloads_once(min_age_seconds=0), 2)
        catalog = self.catalog()
        self.assertEqual(catalog["namFiles"], [])
        pending = dispatch("catalog.namImports", context=self.context)["pendingNamImports"]
        self.assertEqual(len(pending), 1)
        dispatch("catalog.namImport.commit", {"importId": pending[0]["id"], "destination": "pedals"}, self.context)
        catalog = self.catalog()
        model = catalog["pedalNamFiles"][0]
        self.assertEqual(model["assetSource"], "t3k")
        self.assert_manifest("NAM", Path(model["path"]), "t3k", "webkiosk")
        ir = next(a for a in catalog["irFiles"] if a["name"] == "cab")
        self.assert_manifest("IR", Path(ir["path"]), "t3k", "webkiosk")

    def test_catalog_refresh_during_launchpad_rename_keeps_provenance(self) -> None:
        self.download("capture.nam", b'{"metadata":{"gear_type":"amp"}}', url="https://tone3000.com/capture.nam")
        normalize_downloads_once(min_age_seconds=0)
        asset = Path(self.catalog()["namFiles"][0]["path"])
        self.rename_during_catalog_refresh(asset, "data", self.data)

    def test_pending_import_rename_during_catalog_refresh_keeps_provenance(self) -> None:
        self.download("capture.nam", b'{"metadata":{"gear_type":"amp"}}', url="https://tone3000.com/capture.nam")
        normalize_downloads_once(min_age_seconds=0)
        self.rename_during_catalog_refresh(self.imports / "NAM/capture.nam", "imports", self.imports)

    def rename_during_catalog_refresh(self, asset: Path, category: str, root: Path) -> None:
        original_rename = Path.rename
        refresh = None
        with ThreadPoolExecutor(max_workers=1) as pool:
            def rename_while_refreshing(path, target):
                nonlocal refresh
                if path == asset:
                    # Launchpad has prepared metadata but not moved the file
                    # yet. A simultaneous Houston refresh must not discard it.
                    refresh = pool.submit(self.catalog)
                    try:
                        refresh.result(timeout=0.1)
                    except TimeoutError:
                        pass  # The catalog waits for the file transaction.
                return original_rename(path, target)

            with patch.object(Path, "rename", rename_while_refreshing):
                RestrictedFileManager().rename(category, asset.relative_to(root).as_posix(), "renamed.nam")
            self.assertIsNotNone(refresh)
            refresh.result(timeout=5)
        renamed = next(a for a in self.catalog()["namFiles"] if a["name"] == "renamed")
        self.assertEqual(renamed["assetSource"], "t3k")
        self.assert_manifest("NAM", Path(renamed["path"]), "t3k", "webkiosk")

    def test_existing_usb_and_other_sites_stay_generic_even_with_tone3000_names(self) -> None:
        legacy = self.data / "NAM" / "tone3000-legacy.nam"
        legacy.parent.mkdir(parents=True)
        model = b'{"metadata":{"gear_type":"amp"}}'
        legacy.write_bytes(model)
        usb = self.imports / "NAM" / "tone3000-usb.nam"
        usb.parent.mkdir(parents=True)
        usb.write_bytes(model)
        self.download("tone3000-download.nam", model, url="https://tone3000.com.example.net/file.nam", referrer="https://example.net/tone3000.com")
        normalize_downloads_once(min_age_seconds=0)
        entries = self.catalog()["namFiles"]
        self.assertEqual(len(entries), 3)
        for entry in entries:
            self.assertEqual(entry["assetSource"], "other")
            self.assert_manifest("NAM", Path(entry["path"]), "other")
        self.assertEqual(legacy.read_bytes(), model)

    @unittest.skipUnless(os.environ.get("T3K_HOUSTON_EXPORT_FIXTURE"), "native export fixture not requested")
    def test_native_plugin_exports_import_without_modifying_bytes(self) -> None:
        fixture = Path(os.environ["T3K_HOUSTON_EXPORT_FIXTURE"])
        shutil.copytree(fixture, self.imports, dirs_exist_ok=True)
        before = {}
        for sidecar in self.imports.rglob("*.provenance.json"):
            path = Path(str(sidecar).removesuffix(".provenance.json"))
            metadata = json.loads(sidecar.read_text())
            before[path.name] = (path.read_bytes(), metadata)
        self.assertTrue(before, "native fixture must contain actual exports")
        self.catalog()
        pending = dispatch("catalog.namImports", context=self.context)["pendingNamImports"]
        for pack in pending:
            dispatch("catalog.namImport.commit", {"importId": pack["id"], "destination": "amps"}, self.context)
        catalog = self.catalog()
        imported = [a for key in ("namFiles", "irFiles") for a in catalog[key] if a["source"] == "file"]
        self.assertEqual(len(imported), len(before))
        for asset in imported:
            path = Path(asset["path"])
            content, metadata = before[path.name]
            self.assertEqual(path.read_bytes(), content)
            self.assertEqual(asset["assetSource"], metadata["source"])
            self.assertEqual(asset["importOrigin"], "plugin")
            self.assert_manifest("NAM" if path.suffix.lower() == ".nam" else "IR", path, metadata["source"], "plugin")


if __name__ == "__main__":
    unittest.main(verbosity=2)
