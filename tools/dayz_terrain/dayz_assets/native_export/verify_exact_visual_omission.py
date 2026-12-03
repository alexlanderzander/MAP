#!/usr/bin/env python3
"""Independently read back a recovered MLOD tile after exact zero-area omissions."""

import argparse
from collections import Counter
from fractions import Fraction
from hashlib import file_digest
import json
from math import isclose
from pathlib import Path
from struct import pack, unpack, unpack_from


def sha(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


def f32(value):
    return unpack('<f', pack('<f', value))[0]


def native(point):
    e, n, h = point
    return tuple(map(f32, (e, h, n)))


def exactly_zero_area(points):
    a, b, c = points
    ab = [y - x for x, y in zip(a, b, strict=True)]
    ac = [z - x for x, z in zip(a, c, strict=True)]
    return all(ab[i-2] * ac[i-1] == ab[i-1] * ac[i-2] for i in range(3))


def geometry_lods(path):
    data = path.read_bytes()
    magic, _, lod_count = unpack_from('<4s2I', data)
    assert magic == b'MLOD' and 0 < lod_count < 20
    result, cursor = [], 12
    for _ in range(lod_count):
        tag, _, _, vertices, normals, faces, _ = unpack_from('<4s6I', data, cursor)
        assert tag == b'P3DM'
        cursor += 28
        xyz = [unpack_from('<3f', data, cursor + index * 16) for index in range(vertices)]
        cursor += vertices * 16 + normals * 12
        rings = []
        for _ in range(faces):
            size = unpack_from('<I', data, cursor)[0]
            assert size in (3, 4)
            rings.append(tuple(xyz[unpack_from('<I', data, cursor + 4 + 16 * index)[0]] for index in range(size)))
            cursor += 72
            cursor = data.index(b'\0', cursor) + 1
            cursor = data.index(b'\0', cursor) + 1
        assert data[cursor:cursor + 4] == b'TAGG'
        cursor += 4
        components = {}
        while True:
            end = data.index(b'\0', cursor + 1)
            name = data[cursor+1:end].decode()
            length = unpack_from('<I', data, end + 1)[0]
            body = data[end+5:end+5+length]
            cursor = end + 5 + length
            if name == '#EndOfFile#':
                break
            if name.startswith('component'):
                assert name not in components and length == vertices + faces and set(body) <= {0, 1}
                points = [xyz[i] for i, selected in enumerate(body[:vertices]) if selected]
                selected_faces = [rings[i] for i, selected in enumerate(body[vertices:]) if selected]
                components[name] = Counter(points), Counter(selected_faces)
        result.append((unpack_from('<f', data, cursor)[0], rings, components))
        cursor += 4
    assert cursor == len(data)
    return result


def exact_prism(ring, interval):
    outline = [tuple(map(f32, point)) for point in ring]
    count = len(outline)
    assert all((b[0]-a[0])*(c[1]-a[1]) > (b[1]-a[1])*(c[0]-a[0])
               for a, b, c in ((outline[i-2], outline[i-1], outline[i]) for i in range(count)))
    points = [native((e, n, h)) for h in interval for e, n in outline]
    faces = []
    for i in range(1, count - 1):
        faces.extend(((0, i+1, i), (count, count+i, count+i+1)))
    for i in range(count):
        j = (i + 1) % count
        faces.extend(((i, j, count+j), (i, count+j, count+i)))
    return Counter(points), Counter(tuple(points[index] for index in face) for face in faces)


def one_model(path, model, entry, repaired):
    omitted = {(row['sourceSurfaceIndex'], row['sourceFaceIndex']) for row in entry['omittedDegenerateVisualFaces']}
    audit_omitted = {(row['sourceSurfaceIndex'], row['sourceFaceIndex']) for row in repaired['omittedDegenerateVisualFaces']}
    assert omitted and omitted == audit_omitted and not repaired['coveredDegenerateCollision'] and not repaired['normalizedCollisionWinding']
    expected_visual, zero_area = Counter(), []
    for si, surface in enumerate(model['visualSurfaces']):
        for fi, face in enumerate(surface['faces']):
            values = [surface['vertices'][index] for index in face]
            corners = tuple(map(native, values))
            if (si, fi) in omitted:
                assert len(corners) == 3
                assert exactly_zero_area([tuple(Fraction(str(v)) for v in point) for point in values])
                assert exactly_zero_area([tuple(map(Fraction, point)) for point in corners])
                zero_area.append({'sourceSurfaceIndex': si, 'sourceFaceIndex': fi, 'localSourceVertices': values})
            else:
                expected_visual[corners] += 1
    assert len(omitted) == len(zero_area)
    lods = geometry_lods(path)

    def lod(resolution):
        chosen, = [(faces, components) for value, faces, components in lods if isclose(value, resolution, rel_tol=1e-7)]
        return chosen

    assert Counter(lod(1)[0]) == expected_visual
    roadway = model['roadway']
    expected_roadway = Counter(tuple(native(roadway['vertices'][i]) for i in face) for face in roadway['faces'])
    assert Counter(lod(3e15)[0]) == expected_roadway
    assert not model.get('roofCollisionSlabs')
    limits = model.get('collisionLimits') or [[model['collisionBottom'], model['collisionTop']]] * len(model['collisionComponents'])
    expected = {f'component{i:02}': exact_prism(ring, interval) for i, (ring, interval) in
                enumerate(zip(model['collisionComponents'], limits, strict=True), 1)}
    triangles = sum((part[1] for part in expected.values()), Counter())
    for resolution in (1e13, 6e15, 7e15):
        faces, components = lod(resolution)
        assert components == expected and Counter(faces) == triangles
    return {'cityGmlId': model['cityGmlId'], 'dayzXYZ': model['dayzXYZ'], 'physicalModelSha256': sha(path),
            'sourceFaceAndNativeF32AreaExactlyZero': zero_area, 'retainedVisualFacesWithExactWinding': expected_visual.total(),
            'retainedMeasuredRoadwayFaces': expected_roadway.total(), 'exactCollisionLods': 3,
            'exactConvexPrismsPerCollisionLod': len(expected), 'exactCollisionFacesPerLod': triangles.total()}


def verify(args):
    source = args.source
    failure = read_json(args.legacy_failure)
    checkpoint = read_json(source / 'tile-state.json')
    source_hash = checkpoint['sha256']['geometry.json']
    assert failure['tile'] == source.name and failure['inputCheckpointSha256'] == sha(source / 'tile-state.json')
    assert failure['audit']['report']['sourceGeometrySha256'] == source_hash
    assert all(sha(source / name) == expected for name, expected in checkpoint['sha256'].items())
    audit = read_json(args.audit)
    manifest_path = args.editable / 'manifest.json'
    manifest = read_json(manifest_path)
    geometry = {row['cityGmlId']: row for row in read_json(source / 'geometry.json')['buildings']}
    placements = {row['id']: row for row in read_json(source / 'placements.json')['buildings']}
    records = {row['cityGmlId']: row for row in manifest['buildings']}
    count = len(records)
    assert count == len(manifest['buildings']) == checkpoint['tile']['counts']['exportedBuildings'] == audit['requested'] == audit['valid']
    assert not audit['invalid'] and audit['sourceGeometrySha256'] == manifest['sourceGeometrySha256'] == source_hash
    assert records.keys() == geometry.keys() == placements.keys()
    assert {file.name for file in (args.editable / 'models').iterdir()} == {f"{model['name']}.p3d" for model in records.values()}
    for uid, entry in records.items():
        placement = placements[uid]
        assert (entry['name'], entry['className'], entry['nativeModelPath']) == (placement['name'], placement['className'], placement['model'])
        assert pack('<3f', *entry['dayzXYZ']) == pack('<3f', *placement['dayzXYZ'])
        model_path = args.editable / entry['file']
        assert model_path.relative_to(args.editable) == Path('models') / f"{entry['name']}.p3d"
        assert not model_path.is_symlink() and sha(model_path) == entry['sha256']
    repaired = {row['cityGmlId']: row for row in audit['repaired']}
    invalid = {row['cityGmlId'] for row in failure['audit']['report']['invalid']}
    assert len(repaired) == len(audit['repaired']) and repaired.keys() == invalid
    models = [one_model(args.editable / records[uid]['file'], geometry[uid], records[uid], repaired[uid]) for uid in sorted(invalid)]
    return {'format': 'berlin-exact-visual-omission-readback-1', 'tile': source.name,
            'sourceCheckpointSha256': sha(source / 'tile-state.json'), 'sourceGeometrySha256': source_hash,
            'unchangedPlacementFileSha256': checkpoint['sha256']['placements.json'],
            'originalFailureSha256': sha(args.legacy_failure), 'sourceAuditSha256': sha(args.audit),
            'editableWriterSha256': sha(args.writer), 'exportManifestSha256': sha(manifest_path),
            'verifiedEditableModelsAndPlacementRows': count, 'recoveredModels': models,
            'nativeCompilationOrRuntimeValidation': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('source', 'legacy_failure', 'audit', 'editable', 'writer', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    result = verify(args)
    with args.output.open('x') as stream:
        json.dump(result, stream, indent=2)
        stream.write('\n')
    print(f"Verified {result['verifiedEditableModelsAndPlacementRows']} models in {result['tile']}")


if __name__ == '__main__':
    main()
