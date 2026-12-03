#!/usr/bin/env python3
"""Bind the exact native 377_5811 city shard to its Havelchaussee source plan."""

import argparse
import csv
from hashlib import file_digest
import json
from pathlib import Path


TILE = 'lod2_377_5811'
PREFIX = f'riffy/berlinfull/models/city/{TILE}'
ARCHIVE = f'berlin_city_{TILE}.pbo'


def checksum(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def require(condition, note):
    if not condition:
        raise ValueError(note)


def run(cohort, world):
    native = cohort / 'native-signed-shards'
    proof_path, index_path = native / 'proof.json', native / 'shard/city-model-index.json'
    proof, index = [json.loads(path.read_bytes()) for path in (proof_path, index_path)]
    archive_path = native / 'verified' / ARCHIVE
    signature = archive_path.with_name(ARCHIVE + '.berlintilefixture.bisign')
    pub = native / 'berlintilefixture.bikey'
    marker = json.loads((cohort / 'native-complete.json').read_bytes())
    physics = native / 'physics' / f'{TILE}.jsonl'
    require(proof['cityModelIndexSha256'] == checksum(index_path) and proof['archivesSha256'] == {ARCHIVE: checksum(archive_path)}
            and marker['signedShardProofSha256'] == checksum(proof_path) and proof['verifiedNativeModelCount'] == 102
            and proof['exactPboMembersVerified'] == 103 and proof['signatureVerifiedWithFixtureKey'] is True
            and proof['physicsReadbackSha256'] == {TILE: checksum(physics)}, 'The native shard or physics proof changed')
    tiles = index['tiles']
    require(len(tiles) == 1 and tiles[0]['tile'] == TILE and tiles[0]['package']['prefix'] == PREFIX,
            'Unexpected model index or namespace')
    models = {row['path']: row for row in tiles[0]['models']}
    physics_models = [json.loads(line) for line in physics.read_text(encoding='utf-8').splitlines()]
    require(len(physics_models) == len(models) == 102 and all(row['status'] == 'verified' for row in physics_models),
            'This tile has unverified native geometry')
    require({(row['mlodSha256'], row['odolSha256']) for row in physics_models} ==
            {(row['mlodSha256'], row['odolSha256']) for row in models.values()}, 'Model catalog disagrees with native physics evidence')

    preflight_path = cohort / 'havel-city-preflight.json'
    plan_path = cohort / 'havel-city-model-plan/import-plan.json'
    table_path = cohort / 'havel-city-model-plan/models.tsv'
    preflight, plan = [json.loads(path.read_bytes()) for path in (preflight_path, plan_path)]
    world_proof = world / 'verified-world.json'
    old = json.loads(world_proof.read_bytes())
    require(old['editableWrpSha256'] == plan['source_wrp_sha256'] == preflight['existingWrpSha256']
            == checksum(world / 'berlinfull.wrp') and preflight['existingWorldProofSha256'] == checksum(world_proof)
            and marker['sourceWrpPlanPreflightSha256'] == checksum(preflight_path)
            and preflight['retirementPlanSha256'] == checksum(plan_path)
            and set(plan['remove_ids']) == {row['id'] for row in preflight['proposedStockProxyRetirements']}, 'World or calibrated retirement plan changed')
    with table_path.open(newline='') as stream:
        placements = {row['model'].replace('\\', '/').lower(): row['id'] for row in csv.DictReader(stream, delimiter='\t')}
    require(placements == {path: model['cityGmlId'] for path, model in models.items()}, 'Native shard identities differ from the 102 surveyed placements')
    old_index = {tile for group in old['signedTileIndexes'] for tile in group['tiles']}
    require(len(old_index) == 22 and TILE not in old_index, 'Native tile is already carried or the base changed')

    source = native / 'shard/compiled/city' / TILE
    require({p.name for p in source.iterdir()} == {'config.bin'} | {Path(path).name for path in models},
            'Native compiled model membership changed')
    for path, row in models.items():
        require(checksum(source / Path(path).name) == row['odolSha256'], f'Changed verified native model: {path}')
    print('Bound 102 physically verified native models to their exact surveyed planned identities.')
    model_root = cohort / 'signed-model-root'
    alias = model_root / PREFIX
    alias.parent.mkdir(parents=True, exist_ok=True)
    alias.symlink_to(source.resolve())
    result = {
        'format': 'berlin-havelchaussee-377-5811-signed-composition-plan-binding-1', 'tile': TILE,
        'sourceWrpSha256': old['editableWrpSha256'], 'sourceWrpProofSha256': checksum(world_proof),
        'sourcePlanSha256': checksum(plan_path), 'sourcePlacementTableSha256': checksum(table_path),
        'sourceTerrainAndOverlapProofSha256': checksum(preflight_path), 'sourceSignedTileCount': len(old_index),
        'proposedSignedTileCount': len(old_index)+1, 'sourceObjectCount': old['editableObjectCount'],
        'plannedRetirementIds': sorted(plan['remove_ids']), 'plannedNativePlacements': len(models),
        'plannedEditableObjectCount': old['editableObjectCount']-len(plan['remove_ids'])+len(models),
        'newIndexSha256': checksum(index_path), 'signedArchiveSha256': checksum(archive_path),
        'signatureSha256': checksum(signature), 'publicFixtureKeySha256': checksum(pub),
        'signedPhysicsProofSha256': checksum(physics), 'signedShardProofSha256': checksum(proof_path),
        'sourceModelRoot': str(model_root), 'wrpComposed': False, 'nativeWorldCompiled': False,
    }
    with (cohort / 'signed-model-plan-binding.json').open('x', encoding='utf-8') as stream:
        json.dump(result, stream, sort_keys=True, indent=2)
        stream.write('\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cohort', type=Path)
    parser.add_argument('world', type=Path)
    args = parser.parse_args()
    run(args.cohort.resolve(strict=True), args.world.resolve(strict=True))


if __name__ == '__main__':
    main()
