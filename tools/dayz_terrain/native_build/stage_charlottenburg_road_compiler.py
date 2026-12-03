#!/usr/bin/env python3
"""Stage the 366 frozen Charlottenburg MLODs and preserve their placement holds."""

import argparse
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs
from city_shards import check_magic, digest
from package_catalog import BuildError, read_json, require_new, write_json
from stage_road_group import PREFIX, stage


ROAD_TILE = re.compile(r'berlin_road_(carriageway|cycleway|sidewalk)_([0-9]{4})_([0-9]{4})')
PROOF = Path(__file__).parent.parent / 'native_roads/proofs/berlin-charlottenburg-editable-road-source.json'


def require(value, message):
    if not value:
        raise BuildError(message)


def partition(editable, readback, scratch):
    manifest_file = editable / 'manifest.json'
    manifest = read_json(manifest_file)
    require(digest(manifest_file) == readback['exportManifestSha256']
            and digest(editable / 'placements.tsv') == readback['placementManifestSha256']
            and manifest['sourceManifestSha256'] == readback['sourceSurveySha256']
            and manifest['terrainSha256'] == readback['terrainSha256'], 'Editable exports differ from physical readback')
    models, counts, blocks = {}, {}, {}
    for row in manifest['tiles']:
        name = row['name']
        match = ROAD_TILE.fullmatch(name)
        require(match and name not in models and row['kind'] == match[1]
                and row['file'] == f'models/{name}.p3d' and row['model'] == f'{PREFIX}/{name}.p3d',
                f'Unexpected road identity: {name}')
        block = f'r{int(match[2]) // 10:04}-c{int(match[3]) // 10:04}'
        blocks.setdefault(block, []).append(row)
        counts[row['kind']] = counts.get(row['kind'], 0) + 1
        models[name] = row
    filenames = {f'{name}.p3d' for name in models}
    require(len(models) == 366 == len(manifest['tiles']) and counts == readback['editableMlodCountByLayer']
            and sum(row['triangles'] for row in models.values()) == 107749
            and {path.name for path in (editable / 'models').iterdir()} == filenames, 'Wrong full-window model membership')
    for block, rows in blocks.items():
        folder = scratch / block
        (folder / 'models').mkdir(parents=True)
        write_json(folder / 'manifest.json', {**manifest, 'tiles': rows})
        for row in rows:
            path = editable / row['file']
            check_magic(path, b'MLOD')
            require(not path.is_symlink() and digest(path) == row['sha256'], f'Changed editable model: {path}')
            # Both paths are read-only inputs. Stage_road_group writes private copies.
            os.link(path, folder / row['file'])
    return models, blocks


