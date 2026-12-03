#!/usr/bin/env python3
"""Add exact visual-outline, normal-extruded raised interfaces to two existing city MLODs."""

import argparse
from hashlib import sha256
from math import hypot, isclose
from pathlib import Path
from shutil import copytree
from struct import iter_unpack, pack, unpack_from
from subprocess import run
from tempfile import TemporaryDirectory

from shapely import union_all
from shapely.geometry import MultiPoint, box

from package_catalog import file_sha256, read_json, require_new, write_json
from repair_berlin_5810_surveyed_canopies import ROOF_THICKNESS_M
from repair_berlin_5818_gabled_canopy import CANOPY as CIE
from repair_berlin_5818_multipart_canopy import CANOPY as BCD, localise
from review_repaired_berlin_city_overlaps import door_probe, flat_height, player_headroom, solid_parts
from seal_berlin_5810_canopy_mlods import f32
from seal_berlin_5818_shared_roof import COLLISION_LODS, collision_groups
from stage_city_batch import reflink_file
from verify_city_wrp import require


MODELS = (BCD,CIE)
THICKNESS = ROOF_THICKNESS_M


def vector(a,b):
    return [y-x for x,y in zip(a,b,strict=True)]


def dot(a,b):
    return sum(x*y for x,y in zip(a,b,strict=True))


def orientation(a,b,c):
    u,v = vector(a,b),vector(a,c)
    cross = [u[(i+1)%3]*v[(i+2)%3]-u[(i+2)%3]*v[(i+1)%3] for i in range(3)]
    length = hypot(*cross)
    require(length>.0001,'Degenerate measured face')
    return [n/length for n in cross]


def solid(outside, inside):
    normal = orientation(*outside)
    require(dot(normal,vector(outside[0],inside[0]))<0.,'Extrusion crosses the measured exterior in the wrong direction')
    faces = [[0,1,2],[5,4,3]]
    for i,j in ((0,1),(1,2),(2,0)):
        faces.extend([[i,i+3,j+3],[i,j+3,j]])
    return {'vertices':outside+inside,'faces':faces}


def wall_solids(points, welds):
    normal = orientation(*points[:3])
    require(all(abs(dot(normal,vector(points[0],point)))<.000001 for point in points), 'Measured polygon is not planar')
    native = [tuple(f32(c) for c in point) for point in points]
    inward = [welds.get(point,tuple(f32(p-THICKNESS*n) for p,n in zip(point,normal,strict=True))) for point in points]
    thicknesses = [dot(normal,vector(a,b)) for a,b in zip(inward,native,strict=True)]
    require(all(abs(value-THICKNESS)<.000003 for value in thicknesses), 'Native encoding loses the modeled normal thickness')
    require(len(points) in (3,4), 'Expected a measured triangle or quadrilateral')
    solids = [solid([native[i] for i in face],[inward[i] for i in face]) for face in [[0,i,i+1] for i in range(1,len(points)-1)]]
    return solids,normal,thicknesses


def roof_solids(model):
    result = []
    for slab in model['roofCollisionSlabs']:
        top = [tuple(f32(c) for c in point) for point in slab['top']]
        if orientation(*top)[2]<0.:
            top[1],top[2] = top[2],top[1]
        bottom = [(e,n,f32(z-f32(slab['thickness']))) for e,n,z in top]
        result.append(solid(top,bottom))
    return result


def edges(points):
    return {tuple(sorted((tuple(a),tuple(b)))) for a,b in zip(points,points[1:]+points[:1],strict=True)}


