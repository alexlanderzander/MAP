import hashlib, json, pathlib, sys
from collections import Counter
from shapely import affinity
from shapely.geometry import Point,shape
from city_interiors import FULL_ROOM_AREA, WALL_THICKNESS

base,proof,out=map(pathlib.Path,sys.argv[1:4])
bounds=pathlib.Path(sys.argv[4])
def read(p): return json.loads(p.read_bytes())
def sha(data): return hashlib.sha256(data).hexdigest()
plan_path=base/'batch-plan.json'; plan_bytes=plan_path.read_bytes()
plan=json.loads(plan_bytes); results=read(proof)
assert results['scope']['completedTiles']==171
assert sha(plan_bytes)==results['geometryPlanSha256']
assert sha(bounds.read_bytes())==results['districtBoundariesSha256']
district_names={r['id']:r['properties']['name'] for r in read(bounds)['features']}
import shapely
boundaries=shapely.STRtree([shape(r['geometry']) for r in read(bounds)['features']])
district_index=[r['id'] for r in read(bounds)['features']]
states={}
counts=Counter()
conditions=Counter()
district_conditions={}
sample=[]
for tile in plan['tiles'][:171]:
    name=tile['id']; folder=base/name
    state_bytes=(folder/'tile-state.json').read_bytes()
    state=json.loads(state_bytes); states[name]=sha(state_bytes)
    assert (state['tile']['tile'],state['tile']['bounds'],state['tile']['sourceUrl'])==(name,tile['bounds'],tile['url'])
    records=(folder/'placements.json').read_bytes()
    assert sha(records)==state['sha256']['placements.json']
    for model in json.loads(records)['buildings']:
        interior=model['interior']
        counts[interior.get('mode',interior['reason'] if 'reason' in interior else interior['status'])]+=1
        if interior.get('mode')!='entry_room': continue
        footprint=shape(model['footprintUtm']); x,_,z=model['dayzXYZ']
        local=affinity.translate(footprint,xoff=-plan['terrainBounds'][0]-x,yoff=-plan['terrainBounds'][1]-z)
        room=local.buffer(-WALL_THICKNESS,join_style=2)
        core=room.buffer(-.45)
        cx,cz,_=interior['entrance']['localXYZ']; nx,nz=interior['entrance']['inwardXY']
        remaining_core=core.geom_type=='Polygon' and core.covers(Point(cx+nx*.95,cz+nz*.95))
        district=sorted(((-footprint.intersection(boundaries.geometries[i]).area,int(i)) for i in boundaries.query(footprint)))[0][1]
        district=district_index[district]; dist=district_conditions.setdefault(district,Counter())
        key='large_connected_room' if footprint.area>FULL_ROOM_AREA and room.geom_type=='Polygon' else 'fragmented_room'
        conditions[key]+=1; dist[key]+=1
        if key=='large_connected_room' and remaining_core:
            conditions['viable_connected_core_at_existing_entrance']+=1
            dist['viable_connected_core_at_existing_entrance']+=1
            sample.append({'id':model['id'],'tile':name,'district':district,'name':model['name'],
                'footprintArea':round(footprint.area,5),'roomArea':round(room.area,5),
                'solidity':round(room.area/room.convex_hull.area,6),
                'oldEntryArea':interior['clearFloorAreaM2'],'anchor':model['dayzXYZ'],
                'door':interior['entrance'],'sourceGeometrySha256':state['sha256']['geometry.json']})
assert sha(json.dumps(states,sort_keys=True,separators=(',',':')).encode())==results['geometryCheckpointSetSha256']
assert counts['ground_floor']==results['interiorTotals']['wholeGroundFloorCandidates']
assert counts['entry_room']==results['interiorTotals']['localizedEntryRoomCandidates']
report={'sourcePlanSha256':sha(plan_bytes),'source171CheckpointsSha256':results['geometryCheckpointSetSha256'],
    'districtProofSha256':sha(proof.read_bytes()),'interiorTotals':results['interiorTotals'],'counts':counts,
    'entryRoomConditions':conditions,'districtEntryRoomConditions':{district_names[id]:v for id,v in district_conditions.items()},
    'viableCorePool':sample}
out.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({key:value for key,value in report.items() if key!='viableCorePool'},ensure_ascii=False,indent=2))