def seal_stage(build, seed, editable, readback, readback_path, verifier, models, blocks, block_root):
    manifest_file = build / 'src/manifest.json'
    manifest = read_json(manifest_file)
    by_name = {row['name']: row for row in manifest['tiles']}
    require(by_name.keys() == models.keys() and len(by_name) == len(manifest['tiles']), 'Combined staged road membership differs')
    expected_blocks = {name: key for key, rows in blocks.items() for name in (row['name'] for row in rows)}
    original_source_sha = readback['sourceSurveySha256']
    recorded = read_json(build / 'road-cohort-sources.json')
    require(recorded == {key: digest(block_root / key / 'manifest.json') for key in blocks}, 'Staged block receipts differ')
    drives = build / 'compat/pfx/dosdevices'
    for letter, target in (('p:', build / 'project'), ('z:', build)):
        link = drives / letter
        require(not link.exists() or link.is_symlink(), f'Unexpected Wine mount: {link}')
        link.unlink(missing_ok=True)
        link.symlink_to(target)
    registry = build / 'compat/pfx/system.reg'
    require(not registry.samefile(seed / 'compat/pfx/system.reg') and digest(registry) == digest(seed / 'compat/pfx/system.reg'),
            'Compiler registry is not a private exact copy')
    inputs = compiler_inputs(build)
    for uid, row in by_name.items():
        expected = models[uid]
        require(row == {**expected, 'sourceBlock': expected_blocks[uid], 'sourceMeshSha256': original_source_sha},
                f'Changed staged road row: {uid}')
        project = Path('project') / row['model']
        source = Path('src') / row['file']
        require(inputs.get(project) == row['sha256'] == digest(build / project) == digest(build / source)
                and not (build / project).samefile(build / source)
                and not (build / source).samefile(editable / row['file']), f'Road bytes or private copies differ: {uid}')
        inputs[source] = row['sha256']
    provenance = build / 'block-manifests'
    provenance.mkdir()
    for key in sorted(blocks):
        path = provenance / f'{key}.json'
        path.write_bytes((block_root / key / 'manifest.json').read_bytes())
        require(digest(path) == recorded[key], f'Copied block receipt differs: {key}')
        inputs[path.relative_to(build)] = recorded[key]
    holds = [models[name]['model'] for name in readback['holds']['sidewalkModelIdsWithPositiveAreaInHeldFeature']]
    require(len(holds) == len(set(holds)) == 6 and all(models[Path(name).stem]['kind'] == 'sidewalk' for name in holds),
            'Missing six explicit placement exclusions')
    placement = build / 'road-placement-holds.json'
    write_json(placement, {'format': 'berlin-charlottenburg-road-placement-holds-1', 'terrainSha256': manifest['terrainSha256'],
              'sourceReadbackSha256': digest(readback_path), 'compilerIncludesExactSourceAssets': True,
              'placementApproval': 'pending_full_Wrp_and_grade_checks', 'placementApprovedModelPaths': [],
              'blockedFromPlacementModelPaths': sorted(holds), 'sourceHolds': readback['holds'],
              'withheldCarriagewayPhysicalReadback': readback['withheldCarriagewayPhysicalReadback']})
    inputs[placement.relative_to(build)] = digest(placement)
    amended = build / '.inputs.new'
    with amended.open('x') as pin:
        for path, checksum in sorted(inputs.items()):
            require(checksum == digest(build / path), f'Staged input changed before sealing: {path}')
            pin.write(f'{checksum}  {build / path}\n')
    amended.replace(build / 'inputs.sha256')
    require(not any((build / 'output').iterdir()) and not list(build.glob('binarize-*')), 'Compiler stage contains prior results')
    result = {'format': 'berlin-charlottenburg-road-compiler-input-1', 'blockCounts': {key: len(rows) for key, rows in sorted(blocks.items())},
              'editableModels': len(models), 'roadwayTriangles': 107749, 'exactMlodBytesInBothCopies': True,
              'terrainSha256': readback['terrainSha256'], 'sourceReadbackSha256': digest(readback_path),
              'inputLedgerSha256': digest(build / 'inputs.sha256'), 'pinnedFiles': len(inputs),
              'stagedSourceManifestSha256': digest(manifest_file), 'placementHoldManifestSha256': digest(placement),
              'binarizeSha256': digest(build / 'Binarize/binarize.exe'), 'roadOdolVerifierSha256': digest(verifier),
              'privateProtonRegistrySha256': digest(registry), 'outputEmpty': True,
              'binarizeRan': False, 'nativePackageBuilt': False, 'nativeWorldModified': False}
    write_json(build / 'ready.json', result)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ('seed', 'editable', 'verifier', 'output'):
        cli.add_argument(key, type=Path)
    cli.add_argument('--readback', type=Path, default=PROOF)
    args = cli.parse_args()
    try:
        build = args.output.parent.resolve(strict=True) / args.output.name
        require_new(build)
        editable = args.editable.resolve(strict=True)
        readback = read_json(args.readback)
        require(readback['format'] == 'berlin-charlottenburg-editable-road-source-readback-1'
                and not readback['worldModified'] and not readback['nativePackageBuilt'], 'Invalid editable road readback')
        with TemporaryDirectory(prefix='.charlottenburg-road-blocks-', dir=build.parent) as temp:
            scratch = Path(temp)
            models, blocks = partition(editable, readback, scratch)
            require(stage(args.seed, build, [scratch / key for key in blocks]) == len(models), 'Incomplete road staging')
            seal_stage(build, args.seed, editable, readback, args.readback, args.verifier, models, blocks, scratch)
        print(build / 'ready.json')
    except (BuildError, ValueError, KeyError, TypeError, OSError) as error:
        cli.exit(1, f'Charlottenburg road compiler input: {error}\n')


if __name__ == '__main__':
    main()
