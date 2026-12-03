#!/usr/bin/env python3
"""Bound five surveyed roofs without replacing independently measured wall data."""

import argparse
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as etree
from zipfile import ZipFile

from shapely import union_all
from shapely.geometry import LineString

from package_catalog import file_sha256, read_json, require_new, write_json
from repair_berlin_5810_surveyed_canopies import GML, ROOF_CODE, ROOF_THICKNESS_M, surfaces
from repair_berlin_5818_measured_canopy import ARCHIVE_SHA256, TILE
from repair_berlin_5818_multipart_canopy import localise, polygon
from verify_city_wrp import require


# Shape count and previously generated interiors are explicit for this amendment.
CANOPIES = {
    'DEBE04YY50002bjn': (1,11,9,27,25), 'DEBE04YY50002bw1': (16,12,26,3,16),
    'DEBE04YY50002c6D': (1,4,2,15,12), 'DEBE04YY50002cEz': (1,4,2,0,0),
    'DEBE04YY50002ckE': (1,21,19,5,15),
}
DEFERRED = 'DEBE04YY50002cIE'


def measured_shells(archive):
    require(file_sha256(archive)==ARCHIVE_SHA256, 'The official 5818 archive changed')
    found = {}
    with ZipFile(archive) as source:
        names = [name for name in source.namelist() if name.endswith('.xml')]
        require(len(names)==1, 'Expected one source CityGML document')
        with source.open(names[0]) as member:
            chain = []
            for event, elem in etree.iterparse(member, events=('start','end')):
                if event=='start':
                    chain.append(elem)
                    continue
                if elem.tag.endswith('}Building'):
                    identifier = elem.get(GML+'id')
                    if identifier in CANOPIES or identifier==DEFERRED:
                        func = [child.text for child in elem if child.tag.endswith('}function')]
                        labels = {row.tag.rsplit('}',1)[-1] for row in elem.iter()}
                        require(func==[ROOF_CODE] and labels.isdisjoint({'Door','Opening','Window','BuildingPart',
                                'BuildingInstallation','IntBuildingInstallation','OuterFloorSurface','OuterCeilingSurface','ClosureSurface'}),
                                f'Independent shape or structure is present: {identifier}')
                        found[identifier] = surfaces(elem)
                    elem.clear()
                if elem.tag.endswith('}cityObjectMember') and len(chain)>1:
                    chain[-2].remove(elem)
                chain.pop()
                if found.keys()==CANOPIES.keys()|{DEFERRED}:
                    return found
    raise ValueError('The authoritative archive lacks an exact scoped object')


def plan_of(row, origin):
    require(len(row['rings'])==1 and row['polygonId'], 'This repair requires exact measured simple roof and ground rings')
    return localise(row['rings'][0][:-1],origin)


def roof_collision(model, shell, counts):
    roofs,wall_count,triangle_count,_,_ = counts
    origin = model['originUtm']
    require({kind:len(rows) for kind,rows in shell.items()}=={'RoofSurface':roofs,'WallSurface':wall_count,'GroundSurface':1},
            f'Unexpected survey topology: {model["cityGmlId"]}')
    ground = shell['GroundSurface'][0]
    require({row[2] for row in ground['rings'][0]}=={origin[2]}, 'Surveyed ground is not the unchanged model datum')
    floor = polygon(plan_of(ground,origin))
    roof = {row['polygonId']:plan_of(row,origin) for row in shell['RoofSurface']}
    require(len(roof)==roofs and all(polygon(row).is_valid for row in roof.values()), 'Invalid measured roof planes')
    plan = union_all([polygon(ring) for ring in roof.values()])
    require(floor.is_valid and plan.is_valid and floor.symmetric_difference(plan).area<.000001
            and abs(sum(polygon(row).area for row in roof.values())-plan.area)<.000001,
            'The measured roof planes do not form one nonoverlapping ground-closure footprint')
    boundary = plan.boundary.buffer(.0001)
    vertices = {p for ring in roof.values() for p in ring}
    traces, sources = [], []
    for row in shell['WallSurface']:
        points = plan_of(row,origin)
        bases = {p[:2] for p in points if p[2]==0.}
        require(len(bases)==2 and bases=={p[:2] for p in points}
                and all(p[2]==0. or p in vertices for p in points),
                f'Wall is not merely the surveyed vertical roof-to-ground closure: {row["polygonId"]}')
        trace = LineString(sorted(bases))
        require(trace.difference(boundary).length<.000001, f'Wall has an independent trace: {row["polygonId"]}')
        traces.append(trace)
        sources.append(row['polygonId'])
    require(plan.boundary.difference(union_all(traces).buffer(.0001)).length<.000001,
            'Walls do not line the entire roof closure')

    visuals = [row for row in model['visualSurfaces'] if row.get('kind')=='roof']
    require(len(visuals)==1 and len(visuals[0]['faces'])==triangle_count, 'Unexpected source roof visual geometry')
    visual = visuals[0]
    cover = defaultdict(list)
    slabs = []
    for face in visual['faces']:
        points = [visual['vertices'][ix] for ix in face]
        require(len(points)==3, 'Expected triangulated source roof')
        matches = [pid for pid,vertices in roof.items() if {tuple(p) for p in points}.issubset(vertices)]
        require(len(matches)==1, 'Roof triangle is not a unique exact source measurement')
        cover[matches[0]].append(polygon(points))
        slabs.append({'top':points,'thickness':ROOF_THICKNESS_M})
    require(cover.keys()==roof.keys(), 'A surveyed roof plane has no visual triangles')
    for pid, triangles in cover.items():
        fixed = union_all(triangles)
        require(polygon(roof[pid]).symmetric_difference(fixed).area<.000001
                and abs(sum(t.area for t in triangles)-fixed.area)<.000001, 'Roof triangle plan coverage changed')
    return visual, slabs, {'roofPolygonIds':list(roof),'groundClosurePolygonId':ground['polygonId'],
        'excludedGroundClosureWallIds':sources, 'roofPlanM2':plan.area,'roofTriangleCount':len(slabs),'datumMnhn':origin[2],
        'minimumRoofCollisionMnhn':origin[2]+min(p[2]-ROOF_THICKNESS_M for slab in slabs for p in slab['top']),
        'maxRoofMnhn':origin[2]+max(p[2] for slab in slabs for p in slab['top']), 'measuredPillarsPresent':False}


