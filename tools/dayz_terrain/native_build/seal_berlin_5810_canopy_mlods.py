#!/usr/bin/env python3
"""Seal two re-exported canopy MLODs with the other byte-exact 5810 models."""

import argparse
from collections import Counter
from math import isclose
from pathlib import Path
from shutil import copyfile, copytree
from struct import pack, unpack, unpack_from
from tempfile import TemporaryDirectory

from package_catalog import file_sha256, read_json, require_new, write_json
from stage_city_batch import reflink_file
from verify_city_wrp import require


def f32(value):
    return unpack('<f', pack('<f', value))[0]


def roof_geometry_readback(path, slabs, *, visuals=None):
    data = path.read_bytes()
    require(data[:4] == b'MLOD', f'Expected editable roof MLOD: {path.name}')
    cursor = 12
    lods = unpack_from('<I', data, 8)[0]
    checked_lods = {1e13: 'Geometry', 6e15: 'View Geometry', 7e15: 'Fire Geometry'}
    collision_groups = {}
    close_visuals = []
    for _ in range(lods):
        code, _, _, npoints, nnormals, nfaces, _ = unpack_from('<4s6I', data, cursor)
        require(code == b'P3DM', f'Unsupported source LOD {path.name}')
        cursor += 28
        points = []
        for i in range(npoints):
            x, z, y = unpack_from('<3f', data, cursor+16*i)
            points.append((x,y,z))
        cursor += npoints*16 + nnormals*12
        faces = []
        for _ in range(nfaces):
            count = unpack_from('<I', data, cursor)[0]
            faces.append([unpack_from('<I', data, cursor+4+16*i)[0] for i in range(count)])
            cursor += 72
            for _ in range(2):
                cursor = data.index(b'\0',cursor)+1
        require(data[cursor:cursor+4] == b'TAGG', 'Invalid roof MLOD tag list')
        cursor += 4
        selections = []
        while True:
            end = data.index(b'\0',cursor+1)
            name = data[cursor+1:end]
            size = unpack_from('<I', data, end+1)[0]
            weights = data[end+5:end+5+size]
            cursor = end+5+size
            if name == b'#EndOfFile#':
                break
            if name.startswith(b'component'):
                selected = {i for i in range(npoints) if weights[i]}
                group = [face for face in faces if all(i in selected for i in face)]
                edges = Counter(tuple(sorted((a,b))) for face in group for a,b in zip(face, face[1:]+face[:1], strict=True))
                require(len(selected)==6 and len(group)==8 and all(count==2 for count in edges.values()),
                        'Reopened roof collision includes an open or invalid prism')
                selections.append(sorted(points[i] for i in selected))
        resolution = unpack_from('<f',data,cursor)[0]
        cursor += 4
        require(not isclose(resolution, 3e15, rel_tol=1e-7), 'A roof-only asset has a synthetic walking surface')
        if visuals is not None and isclose(resolution, 1, rel_tol=1e-7):
            close_visuals.append(sorted(tuple(sorted(points[i] for i in face)) for face in faces))
        for value, name in checked_lods.items():
            if isclose(resolution, value, rel_tol=1e-7):
                require(name not in collision_groups, f'Duplicate roof LOD: {name}')
                collision_groups[name] = selections
                break
    require(cursor == len(data), 'Unexpected bytes after the roof MLOD')
    expected=[]
    for slab in slabs:
        top = [tuple(f32(c) for c in p) for p in slab['top']]
        lower = [(e,n,f32(z-f32(slab['thickness']))) for e,n,z in top]
        expected.append(sorted(top+lower))
    require(collision_groups.keys() == set(checked_lods.values())
            and all(sorted(groups) == sorted(expected) for groups in collision_groups.values()),
            'MLOD collision changes a measured roof vertex or its explicit thickness')
    result = {'closedCollisionPrisms':len(expected), 'roofVertexCoordinatesExactInFloat32':True,
              'modeledRoadwayAbsent':True, 'readbackLowestCollisionZ': min(p[2] for group in expected for p in group),
              'checkedCollisionLods':list(collision_groups)}
    if visuals is not None:
        triangles = sorted(tuple(sorted(tuple(f32(value) for value in mesh['vertices'][i]) for i in face))
                           for mesh in visuals for face in mesh['faces'])
        require(close_visuals == [triangles], 'MLOD visual faces do not match exact measured Float32 triangles')
        result['verifiedVisualTriangles'] = len(triangles)
    return result