def make_wall_models(model, walls, roofs):
    origin = model['originUtm']
    roof_edges = {edge:row['polygonId'] for row in roofs for edge in edges(localise(row['rings'][0][:-1],origin))}
    surveyed = {row['polygonId']:localise(row['surveyedRingUtm'][:-1],origin) for row in walls}
    roof_groups = roof_solids(model)
    normals = {name:orientation(*points[:3]) for name,points in surveyed.items()}
    welds, shared_inner = {}, []
    ordered = list(surveyed.items())
    for i,(current,points) in enumerate(ordered):
        for other,opposite in ordered[:i]:
            common = edges(points)&edges(opposite)
            if not common:
                continue
            first,second = normals[current],normals[other]
            require(dot(first,second)>.999999, 'Unsupported sharp junction between two raised faces')
            combined = [(a+b)/2 for a,b in zip(first,second,strict=True)]
            for edge in common:
                for point in edge:
                    require(point not in welds,'More than two raised faces meet at the same seam corner')
                    shared = tuple(f32(c-THICKNESS*n) for c,n in zip(point,combined,strict=True))
                    shift = max(hypot(*vector(shared,[c-THICKNESS*n for c,n in zip(point,normal,strict=True)]))
                                for normal in (first,second))
                    require(shift<.000003,'Interior edge weld exceeds its native position tolerance')
                    welds[point] = shared
                shared_inner.append({welds[point] for point in edge})
    records, emitted = [],[]
    for identifier, surface in surveyed.items():
        members,normal,actual = wall_solids(surface,welds)
        world = [{**mesh,'vertices':[[coord+base for coord,base in zip(point,origin,strict=True)] for point in mesh['vertices']]}
                 for mesh in members]
        active = edges(surface)
        matching = active&roof_edges.keys()
        require(len(matching)==2, 'The independently measured wall lost one of its exact roof seams')
        seams = []
        for edge in sorted(matching):
            native_edge = {tuple(f32(c) for c in point) for point in edge}
            require(any(native_edge<=set(mesh['vertices'][:3]) for mesh in roof_groups)
                    and any(native_edge<=set(mesh['vertices'][:3]) for mesh in members), 'A physical seam endpoint diverged in native encoding')
            seams.append({'roofPolygonId':roof_edges[edge],'localEdge':edge,'separationAtBothNativeEndsM':0.})
        shared = [edge for other,points in surveyed.items() if other!=identifier for edge in sorted(active&edges(points))]
        records.append({'polygonId':identifier,'measuredNormal':normal,'modeledThicknessM':THICKNESS,'encodedThicknessRangeM':[min(actual),max(actual)],
            'measuredRoofEdges':seams,'sharedWallEdgesLocal':shared,
            'sharedInwardWallEdgesLocal':[[welds[p] for p in edge] for edge in shared],'worldSolids':world})
        emitted.extend(members)
    for record in records:
        for edge in record['sharedWallEdgesLocal']:
            native_edge = {tuple(f32(c) for c in point) for point in edge}
            require(sum(native_edge<=set(mesh['vertices'][:3]) for mesh in emitted)==2,'Adjacent wall bodies no longer share exact exterior edge')
    for inside in shared_inner:
        require(sum(inside<=set(mesh['vertices'][3:]) for mesh in emitted)==2,
                'Adjacent wall bodies no longer share exact interior edge')
    return roof_groups,emitted,records


def verify_clearance(model, records, candidates):
    facts = []
    for record in records:
        solids = record['worldSolids']
        plan = union_all([MultiPoint([p[:2] for p in mesh['vertices']]).convex_hull for mesh in solids])
        heights = [p[2] for mesh in solids for p in mesh['vertices']]
        low,high = min(heights),max(heights)
        own_headroom = player_headroom(model)
        require(low>own_headroom, 'An elevated face intrudes into its own modeled lower area')
        evidence = []
        for candidate in candidates:
            if candidate['cityGmlId']==model['cityGmlId']:
                continue
            origin = candidate['originUtm']
            corners = [p for shape in candidate['collisionComponents'] for p in shape]
            corners.extend(p[:2] for slab in candidate.get('roofCollisionSlabs',[]) for p in slab['top'])
            if not corners:
                continue
            limits = box(origin[0]+min(p[0] for p in corners),origin[1]+min(p[1] for p in corners),
                         origin[0]+max(p[0] for p in corners),origin[1]+max(p[1] for p in corners))
            # Include the 1.5 m range of the door probe even if its own body begins farther away.
            if not plan.intersects(limits.buffer(2.)):
                continue
            pieces = solid_parts(candidate)
            if not pieces:
                continue
            overlap = plan.intersection(union_all([shape for shape,_,_ in pieces])).area
            clearance = low-player_headroom(candidate)
            if overlap>.00000001:
                require(clearance>0., f'Measured wall {record["polygonId"]} could intrude into {candidate["cityGmlId"]} headroom')
            # Each convex projected enclosure is deliberately a worst-case bound on these angled solids.
            bounds = [(MultiPoint([p[:2] for p in mesh['vertices']]).convex_hull,
                       flat_height(min(p[2] for p in mesh['vertices'])),flat_height(max(p[2] for p in mesh['vertices']))) for mesh in solids]
            door = door_probe(candidate,bounds)
            require(door is None or door['maximumBlockedWidthM']==0., 'An added raised face obstructs an existing doorway')
            if overlap>.00000001 or door:
                evidence.append({'officialId':candidate['cityGmlId'],'projectedContactM2':overlap,
                                 'clearanceAboveModeledHeadroomM':clearance,'doorProbeConservativeBounds':door})
        facts.append({'polygonId':record['polygonId'],'encodedCollisionAltitudeMnhn':[low,high],
                      'clearanceAboveOwnModeledHeadroomM':low-own_headroom,'otherModelChecks':evidence})
    return facts


