#!/usr/bin/env python3
"""Verify one signed floor tile and install it in a copy of the exact accepted package."""

import argparse
import csv
from pathlib import Path
import subprocess
import tempfile

from package_catalog import (BuildError, compiled_files, file_sha256, members_file, read_json,
                             require_new, verify_magic, verify_release, write_json)
from verify_city_wrp import odol_bounds, require


def verify_delta(args):
    ready = read_json(args.ready)
    tile = ready['tile'].lower()
    archive = f'berlin_city_{tile}.pbo'
    old_catalog = args.base/'catalog'
    old_manifest = read_json(old_catalog/'catalog.json')
    old_proof = read_json(args.base/'package-proof.json')
    old_sha = ready['priorSignedIndexSha256']
    old_path = old_catalog/f'city-model-index-{old_sha}.json'
    new_path = args.signed/'shard/city-model-index.json'
    new_sha = file_sha256(new_path)
    sign_proof = read_json(args.signed/'proof.json')
    old_tile, = read_json(old_path)['tiles']
    new_tile, = read_json(new_path)['tiles']
    artifact = args.signed/'verified'/archive
    preflight = args.ready.parent/'compiler-delta/repair-preflight.json'
    require(ready['format'] == 'berlin-signed-floor-delta-compiler-ready-1'
            and ready['compilerPreflightSha256'] == file_sha256(preflight),
            'Wrong floor-stage readiness or compiler preflight receipt')
    expected = read_json(preflight)['recompiledModels']
    changed_ids = ready['replacementModels'].keys()
    require(file_sha256(old_path) == old_sha and old_sha in old_manifest['city_model_indexes']
            and old_proof['catalog_sha256'] == file_sha256(old_catalog/'catalog.json')
            and old_proof['archives_sha256'][archive] == ready['priorArchiveSha256']
            and sign_proof['archivesSha256'] == {archive:file_sha256(artifact)}
            and sign_proof['cityModelIndexSha256'] == new_sha
            and sign_proof['signatureVerifiedWithFixtureKey'] is True
            and sign_proof['physicsReadbackSha256'][tile] == file_sha256(args.signed/'physics'/f'{tile}.jsonl')
            and sign_proof['verifiedNativeModelCount'] == 1107 and sign_proof['exactPboMembersVerified'] == 1108
            and old_tile['package'] == new_tile['package'] and old_tile['tile'] == new_tile['tile'] == tile
            and ready['priorConfigSourceSha256'] == old_tile['configSourceSha256'] == new_tile['configSourceSha256']
            and old_tile['configSha256'] == new_tile['configSha256'],
            'Wrong signed delta ancestry, archive, or configuration')
    chain = new_tile['nativeRepair']
    require(chain.get('baselineRepairBatchSha256') == ready['priorCompilerBatchSha256']
            and chain['repairInputsSha256'] == ready['compilerDeltaInputsSha256']
            and chain['reusedModels'] == ready['untouchedModelsAndNativeOutputs']
            and sorted(chain['recompiledModels']) == sorted(expected), 'Native compiler lineage differs from the floor stage')
    prior = {row['cityGmlId']:row for row in old_tile['models']}
    revised = {row['cityGmlId']:row for row in new_tile['models']}
    require(prior.keys() == revised.keys() and len(prior) == len(revised) == 1107,
            'Shard changed city identities')
    changed_paths = {}
    for uid, future in revised.items():
        previous = prior[uid]
        if uid not in changed_ids:
            require(previous == future, f'Unrelated model or native payload changed: {uid}')
            continue
        leaf = Path(future['path']).name
        require(future.keys() == previous.keys() and all(previous[key]==future[key] for key in ('path','className'))
                and future['mlodSha256'] == expected[leaf] != previous['mlodSha256']
                and future['odolSha256'] != previous['odolSha256'], f'Expected measured floor ODOL: {uid}')
        changed_paths[future['path']] = [previous['odolSha256'],future['odolSha256']]
    require(len(changed_paths) == len(expected) == len(changed_ids) == 9, 'Floor shard did not replace exactly nine native payloads')
    return archive, artifact, old_manifest, old_proof, old_sha, new_sha, new_path, new_tile, changed_paths


