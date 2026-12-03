#!/usr/bin/env python3
"""Distinguish a flat-ceiling failure from deficient headroom over the local floor."""

import argparse
import math
from collections import defaultdict
from pathlib import Path

import shapely
from shapely import affinity
from shapely.geometry import Polygon, box, shape

from city_interiors import DOOR_WIDTH, FLOOR_Y, WALL_THICKNESS, rectangle, surface, triangulated
from exact_collision_probe import as_f32
from expand import read_json, sha_file, write_json
from native_ground import NativeGround
from native_room_fit import (CEILING_CLEARANCE, CEILING_THICKNESS, MODEL_MARGIN, SurveyedRoof, affine_height,
                             clip_ring, native_floor_triangles)
from roof_overhead import RoofOverhead
from sweep_roofs import require


def shortages(model,ground):
    origin = model['originUtm']
    footprint = affinity.translate(shape(model['footprintUtm']),xoff=-origin[0],yoff=-origin[1])
    room = footprint.buffer(-WALL_THICKNESS,join_style=2)
    center = model['interior']['entrance']['localXYZ'][:2]
    inward = model['interior']['entrance']['inwardXY']
    throat = rectangle(center,(inward[1],-inward[0]),inward,DOOR_WIDTH/2,-.26,WALL_THICKNESS+.65)
    zone = room.union(footprint.intersection(throat))

    def elevation(x,z):
        return max(FLOOR_Y,ground.height(origin[0]+x,origin[1]+z)-origin[2]+FLOOR_Y)

    floor = surface([.33,.32,.30,1],native_floor_triangles(zone,ground,origin,triangulated),elevation)
    floor_max = max(p[2] for p in floor['vertices'])
    flat_ceiling = math.ceil((floor_max+CEILING_CLEARANCE+MODEL_MARGIN)*10000)/10000
    audited = RoofOverhead(model['visualSurfaces'],room,flat_ceiling)
    require(audited.reason=='measured_roof_below_ceiling' and audited.available is None,
            'Could not reproduce the original measured-height hold')
    target = CEILING_CLEARANCE+CEILING_THICKNESS+2*MODEL_MARGIN
    roofs = SurveyedRoof([{**row,'vertices':[[as_f32(v) for v in point] for point in row['vertices']]}
                          for row in model['visualSurfaces'] if row.get('kind')=='roof'])
    measured,blocked = [],[]
    low = math.inf
    witness = None
    for triangle in floor['faces']:
        corners = [floor['vertices'][ix] for ix in triangle]
        horizontal = [p[:2] for p in corners]
        part = Polygon(horizontal).intersection(room)
        floor_plane = affine_height(horizontal,[p[2] for p in corners])
        for ix in roofs.index.query(part,predicate='intersects'):
            overlap = part.intersection(roofs.index.geometries[ix])
            if overlap.area<=1e-10:
                continue
            measured.append(overlap)
            roof_plane = roofs.planes[ix]
            for x,z in shapely.get_coordinates(overlap):
                available = roof_plane(x,z)-floor_plane(x,z)
                if available<low:
                    low = available
                    witness = {'xLocal':x,'northLocal':z,'roofHeightLocal':roof_plane(x,z),'floorHeightLocal':floor_plane(x,z)}
            box_ring = list(box(*overlap.bounds).exterior.coords)[:-1]
            insufficient = clip_ring(box_ring,[target+floor_plane(x,z)-roof_plane(x,z) for x,z in box_ring])
            if len(insufficient)>=3:
                deficit = overlap.intersection(Polygon(insufficient))
                if deficit.area>0.:
                    blocked.append(deficit)
    require(witness is not None, 'No measured roof/floor overlap')
    unavailable = shapely.union_all(blocked).area
    return {'flatCeilingBottomLocalM':flat_ceiling,'lowestMeasuredRoofLocalM':audited.minimum,
            'uniformCeilingClearanceDeficitM':flat_ceiling+CEILING_THICKNESS+MODEL_MARGIN-audited.minimum,
            'minimumLocalRoofMinusFloorM':low,'witnessCorner':witness,'localHeightTargetM':target,
            'roomAreaBelowLocalTargetM2':unavailable,
            'roomAreaWithoutRetainedMeasuredProjectionM2':room.difference(shapely.union_all(measured)).area,
            'localMethodOnlyInvestigated':True,'holdRetained':True}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('batch','terrain','probe','out'):
        parser.add_argument(key,type=Path)
    args=parser.parse_args()
    require(not args.out.exists(),'Use a new receipt')
    report=read_json(args.probe)
    plan=read_json(args.batch/'batch-plan.json')
    require(report['scope']['terrainSha256']==plan['terrainWrpSha256']==sha_file(args.terrain)
            and report['scope']['geometryPlanSha256']==sha_file(args.batch/'batch-plan.json'), 'The original terrain or geometry plan changed')
    rows=defaultdict(list)
    for row in report['rows']:
        if row['result']=='measured_roof_below_ceiling':
            rows[row['tile']].append(row)
    result=[]
    with NativeGround(args.terrain,plan['terrainBounds']) as ground:
        for tile,holds in sorted(rows.items()):
            path=args.batch/tile/'geometry.json'
            require(all(row['sourceGeometrySha256']==sha_file(path) for row in holds),'Expected the exact held building source')
            wanted={row['id'] for row in holds}
            models={row['cityGmlId']:row for row in read_json(path)['buildings'] if row['cityGmlId'] in wanted}
            require(models.keys()==wanted,'A held ID is missing')
            for row in holds:
                result.append({'id':row['id'],'tile':tile,**shortages(models[row['id']],ground)})
    area_holds=[{'id':row['id'],'tile':row['tile'],'originalRoofGapM2':row['originalRoofGapM2'],
                 'largestOpenRoofGapRadiusM':row['largestOpenRoofGapRadiusM'],
                 'originalRoofWithinOneMillimetre':row['originalRoofWithinOneMillimetre']} for row in report['rows']
                if row['result']=='original_raw_survey_gap_too_large']
    write_json(args.out,{'format':'berlin-new-roof-measured-plane-held-height-diagnosis-1','roofSampleProofSha256':sha_file(args.probe),
                         'uniformCeilingHeightHolds':result,'originalSurveySeamAreaHolds':area_holds,'replacementModelsWritten':0})
    for row in result:
        print(row['id'],row['uniformCeilingClearanceDeficitM'],row['minimumLocalRoofMinusFloorM'],row['roomAreaBelowLocalTargetM2'])


if __name__=='__main__':
    main()
