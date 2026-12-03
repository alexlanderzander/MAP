"""Evaluate frozen incomplete roof cases using exact retained survey ceiling volumes."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from shapely import affinity
from shapely.geometry import shape

import expand
from city_interiors import WALL_THICKNESS
from exact_collision_probe import exact_merge
from expand import digest, read_json, sha_file, write_json
from native_ground import NativeGround
from roof_overhead import RoofOverhead
import sweep


def evaluators():
    fit_source = Path(expand.__file__).read_text()
    replacement = {
        '    ceiling_rings = [rounded(triangle) for triangle in triangulated(room)]':
            '    # Ceiling components are constructed after the measured overhead check.',
        '    wall_rings = [rounded(triangle) for triangle in triangulated(walls)]':
            '    wall_rings = exact_merge([rounded(triangle) for triangle in triangulated(walls)])',
        '    overhead = len(wall_rings) + len(lintel) + len(ceiling_rings)': '    overhead = len(wall_rings) + len(lintel)',
        '    if not wall_rings or not ceiling_rings or any(Polygon(tri).area <= 1e-8 for tri in wall_rings + ceiling_rings):':
            '    if not wall_rings or any(Polygon(tri).area <= 1e-8 for tri in wall_rings):',
        '    actual_roof = SurveyedRoof(model[\'visualSurfaces\']).minimum_height(room)\n'
        '    if actual_roof is None:\n'
        '        return \'surveyed_roof_evidence_incomplete\', results, None':
            '    evidence = RoofOverhead(model[\'visualSurfaces\'], room, ceiling)\n'
            '    results.update(sourceRoofProjectionGapAreaM2=evidence.roof_gap_area,\n'
            '                   retainedUpperWallProjectionM2=evidence.wall_overspan)\n'
            '    if evidence.available is None:\n'
            '        return evidence.reason, results, None\n'
            '    ceiling_rings = evidence.collision()\n'
            '    if ceiling_rings is None:\n'
            '        return evidence.reason, results, None\n'
            '    overhead += len(ceiling_rings)\n'
            '    results.update(candidateComponents=overhead, exactRoofMethod=evidence.method,\n'
            '                   ceilingCollisionGapM2=evidence.open_collision_area,\n'
            '                   ceilingCollisionOutsideSurveyM2=evidence.outside_survey_area)\n'
            '    if overhead > MAX_COMPONENTS:\n'
            '        return \'collision_component_budget\', results, None\n'
            '    actual_roof = evidence.minimum',
        '    visual = measured + [floor, surface([.42, .40, .36, 1], triangulated(room), ceiling)]':
            '    visual = measured + [floor, evidence.visual_ceiling(ceiling_rings, ceiling)]',
    }
    for old, new in replacement.items():
        assert fit_source.count(old) == 1, old
        fit_source = fit_source.replace(old, new)
    custom = {'__name__': 'roof_model_fit', 'RoofOverhead': RoofOverhead, 'exact_merge': exact_merge}
    exec(compile(fit_source, expand.__file__, 'exec'), custom)
    # Retain the independent verifier's floor, measurements, lintel and loot checks.
    verifier = Path(sweep.__file__).read_text()
    old = "    require(shapely.union_all(slabs).buffer(.00016).covers(room), 'collision_ceiling_coverage')"
    new = ("    ceiling = RoofOverhead(original['visualSurfaces'], room, ceiling_height)\n"
           "    relevant = [ring for ring, (lower, upper) in final_pairs if lower == ceiling_height and upper < top]\n"
           "    require(ceiling.available is not None and ceiling.validate_collision(relevant), 'survey_plane_and_seam_coverage')")
    assert verifier.count(old) == 1
    check = {'__name__': 'roof_model_readback', 'RoofOverhead': RoofOverhead}
    exec(compile(verifier.replace(old, new), sweep.__file__, 'exec'), check)
    return custom['fit'], check['verify_pair']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('batch', 'terrain', 'roof_pilot', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    report = read_json(args.roof_pilot)
    plan_data = (args.batch / 'batch-plan.json').read_bytes()
    plan = json.loads(plan_data)
    assert digest(plan_data) == report['source']['sourcePlanSha256']
    assert sha_file(args.terrain) == plan['terrainWrpSha256']
    groups = defaultdict(list)
    for row in report['rows']:
        groups[row['tile']].append(row)
    args.output.mkdir(exist_ok=False)
    rows = []
    fit, verify = evaluators()
    with NativeGround(args.terrain, plan['terrainBounds']) as ground:
        for tile, selected in sorted(groups.items()):
            source = args.batch / tile / 'geometry.json'
            assert all(row['sourceGeometrySha256'] == sha_file(source) for row in selected)
            document = read_json(source)
            ids = {row['id'] for row in selected}
            originals = {m['cityGmlId']: m for m in document.pop('buildings') if m['cityGmlId'] in ids}
            replacements = []
            for previous in selected:
                original = originals[previous['id']]
                if previous['originalRoofGapM2'] > .05:
                    rows.append({**previous, 'result': 'original_raw_survey_gap_too_large'})
                    continue
                status, evidence, candidate = fit(original, previous, ground)
                row = {**previous, **evidence, 'result': status}
                if candidate is not None:
                    try:
                        row['maxTerrainSupportErrorM'] = verify(row, json.loads(json.dumps(candidate)), original, ground)
                    except ValueError as error:
                        row.update(result='readback_rejection', readbackReason=str(error))
                    else:
                        replacements.append(candidate)
                rows.append(row)
            if replacements:
                write_json(args.output / f'{tile}.json', {**document, 'buildings': replacements})
    counts = Counter(row['result'] for row in rows)
    proof = {'source': report['source'], 'officialRoofPilotSha256': sha_file(args.roof_pilot),
             'methodSha256': sha_file(Path(__file__)), 'tested': len(rows), 'outcomes': counts, 'rows': rows,
             'replacements': {path.name: sha_file(path) for path in sorted(args.output.glob('LoD2_*.json'))}}
    write_json(args.output / 'roof-proof.json', proof)
    print(json.dumps({key: value for key, value in proof.items() if key != 'rows'}, indent=2), flush=True)


if __name__ == '__main__':
    main()