def slices(data):
    require(data[:4]==b'MLOD','Expected an editable P3D')
    pos,result = 12,[]
    for _ in range(unpack_from('<I',data,8)[0]):
        start = pos
        magic,_,_,npoints,nnormals,nfaces,_ = unpack_from('<4s6I',data,pos)
        require(magic==b'P3DM','Unsupported editable LOD')
        pos += 28
        points = []
        for i in range(npoints):
            e,z,n = unpack_from('<3f',data,pos+16*i)
            points.append((e,n,z))
        pos += npoints*16 + nnormals*12
        faces = []
        for _ in range(nfaces):
            length = unpack_from('<I',data,pos)[0]
            faces.append([unpack_from('<I',data,pos+4+16*i)[0] for i in range(length)])
            pos += 72
            for _ in range(2):
                pos = data.index(b'\0',pos)+1
        tag_base = pos
        groups, end = collision_groups(data,points,faces,pos)
        tags = []
        pos += 4
        while pos<end:
            name_end = data.index(b'\0',pos+1)
            name = data[pos+1:name_end]
            size = unpack_from('<I',data,name_end+1)[0]
            next_pos = name_end+5+size
            tags.append((name,data[pos:next_pos],data[name_end+5:next_pos]))
            pos = next_pos
        require(pos==end, 'LOD tags have inconsistent boundaries')
        resolution = unpack_from('<f',data,pos)[0]
        pos += 4
        kind = next((name for value,name in COLLISION_LODS.items() if isclose(value,resolution,rel_tol=1e-7)), None)
        result.append({'kind':kind,'resolution':resolution,'points':npoints,'normals':nnormals,'faces':nfaces,
                       'groups':groups,'preamble':data[start:tag_base+4],'tags':tags,'raw':data[start:pos]})
    require(pos==len(data), 'Unexpected bytes after the editable model')
    return result


def property_tags(lod):
    return [raw for name,raw,_ in lod['tags'] if name==b'#Property#']


def merge(original, donor, joint):
    old,new = slices(original),slices(donor)
    replacements = {lod['kind']:lod for lod in new if lod['kind']}
    payload = bytearray(original[:12])
    for lod in old:
        if not lod['kind']:
            require(not isclose(lod['resolution'],3e15,rel_tol=1e-7),'A measured canopy must not retain an artificial Roadway')
            payload.extend(lod['raw'])
            continue
        collision = replacements[lod['kind']]
        require(collision['resolution']==lod['resolution'] and collision['groups']==joint,
                'Donor collision vertices do not match exact roof and wall sources')
        # Preserve the city house properties. The temporary road donor's properties and Roadway are excluded.
        require(len(property_tags(lod))==3,'Unexpected existing house properties')
        tags = [raw for name,raw,_ in collision['tags'] if name.startswith(b'component')]
        if lod['kind']=='Geometry':
            mass = [(raw,value) for name,raw,value in collision['tags'] if name==b'#Mass#']
            require(len(mass)==1 and len(mass[0][1])==collision['points']*4
                    and abs(sum(value[0] for value in iter_unpack('<f',mass[0][1]))-1000.)<.001,
                    'Refusing invalid static geometry mass')
            tags.append(mass[0][0])
        tags.extend(property_tags(lod))
        tags.extend(raw for name,raw,_ in lod['tags'] if name==b'#EndOfFile#')
        payload.extend(collision['preamble']+b''.join(tags)+pack('<f',lod['resolution']))
    final = slices(bytes(payload))
    require([lod['raw'] for lod in final if not lod['kind']]==[lod['raw'] for lod in old if not lod['kind']]
            and {lod['kind'] for lod in final if lod['kind']}==set(COLLISION_LODS.values()),
            'Visual LOD bytes, original form, or full collision coverage changed')
    for a,b in zip(old,final,strict=True):
        if a['kind']:
            require(property_tags(a)==property_tags(b) and b['groups']==joint, 'Native house properties or exact closed solids changed')
    return bytes(payload),final


