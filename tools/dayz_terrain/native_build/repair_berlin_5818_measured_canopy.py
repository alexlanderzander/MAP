#!/usr/bin/env python3
"""Preserve the measured roof of one canopy whose synthesized door is blocked."""

import argparse
from pathlib import Path
from xml.etree import ElementTree as etree
from zipfile import ZipFile

from shapely import union_all
from shapely.geometry import LineString, Polygon

from package_catalog import file_sha256, read_json, require_new, write_json
from repair_berlin_5810_surveyed_canopies import GML, ROOF_CODE, ROOF_THICKNESS_M, surfaces
from verify_city_wrp import require


CANOPY = 'DEBE04YY50002cIz'
NEIGHBOR = 'DEBE04YY5000003t'
SHARED_ROOF = ('DEBE04YY50003DMT', 'DEBE04YY50003En7')
TILE = 'LoD2_384_5818'
ARCHIVE_SHA256 = '8ede00eebb0fb5ddee9c4fe87c6459e1f8a11922623770490b46fd278a49f00a'


def measured_shell(archive):
    require(file_sha256(archive) == ARCHIVE_SHA256, 'The official 5818 archive changed')
    with ZipFile(archive) as source:
        names = [name for name in source.namelist() if name.endswith('.xml')]
        require(len(names) == 1, 'Expected one source CityGML document')
        with source.open(names[0]) as member:
            chain = []
            for event, elem in etree.iterparse(member, events=('start', 'end')):
                if event == 'start':
                    chain.append(elem)
                    continue
                label = elem.tag.rsplit('}', 1)[-1]
                if label == 'Building':
                    if elem.get(GML+'id') == CANOPY:
                        kinds = {child.tag.rsplit('}', 1)[-1] for child in elem.iter()}
                        functions = [child.text for child in elem if child.tag.endswith('}function')]
                        require(functions == [ROOF_CODE] and kinds.isdisjoint({'Door', 'Opening', 'BuildingPart',
                                'BuildingInstallation', 'IntBuildingInstallation', 'OuterCeilingSurface'}),
                                'The exact canopy no longer has the documented roof-only source semantics')
                        return surfaces(elem)
                    elem.clear()
                if label == 'cityObjectMember' and len(chain) > 1:
                    chain[-2].remove(elem)
                chain.pop()
    raise ValueError(f'Cannot locate the exact official source canopy {CANOPY}')


def repair(model, shell):
    require({kind: len(records) for kind, records in shell.items()} == {'RoofSurface':1,'WallSurface':6,'GroundSurface':1},
            'Expected the isolated canopy roof and six perimeter closure walls')
    roof = shell['RoofSurface'][0]['rings']
    ground = shell['GroundSurface'][0]['rings']
    require(len(roof) == len(ground) == 1 and len(roof[0]) == len(ground[0]) == 7,
            'Expected the documented six-sided measured canopy')
    roof_z = {point[2] for point in roof[0]}
    ground_z = {point[2] for point in ground[0]}
    require(roof_z == {52.676} and ground_z == {34.922}, 'Published canopy datum changed')
    plan = Polygon([p[:2] for p in roof[0]])
    base = Polygon([p[:2] for p in ground[0]])
    require(plan.is_valid and base.is_valid and plan.symmetric_difference(base).area < .001,
            'Roof and synthetic enclosure are no longer congruent in plan')
    walls = []
    for row in shell['WallSurface']:
        rings = row['rings']
        require(len(rings) == 1, 'Unexpected topology in the canopy boundary')
        corners = {tuple(p[:2]) for p in rings[0]}
        require(len(corners) == 2 and {p[2] for p in rings[0]} == roof_z | ground_z,
                'The measured wall could contain independent support or thickness evidence')
        line = LineString(sorted(corners))
        require(line.difference(plan.boundary.buffer(.0001)).length < .00001,
                'The measured wall has an independent trace outside the roof perimeter')
        walls.append(line)
    require(plan.boundary.difference(union_all(walls).buffer(.0001)).length < .00001,
            'The full CityGML perimeter no longer consists of ground-to-roof closure')

    origin = model['originUtm']
    roof_points = {tuple(round(value-centre,4) for value,centre in zip(row,origin,strict=True)) for row in roof[0][:-1]}
    matching = [raw for raw in model['visualSurfaces'] if {tuple(p) for p in raw['vertices']} == roof_points]
    require(len(matching) == 1 and len(matching[0]['faces']) == 4,
            'Published polygons no longer match the exact preexisting measured roof triangles')
    visual = matching[0]
    slabs = [{'top': [visual['vertices'][i] for i in face], 'thickness': ROOF_THICKNESS_M} for face in visual['faces']]
    coverage = union_all([Polygon([p[:2] for p in slab['top']]) for slab in slabs])
    require(all(len(slab['top']) == 3 for slab in slabs) and abs(coverage.area-plan.area) < .001,
            'Measured triangles do not cover the canopy roof')
    low = min(p[2] for slab in slabs for p in slab['top']) - ROOF_THICKNESS_M
    high = max(p[2] for slab in slabs for p in slab['top'])
    old_interior = model['interior']
    require(old_interior['entrance']['widthM'] == 1.35 and len(old_interior['lootSlots']) == 40
            and model.get('roadway', {}).get('faces'), 'The known incorrectly synthesized canopy floor changed')
    old_roadway_count = len(model['roadway']['faces'])
    model.pop('roadway')
    model['interior'] = {'status':'surveyed_overhead_structure', 'lootSlots':[]}
    model['visualSurfaces'] = [visual]
    model['collisionComponents'] = []
    model['collisionLimits'] = []
    model['collisionBottom'], model['collisionTop'] = low, high
    model['roofCollisionSlabs'] = slabs
    return {'officialId':CANOPY, 'modelName':model['name'], 'originUtm':origin, 'officialFunction':ROOF_CODE,
            'measuredRoof':shell['RoofSurface'][0], 'roofTriangleCount':len(slabs), 'roofPlanAreaM2':plan.area,
            'measuredSupportsPresent':False, 'measuredSoffitPresent':False,
            'modeledVerticalThicknessM':ROOF_THICKNESS_M, 'minSolidAltitudeMnhn':low+origin[2],
            'maxSolidAltitudeMnhn':high+origin[2], 'minClearanceFromPublishedGroundM':low+origin[2]-34.922,
            'falseGeneratedDoorRemoved':old_interior['entrance'], 'falseGeneratedRoadwayFacesRemoved':old_roadway_count,
            'falseGeneratedLootSlotIdsRemoved':[row['id'] for row in old_interior['lootSlots']]}


