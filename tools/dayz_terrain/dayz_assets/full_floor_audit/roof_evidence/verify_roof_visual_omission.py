#!/usr/bin/env python3
"""Read back one measured roof rejected solely for exact-zero render faces."""

import argparse
import json
from pathlib import Path
from struct import pack
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'native_export'))
from verify_exact_visual_omission import one_model, read_json, sha


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def verify(args):
    progress_path = args.sweep / 'progress.json'
    progress = read_json(progress_path)
    stage = args.sweep / args.tile
    geometry = stage / 'geometry.json'
    receipt = stage / 'tile-result.json'
    prior_audit = stage / 'mlod-audit.json'
    previous = progress['tiles'][args.tile]
    geom_sha = sha(geometry)
    require(progress['finished'] and progress['allEditableModelBytesReopened']
            and progress['checkpointRange'] == [359, 419]
            and args.id not in progress['verifiedEditableIds']
            and sha(receipt) == previous['roofReceiptSha256']
            and sha(prior_audit) == previous['mlodAuditSha256']
            and geom_sha == previous['sourceGeometrySha256'] == read_json(receipt)['replacementSha256'],
            'Expected an unchanged complete roof audit and an addition absent from its editable list')
    accepted, = (row for row in read_json(receipt)['buildings'] if row['id'] == args.id)
    invalid, = read_json(prior_audit)['invalid']
    require(accepted['result'] == 'expanded_full_ground_floor' and invalid['cityGmlId'] == args.id
            and 'Degenerate source face' in invalid['error']
            and previous['verifiedSourceModels'] == previous['editableModels'] + 1,
            'Expected a single failure of an otherwise verified whole floor')

    report = read_json(args.new_audit)
    repaired, = report['repaired']
    require(report['sourceGeometrySha256'] == geom_sha and not report['invalid']
            and report['requested'] == report['valid'] == previous['verifiedSourceModels']
            and repaired['cityGmlId'] == args.id, 'The replacement exporter audited a different source')
    source, = (row for row in read_json(geometry)['buildings'] if row['cityGmlId'] == args.id)
    manifest_path = args.editable / 'manifest.json'
    manifest = read_json(manifest_path)
    entry, = manifest['buildings']
    expected_file = Path('models') / f"{source['name']}.p3d"
    path = args.editable / expected_file
    require(manifest['sourceGeometrySha256'] == geom_sha and entry['cityGmlId'] == source['cityGmlId']
            and entry['tile'] == source['tile'] == args.tile and entry['name'] == source['name']
            and entry['nativeModelPath'] == source['nativeModelPath']
            and pack('<3f', *entry['dayzXYZ']) == pack('<3f', *source['dayzXYZ'])
            and Path(entry['file']) == expected_file and not path.is_symlink() and sha(path) == entry['sha256'],
            'Wrong focused model, placement or payload')
    physical = one_model(path, source, entry, repaired)
    return {'format': 'berlin-audited-roof-exact-visual-omission-1', 'tile': args.tile,
            'completeRoofProgressSha256': sha(progress_path), 'roofReceiptSha256': sha(receipt),
            'oldRustAuditSha256': sha(prior_audit), 'newRustAuditSha256': sha(args.new_audit),
            'sourceGeometrySha256': geom_sha, 'writerSha256': sha(args.writer),
            'exportManifestSha256': sha(manifest_path), 'exactWholeFloorModel': physical,
            'district': accepted['district'], 'roomAreaM2': accepted['roomAreaM2'],
            'lootSlotsInVerifiedSource': accepted['lootSlots'], 'runtimeCoverageVerified': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('sweep', 'new_audit', 'editable', 'writer', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('tile')
    parser.add_argument('id')
    args = parser.parse_args()
    require(__debug__, 'Independent model verification requires Python assertions')
    proof = verify(args)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(proof, stream, indent=2)
        stream.write('\n')
