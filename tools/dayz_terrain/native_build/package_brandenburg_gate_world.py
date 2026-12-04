#!/usr/bin/env python3
"""Package the physically verified Gate world and preserve signed inherited archives."""

import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs, confirm_world_build, copy_tree, verify_compiler
from package_catalog import MANIFEST, MODEL_LIST, TERRAIN, command, members_file, model_paths, pack, require_new, write_json
from package_wannsee_water_world import copy_catalog_with_world
from prepare_brandenburg_gate_replacement import ARCHIVE, TILE, confirm_digest, read_json, require
from stage_brandenburg_gate_world import GATE_MERGE, GATE_PLAN, GATE_WORLD
from stage_wannsee_water_world import WORLD, verify_asset
from verify_city_wrp import digest


def checked_inputs(args):
    build = args.stage
    stage_path = build / 'stage-proof.json'
    parent_path = args.parent / 'package-proof.json'
    parent_build_path = args.parent_build / 'stage-proof.json'
    stage, parent, parent_build, recipe, world = map(read_json, (stage_path, parent_path, parent_build_path,
                                                               build / GATE_PLAN, build / GATE_WORLD))
    pins = compiler_inputs(build)
    require(stage['format'] == 'berlin-brandenburg-gate-world-compiler-input-1'
            and recipe['format'] == 'berlin-brandenburg-gate-world-package-plan-1'
            and world['format'] == 'berlin-brandenburg-gate-exact-editable-replacement-1'
            and stage['releaseApproval'] is parent['releaseApproval'] is world['releaseApproval'] is False
            and stage['diagnosticOnly'] is parent['diagnosticOnly'] is True
            and stage['parentCompilerStageProofSha256'] == parent['compilerStageProofSha256'] == digest(parent_build_path)
            and stage['parentPackageProofSha256'] == digest(parent_path)
            and stage['parentNativeWrpSha256'] == parent['wrp_sha256']
            and world['parentEditableWrpSha256'] == stage['parentEditableWrpSha256'] == parent['editableWrpSha256']
            and parent_build['editableObjectCount'] + 6 == stage['editableObjectCount'] == world['editableObjectCount']
            and world['readback']['preservedRecordsExact'] == parent_build['editableObjectCount'] - 1
            and world['readback']['unrelatedObjectBytesIdentical'] is True and len(world['nativeModelHashes']) == 7,
            'Gate replacement and compiled predecessor evidence differ')
    new_index = Path(recipe['replacementCityIndex'])
    planned = ((GATE_PLAN, 'packagePlanSha256'), (GATE_WORLD, 'gateReplacementProofSha256'),
               (GATE_MERGE, 'gateMergedArchiveProofSha256'), (new_index, 'cityModelIndexSha256'),
               (WORLD, 'editableWrpSha256'), (Path(MODEL_LIST), 'worldModelsSha256'))
    for path, key in planned:
        require(pins[path] == stage[key], f'Changed staged Gate ledger entry {path.name}')
        if path != WORLD:
            confirm_digest(build / path, pins[path])
    require(pins[WORLD] == world['editableWrpSha256'] and pins[Path(MODEL_LIST)] == world['worldModelsSha256'],
            'World or reference list changed before native packaging')
    parent_catalog = args.parent / 'catalog' / MANIFEST
    confirm_digest(parent_catalog, parent['catalog_sha256'])
    require(parent['catalog_sha256'] == recipe['parentSignedCatalogSha256'] and
            recipe['modelIndexSha256s'] == stage['modelIndexSha256s'], 'Wrong inherited package catalog')
    original_indexes = set(read_json(parent_catalog)['city_model_indexes'])
    old_index_sha, = original_indexes - set(recipe['modelIndexSha256s'])
    require(old_index_sha == world['targetCityShard']['modelIndexSha256'] and
            set(recipe['modelIndexSha256s']) - original_indexes == {pins[new_index]}, 'Gate touched another city index')
    old_index_path = parent_catalog.parent / f'city-model-index-{old_index_sha}.json'
    confirm_digest(old_index_path, old_index_sha)
    prior, revised = map(read_json, (old_index_path, build / new_index))
    prior_others = [row for row in prior['tiles'] if row['tile'] != TILE]
    require(prior_others == [row for row in revised['tiles'] if row['tile'] != TILE], 'An unrelated city shard changed')
    old_tile, = (row for row in prior['tiles'] if row['tile'] == TILE)
    new_tile, = (row for row in revised['tiles'] if row['tile'] == TILE)
    old_models = {row['path']: row for row in old_tile['models']}
    new_models = {row['path']: row for row in new_tile['models']}
    require(len(old_models) == 11 and len(new_models) == 18 and all(new_models[p] == row for p, row in old_models.items())
            and {p: new_models[p]['odolSha256'] for p in new_models.keys() - old_models.keys()} == world['nativeModelHashes'],
            'The Gate tile fails to preserve all eleven existing modeled members')
    inherited = set(model_paths(args.parent / 'catalog' / MODEL_LIST))
    added = set(world['nativeModelHashes'])
    require(inherited.isdisjoint(added) and set(model_paths(build / MODEL_LIST)) == inherited | added,
            'Unexpected Gate and inherited model references')
    return stage, parent, parent_build, recipe, world, new_index, old_index_sha


