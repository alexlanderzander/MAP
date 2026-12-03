#!/usr/bin/env python3
"""Replace two erroneous ground-filled canopy hulls with measured sloped roof slabs."""

import argparse
from pathlib import Path
from xml.etree import ElementTree as etree
from zipfile import ZipFile

from shapely import union_all
from shapely.geometry import LineString, Polygon

from package_catalog import file_sha256, read_json, require_new, write_json
from verify_city_wrp import require


IDS = ('DEBE06YYB0004u7U', 'DEBE06YYB0004uFz')
ARCHIVE_SHA256 = 'aa8f241b87505ccd690e85c85b333ee11c884e299cbe4139365117025de27bb4'
ROOF_CODE = '51009_1610'
ROOF_THICKNESS_M = .06
GML = '{http://www.opengis.net/gml}'


def surfaces(element):
    found = {}
    for child in element.iter():
        label = child.tag.rsplit('}', 1)[-1]
        if label not in ('RoofSurface', 'WallSurface', 'GroundSurface', 'OuterCeilingSurface', 'OuterFloorSurface'):
            continue
        for polygon in child.iter(GML+'Polygon'):
            rings = []
            for positions in polygon.iter(GML+'posList'):
                values = list(map(float, positions.text.split()))
                require(len(values) >= 12 and len(values) % 3 == 0, 'Expected a measured 3-D polygon ring')
                ring = [values[i:i+3] for i in range(0,len(values),3)]
                require(ring[0] == ring[-1], 'The measured ring must be closed')
                rings.append(ring)
            if rings:
                found.setdefault(label, []).append({'polygonId': polygon.get(GML+'id'), 'rings': rings})
    return found


def measured_shells(archive):
    require(file_sha256(archive) == ARCHIVE_SHA256, 'The licensed source CityGML archive changed')
    results = {}
    with ZipFile(archive) as source:
        names = [name for name in source.namelist() if name.endswith('.xml')]
        require(len(names) == 1, 'Expected one official CityGML document')
        with source.open(names[0]) as member:
            chain = []
            for event, elem in etree.iterparse(member, events=('start','end')):
                if event == 'start':
                    chain.append(elem)
                    continue
                label = elem.tag.rsplit('}',1)[-1]
                if label == 'Building':
                    identifier = elem.get(GML+'id')
                    if identifier in IDS:
                        functions = [child.text for child in elem if child.tag.endswith('}function')]
                        supports = [child.tag.rsplit('}',1)[-1] for child in elem.iter()
                                    if child.tag.rsplit('}',1)[-1] in ('BuildingInstallation', 'IntBuildingInstallation', 'BuildingPart')]
                        require(functions == [ROOF_CODE] and not supports, f'No audited support interpretation for {identifier}')
                        results[identifier] = surfaces(elem)
                    elem.clear()
                if label == 'cityObjectMember' and len(chain) > 1:
                    chain[-2].remove(elem)
                chain.pop()
                if results.keys() == set(IDS):
                    break
    require(results.keys() == set(IDS), 'The two targeted official canopies are missing')
    return results


