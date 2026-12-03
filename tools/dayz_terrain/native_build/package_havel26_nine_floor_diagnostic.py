#!/usr/bin/env python3
"""Package an already verified Havel-26 diagnostic bake with its sealed city shards."""

import argparse
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import assemble
from package_catalog import BuildError, checked_file, checked_signing_keys, file_sha256, read_json, require_new, write_json


PHYSICAL_READBACK = (
    '16777216 native elevations, 1048576 material cells, 731 ordered terrain materials, '
    '300829 object IDs/transforms and 13011 indexed model paths match the source WRP'
)


def require(condition, reason):
    if not condition:
        raise BuildError(reason)


def preflight(args):
    require_new(args.output)
    stage = args.stage
    ready, combined = read_json(args.ready), read_json(args.combined)
    world_file = stage/'dependency-artifacts/verified-world.json'
    world, old_package = read_json(world_file), read_json(args.base/'package-proof.json')
    require(ready['format'] == 'berlin-havel26-nine-floors-diagnostic-compiler-input-1'
            and Path(ready['stageDirectory']) == stage and ready['diagnosticOnly'] and not ready['releaseApproval']
            and ready['verifiedCombinedCandidateProofSha256'] == file_sha256(args.combined)
            and ready['stagedWorldProofSha256'] == file_sha256(world_file)
            and world['diagnosticOnly'] and not world['releaseApproval']
            and ready['compilerInputsSha256'] == file_sha256(stage/'inputs.sha256')
            and ready['requiredModelListSha256'] == world['worldModelsSha256'] == file_sha256(stage/'world-models.txt')
            and ready['editableWrpSha256'] == combined['combinedEditableWrpSha256'] == world['editableWrpSha256']
            and ready['packageProofSha256'] == file_sha256(args.base/'package-proof.json')
            and ready['editableObjects'] == world['editableObjectCount'] == 300829
            and ready['verifiedSignedCityModels'] == combined['signedCityModels'] == 11147,
            'Wrong isolated diagnostic inputs, ancestor package, or editable WRP proof')
    model_count = old_package['native_model_count'] + combined['newCharlottenburgPlacements']
    require(model_count == 13004, 'The planned native model count changed')
    checked_signing_keys(args.private_key, args.public_key)
    key = args.public_key.name.lower()
    public_sha = file_sha256(args.public_key)
    require(public_sha == file_sha256(args.base/'release/@BerlinFull/keys'/key),
            'The selected key differs from the accepted Havel-25 release key')
    require(not args.terrain.is_symlink() and (args.terrain/'config.bin').is_file(), 'Invalid terrain asset tree')
    checked_file(args.mod)
    archives = {}
    for group in world['signedTileIndexes']:
        index_sha = group['index']['sha256']
        deps = stage/'dependency-artifacts/by-index'/index_sha
        require(file_sha256(deps/'city-model-index.json') == index_sha
                and file_sha256(deps/'proof.json') == group['signedShardProof']['sha256']
                and file_sha256(deps/key) == public_sha, 'Staged dependency proof, asset index or signing key changed')
        for name, info in group['tiles'].items():
            archive = f'berlin_city_{name}.pbo'
            require(archive not in archives, f'Repeated signed city archive: {archive}')
            checked_file(deps/archive)
            checked_file(deps/f'{archive}.{args.public_key.stem.lower()}.bisign')
            archives[archive] = info['archiveSha256']
    old_city = {name: digest for name,digest in old_package['archives_sha256'].items() if name != 'berlinfull.pbo'}
    require(len(archives) == 26 and len(world['signedTileIndexes']) == 11
            and archives == {**old_city,
                             'berlin_city_lod2_384_5810.pbo':combined['signedFloorTileSha256'],
                             'berlin_city_lod2_384_5818.pbo':combined['signedCharlottenburgTileSha256']},
            'City dependencies differ from the 24 inherited archives, exact floor replacement and Charlottenburg addition')
    print('Independent package metadata verified: 26 city PBOs in 11 groups; 13,004 custom models expected.')
    return world, archives, model_count


def package(args, world, archives, model_count):
    require(args.native_readback_log is not None, 'Supply the successful native physical readback log')
    log = checked_file(args.native_readback_log).read_text(encoding='utf-8').splitlines()
    require(PHYSICAL_READBACK in log, 'The exact combined world has no completed native physical readback')
    direct = checked_file(args.stage/'binarize-direct.log').read_text(encoding='utf-8').splitlines()
    require('Windows compiler exit: 0' in direct and 'Proton exit: 0' in direct
            and checked_file(args.stage/'binarize-direct.exit').read_bytes() == b'0\n',
            'This diagnostic package requires a clean native and Proton completion for the existing attempt')
    with TemporaryDirectory(prefix='.havel26-diagnostic-package-', dir=args.output.parent) as temp:
        target = Path(temp)/'diagnostic-output'
        target.mkdir()
        packed = target/'package'
        assemble(argparse.Namespace(build=args.stage, terrain=args.terrain, output=packed,
                                    importer=args.importer, dayzmake=args.dayzmake, private_key=args.private_key,
                                    public_key=args.public_key, mod=args.mod, confirm_native_finish=None))
        package_file = packed/'package-proof.json'
        proof = read_json(package_file)
        compiled_wrp = args.stage/'output/berlinfull.wrp'
        require(proof['archives_sha256'] == {**archives, 'berlinfull.pbo':proof['archives_sha256']['berlinfull.pbo']}
                and proof['native_model_count'] == model_count
                and proof['wrp_sha256'] == file_sha256(compiled_wrp),
                'Signed package does not preserve the exact city dependencies or baked WRP')
        write_json(target/'offline-diagnostic-package-proof.json', {
            'format': 'berlin-havel26-nine-floors-offline-diagnostic-package-1', 'diagnosticOnly': True,
            'releaseApproval': False, 'nativeGameRun': False, 'nativeCompilerLaunchedByThisTool': False,
            'previousCompilerReceiptSha256': file_sha256(args.ready),
            'verifiedCombinedCandidateProofSha256': file_sha256(args.combined),
            'nativePhysicalReadbackLogSha256': file_sha256(args.native_readback_log),
            'packageProofSha256': file_sha256(package_file), 'independentPackageReadbackSha256': file_sha256(packed/'check-bake.log'),
            'verifiedBuildingArchives': len(archives), 'verifiedSignedArchives': len(proof['archives_sha256']),
            'verifiedNativeModelCount': proof['native_model_count'], 'editableWrpSha256': world['editableWrpSha256'],
            'bakedWrpSha256': proof['wrp_sha256'], 'streetAndInfrastructureIntegrationPending': True,
        })
        require_new(args.output)
        target.rename(args.output)
    print(args.output/'offline-diagnostic-package-proof.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--preflight', action='store_true', help='Check package metadata and signing selection without writing an output')
    for field in ('stage','ready','combined','base','terrain','output','importer','dayzmake','private-key','public-key','mod'):
        parser.add_argument('--'+field, type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument('--native-readback-log', type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    try:
        world, archives, model_count = preflight(args)
        if args.preflight:
            print(args.output/'package/release/@BerlinFull')
            return
        package(args, world, archives, model_count)
    except (BuildError, KeyError, OSError, TypeError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
        parser.exit(1, f'Havel-26 diagnostic package: {error}\n')


if __name__ == '__main__':
    main()