def package(args):
    require_new(args.output)
    build = args.stage
    stage, parent, parent_build, plan, world, city_index, old_city_hash = checked_inputs(args)
    merge = read_json(build / GATE_MERGE)
    require(merge == plan['replacementArchive'] and merge['archive'] == ARCHIVE and merge['signatureVerified'] is True
            and merge['inheritedModelsPreserved'] == 11 and merge['addedGateModels'] == 7 and merge['verifiedArchiveFiles'] == 19,
            'Expected the signed, merged 389_5819 Gate shard')
    original_mod = args.parent / 'release/@BerlinFull'
    confirm_digest(args.public_key, digest(original_mod / 'keys' / args.public_key.name.lower()))
    archive = build / 'outbound/city' / ARCHIVE
    signature = archive.with_name(f'{archive.name}.{args.public_key.stem.lower()}.bisign')
    table = members_file(archive.parent, archive.name)
    confirm_digest(archive, merge['pboSha256'])
    confirm_digest(signature, merge['signatureSha256'])
    confirm_digest(table, merge['memberInventorySha256'])
    command(args.dayzmake, 'verify', args.public_key, archive, signature)
    reused = {name: original_mod / 'addons' / name for name in parent['archives_sha256'] if name != TERRAIN}
    reused[ARCHIVE] = archive
    expected = {name: parent['archives_sha256'][name] for name in reused}
    expected[ARCHIVE] = merge['pboSha256']
    require(expected == plan['expectedNonTerrainArchivesSha256'] == stage['expectedNonTerrainArchivesSha256'],
            'Unexpected non-terrain archive change')
    editable, wrp = build / WORLD, build / 'output/berlinfull.wrp'
    confirm_digest(editable, stage['editableWrpSha256'])
    require((build / 'binarize-world-class-errors.txt').is_file() and
            (build / 'binarize-world-class-errors.txt').stat().st_size == 0, 'World compiler found unresolved class diagnostics')
    recovery = (confirm_world_build(build, args.confirm_native_finish, wrp, editable, args.importer)
                if args.confirm_native_finish else None)
    native_sha = recovery['wrp_sha256_by_attempt'][0] if recovery else verify_compiler(build, wrp)
    physical = subprocess.check_output([args.importer, 'check-bake', editable, wrp, '--physical'], text=True).strip()
    native_references = parent_build['nativeReferencesIncludingStock'] + len(world['nativeModelHashes'])
    require(physical.endswith(f", {stage['editableObjectCount']} object IDs/transforms and "
                              f'{native_references} indexed model paths match the source WRP')
            and (recovery is None or recovery['confirmed_alternate_physical_readback'] == physical),
            'Compiled terrain/object/transform readback differs from the exact seven-model Gate world')
    with TemporaryDirectory(prefix='.berlin-gate-signed-', dir=args.output.parent) as temp:
        ready = Path(temp, 'package')
        terrain = ready / 'compiled/terrain'
        terrain.parent.mkdir(parents=True)
        copy_tree(args.parent / 'compiled/terrain', terrain)
        verify_asset(terrain / 'config.bin', stage['worldConfigMemberSha256'], b'\x00raP')
        verify_asset(terrain / wrp.name, parent['wrp_sha256'], b'OPRW')
        (terrain / wrp.name).unlink()
        copy_tree(wrp, terrain / wrp.name)
        catalog = ready / 'catalog'
        manifest = copy_catalog_with_world(args.parent / 'catalog', catalog, build, wrp)
        target, = (entry for entry in manifest['packages'] if entry['archive'] == ARCHIVE)
        (catalog / f'city-model-index-{old_city_hash}.json').unlink()
        copy_tree(build / city_index, catalog / f"city-model-index-{stage['cityModelIndexSha256']}.json")
        previous_members = members_file(catalog, ARCHIVE)
        previous_members.unlink()
        copy_tree(table, previous_members)
        target['files_sha256'] = merge['memberInventorySha256']
        manifest['city_model_indexes'] = plan['modelIndexSha256s']
        (catalog / MANIFEST).unlink()
        write_json(catalog / MANIFEST, manifest)
        result = pack(catalog, terrain.parent, args.private_key, args.public_key, original_mod / 'mod.cpp',
                      ready / 'release/@BerlinFull', args.dayzmake, reuse=reused)
        observed = result['archives_sha256']
        changed = {key for key, value in observed.items() if value != parent['archives_sha256'][key]}
        require(result['wrp_sha256'] == native_sha and result['native_model_count'] == stage['customModelPaths']
                and observed.keys() == parent['archives_sha256'].keys() and changed == {TERRAIN, ARCHIVE}
                and {key: value for key, value in observed.items() if key != TERRAIN} == expected,
                'Signed package changed something outside the Gate tile and terrain archive')
        write_json(ready / 'package-proof.json', result | {
            'format': 'berlin-brandenburg-gate-diagnostic-signed-package-1', 'diagnosticOnly': True, 'releaseApproval': False,
            'editableWrpSha256': stage['editableWrpSha256'], 'compilerStageProofSha256': digest(build / 'stage-proof.json'),
            'compilerInputLedgerSha256': digest(build / 'inputs.sha256'), 'compilerOutputLedgerSha256': digest(build / 'output.sha256'),
            'parentPackageProofSha256': stage['parentPackageProofSha256'], 'gateReplacementProofSha256': stage['gateReplacementProofSha256'],
            'mergedShardProofSha256': stage['gateMergedArchiveProofSha256'], 'physicalCheckOutput': physical,
            'nativeObjectCount': stage['editableObjectCount'], 'inheritedRecordsByteExact': world['readback']['preservedRecordsExact'],
            'retiredStockRecordId': world['readback']['removed']['id'], 'addedGateNativeModels': len(world['nativeModelHashes']),
            'changedArchives': sorted(changed), 'retainedArchivesByteExact': len(observed) - len(changed), 'gameplayVerified': False,
            **({'nativeCompilerRecovery': recovery} if recovery else {}),
        })
        require_new(args.output)
        ready.rename(args.output)
    print(args.output / 'package-proof.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('stage', 'parent', 'parent-build', 'importer', 'dayzmake', 'public-key', 'private-key', 'output',
                'confirm-native-finish'):
        parser.add_argument('--' + key, type=lambda value: Path(value).resolve(), required=key != 'confirm-native-finish')
    package(parser.parse_args())


if __name__ == '__main__':
    main()
