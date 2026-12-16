#!/usr/bin/env python3
"""Update the three TEST_005 songs with EQ settings and downloaded TONE3000 WAV variants."""
import argparse
import json
from pathlib import Path
import zipfile

ROOT = 'houston/data/'
BANDS = ('bass', 'middle', 'treble')


def apply_tones(document, mode, slot, lane, assets):
    # Slot 3 is the flat control. Other slots exercise all filters, including
    # different A/B settings in Single's saved dual and B-only fixtures.
    def shape(pedal, prefix, index):
        settings = (0, 0, 0) if slot == 3 else (
            1 + (slot + index + lane) % 4, -1 - (index + slot) % 3, 1 + (lane + index) % 3)
        pedal.setdefault('parameters', {}).update({prefix + band: gain for band, gain in zip(BANDS, settings)})

    for pedal in document['pedals']:
        if pedal['type'] == 'amp':
            for index, prefix in enumerate(('mnam_tone_a_', 'mnam_tone_b_', 'ir_tone_')):
                shape(pedal, prefix, index)
        elif pedal['id'] in ('neural-nam', 'neural-snam', 'neural-inline-ir'):
            shape(pedal, 'tone_', {'neural-nam': 3, 'neural-snam': 4, 'neural-inline-ir': 5}[pedal['id']])
            if pedal['id'] == 'neural-inline-ir' and mode != 'legacy':
                asset = assets[(slot - 1 + lane) % len(assets)]
                pedal['name'] = asset['name']
                pedal['metadata'].update(ir_path=asset['path'], ir_collection_id=asset['collectionId'],
                                         ir_collection_name=asset['collectionName'], tone3000=asset['tone3000'],
                                         ir_import_origin='api')


def build(source, destination, assets_path):
    assets = json.loads(assets_path.read_text())
    if not assets or any(a['importOrigin'] != 'api' or a['kind'] != 'ir'
                         or a['extension'] != '.wav' or not a['tone3000'].get('modelId') for a in assets):
        raise ValueError('Expected WAV assets downloaded through the TONE3000 API')
    ids = {f"tone3000:{a['tone3000']['toneId']}:{a['tone3000']['modelId']}" for a in assets}
    manifest_name = ROOT + 'IR/manifest.json'
    manifest = json.loads((assets_path.parent / 'manifest.json').read_text())
    records = [r for r in manifest['collections'] if r.get('id') in ids]
    if {r['id'] for r in records} != ids:
        raise ValueError('Missing TONE3000 provenance in the downloaded asset manifest')
    replacements = {}
    def put(name, document):
        replacements[name] = (json.dumps(document, indent=2, ensure_ascii=False) + '\n').encode()
    with zipfile.ZipFile(source) as archive:
        original_manifest = json.loads(archive.read(manifest_name))
        original_manifest['collections'] = [r for r in original_manifest['collections'] if r.get('id') not in ids] + records
        put(manifest_name, original_manifest)
        for asset in assets:
            name = asset['relativePath']
            if Path(name).name != name:
                raise ValueError('Expected a WAV in the root IR collection')
            replacements[ROOT + 'IR/' + name] = (assets_path.parent / name).read_bytes()
        for mode in ('legacy', 'single', 'lite'):
            for slot in range(1, 6):
                for lane, side in enumerate(('primary', 'secondary')):
                    name = f'{ROOT}presets/nam-profile-{mode}-{slot}/virtual-{side}.json'
                    doc = json.loads(archive.read(name))
                    apply_tones(doc, mode, slot, lane, assets)
                    put(name, doc)
        with zipfile.ZipFile(destination, 'x', compression=zipfile.ZIP_DEFLATED) as new:
            for entry in archive.infolist():
                new.writestr(entry, replacements.pop(entry.filename) if entry.filename in replacements else archive.read(entry))
            for name, data in replacements.items():
                new.writestr(name, data)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('source', 'destination', 'assets'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    build(args.source, args.destination, args.assets)
