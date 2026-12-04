#!/usr/bin/env python3
"""Compose seven verified Gate ODOLs into a separate editable BerlinFull WRP."""

import argparse
from hashlib import sha256
import json
from mmap import ACCESS_READ, mmap
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from city_shards import read_compiler_receipt
from package_catalog import MODEL_LIST, model_paths, require_new, write_json
from prepare_brandenburg_gate_replacement import (
    MODEL_NAMES, TILE, confirm_digest, model_extent, read_json, require,
)
from verify_city_wrp import appended_record, digest, next_record, objects, prefix_end


PHYSICS_LODS = {'Geometry', 'View Geometry', 'Fire Geometry'}


def verified_native_models(args, preflight, ready):
    compiler_proof = args.gate_build / 'gate-native-input-proof.json'
    confirm_digest(compiler_proof, preflight['verifiedInputSha256']['gateCompilerInput'])
    stage = read_json(compiler_proof)
    compiled = read_compiler_receipt(args.gate_build, shared=True)
    require(compiled.input_sha == stage['compilerInputLedgerSha256'] and
            compiled.tool_sha == stage['binarizeExeSha256'], 'Gate native outputs refer to different compiler inputs')
    records = [json.loads(line) for line in args.native_physics.read_text(encoding='utf-8').splitlines()]
    require([row['model'] for row in records] == MODEL_NAMES and
            [row['name'] for row in preflight['assetPlacements']] == MODEL_NAMES, 'Native Gate physics scope changed')
    require({path.name for path in compiled.outputs} == {f'{name}.p3d' for name in MODEL_NAMES},
            'Compiler output inventory differs from the seven Gate models')
    models = {}
    for item, native in zip(preflight['assetPlacements'], records, strict=True):
        name = item['name']
        result = args.gate_build / 'output' / TILE / f'{name}.p3d'
        checksum = compiled.outputs[result]
        require(native['status'] == 'verified' and native['verification'] == 'city_odol_exact_physics_v1'
                and native['mlodSha256'] == item['editableMlodSha256'] and native['odolSha256'] == checksum
                and {lod['resolution'] for lod in native['physicsLods']} == PHYSICS_LODS
                and len(native['physicsLods']) == len(PHYSICS_LODS)
                and all(lod['collisionComponents'] > 0 and lod['faces'] > 0 for lod in native['physicsLods']),
                f'Gate ODOL missing native verification: {name}')
        require(item['requiredNativeMagic'] == 'ODOL56' and item['requiredNativeFile'] == item['model'],
                f'Invalid Gate native destination {name}')
        limits = model_extent(result, checksum)
        destination = ready / 'native-models' / item['model']
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(result, destination)
        confirm_digest(destination, checksum)
        models[item['model']] = {'cityGmlId': item['sourceId'], 'className': item['className'],
                                 'path': item['model'], 'mlodSha256': native['mlodSha256'],
                                 'odolSha256': checksum, 'physics': native, 'odolHeaderCenter': limits[2]}
    return models, {'inputLedgerSha256': compiled.input_sha, 'outputLedgerSha256': compiled.output_sha,
                    'nativePhysicsSha256': digest(args.native_physics),
                    'compilerLogSha256': digest(args.gate_build / 'binarize-direct.log')}


def final_terminator(iterator):
    try:
        next(iterator)
    except StopIteration as finished:
        return finished.value
    raise ValueError('Unexpected trailing WRP object')


