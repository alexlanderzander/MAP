"""Independently verify replacement files and source invariants without exporting assets."""

import argparse
import hashlib
import json
from pathlib import Path

import shapely
from shapely import affinity
from shapely.geometry import Point, Polygon, shape

from city_interiors import MAX_GRADE, terrain_grade
from native_ground import NativeGround


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('batch', 'wrp', 'run'):
        cli.add_argument(name, type=Path)
    args = cli.parse_args()
    plan_data = (args.batch / 'batch-plan.json').read_bytes()
    plan = json.loads(plan_data)
    report = json.loads((args.run / 'fit-report.json').read_bytes())
    assert sha(plan_data) == report['source']['sourcePlanSha256']
    with args.wrp.open('rb') as stream:
        assert hashlib.file_digest(stream, 'sha256').hexdigest() == plan['terrainWrpSha256']
    accepted = {row['id']: row for row in report['buildings'] if row['result'] == 'expanded_full_ground_floor'}
    seen = {}
    with NativeGround(args.wrp, plan['terrainBounds']) as ground:
        for name, digest in report['verifiedOutputSha256'].items():
            target = (args.run / name).read_bytes()
            assert sha(target) == digest
            original = (args.batch / Path(name).stem / 'geometry.json').read_bytes()
            previous = {record['cityGmlId']: record for record in json.loads(original)['buildings']}
            for model in json.loads(target)['buildings']:
                city_id = model['cityGmlId']
                assert city_id in accepted and city_id not in seen
                row, prior = accepted[city_id], previous[city_id]
                assert sha(original) == row['sourceGeometrySha256']
                assert model['interior']['mode'] == 'ground_floor' and prior['interior']['mode'] == 'entry_room'
                for key in ('originUtm', 'dayzXYZ', 'footprintUtm', 'nativeModelPath', 'className', 'collisionTop'):
                    assert model[key] == prior[key]
                assert model['interior']['entrance'] == prior['interior']['entrance']
                old_mesh = [part for part in prior['visualSurfaces'] if part.get('kind') not in (None, 'interior_wall')]
                assert model['visualSurfaces'][:len(old_mesh)] == old_mesh
                assert sha(json.dumps(old_mesh).encode()) == row['surveyedMeshSha256']
                east, north, base = model['originUtm']
                road = model['roadway']
                vertices = road['vertices']
                grades = [terrain_grade(*(vertices[i] for i in face)) for face in road['faces']]
                assert max(grades) <= MAX_GRADE
                support_delta = max(abs(y - max(.06, ground.height(east + x, north + z) - base + .06))
                                    for x, z, y in vertices)
                assert support_delta <= .00019
                assert len(model['collisionComponents']) == len(model['collisionLimits']) <= 160
                collision = list(zip(model['collisionComponents'], model['collisionLimits'], strict=True))
                assert all(Polygon(ring).is_valid and Polygon(ring).exterior.is_ccw and lower < upper
                           for ring, (lower, upper) in collision)
                refs = [(ring, limits) for ring, limits in collision
                        if limits[0] > 0 and limits[1] == model['collisionTop']]
                assert len(refs) == row['retainedLintelComponents']
                assert sha(json.dumps(refs).encode()) == row['retainedLintelSha256']
                old_pairs = list(zip(prior['collisionComponents'], prior['collisionLimits'], strict=True))
                assert all(ref in old_pairs for ref in refs)
                footprint = affinity.translate(shape(model['footprintUtm']), xoff=-east, yoff=-north)
                room = footprint.buffer(-.24, join_style=2)
                core = room.buffer(-.45)
                roof_slabs = shapely.union_all([Polygon(ring) for ring, (lower, upper) in collision
                                                if lower == row['ceilingBottomM'] and upper < model['collisionTop']])
                assert roof_slabs.buffer(.00016).covers(room)
                assert row['surveyedRoofMarginM'] > .0002 and row['floorToCeilingM'] >= 2.58
                assert len(model['interior']['lootSlots']) == row['lootSlots'] > 0
                for slot in model['interior']['lootSlots']:
                    x, z, y = slot['localXYZ']
                    assert core.buffer(.00008).covers(Point(x, z))
                    assert abs(y - (max(.06, ground.height(east + x, north + z) - base + .06) + .05)) <= .00019
                seen[city_id] = {'fullAreaM2': row['roomAreaM2'], 'oldAreaM2': row['oldRoomAreaM2'],
                                 'roadwayFaces': row['roadwayFaces'], 'maxTerrainSupportErrorM': support_delta,
                                 'lootSlots': row['lootSlots'], 'preservedLintelComponents': len(refs)}
    assert seen.keys() == accepted.keys()
    proof = {'verifiedIDs': seen, 'verifiedCount': len(seen),
             'sampleSelection': report['selection'], 'outcomes': report['outcomes'],
             'source': report['source'], 'fitReportSha256': sha((args.run / 'fit-report.json').read_bytes()),
             'limits': ['Surveyed exterior and authored ground-floor geometry readback',
                        'Native-model export and in-game traversal pending']}
    target = args.run / 'readback-proof.json'
    with target.open('x') as stream:
        json.dump(proof, stream, indent=2)
        stream.write('\n')
    print(target)


if __name__ == '__main__':
    main()
