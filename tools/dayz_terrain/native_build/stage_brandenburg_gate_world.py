#!/usr/bin/env python3
"""Stage a separate Gate world compiler and merge the existing 389_5819 city shard."""

import argparse
import csv
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs, copy_tree
from city_shards import ODOL, check_magic, config
from package_catalog import (CITY_MODEL_INDEX_FORMAT, MODEL_LIST, checked_signing_keys, command,
                             inventory, members_file, model_paths, require_new, verify_archive, write_json)
from prepare_brandenburg_gate_replacement import ARCHIVE, MODEL_NAMES, TILE, confirm_digest, read_json, require
from sign_reviewed_city_subset import members
from stage_combined_city_wannsee import CITY_INDEX, FORMAT as COMBINED_FORMAT, PLAN
from stage_reviewed_city_world import copy_compiler_base
from stage_wannsee_water_world import REGISTRIES, WORLD
from verify_city_wrp import digest


GATE_PLAN = Path('receipts/gate-package-plan.json')
GATE_WORLD = Path('receipts/gate-editable-world.json')
GATE_MERGE = Path('receipts/gate-shard-merge.json')


def merge(args, temp, world, prior_index, parent, parent_catalog):
    assets = world['nativeModelIndex']
    require([Path(row['path']).stem for row in assets] == MODEL_NAMES and
            {row['path']: row['odolSha256'] for row in assets} == world['nativeModelHashes'],
            'Expected the seven native-verified Gate models')
    tile, = (row for row in prior_index['tiles'] if row['tile'] == TILE)
    package = tile['package']
    checks = world['targetCityShard']
    require(package['archive'] == checks['archive'] == ARCHIVE and checks['mustMergeExistingShard'] is True
            and len(tile['models']) == checks['existingModelCount'] == 11
            and len(assets) + len(tile['models']) == checks['expectedAfterMerge'] == 18
            and parent['archives_sha256'][ARCHIVE] == checks['archiveSha256'],
            'Unexpected combined parent 389_5819 shard')
    parent_mod = args.signed / 'release/@BerlinFull'
    require(digest(args.public_key) == digest(parent_mod / 'keys' / args.public_key.name), 'Use the active parent fixture key')
    old_archive = parent_mod / 'addons' / ARCHIVE
    signed_name = f'{ARCHIVE}.{args.public_key.stem.lower()}.bisign'
    confirm_digest(old_archive, checks['archiveSha256'])
    command(args.dayzmake, 'verify', args.public_key, old_archive, old_archive.with_name(signed_name))
    old_members_path = members_file(args.signed / 'catalog', ARCHIVE)
    existing_shard, = (row for row in parent_catalog['packages'] if row['archive'] == ARCHIVE)
    confirm_digest(old_members_path, existing_shard['files_sha256'])
    old_pins = {name: checksum for name, checksum, _ in csv.reader(old_members_path.open(encoding='utf-8'), delimiter='\t')}
    old_models = {Path(row['path']).stem: row for row in tile['models']}
    require(old_pins == ({f'{name}.p3d': row['odolSha256'] for name, row in old_models.items()}
                         | {'config.bin': tile['configSha256']}), 'Signed current member inventory does not match city index')
    normalized = {Path(row['path']).stem: {field: row[field] for field in ('path', 'className', 'cityGmlId', 'mlodSha256', 'odolSha256')}
                  for row in assets}
    require(old_models.keys().isdisjoint(normalized), 'Gate model names overlap with inherited tile members')
    merged = dict(sorted((old_models | normalized).items()))
    require(len({row['className'].casefold() for row in merged.values()}) == len(merged)
            and len({row['cityGmlId'] for row in merged.values()}) == len(merged), 'Merged Gate shard has duplicate identities')
    prefix = package['prefix']
    leaf = temp / 'compiled'
    leaf.mkdir()
    model_pins = {}
    for name, row in merged.items():
        path = row['path']
        require(path == f'{prefix}/{name}.p3d' and row['className'] == f'Land_{name}', 'Bad city tile model/class identity')
        source = (args.base / 'project' if name in old_models else args.world / 'native-models') / path
        confirm_digest(source, row['odolSha256'])
        check_magic(source, ODOL)
        copy_tree(source, leaf / source.name)
        model_pins[source.name] = row['odolSha256']
    require(digest(args.base / 'project' / prefix / 'config.bin') == tile['configSha256'], 'Parent city config changed')
    old_source = config(TILE, prefix, old_models)
    from hashlib import sha256
    require(sha256(old_source.encode()).hexdigest() == tile['configSourceSha256'], 'Old tile used a different city class template')
    cfg = temp / 'gate-merged-city-config.cpp'
    cfg.write_text(config(TILE, prefix, merged), encoding='utf-8')
    command(args.dayzmake, 'rapify', cfg, leaf / 'config.bin')
    check_magic(leaf / 'config.bin', b'\x00raP')
    model_pins['config.bin'] = digest(leaf / 'config.bin')
    for member in leaf.iterdir():
        os.utime(member, (0, 0))
    archive, signature = temp / ARCHIVE, temp / signed_name
    command(args.dayzmake, 'pack', '-e', 'prefix=' + prefix.replace('/', '\\'), leaf, archive)
    command(args.dayzmake, 'sign', args.private_key, archive, signature)
    command(args.dayzmake, 'verify', args.public_key, archive, signature)
    with inventory(temp / 'members.sqlite') as database:
        rows = members(database, archive, package, leaf, model_pins)
        verify_archive(args.dayzmake, archive, package, database, temp)
    table = members_file(temp, ARCHIVE)
    with table.open('x', newline='', encoding='utf-8') as out:
        csv.writer(out, delimiter='\t', lineterminator='\n').writerows(rows)
    require(len(rows) == 19, 'Merged archive should contain 18 ODOLs and one config')
    new_tile = {**tile, 'models': list(merged.values()), 'configSha256': model_pins['config.bin'],
                'configSourceSha256': digest(cfg)}
    updated_index = {**prior_index, 'tiles': [new_tile if row['tile'] == TILE else row for row in prior_index['tiles']]}
    return cfg, leaf, (archive, signature, table), updated_index, model_pins


