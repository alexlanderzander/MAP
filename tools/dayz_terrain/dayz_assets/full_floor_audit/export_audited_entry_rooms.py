#!/usr/bin/env python3
"""Export only the independently verified whole-floor replacements in a sealed audit."""

import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from sweep import SUCCESS, read_json, require, sha_file, write_json


def checked_geometry(audit, row, plan_sha):
    tile = row['tile']
    paths = audit / tile
    result_path = paths / 'tile-result.json'
    receipt = read_json(result_path)
    require(sha_file(result_path) == row['resultSha256'] and receipt['sweepPlanSha256'] == plan_sha
            and receipt['tile'] == tile and receipt['verifiedModels'] == row['verifiedModels'], f'Changed audit result: {tile}')
    accepted = {item['id'] for item in receipt['buildings'] if item['result'] == SUCCESS}
    geometry = paths / 'geometry.json'
    if not accepted:
        require(not geometry.exists() and receipt['replacementGeometrySha256'] is None, f'Unexpected geometry: {tile}')
        return None, {}
    require(len(accepted) == row['verifiedModels'] and sha_file(geometry) == receipt['replacementGeometrySha256'],
            f'Changed verified geometry: {tile}')
    records = read_json(geometry)['buildings']
    identities = {item['cityGmlId']: (item['name'], item['nativeModelPath']) for item in records}
    require(len(records) == len(identities) == len(accepted) and identities.keys() == accepted, f'Changed identity set: {tile}')
    return geometry, identities


def checked_export(directory, geometry, expected, tile):
    path = directory / 'manifest.json'
    manifest = read_json(path)
    identities = {}
    for row in manifest['buildings']:
        model = directory / 'models' / f"{row['name']}.p3d"
        require(row['tile'] == tile and row['cityGmlId'] not in identities
                and row['file'] == model.relative_to(directory).as_posix(), f'Unexpected export path or identity: {model}')
        with model.open('rb') as stream:
            require(stream.read(4) == b'MLOD' and sha_file(model) == row['sha256'], f'Invalid editable model: {model}')
        identities[row['cityGmlId']] = (row['name'], row['nativeModelPath'])
    require(manifest['sourceGeometrySha256'] == sha_file(geometry) and identities == expected,
            f'Export and verified geometry were different: {tile}')
    return sha_file(path)


def export(args):
    progress = read_json(args.progress)
    plan_sha = sha_file(args.audit / 'sweep-plan.json')
    rows = progress['tiles']
    require(progress['format'] == 'berlin-new-entry-room-sweep-progress-1' and progress['planSha256'] == plan_sha
            and progress['tilesEvaluated'] == len(rows) == len({row['tile'] for row in rows})
            and sum(row['verifiedModels'] for row in rows) == progress['fullFloorsVerifiedSourceOnly'],
            'Source audit summary and sealed tile results do not agree')
    require(not args.output.exists() and not args.output.is_symlink(), f'Output exists: {args.output}')
    outcomes = []
    with TemporaryDirectory(prefix='berlin-whole-floor-mlods-', dir=args.output.parent) as temp:
        staged = Path(temp) / 'exports'
        staged.mkdir()
        for row in rows:
            tile = row['tile']
            geometry, expected = checked_geometry(args.audit, row, plan_sha)
            if geometry is None:
                continue
            destination = staged / tile
            log = staged / f'{tile}.log'
            with log.open('wb') as stream:
                result = subprocess.run([args.writer, 'export', geometry, destination], stdout=stream, stderr=subprocess.STDOUT)
            if result.returncode:
                outcomes.append({'tile': tile, 'verifiedSourceModels': len(expected), 'exported': 0,
                                 'error': log.read_text().strip()})
                continue
            receipt = checked_export(destination, geometry, expected, tile)
            outcomes.append({'tile': tile, 'verifiedSourceModels': len(expected), 'exported': len(expected),
                             'sourceGeometrySha256': sha_file(geometry), 'manifestSha256': receipt})
        write_json(staged / 'proof.json', {
            'format': 'berlin-audited-entry-room-mlod-export-1', 'progressSha256': sha_file(args.progress),
            'sourcePlanSha256': plan_sha, 'writerSha256': sha_file(args.writer), 'entries': outcomes,
            'verifiedSourceModels': progress['fullFloorsVerifiedSourceOnly'],
            'editableFloorModels': sum(row['exported'] for row in outcomes),
            'scope': 'Independent source and editable P3D verification. Native gameplay, placement and loot runtime are separate.',
        })
        require(not args.output.exists() and not args.output.is_symlink(), f'Output exists: {args.output}')
        staged.rename(args.output)
    print(args.output / 'proof.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('audit', 'progress', 'writer', 'output'):
        parser.add_argument('--' + key, type=Path, required=True)
    try:
        export(parser.parse_args())
    except (OSError, KeyError, ValueError, TypeError) as error:
        parser.exit(1, f'Export audited Berlin ground floors: {error}\n')


if __name__ == '__main__':
    main()
