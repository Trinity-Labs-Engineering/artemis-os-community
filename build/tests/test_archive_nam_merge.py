#!/usr/bin/env python3
"""Keep Launchpad's archive destinations compatible with Houston's NAM loader."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src/houston'), str(ROOT / 'src/launchpad')]

from backend.rpc import BackendContext, dispatch
from models.objects.base.lib.pytarix.models._board_engine import Pedalboard
from webkiosk.user_archive import restore_archive


class ArchiveNamMergeTests(unittest.TestCase):
    def test_merged_presets_and_drawer_assets_pass_the_real_nam_selector(self):
        for pedal_folder, amp_folder in [('Pedals', 'Amps'),
                                          ('Pedals-import-1', 'Amps-import-2')]:
            with self.subTest(pedal_folder=pedal_folder), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                houston = root / 'houston'
                data = houston / 'data'
                files = root / 'user-files'
                files.mkdir()
                environment = {
                    'LAUNCHPAD_HOUSTON_ROOT': str(houston),
                    'LAUNCHPAD_USER_FILES_ROOT': str(files),
                    'HOUSTON_AMP_IMPORTS_DIR': str(files / 'Imports'),
                    'HOUSTON_GUITARIX_IR_DIRS': str(root / 'no-ir'),
                }
                model = json.dumps({'metadata': {'gear_type': 'pedal'}, 'architecture': 'WaveNet'}).encode()
                # Existing same-named captures must retain their own bytes.
                for role in ['Pedals', 'Amps']:
                    directory = data / 'NAM' / role
                    directory.mkdir(parents=True)
                    (directory / 'capture.nam').write_bytes(b'existing capture')
                pedal_path = f'NAM/{pedal_folder}/capture.nam'
                amp_path = f'NAM/{amp_folder}/capture.nam'
                config = {'type': 'VirtualConfig', 'pedals': [
                    {'id': 'neural-nam', 'metadata': {
                        'nam_path': f'/data/artemis/houston/data/{pedal_path}'}},
                    {'type': 'amp', 'metadata': {'amp_stage_config': {'nam': {
                        'enabled': True, 'fileA': f'/data/artemis/houston/data/{amp_path}'}}}},
                ]}
                with zipfile.ZipFile(files / 'gig.zip', 'w') as archive:
                    archive.writestr('houston/data/presets/gig/preset.json', json.dumps({
                        'type': 'Preset', 'virtual_route': {'v1': 1, 'v2': 0},
                        'data': ['virtual-primary.json'],
                    }))
                    archive.writestr('houston/data/presets/gig/virtual-primary.json', json.dumps(config))
                    archive.writestr('houston/data/' + pedal_path, model)
                    archive.writestr('houston/data/' + amp_path, model)
                    archive.writestr('houston/data/NAM/manifest.json', json.dumps({
                        'version': 1, 'collections': [{
                            'id': 'archive:gig', 'name': 'Gig Pack', 'source': 't3k',
                            'origin': 'webkiosk', 'sourceArchive': 'Gig.zip',
                            'files': [pedal_path.removeprefix('NAM/'), amp_path.removeprefix('NAM/')],
                        }],
                    }))
                with patch.dict(os.environ, environment):
                    restore_archive('gig.zip', merge=True)
                    catalog = dispatch('catalog.ampAssets', context=BackendContext(data_root=data))
                saved = json.loads((data / 'presets/gig/virtual-primary.json').read_text())['pedals']
                paths = [saved[0]['metadata']['nam_path'],
                         saved[1]['metadata']['amp_stage_config']['nam']['fileA']]
                board = Pedalboard(enable_runtime=False)
                for path, selector, category in zip(paths, ['nam', 'fileA'], ['pedalNamFiles', 'ampNamFiles']):
                    entry = next(asset for asset in catalog[category] if asset['path'] == path)
                    self.assertTrue(entry['loadable'])
                    self.assertEqual(entry['collectionName'], 'Gig Pack')
                    self.assertEqual(entry['assetSource'], 't3k')
                    self.assertEqual(entry['importOrigin'], 'webkiosk')
                    self.assertEqual(Path(path).read_bytes(), model)
                    # Exercise the production path check and selector lookup,
                    # without opening an audio engine on the build computer.
                    self.assertEqual(board._notify_nam_stage_file(selector, path), path)
                    self.assertEqual((Path(path).parent / 'capture.nam').read_bytes(), b'existing capture')


if __name__ == '__main__':
    unittest.main()