def stage(args):
    target = args.output
    require_new(target)
    require(all(not target.is_relative_to(path) for path in (args.base, args.signed, args.world)),
            'Use a fresh compiler stage outside the exact input directories')
    checked_signing_keys(args.private_key, args.public_key)
    world_proof, stage_proof, package_proof = args.world / 'proof.json', args.base / 'stage-proof.json', args.signed / 'package-proof.json'
    world, previous, parent = map(read_json, (world_proof, stage_proof, package_proof))
    pins = compiler_inputs(args.base)
    require(world['format'] == 'berlin-brandenburg-gate-exact-editable-replacement-1'
            and world['readback']['unrelatedObjectBytesIdentical'] is True and world['ce']['ceDeletionCount'] == 0
            and world['releaseApproval'] is world['nativeTerrainCompiled'] is False
            and previous['format'] == COMBINED_FORMAT and previous['releaseApproval'] is parent['releaseApproval'] is False
            and previous['editableWrpSha256'] == parent['editableWrpSha256'] == world['parentEditableWrpSha256'] == pins[WORLD]
            and parent['compilerStageProofSha256'] == digest(stage_proof)
            and digest(package_proof) == world['targetCityShard']['combinedPackageProofSha256'], 'Wrong combined world or Gate input')
    verify = world['readback']
    require(previous['editableObjectCount'] == verify['preservedRecordsExact'] + 1 and len(verify['appended']) == 7
            and world['editableObjectCount'] == previous['editableObjectCount'] + 6, 'The planned WRP delta differs from the exact import')
    confirm_digest(args.base / CITY_INDEX, pins[CITY_INDEX])
    confirm_digest(args.base / PLAN, pins[PLAN])
    parent_index = read_json(args.base / CITY_INDEX)
    require(parent_index['format'] == CITY_MODEL_INDEX_FORMAT
            and pins[CITY_INDEX] == previous['cityModelIndexSha256'] == world['targetCityShard']['modelIndexSha256'],
            'Changed signed source city index')
    parent_catalog_path = args.signed / 'catalog/catalog.json'
    confirm_digest(parent_catalog_path, world['targetCityShard']['catalogSha256'])
    parent_catalog = read_json(parent_catalog_path)
    confirm_digest(args.world / 'berlinfull.wrp', world['editableWrpSha256'])
    confirm_digest(args.world / MODEL_LIST, world['worldModelsSha256'])
    inherited = set(model_paths(args.base / MODEL_LIST))
    prospective = set(model_paths(args.world / MODEL_LIST))
    require(inherited.isdisjoint(world['nativeModelHashes']) and prospective == inherited | world['nativeModelHashes'].keys(),
            'The Gate must append exactly seven new references')
    old_pins = pins.copy()

    with TemporaryDirectory(prefix='.berlin-gate-stage-', dir=target.parent) as temp:
        work = Path(temp)
        cfg, native, compiled, index, models = merge(args, work, world, parent_index, parent, parent_catalog)
        output = work / 'stage'
        copy_compiler_base(args.base, output, target)
        copy_tree(args.base / 'outbound', output / 'outbound')
        for path in REGISTRIES:
            pins[path] = digest(output / path)
        (output / WORLD).unlink()
        for relative, source in ((WORLD, args.world / 'berlinfull.wrp'), (Path(MODEL_LIST), args.world / MODEL_LIST),
                                 (GATE_WORLD, world_proof)):
            copy_tree(source, output / relative)
            pins[relative] = digest(output / relative)
        gate_prefix = Path('project') / next(row for row in index['tiles'] if row['tile'] == TILE)['package']['prefix']
        config_path = output / gate_prefix / 'config.bin'
        config_path.unlink()
        for name, checksum in models.items():
            relative = gate_prefix / name
            destination = output / relative
            if not destination.exists():
                copy_tree(native / name, destination)
            confirm_digest(destination, checksum)
            pins[relative] = checksum
        for source in compiled:
            relative = Path('outbound/city') / source.name
            (output / relative).unlink()
            copy_tree(source, output / relative)
            pins[relative] = digest(output / relative)
        config_receipt = Path('receipts/gate-merged-city-config.cpp')
        copy_tree(cfg, output / config_receipt)
        pins[config_receipt] = digest(output / config_receipt)
        new_index = Path('receipts/gate-merged-city-model-index.json')
        write_json(output / new_index, index)
        pins[new_index] = digest(output / new_index)
        archive, signature, table = compiled
        pack = {'archive': ARCHIVE, 'pboSha256': digest(archive), 'signatureSha256': digest(signature),
                'memberInventorySha256': digest(table), 'configSourceSha256': digest(cfg), 'nativeMembers': models,
                'inheritedModelsPreserved': 11, 'addedGateModels': 7, 'verifiedArchiveFiles': 19, 'signatureVerified': True}
        write_json(output / GATE_MERGE, pack)
        pins[GATE_MERGE] = digest(output / GATE_MERGE)
        archives = {name: checksum for name, checksum in parent['archives_sha256'].items() if name != 'berlinfull.pbo'}
        archives[ARCHIVE] = pack['pboSha256']
        indexes = sorted(set(parent_catalog['city_model_indexes']) - {pins[CITY_INDEX]} | {pins[new_index]})
        write_json(output / GATE_PLAN, {'format': 'berlin-brandenburg-gate-world-package-plan-1',
                                       'replacementArchive': pack, 'expectedNonTerrainArchivesSha256': archives,
                                       'modelIndexSha256s': indexes, 'replacementCityIndex': new_index.as_posix(),
                                       'parentSignedCatalogSha256': parent['catalog_sha256']})
        pins[GATE_PLAN] = digest(output / GATE_PLAN)
        changed = {path.as_posix() for path in old_pins if old_pins[path] != pins[path]}
        allowed = {WORLD.as_posix(), MODEL_LIST, (gate_prefix / 'config.bin').as_posix(),
                   *((Path('outbound/city') / file.name).as_posix() for file in compiled),
                   *(path.as_posix() for path in REGISTRIES)}
        require(changed <= allowed and len(pins) - len(old_pins) == 7 + 5,
                'Unexpected changes to inherited compiler inputs')
        write_json(output / 'stage-proof.json', {
            'format': 'berlin-brandenburg-gate-world-compiler-input-1', 'diagnosticOnly': True, 'releaseApproval': False,
            'editableWrpSha256': pins[WORLD], 'worldModelsSha256': pins[Path(MODEL_LIST)],
            'editableObjectCount': world['editableObjectCount'], 'parentEditableWrpSha256': world['parentEditableWrpSha256'],
            'parentCompilerStageProofSha256': digest(stage_proof), 'parentCompilerLedgerSha256': digest(args.base / 'inputs.sha256'),
            'parentPackageProofSha256': digest(package_proof), 'parentNativeWrpSha256': parent['wrp_sha256'],
            'nativeTerrainCompiled': False, 'worldCompilerStagingRun': True, 'gateReplacementProofSha256': pins[GATE_WORLD],
            'gateMergedArchiveProofSha256': pins[GATE_MERGE], 'packagePlanSha256': pins[GATE_PLAN],
            'expectedNonTerrainArchivesSha256': archives, 'expectedArchiveCountWithNewTerrain': len(archives) + 1,
            'cityModelIndexSha256': pins[new_index], 'modelIndexSha256s': indexes,
            'worldConfigMemberSha256': previous['worldConfigMemberSha256'], 'configuredPrototypeClasses': previous['configuredPrototypeClasses'],
            'stockWorldClassProofSha256': previous['stockWorldClassProofSha256'],
            'customModelPaths': len(prospective), 'compilerInputCount': len(pins), 'changedInheritedInputPaths': sorted(changed),
        })
        (output / 'inputs.sha256').write_text(''.join(f'{value}  {target / path}\n' for path, value in sorted(pins.items())),
                                             encoding='utf-8')
        require_new(target)
        output.rename(target)
    print(target / 'stage-proof.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('base', 'signed', 'world', 'dayzmake', 'public-key', 'private-key', 'output'):
        parser.add_argument(f'--{name}', type=lambda raw: Path(raw).resolve(), required=True)
    stage(parser.parse_args())


if __name__ == '__main__':
    main()