def readback(original, successor, preflight, models, model_root):
    requests = {row['model']: {'id': row['sourceId'], 'dayzXYZ': row['dayzXYZ']} for row in preflight['assetPlacements']}
    model_index = models.copy()
    count, removed = 0, None
    retained_paths = set()
    with (original.open('rb') as old, successor.open('rb') as new,
          mmap(old.fileno(), 0, access=ACCESS_READ) as parent, mmap(new.fileno(), 0, access=ACCESS_READ) as child,
          memoryview(parent) as old_view, memoryview(child) as new_view):
        old_offset, new_offset = prefix_end(parent), prefix_end(child)
        old_hash, new_hash = sha256(old_view[:old_offset]), sha256(new_view[:new_offset])
        require(old_offset == new_offset and old_hash.digest() == new_hash.digest(), 'Terrain/material bytes changed')
        terrain_hash = old_hash.hexdigest()
        parent_terminator = parent[-56:]
        before, after = objects(parent, old_offset), objects(child, new_offset)
        for identifier, model, pose, raw in before:
            old_hash.update(raw)
            if identifier == preflight['retirement']['id']:
                expected = preflight['retirement']
                require(removed is None and model == expected['model'] and pose == tuple(expected['matrix'])
                        and sha256(raw).hexdigest() == expected['sha256'], 'The expected placeholder record changed')
                removed = expected
                continue
            new_raw = next_record(after)[3]
            require(new_raw == raw, f'Changed retained WRP record {identifier}')
            new_hash.update(new_raw)
            retained_paths.add(model)
            count += 1
        require(removed is not None and count == preflight['expectedPreservedWrpRecords'], 'Incorrect retained world inventory')
        appended = []
        for identifier, expected in zip(preflight['expectedNewRecordIds'], preflight['assetPlacements'], strict=True):
            record = next_record(after)
            require(record[1] == expected['model'] and record[1] not in retained_paths, 'Wrong or repeated appended Gate path')
            appended.append(appended_record(record, requests, identifier, model_index, model_root))
            new_hash.update(record[3])
        require(not requests and not model_index and final_terminator(after) == parent_terminator,
                'The WRP terminator changed or the import is incomplete')
        old_hash.update(parent_terminator)
        new_hash.update(parent_terminator)
    require(old_hash.hexdigest() == preflight['parentEditableWrpSha256'] and
            count + len(appended) == preflight['expectedResultRecordCount'], 'Wrong WRP parent bytes or successor record count')
    return {'preservedRecordsExact': count, 'removed': removed, 'appended': appended,
            'editableWrpSha256': new_hash.hexdigest(), 'terrainAndMaterialPrefixSha256': terrain_hash,
            'terrainAndMaterialPrefixBytes': old_offset, 'unrelatedObjectBytesIdentical': True}, retained_paths


def apply(args):
    require_new(args.output)
    proof_path = args.preflight / 'replacement-preflight.json'
    preflight = read_json(proof_path)
    plan, placements = args.preflight / 'import-plan.json', args.preflight / 'placements.tsv'
    require(preflight['format'] == 'berlin-brandenburg-gate-combined-replacement-preflight-1'
            and preflight['terrainFilesWritten'] is False and preflight['releaseApproval'] is False
            and read_json(plan) == {'version': 1, 'source_wrp_sha256': preflight['parentEditableWrpSha256'],
                                    'placements': [placements.name], 'remove_ids': [preflight['retirement']['id']]},
            'Expected the scoped offline Gate importer recipe')
    confirm_digest(plan, preflight['importPlanSha256'])
    confirm_digest(placements, preflight['placementTsvSha256'])
    confirm_digest(args.importer, preflight['verifiedInputSha256']['importer'])
    model_list = args.wrp.parent / MODEL_LIST
    confirm_digest(model_list, preflight['verifiedInputSha256']['combinedModelList'])
    inherited = set(model_paths(model_list))
    with TemporaryDirectory(prefix='.berlin-gate-editable-', dir=args.output.parent) as temp:
        ready = Path(temp, 'world')
        ready.mkdir()
        models, native = verified_native_models(args, preflight, ready)
        successor = ready / 'berlinfull.wrp'
        subprocess.run([args.importer, 'compose', args.wrp, plan, ready / 'native-models', successor], check=True)
        exact, retained_paths = readback(args.wrp, successor, preflight, models, ready / 'native-models')
        retained_custom = {path for path in retained_paths if path.startswith('riffy/')}
        require(retained_custom == inherited and inherited.isdisjoint(models), 'Unexpected retained custom model inventory')
        listing = ready / MODEL_LIST
        listing.write_text(''.join(f'{path}\n' for path in sorted(inherited | models.keys())), encoding='utf-8')
        write_json(ready / 'proof.json', {
            'format': 'berlin-brandenburg-gate-exact-editable-replacement-1', 'parentEditableWrpSha256': preflight['parentEditableWrpSha256'],
            'editableWrpSha256': exact['editableWrpSha256'], 'editableObjectCount': preflight['expectedResultRecordCount'],
            'worldModelsSha256': digest(listing), 'nativeModelHashes': {path: model['odolSha256'] for path, model in models.items()},
            'nativeModelIndex': list(models.values()), 'nativeReceipts': native, 'readback': exact,
            'scope': 'one stock record removed and seven verified Gate models added',
            'preflightSha256': digest(proof_path), 'ce': preflight['ce'], 'retiredStockRuntimeVerified': False,
            'targetCityShard': preflight['targetCityShard'], 'nativeTerrainCompiled': False, 'releaseApproval': False,
        })
        require_new(args.output)
        ready.rename(args.output)
    print(args.output / 'proof.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('preflight', 'gate-build', 'native-physics', 'wrp', 'importer', 'output'):
        parser.add_argument(f'--{name}', type=lambda raw: Path(raw).resolve(), required=True)
    apply(parser.parse_args())


if __name__ == '__main__':
    main()
