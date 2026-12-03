"""Read frozen geometry. Test existing-door full-room fit in the audit directory only."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path

import shapely
from shapely import affinity
from shapely.geometry import Point, Polygon, shape

from city_interiors import (DOOR_HEIGHT, DOOR_WIDTH, FLOOR_Y, MAX_GRADE, WALL_THICKNESS,
                            loot_slots, rectangle, surface, terrain_grade, triangulated)
from native_ground import NativeGround
from native_room_fit import (CEILING_CLEARANCE, CEILING_THICKNESS, MODEL_MARGIN, SurveyedRoof,
                             native_floor_triangles)


XY_MARGIN = .00016
MAX_COMPONENTS = 160
MAX_LOD_VERTICES = 65000


def read_json(path):
    return json.loads(path.read_bytes())


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')


def digest(value):
    return hashlib.sha256(value).hexdigest()


def sha_file(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def rounded(ring):
    return [[round(x, 4), round(z, 4)] for x, z in ring]


def fit(model, record, ground):
    prior = model['interior']
    assert prior['mode'] == 'entry_room' and prior['terrainAdapted']
    assert record['anchor'] == model['dayzXYZ'] and prior['entrance'] == record['door']
    origin = model['originUtm']
    footprint = affinity.translate(shape(model['footprintUtm']), xoff=-origin[0], yoff=-origin[1])
    room = footprint.buffer(-WALL_THICKNESS, join_style=2)
    core = room.buffer(-.45)
    cx, cz, threshold = prior['entrance']['localXYZ']
    nx, nz = inward = tuple(prior['entrance']['inwardXY'])
    axis = (nz, -nx)
    center = (cx, cz)
    if core.geom_type != 'Polygon' or not core.covers(Point(cx + nx * .95, cz + nz * .95)):
        return 'existing_door_missing_connected_core', {}, None

    def elevation(x, z):
        return max(FLOOR_Y, ground.height(origin[0] + x, origin[1] + z) - origin[2] + FLOOR_Y)

    width_heights = [elevation(cx + axis[0] * side, cz + axis[1] * side)
                     for side in (-DOOR_WIDTH / 2, 0, DOOR_WIDTH / 2)]
    head = max(width_heights) + DOOR_HEIGHT
    portal = rectangle(center, axis, inward, DOOR_WIDTH / 2, -.26, WALL_THICKNESS + .65)
    throat = footprint.difference(room).intersection(portal)
    walls = footprint.difference(room).difference(portal)
    pairs = list(zip(model['collisionComponents'], model['collisionLimits'], strict=True))
    lintel = [(ring, limits) for ring, limits in pairs if abs(limits[0] - head) <= 1e-7
              and limits[1] == model['collisionTop']]
    if (round(elevation(cx, cz), 4) != threshold or not lintel or
            not shapely.union_all([Polygon(ring) for ring, _ in lintel]).buffer(XY_MARGIN).covers(throat)):
        return 'old_lintel_or_threshold_mismatch', {}, None

    wall_rings = [rounded(triangle) for triangle in triangulated(walls)]
    ceiling_rings = [rounded(triangle) for triangle in triangulated(room)]
    overhead = len(wall_rings) + len(lintel) + len(ceiling_rings)
    results = {'candidateComponents': overhead, 'roomAreaM2': round(room.area, 3),
               'oldRoomAreaM2': prior['clearFloorAreaM2']}
    if overhead > MAX_COMPONENTS:
        return 'collision_component_budget', results, None
    if not wall_rings or not ceiling_rings or any(Polygon(tri).area <= 1e-8 for tri in wall_rings + ceiling_rings):
        return 'collision_ring_quantization', results, None
    old_shell = shapely.union_all([Polygon(ring) for ring, limits in pairs
                                 if limits[0] == -0.5 and limits[1] == model['collisionTop']])
    new_shell = shapely.union_all([Polygon(ring) for ring in wall_rings])
    expected_shell = footprint.difference(room).difference(portal)
    if not (old_shell.buffer(XY_MARGIN).covers(expected_shell) and new_shell.buffer(XY_MARGIN).covers(expected_shell)):
        return 'exterior_shell_coverage', results, None

    zone = room.union(footprint.intersection(portal))
    triangles = native_floor_triangles(zone, ground, origin, triangulated)
    floor = surface([.33, .32, .30, 1], triangles, elevation)
    faces = [[floor['vertices'][i] for i in indices] for indices in floor['faces']]
    if not faces or len(floor['vertices']) > MAX_LOD_VERTICES:
        return 'roadway_lod_budget', results, None
    grade = max(terrain_grade(*face) for face in faces)
    results.update(maxRoadwayGrade=round(grade, 6), roadwayFaces=len(faces))
    if grade > MAX_GRADE:
        return 'exact_native_roadway_grade', results, None
    floor_shape = shapely.union_all([Polygon([p[:2] for p in face]) for face in faces])
    if not floor_shape.buffer(XY_MARGIN).covers(zone):
        return 'roadway_quantized_coverage', results, None
    ceiling = math.ceil((max(vertex[2] for vertex in floor['vertices']) + CEILING_CLEARANCE + MODEL_MARGIN) * 10000) / 10000
    actual_roof = SurveyedRoof(model['visualSurfaces']).minimum_height(room)
    if actual_roof is None:
        return 'surveyed_roof_evidence_incomplete', results, None
    roof_margin = actual_roof - (ceiling + CEILING_THICKNESS)
    results.update(surveyedRoofMarginM=round(roof_margin, 6), ceilingBottomM=ceiling,
                   floorToCeilingM=round(ceiling - max(vertex[2] for vertex in floor['vertices']), 5))
    if roof_margin < MODEL_MARGIN:
        return 'surveyed_roof_headroom', results, None

    slots = loot_slots(model['name'], room, center, inward, elevation)
    if not slots:
        return 'no_verified_loot_slots', results, None
    east, up, north = model['dayzXYZ']
    for slot in slots:
        x, z, y = slot['localXYZ']
        slot['dayzXYZ'] = [round(east + x, 4), round(up + y, 4), round(north + z, 4)]
    measured = [part for part in model['visualSurfaces'] if part.get('kind') not in (None, 'interior_wall')]
    visual = measured + [floor, surface([.42, .40, .36, 1], triangulated(room), ceiling)]
    candidate = {**model, 'visualSurfaces': visual,
                 'collisionComponents': wall_rings + [ring for ring, _ in lintel] + ceiling_rings,
                 'collisionLimits': [[-.5, model['collisionTop']]] * len(wall_rings) + [limits for _, limits in lintel]
                                    + [[ceiling, ceiling + CEILING_THICKNESS]] * len(ceiling_rings),
                 'roadway': {**model['roadway'], **floor},
                 'interior': {**prior, 'mode': 'ground_floor', 'clearFloorAreaM2': round(room.area, 3),
                              'lootSlots': slots}}
    assert {k: candidate[k] for k in ('originUtm', 'dayzXYZ', 'footprintUtm')} == {
        k: model[k] for k in ('originUtm', 'dayzXYZ', 'footprintUtm')}
    assert candidate['interior']['entrance'] == model['interior']['entrance']
    for part in measured:
        assert part in candidate['visualSurfaces']
    results.update(lootSlots=len(slots), surveyedMeshSha256=digest(json.dumps(measured).encode()),
                   retainedLintelSha256=digest(json.dumps(lintel).encode()),
                   retainedLintelComponents=len(lintel))
    return 'expanded_full_ground_floor', results, candidate


def select_records(records):
    strata = defaultdict(list)
    for record in records:
        area = record['roomArea']
        band = 0 if area < 1200 else 1 if area < 2500 else 2 if area < 6500 else None
        if band is not None:
            strata[record['district'], band].append(record)
    return [record for (district, _), group in sorted(strata.items())
            for record in sorted(group, key=lambda row: digest(row['id'].encode()))[:(5 if district == '05' else 3)]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('batch', 'terrain', 'census', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    plan_data = (args.batch / 'batch-plan.json').read_bytes()
    plan = json.loads(plan_data)
    census = read_json(args.census)
    assert digest(plan_data) == census['sourcePlanSha256']
    assert sha_file(args.terrain) == plan['terrainWrpSha256']
    selected = defaultdict(list)
    for record in select_records(census['viableCorePool']):
        selected[record['tile']].append(record)
    args.output.mkdir(exist_ok=False)
    rows = []
    with NativeGround(args.terrain, plan['terrainBounds']) as ground:
        for tile, records in sorted(selected.items()):
            geometry = (args.batch / tile / 'geometry.json').read_bytes()
            assert all(digest(geometry) == record['sourceGeometrySha256'] for record in records)
            document = json.loads(geometry)
            del geometry
            by_id = {model['cityGmlId']: model for model in document['buildings']}
            improvements = []
            for record in records:
                status, evidence, candidate = fit(by_id[record['id']], record, ground)
                rows.append({**record, **evidence, 'result': status})
                if candidate is not None:
                    improvements.append(candidate)
            if improvements:
                document['buildings'] = improvements
                write_json(args.output / f'{tile}.json', document)
            del by_id, document, improvements
    report = {'source': {k: census[k] for k in ('sourcePlanSha256', 'source171CheckpointsSha256', 'districtProofSha256')},
              'terrainWrpSha256': plan['terrainWrpSha256'],
              'candidateSourceSha256': sha_file(Path(__file__)),
              'selection': 'Four observed districts, three room-size bands below 6500m², stable ID hash rank, at most five per band in Spandau and three elsewhere',
              'verifiedOutputSha256': {path.name: sha_file(path) for path in sorted(args.output.glob('LoD2_*.json'))},
              'sampleCount': len(rows), 'tiles': len(selected),
              'outcomes': dict(Counter(row['result'] for row in rows)), 'buildings': rows}
    write_json(args.output / 'fit-report.json', report)
    print(json.dumps({key: value for key, value in report.items() if key != 'buildings'}, indent=2))


if __name__ == '__main__':
    main()