def derive(args):
    root = args.geometry
    checkpoint = read_json(root/'tile-state.json')
    geom_path, place_path = root/'geometry.json', root/'placements.json'
    old_geom, old_placement = read_json(geom_path), read_json(place_path)
    baseline = read_json(args.review)
    require(checkpoint['tile']['tile'] == TILE and checkpoint['tile']['sourceSha256'] == ARCHIVE_SHA256
            and file_sha256(geom_path) == checkpoint['sha256']['geometry.json']
            and file_sha256(place_path) == checkpoint['sha256']['placements.json']
            and baseline['sourceGeometrySha256'] == checkpoint['sha256']['geometry.json']
            and len(old_geom['buildings']) == len(old_placement['buildings']) == 713,
            'Expected the complete original 713-model checkpoint')
    exact = [row for row in baseline['materialPlanPairsAndDoorBlockers'] if {row['first'],row['second']} == {CANOPY,NEIGHBOR}]
    require(len(exact) == 1 and exact[0]['doorCollisionProbes'][CANOPY]['maximumBlockedWidthM'] > 1.34
            and exact[0]['doorCollisionProbes'][NEIGHBOR]['maximumBlockedWidthM'] < .001,
            'Blocked door ownership differs from the original measured overlap evidence')
    canopy = next(row for row in old_geom['buildings'] if row['cityGmlId']==CANOPY)
    placement = next(row for row in old_placement['buildings'] if row['id']==CANOPY)
    require(placement['interior'] == canopy['interior'], 'Initial source placement does not match the synthesized canopy room')
    audit = repair(canopy, measured_shell(args.archive))
    placement['interior'] = canopy['interior']
    original_geom, original_placement = read_json(geom_path), read_json(place_path)
    for before, after in zip(original_geom['buildings'],old_geom['buildings'],strict=True):
        if before['cityGmlId'] == CANOPY:
            keys = ('cityGmlId','name','className','tile','nativeModelPath','originUtm','dayzXYZ','footprintUtm','footprintBasis')
            require(all(before[key]==after[key] for key in keys), 'Affected canopy identity or measured placement changed')
        else:
            require(before==after, f'An unrelated model changed: {before["cityGmlId"]}')
    for before, after in zip(original_placement['buildings'],old_placement['buildings'],strict=True):
        expected = before | {'interior': after['interior']} if before['id']==CANOPY else before
        require(expected==after, f'An unrelated placement or transform changed: {before["id"]}')
    require_new(args.out)
    args.out.mkdir()
    geometry_path, placements_path = args.out/'geometry.json', args.out/'placements.json'
    write_json(geometry_path,old_geom)
    write_json(placements_path,old_placement)
    write_json(args.out/'canopy-geometry-proof.json', {
        'format':'berlin-5818-single-measured-canopy-roof-repair-1','tile':TILE,
        'officialArchiveSha256':ARCHIVE_SHA256,'originalSourceCheckpointSha256':file_sha256(root/'tile-state.json'),
        'originalSourceGeometrySha256':file_sha256(geom_path),'repairedSourceGeometrySha256':file_sha256(geometry_path),
        'originalPlacementFileSha256':file_sha256(place_path),'canopyMetadataCorrectedPlacementFileSha256':file_sha256(placements_path),
        'blockedDoorOwnerOfficialId':CANOPY,'preRepairBlockingSolidOfficialId':NEIGHBOR,
        'preservedRealNeighborDoor':exact[0]['doorCollisionProbes'][NEIGHBOR],
        'preservedNorthernSharedRoofPair':list(SHARED_ROOF),'priorBodyHeightOverlapReviewSha256':file_sha256(args.review),
        'preservedOtherBuildingRecords':712,'allPlacementsAndFootprintsPreserved':True,'canopyRepair':audit,
        'nativeValidationPending':True,'otherNorthernOverlapHoldsStillApply':True,
    })


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('geometry','archive','review','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    derive(parser.parse_args())


if __name__ == '__main__':
    main()
