#!/usr/bin/env python3
"""Verify the reflink-only recovery input for a staged Berlin native world."""

import argparse
from collections import Counter
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import subprocess


REGISTRIES = {Path('compat/pfx') / name for name in ('system.reg', 'user.reg', 'userdef.reg')}
PINNED_GROUPS = {'Binarize', 'compat', 'dependency-artifacts', 'project', 'world-models.txt'}
EXTERNAL_RESOURCES = (Path('project/DZ'), Path('project/riffy/berlinfull/data'))
WORLD_PROOF = Path('dependency-artifacts/verified-world.json')
WRP = Path('project/riffy/berlinfull/berlinfull.wrp')
HASH = re.compile(r'[a-f0-9]{64}')
HAVEL_24 = 'berlin-havel-24-signed-city-whole-world-compiler-ready-1'
HAVEL_ADDITIVE = 'berlin-havel-additive-signed-city-whole-world-compiler-ready-1'
HAVEL26_DIAGNOSTIC = 'berlin-havel26-nine-floors-diagnostic-compiler-input-1'
SIGNED_GROUPS = {'berlin-fischerhuettenweg-whole-world-compiler-ready-1': 7, HAVEL_24: 9}


def require(condition, note):
    if not condition:
        raise ValueError(note)


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def read_pins(path, root):
    pins = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        expected, filename = line.split('  ', 1)
        relative = Path(filename).relative_to(root)
        require(str(relative) != '.' and '..' not in relative.parts and relative not in pins
                and HASH.fullmatch(expected), f'Invalid or repeated compiler pin: {relative}')
        pins[relative] = expected
    return pins


def check_clone(active, seed, clone, final, pins):
    require(not final.exists() and clone.is_dir() and not list((clone / 'output').iterdir()),
            'Expected a fresh compiler clone')
    require({item.name for item in clone.iterdir()} == PINNED_GROUPS | {'output'},
            'Previous compiler output/results were copied into the clone')

    for relative in REGISTRIES:
        require(digest(seed / relative) == pins[relative] == digest(clone / relative),
                f'Fresh prefix registry differs from the original frozen input: {relative}')
    aliases = {
        Path('project/binarize'): final / 'Binarize',
        Path('compat/pfx/dosdevices/p:'): final / 'project',
        Path('compat/pfx/dosdevices/z:'): final,
    }
    for relative, target in aliases.items():
        link = clone / relative
        require(link.is_symlink() and link.readlink() == target,
                f'Wrong isolated drive or compiler alias: {relative}')
    for relative in EXTERNAL_RESOURCES:
        old_link = active / relative
        link = clone / relative
        require(old_link.is_symlink() and link.is_symlink() and link.readlink() == old_link.readlink()
                and not link.resolve(strict=True).is_relative_to(active),
                f'Unapproved or mutable shared asset binding: {relative}')

    copied = 0
    for relative in pins:
        original = (seed if relative in REGISTRIES else active) / relative
        target = clone / relative
        require(target.is_file(), f'Missing immutable clone input: {relative}')
        if any(relative.is_relative_to(link) for link in EXTERNAL_RESOURCES):
            require(target.resolve(strict=True) == original.resolve(strict=True),
                    f'Unexpected shared asset target: {relative}')
        else:
            require(not target.is_symlink() and not target.samefile(original),
                    f'Input still hard linked or source-linked: {relative}')
            copied += 1
    return copied, aliases


