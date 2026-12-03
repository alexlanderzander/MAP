"""Merge only representably identical adjacent convex collision prisms."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import struct

import shapely
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient

from expand import digest, read_json, sha_file, write_json
from native_ground import NativeGround
from sweep import verify_pair


def as_f32(value):
    return struct.unpack('f', struct.pack('f', value))[0]


def native_winding(ring):
    for i, a in enumerate(ring):
        b = ring[(i+1) % len(ring)]
        c = ring[(i+2) % len(ring)]
        if (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0]) <= 1e-10:
            return False
    return True


def exact_merge(rings):
    parts = [Polygon([(as_f32(x), as_f32(z)) for x, z in ring]) for ring in rings]
    if any(not part.is_valid or not native_winding(list(part.exterior.coords)[:-1]) for part in parts):
        return rings
    original_union = shapely.union_all(parts)
    while True:
        index = shapely.STRtree(parts)
        consumed, merged = set(), []
        for i, first in enumerate(parts):
            if i in consumed:
                continue
            for j in sorted(map(int, index.query(first, predicate='touches'))):
                if j <= i or j in consumed or first.intersection(parts[j]).length == 0:
                    continue
                second = parts[j]
                joined = first.union(second)
                if joined.geom_type != 'Polygon' or joined.interiors or not joined.equals(joined.convex_hull):
                    continue
                outline = orient(joined.convex_hull, sign=1)
                points = list(outline.exterior.coords)[:-1]
                if len(points) > 64 or not native_winding(points):
                    continue
                if not set(points) <= set(first.exterior.coords) | set(second.exterior.coords):
                    continue
                consumed.update((i, j))
                merged.append(outline)
                break
        if not merged:
            break
        parts = merged + [part for i, part in enumerate(parts) if i not in consumed]
    assert shapely.union_all(parts).equals(original_union)
    return [list(part.exterior.coords)[:-1] for part in parts]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('batch', 'terrain', 'sweep', 'output'):
        cli.add_argument(name, type=Path)
    args = cli.parse_args()
    plan_data = (args.batch / 'batch-plan.json').read_bytes()
    plan = json.loads(plan_data)
    base_report = read_json(args.sweep / 'progress.json')
    assert sha_file(args.terrain) == plan['terrainWrpSha256']
    assert digest(plan_data) == base_report['source']['sourcePlanSha256']
    pinned_probe = Path(__file__).with_name('expand.py')
    baseline = pinned_probe.read_text()
    replacements = ('wall_rings', 'ceiling_rings')
    lines = baseline.splitlines()
    for key in replacements:
        anchor = next(i for i, line in enumerate(lines) if line.startswith(f'    {key} = [rounded('))
        lines[anchor] = f'    {key} = exact_merge(' + lines[anchor].split(' = ', 1)[1] + ')'
    namespace = {'__name__': 'convex_collision_fit', 'exact_merge': exact_merge}
    exec(compile('\n'.join(lines), str(pinned_probe), 'exec'), namespace)
    measured = defaultdict(list)
    bounds = [(161,180), (181,220), (221,280), (281,360), (361,436)]
    counts = Counter()
    for tile, refs in base_report['evidence'].items():
        state = args.sweep / tile / 'tile-result.json'
        assert sha_file(state) == refs['resultSha256']
        for row in read_json(state)['buildings']:
            if row['result'] != 'collision_component_budget':
                continue
            count = row['candidateComponents']
            counts[count] += 1
            band = next((low, high) for low, high in bounds if low <= count <= high)
            measured[band].append(row)
    assert sum(counts.values()) == 229
    groups = defaultdict(list)
    for rows in measured.values():
        for row in sorted(rows, key=lambda value: hashlib.sha256(value['id'].encode()).digest())[:3]:
            groups[row['tile']].append(row)
    args.output.mkdir(exist_ok=False)
    results = []
    with NativeGround(args.terrain, plan['terrainBounds']) as ground:
        for tile, rows in sorted(groups.items()):
            source = (args.batch / tile / 'geometry.json').read_bytes()
            assert all(digest(source) == row['sourceGeometrySha256'] for row in rows)
            document = json.loads(source)
            ids = {row['id'] for row in rows}
            originals = {m['cityGmlId']: m for m in document.pop('buildings') if m['cityGmlId'] in ids}
            del source
            verified = []
            for row in rows:
                source_model = originals[row['id']]
                reason, evidence, candidate = namespace['fit'](source_model, row, ground)
                item = {**row, **evidence, 'requestedCollisionComponents': row['candidateComponents'], 'result': reason}
                if candidate is not None:
                    try:
                        item['maxTerrainSupportErrorM'] = verify_pair(item, json.loads(json.dumps(candidate)), source_model, ground)
                    except ValueError as error:
                        item['result'] = 'independent_readback_rejection'
                        item['rejectedCheck'] = str(error)
                    else:
                        verified.append(candidate)
                results.append(item)
            if verified:
                write_json(args.output / f'{tile}.json', {**document, 'buildings': verified})
    proof = {'source': base_report['source'], 'sourceFullFloorSweepSha256': sha_file(args.sweep / 'progress.json'),
             'sourceEvaluatorSha256': sha_file(pinned_probe), 'mergeProbeSha256': sha_file(Path(__file__)),
             'requestedCapHistogram': dict(sorted(counts.items())),
             'requestedCapBands': [{'requested': band, 'candidates': len(measured[band])} for band in bounds],
             'trialMethod': 'Stable ID rank, three per requested component band; partitions merge on f32 coordinates; original union must match exactly',
             'outcomes': Counter(row['result'] for row in results), 'rows': results,
             'replacementSha256': {path.name: sha_file(path) for path in sorted(args.output.glob('LoD2_*.json'))}}
    write_json(args.output / 'merge-proof.json', proof)
    print(json.dumps({key: value for key, value in proof.items() if key not in ('rows', 'requestedCapHistogram')}, indent=2))


if __name__ == '__main__':
    main()
