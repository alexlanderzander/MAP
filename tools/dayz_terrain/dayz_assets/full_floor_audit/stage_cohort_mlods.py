#!/usr/bin/env python3
"""Stage one proven source cohort for the native city compiler."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from stage_source_cohort import MODEL_KEYS, canonical, index, read, require, save, sha

NATIVE_BUILD = Path(__file__).resolve().parents[2] / 'native_build'
sys.path.insert(0, str(NATIVE_BUILD))
from stage_city_batch import reflink_file, stage as build_inputs


def same_inode(left, right):
    a, b = left.stat(), right.stat()
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def interiors_match(actual, source):
    if actual == source:
        return True
    if actual.keys() != source.keys() or 'entrance' not in actual:
        return False
    if any(actual[key] != source[key] for key in actual.keys() - {'entrance'}):
        return False
    left, right = actual['entrance'], source['entrance']
    return left.keys() == right.keys() and all(
        left[key] == right[key] or (
            key in ('localXYZ', 'inwardXY') and len(left[key]) == len(right[key]) and
            all(abs(a - b) <= 2 * max(math.ulp(a), math.ulp(b)) for a, b in zip(left[key], right[key], strict=True))
        ) for key in left)


def tsv_by_id(path, field):
    with path.open(newline='') as stream:
        return index(list(csv.DictReader(stream, delimiter='\t')), field)


def geometry_inputs(args, proof, root):
    tile = proof['tile']
    geometry = args.source / 'geometry' / tile
    originals = args.baseline
    approved = args.source / 'replacement-only-geometry.json'
    unchanged = args.source / 'unchanged-mlods.tsv'
    ledger_path = originals / 'mlod-tile-state.json'
    manifest_path = originals / 'manifest.json'
    stock = args.source / 'candidate-stock-plan'
    pinned = {geometry / name: value for name, value in proof['derivedInputsSha256'].items()}
    pinned.update({geometry / 'tile-state.json': proof['derivedTileStateSha256'],
                   approved: proof['replacementOnlyGeometrySha256'], unchanged: proof['unchangedMlodLedgerSha256'],
                   ledger_path: proof['baselineMlodLedgerSha256'], manifest_path: proof['baselineMlodManifestSha256']})
    pinned.update({stock / name: value for name, value in proof['stockProxyCompatibility']['unchangedFilesSha256'].items()})
    for path, digest in pinned.items():
        require(path.is_file() and sha(path) == digest, f'changed pinned source: {path}')
    models = index(read(geometry / 'geometry.json')['buildings'], 'cityGmlId')
    places = index(read(geometry / 'placements.json')['buildings'], 'id')
    transforms = tsv_by_id(stock / 'models.tsv', 'id')
    ledger, manifest = read(ledger_path), read(manifest_path)
    old = index(manifest['buildings'], 'cityGmlId')
    reuse = tsv_by_id(unchanged, 'cityGmlId')
    overlay = index(read(approved)['buildings'], 'cityGmlId')
    approvals = index(proof['positiveReplacements'], 'cityGmlId')
    require(models.keys() == places.keys() == transforms.keys() == old.keys() and
            (reuse.keys() | overlay.keys()) == models.keys() and not (reuse.keys() & overlay.keys()) and
            overlay.keys() == approvals.keys() and len(models) == proof['baselineModels'] == ledger['models'] and
            len(reuse) == proof['unchangedModels'] and len(overlay) == proof['approvedReplacementModels'] and
            all(overlay[uid] == models[uid] for uid in overlay), 'source identity sets drifted')

    delta = root / 'replacement-mlods'
    subprocess.run([args.exporter, 'export', approved, delta], check=True)
    changed_manifest = read(delta / 'manifest.json')
    new = index(changed_manifest['buildings'], 'cityGmlId')
    require(new.keys() == overlay.keys() and changed_manifest['sourceGeometrySha256'] == sha(approved) and
            all(changed_manifest[k] == manifest[k] for k in changed_manifest.keys() - {'sourceGeometrySha256', 'buildings'}),
            'delta export does not match the twelve approved geometries')

    merged = root / 'mlods' / tile
    (merged / 'models').mkdir(parents=True)
    selected, reference, hashes = {}, {}, {}
    for uid, source in models.items():
        old_model, place, transform = old[uid], places[uid], transforms[uid]
        row = new.get(uid, old_model)
        require(all(row[k] == old_model[k] == source[k] for k in MODEL_KEYS) and
                row['file'] == old_model['file'] == f"models/{row['name']}.p3d" and
                canonical(place['model']) == canonical(transform['model']) == canonical(row['nativeModelPath']) and
                [float(transform[axis]) for axis in ('x', 'y', 'z')] == place['dayzXYZ'] == row['dayzXYZ'] and
                interiors_match(row['interior'], source['interior']), f'MLOD identity, transform or interior changed: {uid}')
        if uid in reuse:
            record = reuse[uid]
            require(record['relativeBaseFile'] == row['file'] and record['sha256'] == row['sha256'] == ledger['files'][row['file']],
                    f'base MLOD receipt mismatch: {uid}')
            origin = originals / row['file']
        else:
            record = approvals[uid]
            require(record['baseMlodFile'] == row['file'] and record['baseMlodSha256'] == old_model['sha256'] != row['sha256'],
                    f'changed MLOD does not belong to its approved baseline: {uid}')
            origin = delta / row['file']
        target = reflink_file(origin, merged / row['file'])
        require(not same_inode(origin, target) and sha(target) == row['sha256'], f'MLOD reflink bytes changed: {uid}')
        selected[uid], reference[uid], hashes[row['file']] = row, origin, row['sha256']
    require(len(hashes) == len(models), 'duplicate output model path')
    for name in ('cfgVehicles-city.hpp', 'template-names.csv', 'terrain-builder-pilot.txt'):
        target = reflink_file(originals / name, merged / name)
        require(sha(target) == ledger['files'][name], f'baseline static model metadata changed: {name}')
        hashes[name] = ledger['files'][name]
    save(merged / 'manifest.json', {**manifest, 'sourceGeometrySha256': proof['derivedInputsSha256']['geometry.json'],
                                    'buildings': list(selected.values())})
    hashes['manifest.json'] = sha(merged / 'manifest.json')
    save(merged / 'mlod-tile-state.json', {**ledger, 'files': hashes, 'inputFiles': proof['derivedInputsSha256'],
                                          'sourceCheckpointSha256': proof['derivedTileStateSha256']})
    return merged, selected, reference


def compiler_inputs(args, root, tile, merged):
    stage = root / 'compiler-input'
    count, tile_count, empty = build_inputs(root / 'mlods', args.compiler_seed, stage, [tile], reflink=True)
    require(tile_count == 1 and empty == 0 and not any((stage / 'output').iterdir()), 'expected one untouched compile-output folder')
    published = args.output / 'compiler-input'
    batch = read(stage / 'batch.json')
    require(batch['tiles'][0]['exports'] == [str(merged / 'manifest.json')], 'compiler references unexpected MLOD manifest')
    batch['tiles'][0]['exports'] = [str(args.output / merged.relative_to(root) / 'manifest.json')]
    (stage / 'batch.json').unlink()
    save(stage / 'batch.json', batch)
    pins = {}
    receipt = stage / 'inputs.sha256'
    for line in receipt.read_text().splitlines():
        digest, model = line.split('  ', 1)
        absolute = Path(model)
        relative = absolute.relative_to(stage)
        require(relative not in pins and sha(absolute) == digest, f'bad compiler input: {relative}')
        pins[relative] = digest
    seed_compiler = {file.relative_to(args.compiler_seed): sha(file)
                     for file in (args.compiler_seed / 'Binarize').rglob('*') if file.is_file()}
    require({file: value for file, value in pins.items() if file.parts[0] == 'Binarize'} == seed_compiler and
            all(not same_inode(args.compiler_seed / file, stage / file) for file in seed_compiler),
            'compiler dependency is missing, changed or shares inodes with seed')
    with receipt.open('w') as stream:
        for file, value in sorted(pins.items()):
            stream.write(f'{value}  {published / file}\n')
    devices = stage / 'compat/pfx/dosdevices'
    for name, location in (('p:', published / 'project'), ('z:', published)):
        mount = devices / name
        require(not mount.exists() or mount.is_symlink(), f'unexpected compiler Windows drive content: {mount}')
        mount.unlink(missing_ok=True)
        mount.symlink_to(location)
    require(not same_inode(args.compiler_seed / 'compat/pfx/system.reg', stage / 'compat/pfx/system.reg'),
            'Proton prefix registry shares an inode with seed')
    return stage, pins, count


def reread_compiler_models(args, root, compiler, export, chosen, reference, pinned):
    results = root / 'compiler-model-readback.tsv'
    directory = compiler / 'project/riffy/berlinfull/models/city' / export.name.lower()
    require({file.name for file in directory.glob('*.p3d')} == {Path(row['file']).name for row in chosen.values()},
            'staged directory contains missing or extra models')
    with results.open('x') as stream:
        writer = csv.writer(stream, delimiter='\t', lineterminator='\n')
        writer.writerow(['cityGmlId', 'modelPath', 'x', 'y', 'z', 'sha256', 'decodedLodStatisticsSha256'])
        for uid, row in chosen.items():
            source = reference[uid]
            model = directory / Path(row['file']).name
            require(not model.is_symlink() and not same_inode(source, model) and not same_inode(export / row['file'], model) and
                    pinned[model.relative_to(compiler)] == row['sha256'] == sha(model), f'staged P3D bytes changed: {uid}')
            decoded = subprocess.run([args.exporter, 'compare', source, model], check=True, text=True, capture_output=True)
            result = json.loads(decoded.stdout)
            require(result['equalCoreMlodGeometry'] and result['direct'] == result['blender'] == row['lods'],
                    f'staged physical MLOD LOD statistics differ: {uid}')
            lod_sha = hashlib.sha256(json.dumps(result['direct'], sort_keys=True).encode()).hexdigest()
            writer.writerow([uid, row['nativeModelPath'], *row['dayzXYZ'], row['sha256'], lod_sha])
    return sha(results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('source', 'baseline', 'compiler-seed', 'exporter', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--source-proof-sha256', required=True)
    args = parser.parse_args()
    args.output = args.output.resolve()
    require(not args.output.exists(), 'new compiler input destination already exists')
    require(sha(args.source / 'proof.json') == args.source_proof_sha256, 'source cohort proof changed')
    proof = read(args.source / 'proof.json')
    with TemporaryDirectory(prefix='.unsealed-native-cohort-', dir=args.output.parent) as temp:
        root = Path(temp) / args.output.name
        root.mkdir()
        export, chosen, reference = geometry_inputs(args, proof, root)
        compiler, pinned, count = compiler_inputs(args, root, proof['tile'], export)
        require(count == len(chosen), 'compiler model count differs from sealed editable export')
        physical_sha = reread_compiler_models(args, root, compiler, export, chosen, reference, pinned)
        result = {'format': 'berlin-audited-city-compiler-ready-1', 'tile': proof['tile'],
                  'sourceCohortProofSha256': args.source_proof_sha256, 'editedModels': proof['approvedReplacementModels'],
                  'unchangedModels': proof['unchangedModels'], 'compilerModelCount': count, 'compilerInputFileCount': len(pinned),
                  'verifiedPhysicalMlodFiles': count, 'verifiedTransformRows': count, 'allIndependentReflinks': True,
                  'editableWorldSha256': proof['editableWrpSha256'], 'stockProxyCompatibility': proof['stockProxyCompatibility'],
                  'completeGeometrySha256': proof['derivedInputsSha256']['geometry.json'],
                  'baselineMlodLedgerSha256': proof['baselineMlodLedgerSha256'], 'baselineMlodManifestSha256': proof['baselineMlodManifestSha256'],
                  'combinedMlodLedgerSha256': sha(export / 'mlod-tile-state.json'), 'combinedMlodManifestSha256': sha(export / 'manifest.json'),
                  'deltaMlodManifestSha256': sha(root / 'replacement-mlods/manifest.json'), 'expectedNativePackageMembers': count + 1,
                  'compilerInputsSha256': sha(compiler / 'inputs.sha256'), 'compilerBatchSha256': sha(compiler / 'batch.json'),
                  'protonRegistrySha256': sha(compiler / 'compat/pfx/system.reg'), 'physicalReadbackSha256': physical_sha,
                  'compilerSeedBinaries': {str(file): value for file, value in pinned.items() if file.parts[0] == 'Binarize'},
                  'stageToolsSha256': {'cohort': sha(Path(__file__)), 'batch': sha(NATIVE_BUILD / 'stage_city_batch.py'),
                                       'mlodExporter': sha(args.exporter)},
                  'compilerOutputEmpty': not any((compiler / 'output').iterdir()), 'nativeCompilerWasRun': False,
                  'expectedNativeArchive': f"berlin_city_{proof['tile'].lower()}.pbo"}
        save(root / 'compiler-ready-proof.json', result)
        require(not args.output.exists(), 'compiler input destination appeared during staging')
        root.rename(args.output)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