def verify_placement_centres(tool, earlier, revised, changed, cache):
    cache.mkdir()
    measured = {}
    for path, pair in changed.items():
        leaf = Path(path).name
        bounds = []
        for side, archive, expected_sha in zip(('previous', 'replacement'), (earlier, revised), pair, strict=True):
            target = cache / f'{side}-{leaf}'
            subprocess.run([tool, 'cat', archive, leaf, target], stdout=subprocess.DEVNULL, check=True)
            require(file_sha256(target) == expected_sha, f'Signed source model differs from its manifest: {path}')
            bounds.append(odol_bounds(target))
        require(bounds[0] == bounds[1], f'The native model centre or limits moved at the fixed WRP position: {path}')
        measured[path] = list(bounds[0][2])
    return measured


def reflink(source, target):
    subprocess.run(['cp', '-a', '--reflink=always', '--', source, target], check=True)


def stage(args):
    require_new(args.output)
    archive, artifact, manifest, old_proof, old_sha, new_sha, new_path, tile, changed = verify_delta(args)
    with tempfile.TemporaryDirectory(prefix='.floor-release-', dir=args.output.parent) as temp:
        earlier_archive = args.base / 'release/@BerlinFull/addons' / archive
        require(file_sha256(earlier_archive) == old_proof['archives_sha256'][archive], 'The accepted archive changed')
        centres = verify_placement_centres(args.dayzmake, earlier_archive, artifact, changed, Path(temp) / 'centre-readback')
        workspace = Path(temp)/'package'
        workspace.mkdir()
        base_catalog = args.base/'catalog'
        catalog = workspace/'catalog'
        reflink(base_catalog, catalog)
        release = workspace/'release'
        reflink(args.base/'release', release)
        addon = release/'@BerlinFull'
        addons, keys = addon/'addons', addon/'keys'
        public, = keys.glob('*.bikey')
        require(file_sha256(public) == file_sha256(args.signed/public.name), 'Floor tile uses a different signing key')
        new_index = catalog/f'city-model-index-{new_sha}.json'
        reflink(new_path, new_index)
        (catalog/f'city-model-index-{old_sha}.json').unlink()
        manifest['city_model_indexes'] = sorted(new_sha if sha==old_sha else sha for sha in manifest['city_model_indexes'])
        target = members_file(catalog,archive)
        target.unlink()
        compiled = args.signed/'shard/compiled'/tile['package']['source']
        with target.open('x', encoding='utf-8', newline='\n') as stream:
            writer=csv.writer(stream,delimiter='\t',lineterminator='\n')
            for path, file in compiled_files(compiled):
                size=file.stat().st_size
                with file.open('rb') as leaf:
                    verify_magic(leaf,path,size)
                writer.writerow((path,file_sha256(file),size))
        package, = [pkg for pkg in manifest['packages'] if pkg['archive']==archive]
        package['files_sha256'] = file_sha256(target)
        (catalog/'catalog.json').unlink()
        write_json(catalog/'catalog.json',manifest)
        signature = f'{archive}.{public.stem}.bisign'
        for name in (archive, signature):
            (addons/name).unlink()
            reflink(artifact.parent/name, addons/name)
        verified = verify_release(catalog, addon, args.dayzmake)
        require(verified['archives_sha256'] == {**old_proof['archives_sha256'],archive:file_sha256(artifact)}
                and all(verified[key] == old_proof[key] for key in ('wrp_sha256','native_model_count')),
                'Isolated release changed a different archive, terrain, or model membership')
        write_json(workspace/'package-proof.json',verified)
        write_json(workspace/'replacement-proof.json',{
            'format':'berlin-havel25-floor-replacement-package-1', 'basePackageProofSha256':file_sha256(args.base/'package-proof.json'),
            'readinessSha256':file_sha256(args.ready), 'newSignedTileProofSha256':file_sha256(args.signed/'proof.json'),
            'replacementArchive':archive, 'replacementArchiveSha256':file_sha256(artifact),
            'retainedArchiveCount':len(verified['archives_sha256'])-1, 'unchangedWrpSha256':verified['wrp_sha256'],
            'unchangedModelCount':verified['native_model_count']-len(changed), 'replacedModels':changed,
            'unchangedNativeCentres': centres,
            'nativeGameRun':False, 'resultPackageProofSha256':file_sha256(workspace/'package-proof.json'),
        })
        require_new(args.output)
        workspace.rename(args.output)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('ready','base','signed','dayzmake','output'):
        parser.add_argument('--'+name, type=Path, required=True)
    try:
        stage(parser.parse_args())
    except (BuildError, KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Stage the signed Havel-25 floor replacement: {error}\n')


if __name__=='__main__':
    main()
