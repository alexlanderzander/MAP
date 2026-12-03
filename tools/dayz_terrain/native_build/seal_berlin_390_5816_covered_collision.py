#!/usr/bin/env python3
"""Prove and remove the covered zero-width source prism in LoD2_390_5816."""

import argparse
import hashlib
import json
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile


TILE = 'LoD2_390_5816'
BUILDING = 'DEBE02YY400000Hw'
MODEL = 'berlin_debe02yy400000hw'
REMOVAL = 12
COVER = 19
SOURCE = '5a543dac968215c23a2891935299b26de96a5a2899da441b2b5bbae00d5bd09b'
STATE = 'd18d11af3b33544124a193557ce5d903402370b4693049b20c20569cf2de0f61'
EXPORTER = 'de0bfae6a59df9365b0ab70bb56f2d3b96dd1c0f9673e290d491db081a4370de'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(value).hexdigest()


def compact(value):
    return json.dumps(value, separators=(',', ':'), ensure_ascii=False).encode()


def side(a, b, point):
    return (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0])


def edges(ring):
    return zip(ring, ring[1:] + ring[:1])


def binary32(value):
    return Fraction(struct.unpack('<f', struct.pack('<f', float(value)))[0])


def proves_cover(model, coordinate):
    components = model['collisionComponents']
    limits = model['collisionLimits']
    removed, cover = [
        [tuple(map(coordinate, vertex)) for vertex in components[index]]
        for index in (REMOVAL, COVER)
    ]
    height, cover_height = [list(map(coordinate, limits[index])) for index in (REMOVAL, COVER)]
    require(len(removed) == len(set(removed)) == 3, 'Expected exactly three distinct points')
    start, middle, end = sorted(removed)
    determinant = side(start, end, middle)
    require(determinant == 0, 'Removing a nonzero-area collision polygon would alter geometry')
    require(height == cover_height and height[0] < height[1], 'Collision heights differ')
    turns = [side(cover[i - 1], a, b) for i, (a, b) in enumerate(edges(cover))]
    require(len(turns) >= 3 and all(turns), 'Expected a strictly convex cover')
    sign = 1 if turns[0] > 0 else -1
    require(all(sign * turn > 0 for turn in turns), 'Cover winding is inconsistent')
    require(all(sign * side(a, b, p) >= 0 for a, b in edges(cover) for p in cover),
            'Cover polygon does not equal its convex half-plane intersection')
    minima = [min(sign * side(a, b, p) for p in (start, end)) for a, b in edges(cover)]
    require(all(value >= 0 for value in minima), 'The cover misses part of the removed solid')
    return {
        'removedPoints': [list(map(str, point)) for point in removed],
        'coverPoints': [list(map(str, point)) for point in cover],
        'removedDeterminant': str(determinant),
        'heightInterval': list(map(str, height)),
        'coverEdgeMinimumDeterminants': list(map(str, minima)),
    }


def file_digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def run(tool, *args, status=0):
    proc = subprocess.run([tool, *args], capture_output=True, text=True, check=False)
    require(proc.returncode == status,
            f'{args[0]} returned {proc.returncode}, expected {status}: {proc.stderr.strip()}')
    return json.loads(proc.stdout) if proc.stdout else None


def focused_check(writer, scratch, doc, old_model, new_model):
    rejected, repaired = [scratch / f'focused-{kind}.json' for kind in ('before', 'after')]
    for path, model in ((rejected, old_model), (repaired, new_model)):
        path.write_bytes(compact({**doc, 'buildings': [model]}))
    old_audit = run(writer, 'audit', rejected, status=1)
    new_audit = run(writer, 'audit', repaired)
    require(old_audit['requested'] == 1 and old_audit['valid'] == 0
            and len(old_audit['invalid']) == 1
            and old_audit['invalid'][0]['cityGmlId'] == BUILDING
            and old_audit['invalid'][0]['error'].startswith(f'Collision component {REMOVAL}:'),
            'Focused original did not reproduce the pinned failure')
    require(new_audit['requested'] == new_audit['valid'] == 1 and not new_audit['invalid'],
            'Repaired source failed focused Rust audit')
    first, repeat = [scratch / name for name in ('rendered-mlod', 'repeat-mlod')]
    run(writer, 'export', repaired, first)
    run(writer, 'export', repaired, repeat)
    manifest = json.loads((first / 'manifest.json').read_bytes())
    model, = manifest['buildings']
    require(model['name'] == MODEL and model['cityGmlId'] == BUILDING,
            'Rust exported a different model')
    p3d, second_p3d = [directory / model['file'] for directory in (first, repeat)]
    comparison = run(writer, 'compare', p3d, second_p3d)
    require(comparison['equalCoreMlodGeometry'] and comparison['nativeValidationPending']
            and comparison['direct'] == comparison['blender'] == model['lods'],
            'Readback LODs differ from the directly exported manifest')
    checksum = file_digest(p3d)
    require(checksum == file_digest(second_p3d) == model['sha256'], 'Repeated exports differ')
    return {
        'originalAudit': old_audit,
        'repairedAudit': new_audit,
        'authoredComponents': len(new_model['collisionComponents']),
        'nativeSourceComponents': model['collisionComponents'],
        'mlodSha256': checksum,
        'repeatedExportByteIdentical': True,
        'readbackLods': model['lods'],
        'nativeValidationPending': comparison['nativeValidationPending'],
    }