def input_expectation(active, source_manifest_sha, seed_proof, stage_proof):
    if stage_proof is None:
        return {
            'pinnedInputCount': 12279,
            'editableObjectCount': 299435,
            'terrainProofField': 'preservedTerrainAndMaterialPrefixSha256',
            'signedGroupCount': 7,
        }
    ready = json.loads(stage_proof.read_bytes())
    if ready['format'] == HAVEL26_DIAGNOSTIC:
        world_path = active / WORLD_PROOF
        world = json.loads(world_path.read_bytes())
        seed = json.loads(seed_proof.read_bytes())
        require(Path(ready['stageDirectory']) == active
                and ready['diagnosticOnly'] is True and ready['releaseApproval'] is False
                and ready['emptyCompilerOutputVerified'] is True and ready['nativeCompilerRun'] is False
                and ready['compilerInputsSha256'] == source_manifest_sha
                and ready['stagedWorldProofSha256'] == digest(world_path)
                and ready['requiredModelListSha256'] == world['worldModelsSha256'] == digest(active/'world-models.txt')
                and ready['editableWrpSha256'] == world['editableWrpSha256']
                and ready['editableTerrainAndMaterialsSha256'] == world['terrainAndMaterialPrefixSha256']
                and ready['signedTiles'] == 26 and ready['verifiedSignedCityModels'] == 11147
                and ready['updatedHavelFloorModels'] == 9 and ready['includedNewCharlottenburgModels'] == 713
                and ready['editableObjects'] == world['editableObjectCount'] == 300829
                and world['format'] == 'berlin-havel26-floor-combined-diagnostic-world-1'
                and world['diagnosticOnly'] is True and world['releaseApproval'] is False
                and len(world['modelIndexSha256s']) == 11
                and seed['compilerSeedInputsSha256'] == world['previousAssetSeedInputsSha256']
                and seed['assetBaseProofSha256'] == world['previousAssetBaseProofSha256'] == digest(seed_proof.parent/'proof.json'),
                'The diagnostic reserve must use the exact combined Havel-26 world and verified seed')
        return {**ready, 'terrainProofField': 'terrainAndMaterialPrefixSha256',
                'editableTerrainAndMaterialPrefixSha256': ready['editableTerrainAndMaterialsSha256'],
                'compilerSeedInputsSha256': seed['compilerSeedInputsSha256'],
                'readyReceiptSha256': digest(stage_proof), 'signedGroupCount': 11,
                'worldModelIndexSha256s': world['modelIndexSha256s'],
                'pinnedInputCount': ready['pins'], 'editableObjectCount': ready['editableObjects']}
    additive = ready['format'] == HAVEL_ADDITIVE
    require((ready['format'] in SIGNED_GROUPS or additive)
            and ready['compilerInputsSha256'] == source_manifest_sha
            and ready['compilerSeedProofSha256'] == digest(seed_proof)
            and ready['stagedWorldProofSha256'] == digest(active / WORLD_PROOF)
            and ready['emptyOutputVerified'] is True and ready['nativeCompilerRun'] is False,
            'The recovery input does not match a verified whole-world snapshot')
    if additive:
        require(Path(ready['stageDirectory']) == active
                and HASH.fullmatch(ready['authenticatedPreviousReadyProofSha256'])
                and HASH.fullmatch(ready['authenticatedPreviousPackage']['packageProofSha256'])
                and ready['authenticatedPreviousInputsSha256'] == ready['previousCompilerInputsSha256']
                and bool(ready['expectedAddedTileModelCounts']),
                'The additive world lacks its authenticated predecessor or exact tile scope')
        count = len(ready['worldModelIndexSha256s'])
    else:
        count = SIGNED_GROUPS[ready['format']]
    return {**ready, 'terrainProofField': 'terrainAndMaterialPrefixSha256',
            'readyReceiptSha256': digest(stage_proof), 'signedGroupCount': count}