def seal(args):
    geometry_path = args.geometry / 'geometry.json'
    recipe_path = args.geometry / 'canopy-geometry-proof.json'
    source = read_json(recipe_path)
    models = {row['name']: row for row in read_json(geometry_path)['buildings'] if row.get('roofCollisionSlabs')}
    review = read_json(args.review)
    require(source['repairedSourceGeometrySha256'] == file_sha256(geometry_path) == review['sourceGeometrySha256']
            and review['allPlanarPairsExaminedAgainstSourcePrisms'] == 95
            and all(row['resolvedClass'] in ('seam_or_disjoint_prisms','measured_roof_overlap_above_modeled_walkable_floor_headroom')
                    for row in review['materialPlanPairsAndDoorBlockers'])
            and all(not row['actualDoorBodyProbe']['maximumBlockedWidthM'] for row in review['priorOutwardDoorlineCases']),
            'The derivative still has a blocking ground/floor source overlap or lacks the completed source probe')
    old_manifest, new_manifest = (read_json(folder / 'manifest.json') for folder in (args.prior, args.repaired))
    old_state = read_json(args.prior/'mlod-tile-state.json')
    patches = {r['name']:r for r in new_manifest['buildings']}
    require(new_manifest['sourceGeometrySha256']==source['repairedSourceGeometrySha256']
            and old_state['files']['manifest.json']==file_sha256(args.prior/'manifest.json')
            and old_state['originalPlacementFileSha256']==source['unchangedPlacementFileSha256']
            and len(old_manifest['buildings'])==1107 and len(patches)==2 and patches.keys()==models.keys(),
            'Recovered MLOD manifests do not match the two exact canopy aliases')
    require_new(args.out)
    with TemporaryDirectory(prefix='berlin-5810-roof-repair.',dir=args.out.parent) as temp:
        target=Path(temp,'sealed')
        copytree(args.prior, target, copy_function=reflink_file)
        hashes=dict(old_state['files'])
        model_receipts=[]
        for index, row in enumerate(old_manifest['buildings']):
            if row['name'] not in patches:
                continue
            replacement=patches[row['name']]
            keys=('name','cityGmlId','className','tile','nativeModelPath','originUtm','dayzXYZ','file','interior')
            require(all(replacement[key]==row[key] for key in keys), 'A canopy WRP identity or local transform changed')
            leaf=args.repaired/replacement['file']
            evidence=roof_geometry_readback(leaf,models[row['name']]['roofCollisionSlabs'])
            require(file_sha256(leaf)==replacement['sha256'] and replacement['collisionComponents']==2,
                    'MLOD roof readback is not bound to the exact repaired model')
            destination=target/replacement['file']
            destination.unlink()
            copyfile(leaf,destination)
            hashes[replacement['file']]=replacement['sha256']
            old_manifest['buildings'][index]=replacement
            model_receipts.append({'officialId':row['cityGmlId'],'modelPath':row['nativeModelPath'],
                                   'originalMlodSha256':row['sha256'],'repairedMlodSha256':replacement['sha256'],**evidence})
        old_manifest['sourceGeometrySha256']=source['repairedSourceGeometrySha256']
        (target/'manifest.json').unlink()
        write_json(target/'manifest.json',old_manifest)
        hashes['manifest.json']=file_sha256(target/'manifest.json')
        require(len(model_receipts)==2 and len([n for n in hashes if n.startswith('models/')])==1107
                and all(file_sha256(target/name)==digest for name,digest in hashes.items()),
                'Sealed source lost or changed an unchanged model')
        (target/'mlod-tile-state.json').unlink()
        write_json(target/'mlod-tile-state.json', {**old_state,'files':hashes,
                    'scope':'measured_roof_collision_only_for_two_canopies',
                    'sourceCanopyGeometryProofSha256':file_sha256(recipe_path),
                    'roofAndDoorClearanceReviewSha256':file_sha256(args.review)})
        write_json(target/'canopy-native-source-seal.json',{
            'format':'berlin-5810-repaired-roof-mlod-cohort-1','sourceCanopyGeometryProofSha256':file_sha256(recipe_path),
            'sourceMlodManifestSha256':file_sha256(args.prior/'manifest.json'),'newMlodManifestSha256':hashes['manifest.json'],
            'unchangedPlacementFileSha256':source['unchangedPlacementFileSha256'],'sourceClearanceReviewSha256':file_sha256(args.review),
            'reusedExactOriginalMlods':1105,'repairedMlods':model_receipts,'models':1107,'nativeValidationPending':True})
        target.rename(args.out)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('geometry','review','prior','repaired','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    seal(parser.parse_args())


if __name__ == '__main__':
    main()
