#!/usr/bin/env python3
"""Pin the exact Charlottenburg successor compiler and terrain archive delta."""

import argparse
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs
from package_catalog import BuildError, ROOT, checked_file, file_sha256, model_paths, read_json, require_new, write_json


WRP = Path('project') / ROOT / 'berlinfull.wrp'
WORLD = Path('dependency-artifacts/verified-world.json')
MODELS = Path('world-models.txt')
REPLACEMENTS = (WRP, WORLD, MODELS)
REGISTRIES = tuple(Path('compat/pfx') / name for name in ('system.reg', 'user.reg', 'userdef.reg'))


def require(value, note):
    if not value:
        raise BuildError(note)


def members(path):
    rows = {}
    for line in checked_file(path).read_text().splitlines():
        member, digest, size = line.split('\t')
        require(member not in rows and len(digest) == 64 and int(size) > 0, f'Invalid PBO member row: {member}')
        rows[member] = digest, int(size)
    return rows


def normalized(pins):
    return ''.join(f'{digest}  {path.as_posix()}\n' for path, digest in sorted(pins.items()))


def define(args):
    require_new(args.output)
    stage = args.parent / 'compile-input'
    current_proof = args.parent / 'compiler-stage-diagnostic-receipt.json'
    previous_package = args.parent / 'diagnostic-output/package'
    signed_path = previous_package.parent / 'offline-diagnostic-package-proof.json'
    base, signed, package = map(read_json, (current_proof, signed_path, previous_package / 'package-proof.json'))
    base_world = read_json(stage / WORLD)
    prior_pins = compiler_inputs(stage)
    require(base['format'] == 'berlin-havel26-nine-floors-diagnostic-compiler-input-1'
            and base['stageDirectory'] == str(stage) and base['pins'] == len(prior_pins) == 14235
            and base['compilerInputsSha256'] == file_sha256(stage / 'inputs.sha256')
            and base['stagedWorldProofSha256'] == prior_pins[WORLD] == file_sha256(stage / WORLD)
            and base['editableWrpSha256'] == signed['editableWrpSha256'] == prior_pins[WRP]
            and base['requiredModelListSha256'] == base_world['worldModelsSha256'] == prior_pins[MODELS]
            and signed['previousCompilerReceiptSha256'] == file_sha256(current_proof)
            and signed['packageProofSha256'] == file_sha256(previous_package / 'package-proof.json'),
            'Wrong signed Havel-26 package or compiler ancestry')
    seed_proof = args.seed.parent / 'compiler-seed-proof.json'
    seed = read_json(seed_proof)
    reserve = read_json(args.parent / 'independent-native-reserve/recovery-ready-proof.json')
    require(file_sha256(args.seed / 'inputs.sha256') == seed['compilerSeedInputsSha256'] == reserve['freshCompilerSeedInputsSha256']
            and file_sha256(seed_proof) == reserve['freshCompilerSeedProofSha256']
            and reserve['activeFrozenInputsSha256'] == base['compilerInputsSha256']
            and all(file_sha256(args.seed / path) == prior_pins[path] for path in REGISTRIES),
            'Successor needs the same clean, frozen Proton seed as Havel-26')

    draft_proof = args.draft / 'charlottenburg-road-draft-readback.json'
    draft_receipt = args.draft / 'verified-world.json'
    draft_meshes = args.draft / 'added-road-package-hashes.json'
    draft, world, road_hashes = map(read_json, (draft_proof, draft_receipt, draft_meshes))
    fixture_path = args.fixture / 'fixture-proof.json'
    fixture = read_json(fixture_path)
    physical_path = args.fixture / 'physical-readback.json'
    physical = read_json(physical_path)
    require(draft['format'] == 'berlin-charlottenburg-road-draft-readback-1' and not draft['releaseApproval']
            and draft['baseEditableWrpSha256'] == base['editableWrpSha256']
            and draft['editableWrpSha256'] == world['editableWrpSha256'] == file_sha256(args.draft / 'berlinfull.wrp')
            and draft['draftWorldReceiptSha256'] == file_sha256(draft_receipt)
            and draft['surveyTerrainPrefixSha256'] == world['terrainAndMaterialPrefixSha256'] == base['editableTerrainAndMaterialsSha256']
            and draft['exactOriginalObjectRecordsPreserved'] == base['editableObjects'] == 300829
            and not draft['retiredObjectIds'] and world['editableObjectCount'] == 301189
            and world['modelIndexSha256s'] == base_world['modelIndexSha256s']
            and world['signedTileIndexes'] == base_world['signedTileIndexes']
            and world['worldModelsSha256'] == file_sha256(args.draft / MODELS), 'Draft road source changed its world, terrain or city lineage')
    require(file_sha256(fixture_path) == draft['nativeFixture']['fixtureProofSha256'] and fixture['fixtureSignatureVerified'] is True
            and fixture['archiveSha256'] == draft['nativeFixture']['fixtureArchiveSha256']
            and fixture['physicalReadbackSha256'] == draft['nativeFixture']['physicalReadbackSha256'] == file_sha256(physical_path)
            and physical['verifiedModelCount'] == 366 == len(physical['models'])
            and physical['windowsCompilerExit'] == physical['protonExit'] == 0, 'Wrong signed road fixture or native readback')
    blocked = set(draft['excludedPlacementModelPaths'])
    selected = {row['model']: row for row in physical['models'] if row['model'] not in blocked}
    require(len(blocked) == 6 and len(selected) == len(road_hashes) == draft['newSurveyedRoadPlacements'] == 360
            and road_hashes == {model: row['odolSha256'] for model, row in selected.items()}
            and sum(row['roadwayFaces'] for row in selected.values()) == draft['newRoadwayFaces'] == 104920,
            'Road archive and six excluded model paths did not yield the exact 360 additions')
    require(set(model_paths(args.draft / MODELS)) == set(model_paths(stage / MODELS)) | road_hashes.keys()
            and not set(model_paths(args.draft / MODELS)).intersection(blocked), 'World model list changed outside the road subset')

    city_archives = {name: digest for name, digest in package['archives_sha256'].items() if name != 'berlinfull.pbo'}
    archived_city = {f'berlin_city_{tile}.pbo': fields['archiveSha256'] for group in world['signedTileIndexes']
                     for tile, fields in group['tiles'].items()}
    city_pins = {path.name: digest for path, digest in prior_pins.items()
                 if path.parts[0] == 'dependency-artifacts' and path.suffix == '.pbo'}
    require(len(city_archives) == signed['verifiedBuildingArchives'] == 26 and city_archives == city_pins == archived_city,
            'Inherited city archives or their exact compiler pins changed')
    for path in prior_pins:
        if path.parts[0] == 'dependency-artifacts' and path.suffix == '.pbo':
            sigs = [ref for ref in prior_pins if ref.parent == path.parent and ref.name.startswith(path.name + '.') and ref.suffix == '.bisign']
            require(len(sigs) == 1, f'Missing independent signature pin for {path.name}')
    old_terrain_path = previous_package / 'catalog/berlinfull.pbo.files.tsv'
    old_terrain = members(old_terrain_path)
    require(old_terrain['berlinfull.wrp'][0] == package['wrp_sha256'] == signed['bakedWrpSha256'],
            'Old terrain archive WRP inventory differs from the accepted package')
    add_members = {model.removeprefix(ROOT+'/'): digest for model, digest in road_hashes.items()}
    require(len(add_members) == 360 and not add_members.keys() & old_terrain.keys(), 'New terrain members collide with inherited files')
    new_pins = {Path('project') / model: digest for model, digest in road_hashes.items()}
    require(not new_pins.keys() & prior_pins.keys(), 'New road paths collide with existing compiler inputs')
    for model, digest in road_hashes.items():
        odol = checked_file(args.draft / 'road-assets' / model)
        with odol.open('rb') as stream:
            require(stream.read(4) == b'ODOL' and file_sha256(odol) == digest, f'Wrong successor road bytes: {model}')
    changed = {WRP: draft['editableWrpSha256'], WORLD: draft['draftWorldReceiptSha256'], MODELS: world['worldModelsSha256']}
    expected = prior_pins | changed | new_pins
    require(len(expected) == 14595 and {key for key, value in prior_pins.items() if expected[key] != value} == set(REPLACEMENTS),
            'Exactly three replacements and 360 additional native pins are required')
    base_readback = previous_package / 'check-bake.log'
    require(file_sha256(base_readback) == signed['independentPackageReadbackSha256']
            and '300829 object IDs/transforms and 13011 indexed model paths' in base_readback.read_text(),
            'Signed ancestor physical world report changed')
    line = ('16777216 native elevations, 1048576 material cells, 731 ordered terrain materials, '
            '301189 object IDs/transforms and 13371 indexed model paths match the source WRP')
    args.output.mkdir()
    ledger = args.output / 'relative-inputs.sha256'
    ledger.write_text(normalized(expected))
    result = {'format': 'berlin-charlottenburg-native-successor-plan-1', 'currentPackageProofSha256': signed['packageProofSha256'],
              'currentSignedDiagnosticProofSha256': file_sha256(signed_path), 'currentReadyProofSha256': file_sha256(current_proof),
              'currentTerrainArchiveSha256': package['archives_sha256']['berlinfull.pbo'],
              'currentTerrainMemberLedgerSha256': file_sha256(old_terrain_path), 'currentTerrainMemberCount': len(old_terrain),
              'inheritedCityArchives': city_archives, 'draftReadbackSha256': file_sha256(draft_proof),
              'expectedEditableWrpSha256': changed[WRP], 'expectedWorldProofSha256': changed[WORLD],
              'expectedWorldModelListSha256': changed[MODELS], 'expectedEditableObjects': world['editableObjectCount'],
              'expectedTerrainAndMaterialPrefixSha256': draft['surveyTerrainPrefixSha256'],
              'expectedNativeModelCount': package['native_model_count'] + len(selected),
              'expectedPhysicalReadbackLine': line, 'excludedRoadModelPaths': sorted(blocked),
              'expectedNativeTerrainAdditions': add_members, 'expectedReplacedTerrainMembers': ['berlinfull.wrp'],
              'sourceFixtureArchiveSha256': fixture['archiveSha256'], 'sourceFixturePhysicalReadbackSha256': file_sha256(physical_path),
              'cleanCompilerSeedInputsSha256': seed['compilerSeedInputsSha256'],
              'freshRegistryPins': {path.as_posix(): prior_pins[path] for path in REGISTRIES},
              'expectedRelativeInputLedgerSha256': file_sha256(ledger), 'expectedCompilerPins': len(expected),
              'changedCompilerPins': {path.as_posix(): digest for path, digest in changed.items()},
              'parent': str(args.parent), 'seed': str(args.seed), 'draft': str(args.draft),
              'compilerMaterialized': False, 'nativeSuccessorBuilt': False, 'releaseApproval': False}
    write_json(args.output / 'successor-plan.json', result)
    print(args.output / 'successor-plan.json')