def apply_shell(model, shell):
    counts = CANOPIES[model['cityGmlId']]
    visual,slabs,evidence = roof_collision(model,shell,counts)
    _,_,_,nslots,nroad = counts
    interior = model['interior']
    slots = [slot['id'] for slot in interior.get('lootSlots',[])]
    artificial_door = interior.get('entrance')
    require(len(slots)==nslots and len(model.get('roadway',{}).get('faces',[]))==nroad
            and (artificial_door is not None)==bool(nroad), 'The previously verified interior baseline changed')
    model.pop('roadway',None)
    model['interior'] = {'status':'surveyed_overhead_structure','lootSlots':[]}
    model['visualSurfaces'] = [visual]
    model['collisionComponents'],model['collisionLimits'] = [],[]
    model['roofCollisionSlabs'] = slabs
    model['collisionBottom'] = min(p[2]-ROOF_THICKNESS_M for slab in slabs for p in slab['top'])
    model['collisionTop'] = max(p[2] for slab in slabs for p in slab['top'])
    return {**evidence,'name':model['name'],'removedSourceLootSlotIds':slots,'removedArtificialDoor':artificial_door,
            'removedArtificialRoadwayFaces':nroad,'roofModeledThicknessM':ROOF_THICKNESS_M}


def derive(args):
    old_geometry, old_placement = args.geometry/'geometry.json', args.placements
    predecessor = args.geometry/'shared-roof-geometry-proof.json'
    prior, review = read_json(predecessor), read_json(args.review)
    require(prior['format']=='berlin-5818-shared-roof-single-collision-owner-1' and prior['tile']==TILE
            and prior['repairedGeometrySha256']==file_sha256(old_geometry)==review['sourceGeometrySha256']
            and prior['sourcePlacementFileSha256']==file_sha256(old_placement), 'Expected the verified ordinary shared-roof descendant')
    shells = measured_shells(args.archive)
    geo, placement = read_json(old_geometry),read_json(old_placement)
    models = {row['cityGmlId']:row for row in geo['buildings'] if row['cityGmlId'] in CANOPIES}
    places = {row['id']:row for row in placement['buildings'] if row['id'] in CANOPIES}
    require(len(geo['buildings'])==len(placement['buildings'])==713 and models.keys()==places.keys()==CANOPIES.keys(),
            'The complete exact source tile and all five listed canopies are required')
    fixed = {}
    for key, model in models.items():
        require(places[key]['interior']==model['interior'], 'Placement interior does not match the pre-existing source model')
        fixed[key] = apply_shell(model,shells[key])
        places[key]['interior'] = model['interior']
    cIE = shells[DEFERRED]
    elevated = [row for row in cIE['WallSurface'] if min(p[2] for p in row['rings'][0])>40.143]
    require(len(elevated)==2, 'The separately held canopy elevated surfaces changed')
    require_new(args.out)
    with TemporaryDirectory(prefix='.5818-perimeter-canopies.',dir=args.out.parent) as temp:
        result = Path(temp,'sealed')
        result.mkdir()
        write_json(result/'geometry.json',geo)
        write_json(result/'placements.json',placement)
        write_json(result/'perimeter-canopy-geometry-proof.json',{
            'format':'berlin-5818-perimeter-only-surveyed-canopies-1','tile':TILE,'sourceGeometryPredecessorProofSha256':file_sha256(predecessor),
            'sourceGeometrySha256':file_sha256(old_geometry),'priorPlacementFileSha256':file_sha256(old_placement),
            'priorCollisionReviewSha256':file_sha256(args.review),'repairedGeometrySha256':file_sha256(result/'geometry.json'),
            'effectivePlacementFileSha256':file_sha256(result/'placements.json'),'officialArchiveSha256':ARCHIVE_SHA256,
            'canopies':fixed,'modeledThicknessM':ROOF_THICKNESS_M,'noChangesToOtherBuildingGeometry':708,
            'deferredElevatedRoofInterface':{'officialId':DEFERRED,'surveyedSurfaces':elevated},'nativeValidationPending':True})
        require_new(args.out)
        result.rename(args.out)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('geometry','placements','archive','review','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    derive(parser.parse_args())


if __name__=='__main__':
    main()