def point_groups(vertices):
    return sorted(tuple(sorted(tuple(f32(c) for c in p) for p in solid_['vertices'])) for solid_ in vertices)


def run_export(args):
    cie_path = args.geometry/'gabled-canopy-geometry-proof.json'
    bcd_path = args.bcd/'multipart-canopy-proof.json'
    state = read_json(args.prior/'mlod-tile-state.json')
    cie,bcd = read_json(cie_path),read_json(bcd_path)
    source = args.geometry/'geometry.json'
    places = args.geometry/'placements.json'
    prior_manifest = args.prior/'manifest.json'
    manifest = read_json(prior_manifest)
    ancestor = read_json(args.prior/'gabled-canopy-native-source-seal.json')
    require(state['format']=='berlin-city-mlod-tile-1' and state['models']==len(manifest['buildings'])==713
            and state['gabledCanopyGeometryProofSha256']==file_sha256(cie_path)
            and state['multipartCanopyGeometryProofSha256']==file_sha256(bcd_path)
            and state['effectivePlacementFileSha256']==cie['repairedPlacementFileSha256']==file_sha256(places)
            and manifest['sourceGeometrySha256']==cie['repairedGeometrySha256']==file_sha256(source)
            and state['files']['manifest.json']==ancestor['sealedMlodManifestSha256']==file_sha256(prior_manifest)
            and ancestor['sealedMlodTileStateSha256']==file_sha256(args.prior/'mlod-tile-state.json')
            and ancestor['placement']['unchangedPlacements']==713 and ancestor['placement']['unchangedProxyRetirements']==252,
            'Expected the exact cIE/BCD verified ancestor')
    survey = {CIE:(cie['survey']['raisedGables'],cie['survey']['roofPolygons']),
              BCD:(bcd['canopy']['elevatedRoofInterfacesPreservedAsVisual'],[row for part in bcd['canopy']['parts'].values() for row in part['roofPolygons']])}
    geometry = read_json(source)
    selected = {row['cityGmlId']:row for row in geometry['buildings'] if row['cityGmlId'] in MODELS}
    require(len(geometry['buildings'])==713 and selected.keys()==survey.keys(), 'Expected exactly two targets')
    require_new(args.out)
    with TemporaryDirectory(prefix='.5818-raised-interface.',dir=args.out.parent) as temp:
        location = Path(temp)
        target = location/'sealed'
        cohort = target/state['tile']
        target.mkdir()
        copytree(args.prior,cohort,copy_function=reflink_file)
        updates = dict(state['files'])
        facts = {}
        for record in manifest['buildings']:
            identifier = record['cityGmlId']
            if identifier not in MODELS:
                continue
            model = selected[identifier]
            old = args.prior/record['file']
            require(file_sha256(old)==record['sha256']==updates[record['file']]
                    and record['interior']==model['interior']=={'status':'surveyed_overhead_structure','lootSlots':[]},
                    'The original roof-only model or its placement identity changed')
            roof,skin,wall_evidence = make_wall_models(model,*survey[identifier])
            require(len(skin)==(7 if identifier==BCD else 2), 'Unexpected raised interface decomposition')
            checks = verify_clearance(model,wall_evidence,geometry['buildings'])
            baseline = {lod['kind']:lod['groups'] for lod in slices(old.read_bytes()) if lod['kind']}
            require(baseline.keys()==set(COLLISION_LODS.values())
                    and all(groups==point_groups(roof) for groups in baseline.values()), 'Original roof-only collision geometry changed')
            # The prebuilt helper needs a separate visual/Roadway fixture. Neither of those LODs enters the sealed result.
            fixture = {'vertices':[[120,120,0],[121,120,0],[120,121,0]],'faces':[[0,1,2]]}
            donor_in, donor_out = location/f'{identifier}.json',location/identifier
            donor_name = 'berlin_raised_interface_donor'
            write_json(donor_in,{'name':donor_name,'originUtm':model['originUtm'],
                'visual':{**fixture,'material':['stone']},'roadway':fixture,'colliders':roof+skin})
            result = run([args.writer,donor_in,donor_out],capture_output=True,text=True)
            require(result.returncode==0, f'Prebuilt closed-prism writer rejected {identifier}: {result.stderr.strip()}')
            blob, lods = merge(old.read_bytes(),(donor_out/'models'/f'{donor_name}.p3d').read_bytes(),point_groups(roof+skin))
            leaf = cohort/record['file']
            leaf.unlink()
            leaf.write_bytes(blob)
            old_sha = record['sha256']
            record['sha256'] = updates[record['file']] = file_sha256(leaf)
            record['collisionComponents'] = len(roof)+len(skin)
            for lod in lods:
                if lod['kind']:
                    record['lods'][lod['kind']] = {'components':len(lod['groups']),'faces':lod['faces'],'vertices':lod['points']}
            model['raisedInterfacePrisms'] = skin
            facts[identifier] = {'modelPath':record['nativeModelPath'],'priorMlodSha256':old_sha,'repairedMlodSha256':record['sha256'],
                'preservedRoofPrisms':len(roof),'newRaisedInterfacePrisms':len(skin),'verifiedCollisionLods':sorted(baseline),
                'preservedVisualLodSha256':[sha256(lod['raw']).hexdigest() for lod in lods if not lod['kind']],
                'raisedInterfaces':wall_evidence,'boundedClearanceChecks':checks,'prebuiltWriterReport':result.stdout.strip()}
        require(facts.keys()==survey.keys(),'Exactly two MLOD replacements are required')
        write_json(target/'geometry.json',geometry)
        manifest['sourceGeometrySha256'] = file_sha256(target/'geometry.json')
        (cohort/'manifest.json').unlink()
        write_json(cohort/'manifest.json',manifest)
        updates['manifest.json'] = file_sha256(cohort/'manifest.json')
        require(len([name for name in updates if name.startswith('models/')])==713
                and {name for name,sha in state['files'].items() if updates[name]!=sha}==
                    {'manifest.json'}|{row['file'] for row in manifest['buildings'] if row['cityGmlId'] in MODELS}
                and all(file_sha256(cohort/name)==sha for name,sha in updates.items()),'Old or unrelated source assets changed')
        (cohort/'mlod-tile-state.json').unlink()
        write_json(cohort/'mlod-tile-state.json',{**state,'files':updates,'scope':'two_surveyed_raised_interface_collision_assemblies',
            'sourceGeometryBeforeRaisedInterfacesSha256':file_sha256(source),'sourceGeometryAfterRaisedInterfacesSha256':manifest['sourceGeometrySha256'],
            'raisedInterfaceWriterSha256':file_sha256(args.writer),'dedicatedRaisedInterfaceCollisionSourceVerified':True})
        write_json(cohort/'raised-interface-native-source-seal.json',{
            'format':'berlin-5818-measured-raised-interface-closed-volume-1','tile':state['tile'],'models':713,'unchangedMlods':711,
            'sourceGeometryAfterRaisedInterfacesSha256':manifest['sourceGeometrySha256'],'sealedManifestSha256':updates['manifest.json'],
            'sealedMlodTileStateSha256':file_sha256(cohort/'mlod-tile-state.json'),'sourceCieProofSha256':file_sha256(cie_path),
            'sourceBcdProofSha256':file_sha256(bcd_path),'prebuiltWriterSha256':file_sha256(args.writer),
            'unchangedPlacementFileSha256':file_sha256(places),'priorVerifiedPlacementPlan':ancestor['placement'],
            'nativeValidationPending':True,'modelsCheckedAgainstCandidateWallFootprint':713,
            'modeledNormalThicknessM':THICKNESS,'measuredSupportPillarsAdded':False,'repairedModels':facts})
        require_new(args.out)
        target.rename(args.out)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('geometry','bcd','prior','writer','out'):
        parser.add_argument('--'+name,type=Path,required=True)
    run_export(parser.parse_args())


if __name__=='__main__':
    main()