def package_delta(args):
    plan = read_json(args.plan)
    candidate = read_json(args.package / 'package-proof.json')
    current = Path(plan['parent']) / 'diagnostic-output/package/catalog/berlinfull.pbo.files.tsv'
    require(plan['format'] == 'berlin-charlottenburg-native-successor-plan-1' and not plan['releaseApproval']
            and file_sha256(current) == plan['currentTerrainMemberLedgerSha256'], 'Changed successor or inherited terrain archive manifest')
    line = plan['expectedPhysicalReadbackLine']
    require(line in checked_file(args.primary_readback).read_text().splitlines(), 'Missing full physical readback for the successor world')
    if 'native_compiler_recovery' in candidate:
        require(args.reserve_readback is not None and not args.reserve_readback.samefile(args.primary_readback)
                and line in checked_file(args.reserve_readback).read_text().splitlines(), 'Recovery requires an independent physical readback')
    archives = candidate['archives_sha256']
    require(len(archives) == 27 and {name: sha for name, sha in archives.items() if name != 'berlinfull.pbo'} == plan['inheritedCityArchives']
            and archives['berlinfull.pbo'] != plan['currentTerrainArchiveSha256']
            and candidate['native_model_count'] == plan['expectedNativeModelCount'], 'Wrong terrain revision or inherited city archive set')
    previous = members(current)
    successor = members(args.package / 'catalog/berlinfull.pbo.files.tsv')
    new = successor.keys() - previous.keys()
    removed = previous.keys() - successor.keys()
    changed = {key for key in previous.keys() & successor.keys() if previous[key] != successor[key]}
    require(new == plan['expectedNativeTerrainAdditions'].keys() and not removed
            and changed == set(plan['expectedReplacedTerrainMembers'])
            and {key: successor[key][0] for key in new} == plan['expectedNativeTerrainAdditions']
            and successor['berlinfull.wrp'][0] == candidate['wrp_sha256'], 'Terrain PBO changed outside the expected WRP plus 360 ODOLs')
    print(f'Checked metadata against the compiled and signed successor: {len(archives)} archives, {len(new)} new road model members.')
    print('Restart remains gated on verified signatures, exact mission/catalog binding, and the published server/client mod match.')


