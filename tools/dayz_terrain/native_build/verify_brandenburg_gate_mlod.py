#!/usr/bin/env python3
"""Independently read final MLOD face bytes after float32 WRP placement."""

import argparse
import json
from pathlib import Path
import math
import struct

import numpy as np

from prepare_brandenburg_gate import (
    CENTRAL_PARTS, MAX_VISUAL_CORNERS, MAX_VISUAL_POINTS, PARTS,
    pin_small_file, read_json, require, require_visual_budget, sha,
)


LOD_TYPES = {'visual': 1., 'visual_far': 3., 'solid': 1e13, 'roadway': 3e15, 'view': 6e15, 'fire': 7e15}


def lods(path, expected_sha):
    data = pin_small_file(path, expected_sha)
    magic, _, count = struct.unpack_from('<4s2I', data)
    require(magic == b'MLOD' and 0 < count <= 5, 'Expected editable P3D')
    at, found = 12, {}
    for _ in range(count):
        kind, _, _, vertices, normals, faces, _ = struct.unpack_from('<4s6I', data, at)
        require(kind == b'P3DM' and 0 < max(vertices, normals, faces) < 40000, 'Invalid editable LOD')
        at += 28
        xyz = np.ndarray((vertices, 3), dtype='<f4', buffer=data, offset=at, strides=(16, 4))
        at += 16 * vertices + 12 * normals
        polygons, face_indices = [], []
        for _ in range(faces):
            width = struct.unpack_from('<I', data, at)[0]
            require(width in (3, 4), 'Unexpected P3D polygon')
            indices = [struct.unpack_from('<I', data, at + 4 + 16 * j)[0] for j in range(width)]
            require(max(indices) < vertices, 'P3D face has an out-of-range vertex')
            polygons.append(xyz[indices].astype('f8'))
            face_indices.append(indices)
            at += 72
            for _ in range(2):
                end = data.find(b'\0', at, at + 1024)
                require(end != -1, 'Unterminated P3D face field')
                at = end + 1
        require(data[at:at + 4] == b'TAGG', 'Invalid P3D TAGG section')
        at += 4
        selections = {}
        while True:
            end = data.find(b'\0', at + 1, at + 1024)
            require(end > at + 1, 'Invalid P3D tag name')
            active = data[at]
            name = data[at + 1:end]
            length = struct.unpack_from('<I', data, end + 1)[0]
            payload = end + 5
            at = payload + length
            if name == b'#EndOfFile#':
                require(length == 0, 'Invalid P3D TAGG terminator')
                break
            if name.startswith(b'component'):
                require(active == 1 and name not in selections and length == vertices + faces,
                        'Unexpected component weights')
                flags = np.frombuffer(data, dtype=np.uint8, count=length, offset=payload)
                points = flags[:vertices] != 0
                selected_faces = np.flatnonzero(flags[vertices:])
                require(np.count_nonzero(points) >= 4 and len(selected_faces) >= 4
                        and np.all(flags <= 1), 'Empty or invalid collision component')
                require(all(points[face_indices[index]].all() for index in selected_faces),
                        'Selected face escapes its collision component')
                selections[name] = xyz[points].astype('f8'), selected_faces
        resolution = struct.unpack_from('<f', data, at)[0]
        at += 4
        label = next((name for name, value in LOD_TYPES.items() if math.isclose(resolution, value, rel_tol=1e-7)), None)
        require(label is not None and label not in found, 'Unexpected or duplicate P3D LOD')
        if selections:
            require(np.array_equal(
                np.sort(np.concatenate([faces for _, faces in selections.values()])), np.arange(len(polygons))),
                'Collision selections must cover every stored face exactly once')
        found[label] = polygons, {name: points for name, (points, _) in selections.items()}, vertices
    require(at == len(data), 'Unexpected trailing or unparsed MLOD data')
    return found


