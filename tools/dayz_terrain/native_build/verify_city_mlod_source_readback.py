#!/usr/bin/env python3
"""Read every editable city MLOD and check it against its bound tile checkpoint."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess


TILE_FIELDS = ('attribution', 'axes', 'crs', 'license', 'verticalCrs')
MODEL_IDENTITIES = ('cityGmlId', 'className', 'name', 'nativeModelPath', 'tile')
EXPORT_FILES = ('cfgVehicles-city.hpp', 'manifest.json', 'template-names.csv',
                'terrain-builder-pilot.txt')
BATCH_RECEIPT = 'mlod-tile-state.json'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha256(path):
    require(path.is_file() and not path.is_symlink(), f'Expected a regular file: {path}')
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def readback(source, output, reader, styled_geometry=None):
    state_file = source / 'tile-state.json'
    state_sha = sha256(state_file)
    state = json.loads(state_file.read_bytes())
    tile = state['tile']['tile']
    require(source.name == tile and re.fullmatch(r'LoD2_[0-9]{3}_[0-9]{4}', tile),
            'Unexpected source tile identity')
    source_hashes = state['sha256']
    require(set(source_hashes) == {'coverage.json', 'geometry.json', 'identities.jsonl', 'placements.json'},
            'Unexpected source checkpoint inventory')
    for name, checksum in source_hashes.items():
        require(sha256(source / name) == checksum, f'Checkpoint mismatch for {name}')
    geometry = json.loads((source / 'geometry.json').read_bytes())
    receipt_file = output / BATCH_RECEIPT
    receipt = json.loads(receipt_file.read_bytes())
    expected_geometry = source_hashes['geometry.json']
    style = receipt.get('facadeStyle')
    require((style is None) == (styled_geometry is None),
            'Styled exports require the exact --styled-geometry from the façade report')
    if styled_geometry is not None:
        style_receipt = styled_geometry.with_name('receipt.json')
        expected_geometry = sha256(styled_geometry)
        style_hash = sha256(style_receipt)
        style_source = json.loads(style_receipt.read_bytes())
        expected_key = hashlib.sha256(f"{source_hashes['geometry.json']}:{expected_geometry}".encode()).hexdigest()
        require(style == {'geometrySha256': expected_geometry, 'styleReceiptSha256': style_hash}
                and style_source == {'inputSha256': source_hashes['geometry.json'],
                                     'styledSha256': expected_geometry, 'sourceKey': expected_key}
                and styled_geometry.parent.name == expected_key,
                'Styled geometry or its receipt does not match the baseline checkpoint and Rust export')
    manifest_file = output / 'manifest.json'
    manifest = json.loads(manifest_file.read_bytes())
    require(manifest['format'] == 'berlin-city-direct-mlod-1' and manifest['world'] == 'berlinfull'
            and manifest['sourceGeometrySha256'] == expected_geometry
            and all(manifest[key] == geometry[key] for key in TILE_FIELDS), 'MLOD manifest binds a different source')
    source_models = geometry['buildings']
    exported_models = manifest['buildings']
    count = len(source_models)
    require(count == state['tile']['counts']['exportedBuildings'] == len(exported_models),
            'Model counts differ between source checkpoint and export')
    require(receipt['format'] == 'berlin-city-mlod-tile-1' and receipt['tile'] == tile
            and receipt['sourceCheckpointSha256'] == state_sha
            and receipt['sourceArchiveSha256'] == state['tile']['sourceSha256']
            and receipt['inputFiles'] == source_hashes and receipt['models'] == count
            and receipt['nativeValidationPending'], 'Missing matching Rust batch verification')
    require({path.name for path in output.iterdir()} == set(EXPORT_FILES) | {'models', BATCH_RECEIPT},
            'Unexpected output directory inventory')
    models = output / 'models'
    require(not models.is_symlink(), 'Model directory must be a physical directory')
    file_names = set()
    model_digest = hashlib.sha256()
    lod_totals = Counter()
    source_bytes = 0
    verified = {name: sha256(output / name) for name in EXPORT_FILES}
    for building, exported in zip(source_models, exported_models):
        name = building['name']
        # The Rust batch receipt already checks typed coordinates and interior data using
        # the same JSON parser for both sides. Check identity and readback independently.
        require(re.fullmatch(r'berlin_[a-z0-9_]+', name)
                and all(building[key] == exported[key] for key in MODEL_IDENTITIES)
                and building['tile'] == tile
                and building['className'] == f'Land_{name}'
                and building['nativeModelPath'] == rf'riffy\berlinfull\models\city\{tile.lower()}\{name}.p3d',
                f'Exported identity or placement differs for {name}')
        filename = f'{name}.p3d'
        require(filename not in file_names and exported['file'] == f'models/{filename}',
                f'Unexpected or repeated model path {filename}')
        file_names.add(filename)
        path = models / filename
        model_hash = sha256(path)
        require(model_hash == exported['sha256'], f'MLOD checksum differs for {name}')
        verified[exported['file']] = model_hash
        # The reader's two-input mode decodes each input and emits its full LOD tallies.
        proc = subprocess.run([reader, 'compare', path, path], capture_output=True, check=True)
        summary = json.loads(proc.stdout)
        lods = summary['direct']
        require(summary['equalCoreMlodGeometry'] and summary['nativeValidationPending']
                and lods == summary['blender'] == exported['lods'], f'MLOD LOD readback differs for {name}')
        lod_totals.update(lods.keys())
        source_bytes += path.stat().st_size
        model_digest.update(f'{filename}\t{model_hash}\n'.encode())
    require({path.name for path in models.iterdir()} == file_names, 'Unexpected files in MLOD model directory')
    require(verified == receipt['files'], 'Readback file hashes differ from the Rust batch receipt')
    require(sha256(state_file) == state_sha, 'Tile checkpoint changed during readback')
    if styled_geometry is not None:
        require(sha256(styled_geometry) == expected_geometry and sha256(style_receipt) == style_hash,
                'Styled source changed during readback')
    return {
        'format': 'berlin-city-mlod-full-tile-readback-1',
        'tile': tile,
        'sourceCheckpointSha256': state_sha,
        'sourceArchiveSha256': state['tile']['sourceSha256'],
        'sourceFilesSha256': source_hashes,
        **({'facadeStyle': style} if style is not None else {}),
        'exportReceiptsSha256': {**{name: verified[name] for name in EXPORT_FILES},
                                 BATCH_RECEIPT: sha256(receipt_file)},
        'readerSha256': sha256(reader),
        'verifiedModels': count,
        'verifiedMlodBytes': source_bytes,
        'lodsPresentPerModel': dict(sorted(lod_totals.items())),
        'modelNamesAndPayloadSha256InSourceOrder': model_digest.hexdigest(),
        'nativeValidationPending': True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-tile', type=Path, required=True)
    parser.add_argument('--export-dir', type=Path, required=True)
    parser.add_argument('--reader', type=Path, required=True)
    parser.add_argument('--styled-geometry', type=Path)
    parser.add_argument('--proof', type=Path, required=True)
    args = parser.parse_args()
    require(not args.proof.exists(), 'Proof already exists')
    proof = readback(args.source_tile.resolve(), args.export_dir.resolve(), args.reader.resolve(),
                     args.styled_geometry)
    with args.proof.open('x') as document:
        json.dump(proof, document, indent=2)
        document.write('\n')


if __name__ == '__main__':
    main()