def reflink(source, target):
    subprocess.run(['cp', '-a', '--reflink=always', '--', source, target], check=True)


def materialize(args):
    target = args.output.resolve()
    require_new(target)
    plan = read_json(args.plan)
    ledger_path = args.plan.with_name('relative-inputs.sha256')
    require(plan['format'] == 'berlin-charlottenburg-native-successor-plan-1'
            and file_sha256(ledger_path) == plan['expectedRelativeInputLedgerSha256']
            and not plan['releaseApproval'], 'Invalid successor input plan')
    ledger = {}
    for line in checked_file(ledger_path).read_text().splitlines():
        digest, raw = line.split('  ', 1)
        path = Path(raw)
        require(not path.is_absolute() and '..' not in path.parts and path not in ledger, f'Invalid compiler pin: {raw}')
        ledger[path] = digest
    require(len(ledger) == plan['expectedCompilerPins'], 'Compiler ledger count changed')
    parent, seed, draft = [Path(plan[key]) for key in ('parent', 'seed', 'draft')]
    base = parent / 'compile-input'
    package = parent / 'diagnostic-output/package'
    require(file_sha256(parent / 'compiler-stage-diagnostic-receipt.json') == plan['currentReadyProofSha256']
            and file_sha256(package / 'package-proof.json') == plan['currentPackageProofSha256']
            and file_sha256(seed / 'inputs.sha256') == plan['cleanCompilerSeedInputsSha256']
            and all(file_sha256(seed / path) == digest for path, digest in plan['freshRegistryPins'].items())
            and file_sha256(draft / 'charlottenburg-road-draft-readback.json') == plan['draftReadbackSha256'],
            'Successor compile source changed after planning')
    final = target / 'compile-input'
    with TemporaryDirectory(prefix='.charlottenburg-successor-', dir=target.parent) as temp:
        work = Path(temp) / 'successor'
        clone = work / 'compile-input'
        clone.mkdir(parents=True)
        (clone / 'output').mkdir()
        for folder in ('Binarize', 'project', 'dependency-artifacts'):
            reflink(base / folder, clone / folder)
        reflink(seed / 'compat', clone / 'compat')
        for link, dest in (('project/binarize', final / 'Binarize'),
                           ('compat/pfx/dosdevices/p:', final / 'project'),
                           ('compat/pfx/dosdevices/z:', final)):
            path = clone / link
            require(not path.exists() or path.is_symlink(), f'Unexpected compiler drive entry: {link}')
            path.unlink(missing_ok=True)
            path.symlink_to(dest)
        for path, name in ((WRP, 'berlinfull.wrp'), (WORLD, 'verified-world.json'), (MODELS, 'world-models.txt')):
            reflink(draft / name, clone / path)
        terrain = work / 'terrain-assets'
        reflink(package / 'compiled/terrain', terrain)
        for member, digest in plan['expectedNativeTerrainAdditions'].items():
            native = draft / 'road-assets' / ROOT / member
            project = clone / 'project' / ROOT / member
            release = terrain / member
            require(not project.exists() and not release.exists() and file_sha256(native) == digest,
                    f'Road addition changed or overlaps an inherited asset: {member}')
            project.parent.mkdir(parents=True, exist_ok=True)
            release.parent.mkdir(parents=True, exist_ok=True)
            reflink(native, project)
            reflink(native, release)
            require(file_sha256(release) == digest and not release.samefile(native), f'Wrong terrain ODOL copy: {member}')
        checked = ''.join(f'{digest}  {clone / path}\n' for path, digest in ledger.items())
        subprocess.run(['sha256sum', '--strict', '--quiet', '--check', '-'], input=checked, text=True, check=True)
        with (clone / 'inputs.sha256').open('x') as out:
            for path, digest in ledger.items():
                out.write(f'{digest}  {final / path}\n')
        write_json(work / 'compiler-ready.json', {
            'format': 'berlin-charlottenburg-native-successor-ready-1', 'planSha256': file_sha256(args.plan),
            'relativeInputLedgerSha256': file_sha256(ledger_path), 'compilerInputsSha256': file_sha256(clone / 'inputs.sha256'),
            'pinnedFilesRechecked': len(ledger), 'expectedEditableWrpSha256': plan['expectedEditableWrpSha256'],
            'terrainRoadAssetsAdded': len(plan['expectedNativeTerrainAdditions']), 'emptyCompilerOutput': True,
            'nativeCompilerRun': False, 'releaseApproval': False})
        require_new(target)
        work.rename(target)
    print(target / 'compiler-ready.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    plan = actions.add_parser('plan')
    for name in ('parent', 'seed', 'draft', 'fixture', 'output'):
        plan.add_argument(name, type=lambda value: Path(value).resolve())
    clone = actions.add_parser('materialize')
    clone.add_argument('plan', type=Path)
    clone.add_argument('output', type=Path)
    check = actions.add_parser('check-package-delta')
    for name in ('plan', 'package', 'primary-readback'):
        check.add_argument(name.replace('-', '_'), type=Path)
    check.add_argument('--reserve-readback', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'plan':
            define(args)
        elif args.action == 'materialize':
            materialize(args)
        else:
            package_delta(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f'Charlottenburg native successor: {error}\n')


if __name__ == '__main__':
    main()