def repair(model, shell):
    identifier = model['cityGmlId']
    require({kind: len(records) for kind, records in shell.items()} == {'RoofSurface':1,'WallSurface':4,'GroundSurface':1},
            f'{identifier}: expected one roof and only the four perimeter closure walls')
    roof = shell['RoofSurface'][0]['rings']
    ground = shell['GroundSurface'][0]['rings']
    require(len(roof) == len(ground) == 1 and len(roof[0]) == len(ground[0]) == 5,
            f'{identifier}: expected one measured quadrilateral roof')
    plan = Polygon([p[:2] for p in roof[0]])
    require(plan.is_valid and plan.area > 1., 'Invalid measured canopy plan')
    perimeter = []
    for polygon in shell['WallSurface']:
        require(len(polygon['rings']) == 1,
                f'{identifier}: a measured wall includes special structure')
        wall = polygon['rings'][0]
        unique = {tuple(p[:2]) for p in wall}
        require(len(unique) == 2, f'{identifier}: a wall contains measured depth/support information')
        edge = LineString(sorted(unique))
        require(edge.difference(plan.boundary.buffer(.0001)).length < .00001
                and abs(min(row[2] for row in wall) - ground[0][0][2]) < .001,
                f'{identifier}: vertical shape is not the ground-to-roof perimeter closure')
        perimeter.append(edge)
    require(plan.boundary.difference(union_all(perimeter).buffer(.0001)).length < .00001,
            f'{identifier}: source perimeter-wall set is incomplete')
    ox,oy,oz = model['originUtm']
    published = {tuple(round(value-centre,4) for value,centre in zip(row,(ox,oy,oz),strict=True)) for row in roof[0][:-1]}
    matches = [raw for raw in model['visualSurfaces'] if {tuple(p) for p in raw['vertices']} == published]
    require(len(matches) == 1 and len(matches[0]['faces']) == 2 and model.get('roadway') is None
            and not model['interior'].get('lootSlots'), f'{identifier}: roof visual or original indoor state differs')
    roof_visual = matches[0]
    slabs = [{'top': [roof_visual['vertices'][i] for i in face], 'thickness': ROOF_THICKNESS_M}
             for face in roof_visual['faces']]
    require(all(len(slab['top']) == 3 for slab in slabs)
            and abs(union_all([Polygon([p[:2] for p in slab['top']]) for slab in slabs]).area - plan.area) < .001,
            f'{identifier}: roof collider no longer covers the original planar footprint')
    low = min(p[2] for slab in slabs for p in slab['top']) - ROOF_THICKNESS_M
    high = max(p[2] for slab in slabs for p in slab['top'])
    model['visualSurfaces'] = [roof_visual]
    model['collisionComponents'] = []
    model['collisionLimits'] = []
    model['collisionBottom'], model['collisionTop'] = low, high
    model['roofCollisionSlabs'] = slabs
    return {'canopyId': identifier, 'modelName': model['name'], 'originUtm': model['originUtm'],
            'officialFunction': ROOF_CODE, 'retainedMeasuredRoofPolygon': shell['RoofSurface'][0],
            'groundAndVerticalSurfacesAreModeledPerimeterClosure': True, 'measuredSupportsPresent': False,
            'measuredSoffitPresent': False, 'modeledVerticalSlabThicknessM': ROOF_THICKNESS_M,
            'minSolidAltitudeMnhn': low+oz, 'maxSolidAltitudeMnhn': high+oz,
            'minClearanceFromPublishedGroundM': low+oz-ground[0][0][2], 'roofTriangleCount': len(slabs),
            'sourceRoofFootprintM2': plan.area}


def derive(args):
    root = args.geometry
    checkpoint = read_json(root / 'tile-state.json')
    geometry_path = root / 'geometry.json'
    placement_path = root / 'placements.json'
    geometry = read_json(geometry_path)
    require(checkpoint['tile']['tile'] == 'LoD2_384_5810' and checkpoint['tile']['sourceSha256'] == ARCHIVE_SHA256
            and checkpoint['sha256']['geometry.json'] == file_sha256(geometry_path)
            and checkpoint['sha256']['placements.json'] == file_sha256(placement_path)
            and len(geometry['buildings']) == 1107, 'Expected the original exact 1107-model tile')
    raw = measured_shells(args.archive)
    audit = [repair(model, raw[model['cityGmlId']]) for model in geometry['buildings'] if model['cityGmlId'] in raw]
    require(len(audit) == len(IDS), 'Expected only two canopy geometry changes')
    require_new(args.out)
    args.out.mkdir()
    repaired_path = args.out / 'geometry.json'
    write_json(repaired_path, geometry)
    original = read_json(geometry_path)
    for before, after in zip(original['buildings'], geometry['buildings'], strict=True):
        if before['cityGmlId'] not in IDS:
            require(before == after, f'Unrelated building changed: {before["cityGmlId"]}')
        else:
            fields = ('cityGmlId','name','className','tile','nativeModelPath','originUtm','dayzXYZ',
                      'footprintUtm','footprintBasis','interior','roadway')
            require(all(before.get(field) == after.get(field) for field in fields), 'Canopy placement or identity changed')
    (args.out / 'placements.json').write_bytes(placement_path.read_bytes())
    write_json(args.out / 'canopy-geometry-proof.json', {
        'format':'berlin-5810-surveyed-canopy-roof-collision-repair-1', 'tile':checkpoint['tile']['tile'],
        'officialArchiveSha256':ARCHIVE_SHA256, 'originalSourceCheckpointSha256':file_sha256(root/'tile-state.json'),
        'originalSourceGeometrySha256':file_sha256(geometry_path), 'repairedSourceGeometrySha256':file_sha256(repaired_path),
        'unchangedPlacementFileSha256':file_sha256(args.out/'placements.json'), 'preservedOtherBuildingRecords':1105,
        'repairedCanopies':audit, 'physicalNativeCompilePending':True,
    })


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('geometry','archive','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    derive(parser.parse_args())


if __name__ == '__main__':
    main()