def verify(args):
    require(not args.output.exists() and not args.output.is_symlink(), 'Choose a new verification receipt')
    source = read_json(args.source_proof)
    manifest_path = args.editable / 'manifest.json'
    manifest = read_json(manifest_path)
    names = [f'berlin_brandenburger_tor_{part}' for part in PARTS]
    require(source['format'] == 'berlin-brandenburg-gate-editable-source-2'
            and manifest['format'] == 'berlin-city-direct-mlod-1' and manifest['world'] == 'berlinfull'
            and source['geometrySha256'] == manifest['sourceGeometrySha256']
            and [part['name'] for part in source['modelParts']] == names
            and [part['name'] for part in manifest['buildings']] == names
            and sum(part['visualTriangles'] for part in source['modelParts']) == source['visualTriangles'] == 33_936,
            'Incorrect MLOD source binding')
    require(source['nativeInputBudget'] == {'visualPoints': MAX_VISUAL_POINTS,
                                            'visualFaceCorners': MAX_VISUAL_CORNERS}, 'Changed native input budget')
    pin_small_file(args.geometry, source['geometrySha256'])
    require(source['placementYawDeg'] == 0 and [p['passage'] for p in source['passages']] == list(range(1, 6)),
            'Expected the five Gate corridors at the baked orientation')
    boxes = np.asarray([p['protectedLocalBox'] for p in source['passages']])
    require(boxes.shape == (5, 2, 3) and np.isfinite(boxes).all()
            and np.allclose(boxes[:, 1, :2] - boxes[:, 0, :2], [1.8, 16.])
            and np.all(boxes[:, 1, 2] - boxes[:, 0, 2] >= 2.18 - 1e-10), 'Invalid protected corridor bounds')
    angle = math.radians(source['sourceModelAxisDegBaked'])
    cos, sin = math.cos(angle), math.sin(angle)
    rotate = np.array([[cos, sin], [sin, -cos]])
    origin = np.asarray(source['world']['worldBaseDayzXYZ'])
    result = []
    for part, expected, model in zip(PARTS, source['modelParts'], manifest['buildings'], strict=True):
        actual_pose = np.asarray(model['dayzXYZ'], dtype='f4')
        source_pose = np.asarray(expected['dayzXYZ'], dtype='f4')
        require(expected['name'] == model['name'] and np.array_equal(actual_pose, source_pose),
                'Wrong Gate part or float32 WRP origin')
        require(part not in CENTRAL_PARTS or np.array_equal(actual_pose, origin.astype('f4')),
                'Split Gate center lost its shared placement pivot')
        model_file = f"models/{expected['name']}.p3d"
        require(model['file'] == model_file, 'Unexpected relative Gate model file')
        path = args.editable / model_file
        layers = lods(path, model['sha256'])
        require(set(layers) - {'visual_far'} == {'visual', 'solid', 'view', 'fire'}, 'Unexpected Gate MLOD set')
        require(len(layers['visual'][0]) == expected['visualTriangles'], 'MLOD visual count changed')
        pose = actual_pose.astype('f8')
        face_hits, solid_hits, bounds_by_lod, visual_budget = {}, {}, {}, {}

        def in_gate_frame(points):
            xyz = points + (pose - origin)
            return np.column_stack((xyz[:, [0, 2]] @ rotate, xyz[:, 1]))

        def envelope_hits(sets):
            minimum = np.asarray([points.min(axis=0) for points in sets])
            maximum = np.asarray([points.max(axis=0) for points in sets])
            hits = [int(np.count_nonzero(((maximum >= low) & (minimum <= high)).all(axis=1)))
                    for low, high in boxes]
            return hits, [minimum.min(axis=0).tolist(), maximum.max(axis=0).tolist()]

        for label, (polygons, components, points) in layers.items():
            if label in {'solid', 'view', 'fire'}:
                require(len(components) == len(expected['collisionParts']), f'Wrong stored component count for {label}')
                solid_hits[label], _ = envelope_hits([in_gate_frame(points) for points in components.values()])
                require(not any(solid_hits[label]), f"{model['name']} {label} has a solid overlapping a protected passage")
            else:
                require(not components, 'Visual LOD has unexpected collision selections')
                face_corners = sum(map(len, polygons))
                require_visual_budget(f"{model['name']} {label}", points, face_corners)
                if label == 'visual':
                    require(points == expected['visualPoints'] and face_corners == expected['visualFaceCorners'],
                            'Native source visual size differs from the partition proof')
                visual_budget[label] = {'points': points, 'faceCorners': face_corners}
            face_hits[label], bounds_by_lod[label] = envelope_hits([in_gate_frame(face) for face in polygons])
            require(not any(face_hits[label]), f"{model['name']} {label} blocks a protected passage")
        result.append({'name': model['name'], 'sha256': model['sha256'], 'poseF32DayzXYZ': pose.tolist(),
                       'maximumPlacementRoundingM': float(np.max(np.abs(pose - model['dayzXYZ']))),
                       'passageFaceAabbHitsByLod': face_hits, 'passageSolidAabbHitsByLod': solid_hits,
                       'boundsByLodInGateFrame': bounds_by_lod, 'visualBudgetByLod': visual_budget})
    proof = {'format': 'berlin-brandenburg-gate-independent-mlod-readback-2', 'manifestSha256': sha(manifest_path.read_bytes()),
             'sourceProofSha256': sha(args.source_proof.read_bytes()), 'readbackModels': result,
             'passagesVerifiedGeometrically': len(source['passages']), 'runtimeVerified': False, 'releaseApproval': False}
    with args.output.open('x') as document:
        json.dump(proof, document, indent=2)
        document.write('\n')
    print(f"Verified {len(result)} actual MLOD files and {len(source['passages'])} float32-positioned passages")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-proof', type=Path, required=True)
    parser.add_argument('--geometry', type=Path, required=True)
    parser.add_argument('--editable', type=Path, required=True, help='Rust MLOD export directory')
    parser.add_argument('--output', type=Path, required=True, help='New JSON verification receipt')
    verify(parser.parse_args())


if __name__ == '__main__':
    main()
