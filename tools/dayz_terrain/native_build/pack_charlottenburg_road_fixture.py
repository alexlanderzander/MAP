#!/usr/bin/env python3
"""Verify native Charlottenburg roads and build a local, asset-only signed fixture."""

import argparse
import json
from pathlib import Path
from shutil import copyfile
from subprocess import CalledProcessError, check_output
from tempfile import TemporaryDirectory

from package_catalog import (BuildError, checked_signing_keys, command, file_sha256, inventory,
                             read_json, require_new, verify_archive, write_json)
from stage_road_group import PREFIX


ARCHIVE = 'berlin_charlottenburg_road_fixture.pbo'


def require(value, message):
    if not value:
        raise BuildError(message)


def verify_native(build, verifier):
    ready = read_json(build / 'ready.json')
    manifest_path = build / 'src/manifest.json'
    manifest = read_json(manifest_path)
    hold_path = build / 'road-placement-holds.json'
    holds = read_json(hold_path)
    require(ready['format'] == 'berlin-charlottenburg-road-compiler-input-1'
            and ready['inputLedgerSha256'] == file_sha256(build / 'inputs.sha256')
            and ready['roadOdolVerifierSha256'] == file_sha256(verifier)
            and ready['stagedSourceManifestSha256'] == file_sha256(manifest_path)
            and ready['placementHoldManifestSha256'] == file_sha256(hold_path)
            and len(holds['blockedFromPlacementModelPaths']) == 6 and not holds['placementApprovedModelPaths'],
            'Compiler input, placement holds or native road verifier differs from readiness proof')
    require((build / 'binarize-direct.exit').is_file() and (build / 'output.sha256').is_file(),
            'Complete and verify the isolated native road compilation before packaging')
    proof = json.loads(check_output([verifier, build / 'src', build], text=True))
    require(proof['format'] == 'berlin-street-native-odol-1' and proof['status'] == 'verified_exact_native_road_models'
            and proof['compilerInputsSha256'] == ready['inputLedgerSha256']
            and proof['binarizeSha256'] == ready['binarizeSha256']
            and proof['sourceManifestSha256'] == ready['stagedSourceManifestSha256']
            and proof['terrainSha256'] == ready['terrainSha256']
            and proof['windowsCompilerExit'] == proof['protonExit'] == 0
            and proof['verifiedModelCount'] == ready['editableModels'] == 366
            and sum(row['roadwayFaces'] for row in proof['models']) == ready['roadwayTriangles'] == 107749,
            'Native road readback does not match the sealed compilation scope')
    source = {row['model']: (row['sha256'], row['dayzXYZ'], row['triangles']) for row in manifest['tiles']}
    native = {row['model']: (row['mlodSha256'], row['dayzXYZ'], row['roadwayFaces']) for row in proof['models']}
    require(len(native) == len(source) == 366 and native == source
            and all(row['modelCenter'] == [0., 0., 0.] and row['geometryFaces'] == 0 for row in proof['models']),
            'Native model identities, physical origin or Roadway counts changed')
    return proof, hold_path, ready


def make_fixture(args):
    build = args.build.resolve(strict=True)
    target = args.output.parent.resolve(strict=True) / args.output.name
    require_new(target)
    proof, hold_path, ready = verify_native(build, args.verifier)
    checked_signing_keys(args.private_key, args.public_key)
    with TemporaryDirectory(prefix='.charlottenburg-road-fixture-', dir=target.parent) as temp:
        temp = Path(temp)
        folder = temp / 'fixture'
        folder.mkdir()
        archive = folder / ARCHIVE
        signature = archive.with_name(f'{archive.name}.{args.public_key.stem.lower()}.bisign')
        package = {'archive': ARCHIVE, 'prefix': PREFIX}
        with inventory(temp / 'inventory.sqlite') as index:
            for row in proof['models']:
                filename = Path(row['model']).name
                path = build / 'output' / filename
                require(row['model'] == f'{PREFIX}/{row["name"]}.p3d'
                        and not path.is_symlink() and row['odolSha256'] == file_sha256(path),
                        f'Changed native asset before fixture packing: {filename}')
                index.execute('INSERT INTO files(archive,path,virtual,sha,size) VALUES(?,?,?,?,?)',
                              (ARCHIVE, filename, row['model'], row['odolSha256'], path.stat().st_size))
            command(args.dayzmake, 'pack', '-e', 'prefix=' + PREFIX.replace('/', '\\'), build / 'output', archive)
            command(args.dayzmake, 'sign', args.private_key, archive, signature)
            command(args.dayzmake, 'verify', args.public_key, archive, signature)
            verify_archive(args.dayzmake, archive, package, index, temp)
            require(index.execute('SELECT count(*) FROM files WHERE seen=1').fetchone()[0] == 366,
                    'Fixture package member inventory differs')
        copyfile(args.public_key, folder / args.public_key.name.lower())
        copyfile(hold_path, folder / hold_path.name)
        write_json(folder / 'physical-readback.json', proof)
        write_json(folder / 'fixture-proof.json', {'format': 'berlin-charlottenburg-signed-road-fixture-1',
                  'compilerInputsSha256': ready['inputLedgerSha256'], 'archiveSha256': file_sha256(archive),
                  'signatureSha256': file_sha256(signature), 'physicalReadbackSha256': file_sha256(folder / 'physical-readback.json'),
                  'placementHoldManifestSha256': file_sha256(folder / hold_path.name),
                  'verifiedNativeRoadModels': 366, 'exactOdolPackageMembers': 366, 'fixtureSignatureVerified': True,
                  'worldModified': False, 'placementApproval': 'pending_full_Wrp_and_grade_checks'})
        require_new(target)
        folder.rename(target)
    print(target / 'fixture-proof.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('build', 'verifier', 'output'):
        parser.add_argument(key, type=Path)
    for key in ('dayzmake', 'private-key', 'public-key'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    try:
        make_fixture(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, CalledProcessError) as error:
        parser.exit(1, f'Charlottenburg road fixture: {error}\n')


if __name__ == '__main__':
    main()