def finish(active, seed, trial, stage_proof=None):
    clone = trial / 'clone-pending'
    final = trial / 'compile-input'
    previous = active / 'inputs.sha256'
    seed_proof = seed.parent / 'compiler-seed-proof.json'
    source_manifest_sha = digest(previous)
    expectation = input_expectation(active, source_manifest_sha, seed_proof, stage_proof)
    pins = read_pins(previous, active)
    require(len(pins) == expectation['pinnedInputCount'] and {path.parts[0] for path in pins} == PINNED_GROUPS
            and {path for path in pins if path.parts[0] == 'compat'} == REGISTRIES,
            'Source changed the exact frozen pin inventory')
    seed_manifest_sha = digest(seed / 'inputs.sha256')
    require(seed_manifest_sha == json.loads(seed_proof.read_bytes())['compilerSeedInputsSha256'],
            'Fresh immutable prefix seed is not verified')
    copied, aliases = check_clone(active, seed, clone, final, pins)
    world_proof = json.loads((clone / WORLD_PROOF).read_bytes())
    require(world_proof['editableWrpSha256'] == pins[WRP]
            and world_proof['editableObjectCount'] == expectation['editableObjectCount']
            and len(world_proof['modelIndexSha256s']) == expectation['signedGroupCount'],
            'Wrong editable world or signed city groups')
    prefix_sha = world_proof[expectation['terrainProofField']]
    if stage_proof is not None:
        require(expectation['editableWrpSha256'] == pins[WRP]
                and expectation['stagedWorldProofSha256'] == pins[WORLD_PROOF]
                and world_proof['modelIndexSha256s'] == expectation['worldModelIndexSha256s']
                and prefix_sha == expectation['editableTerrainAndMaterialPrefixSha256'],
                'Recovery WRP, terrain or city index differs from the ready snapshot')
    havel = expectation.get('format') in (HAVEL_24, HAVEL_ADDITIVE, HAVEL26_DIAGNOSTIC)
    if havel:
        groups = world_proof['signedTileIndexes']
        require(seed_manifest_sha == expectation['compilerSeedInputsSha256']
                and [group['index']['sha256'] for group in groups] == world_proof['modelIndexSha256s'],
                'Havel compiler seed or signed group order differs from the ready snapshot')
        tiles = [tile for group in groups for tile in group['tiles']]
        require(len(tiles) == len(set(tiles)) == expectation['signedTiles']
                and (expectation['format'] != HAVEL_24 or len(tiles) == 24)
                and set(expectation.get('expectedAddedTileModelCounts', {})) <= set(tiles),
                'Signed Havel tile scope differs from the verified whole-world snapshot')
        for group in groups:
            index_sha = group['index']['sha256']
            require(HASH.fullmatch(index_sha), 'Invalid Havel city index checksum')
            directory = Path('dependency-artifacts/by-index') / index_sha
            require(pins.get(directory / 'city-model-index.json') == index_sha
                    and pins.get(directory / 'proof.json') == group['signedShardProof']['sha256'],
                    'Havel signed dependency files differ from the frozen group proof')

    # Check all cloned data at the temporary path; relative pin hashes stay exactly the same.
    validation = ''.join(f'{checksum}  {clone / path}\n' for path, checksum in pins.items())
    subprocess.run(['sha256sum', '--strict', '--quiet', '--check', '-'],
                   input=validation, text=True, check=True)
    with (clone / 'inputs.sha256').open('x', encoding='utf-8') as receipt:
        for path, checksum in pins.items():
            receipt.write(f'{checksum}  {final / path}\n')
    require(digest(previous) == source_manifest_sha and read_pins(clone / 'inputs.sha256', final) == pins,
            'Frozen source or normalized pins changed')
    (clone / 'status.txt').write_text('Reflink-verified recovery input. No compiler has run.\n', encoding='utf-8')
    clone.rename(final)
    require(all((final / relative).resolve(strict=True) == target for relative, target in aliases.items())
            and not list((final / 'output').iterdir()), 'Final recovery links or output state changed')

    normalized = ''.join(f'{value}  {path.as_posix()}\n' for path, value in sorted(pins.items()))
    details = {
        'format': 'berlin-reflink-native-recovery-input-1',
        'activeFrozenInputsSha256': source_manifest_sha,
        'freshCompilerSeedProofSha256': digest(seed_proof),
        'freshCompilerSeedInputsSha256': seed_manifest_sha,
        'relativeNormalizedInputsSha256': sha256(normalized.encode()).hexdigest(),
        'recoveryInputsSha256': digest(final / 'inputs.sha256'),
        'independentInputFileCount': len(pins),
        'pinnedInputGroups': dict(Counter(path.parts[0] for path in pins)),
        'separateInputFileInodes': copied,
        'sharedReadOnlyResourcePins': len(pins) - copied,
        'editableWrpSha256': world_proof['editableWrpSha256'],
        'editableObjectCount': world_proof['editableObjectCount'],
        'cityModelIndexSha256s': world_proof['modelIndexSha256s'],
        'verifiedWorldProofSha256': pins[WORLD_PROOF],
        'preservedTerrainAndMaterialPrefixSha256': prefix_sha,
        'newPrefixUsesVerifiedSeedRegistryHashes': {path.as_posix(): pins[path] for path in sorted(REGISTRIES)},
        'freshOutputDirectoryEmpty': True,
        'nativeCompilerRun': False,
        'oldCompilerStateNotRead': True,
    }
    if stage_proof is not None:
        details['sourceWholeWorldReadyReceiptSha256'] = expectation['readyReceiptSha256']
    if havel:
        details['verifiedSignedCityGroups'] = len(groups)
        details['verifiedSignedCityTiles'] = sorted(tiles)
    if expectation.get('format') == HAVEL26_DIAGNOSTIC:
        details['diagnosticOnly'] = True
        details['releaseApproval'] = False
    with (trial / 'recovery-ready-proof.json').open('x', encoding='utf-8') as proof:
        json.dump(details, proof, sort_keys=True, indent=2)
        proof.write('\n')
    print(f'Verified and published {len(pins):,} exact input files in {final}.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('active', 'compiler_seed', 'trial'):
        parser.add_argument(key, type=lambda value: Path(value).resolve(strict=True))
    parser.add_argument('--stage-proof', type=lambda value: Path(value).resolve(strict=True),
                        help='Bind the recovered Fischer or Havel clone to its exact whole-world ready receipt')
    args = parser.parse_args()
    try:
        finish(args.active, args.compiler_seed, args.trial, args.stage_proof)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'World compiler recovery: {error}\n')


if __name__ == '__main__':
    main()