def seal(source, writer, scratch):
    raw = (source / 'geometry.json').read_bytes()
    state_bytes = (source / 'tile-state.json').read_bytes()
    require(digest(raw) == SOURCE and digest(state_bytes) == STATE, 'Source checkpoint differs')
    require(file_digest(writer) == EXPORTER, 'Expected the unchanged frozen Rust exporter')
    state = json.loads(state_bytes)
    require(state['tile']['tile'] == TILE, 'Unexpected tile name')
    source_hashes = dict(state['sha256'])
    doc = json.loads(raw)
    model, = [building for building in doc['buildings'] if building['cityGmlId'] == BUILDING]
    require(model['name'] == MODEL, 'Unexpected model name')
    row = compact(model)
    require(raw.count(row) == 1, 'Expected the exact model row once in the checkpoint')
    # Parse the original number lexemes without round-tripping through binary64.
    exact = json.loads(row, parse_float=Decimal)
    coverage = {label: proves_cover(exact, converter)
                for label, converter in (('authoredDecimal', Fraction), ('nativeFloat32', binary32))}
    new_model = dict(model)
    for key in ('collisionComponents', 'collisionLimits'):
        new_model[key] = model[key][:REMOVAL] + model[key][REMOVAL + 1:]
        exact[key].pop(REMOVAL)
    replacement = compact(new_model)
    require(json.loads(replacement, parse_float=Decimal) == exact, 'Source numbers changed')
    corrected = raw.replace(row, replacement, 1)
    candidate_tile = scratch / TILE
    candidate_tile.mkdir()
    for filename, expected in source_hashes.items():
        require(file_digest(source / filename) == expected, f'Checkpoint mismatch for {filename}')
        if filename != 'geometry.json':
            shutil.copyfile(source / filename, candidate_tile / filename)
    (candidate_tile / 'geometry.json').write_bytes(corrected)
    state['sha256']['geometry.json'] = digest(corrected)
    new_state_bytes = compact(state) + b'\n'
    (candidate_tile / 'tile-state.json').write_bytes(new_state_bytes)
    proof = {
        'format': 'berlin-390-5816-covered-collision-source-proof-1',
        'tile': TILE,
        'cityGmlId': BUILDING,
        'model': MODEL,
        'indicesZeroBased': True,
        'removedSourceComponent': REMOVAL,
        'coverSourceComponent': COVER,
        'sourceTileStateSha256': STATE,
        'candidateTileStateSha256': digest(new_state_bytes),
        'sourceFilesSha256': source_hashes,
        'candidateFilesSha256': state['sha256'],
        'checkpointBuildings': len(doc['buildings']),
        'checkpointOtherRowsBytePreserved': len(doc['buildings']) - 1,
        'closedCollisionUnionUnchanged': True,
        'nativeSourceExporterSha256': EXPORTER,
        **coverage,
        'focusedRust': focused_check(writer, scratch, doc, model, new_model),
    }
    (scratch / 'covered-collision-proof.json').write_text(json.dumps(proof, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-tile', type=Path, required=True)
    parser.add_argument('--exporter', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    require(not output.exists(), 'Output already exists')
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=f'.{output.name}-') as temp:
        staged = Path(temp) / 'candidate'
        staged.mkdir()
        seal(args.source_tile.resolve(), args.exporter.resolve(), staged)
        staged.rename(output)
    print(output / 'covered-collision-proof.json')


if __name__ == '__main__':
    main()
