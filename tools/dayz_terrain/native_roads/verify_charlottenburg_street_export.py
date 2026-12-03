#!/usr/bin/env python3
"""Bind editable Charlottenburg road surfaces to unchanged source and open holds."""

import argparse
from collections import Counter
import csv
import json
from math import isclose, ulp
from pathlib import Path
from struct import pack, unpack

import shapely
from shapely.geometry import Polygon, box, shape

from street_index import FRAME, LAYERS, StreetIndex
from verify_exact_visual_omission import f32, geometry_lods, native, sha


PROOFS = Path(__file__).parent.parent / 'native_build' / 'proofs'


def data(path):
    return json.loads(path.read_bytes())


def survey_holds(source, cohort, index_path):
    sidewalks = {row['roadFeature']: row for row in cohort['features'] if row['state'].startswith('hold_')}
    assert len(sidewalks) == cohort['remainingSidewalkCount'] == 7
    with StreetIndex(index_path) as index:
        assert index.receipt_sha256 == cohort['streetIndexReceiptSha256'] == source['streetIndexReceiptSha256']
        layer = LAYERS.index(('sidewalk', 'road_sidewalks'))
        slots = ','.join('?' for _ in sidewalks)
        shapes = {key: shapely.from_wkb(wkb) for key, wkb in index.db.execute(
            f'SELECT source_id, wkb FROM feature WHERE layer = ? AND source_id IN ({slots})',
            (layer, *sidewalks))}
    assert shapes.keys() == sidewalks.keys()
    return sidewalks, shapes


def mask(path, expected):
    assert sha(path) == expected
    return shapely.union_all([shape(feature['geometry']) for feature in data(path)['features']])


def native_roundtrip(tile, faces):
    observed = {}
    for indices, corners in zip(tile['faces'], faces, strict=True):
        assert len(indices) == len(corners)
        for index, point in zip(indices, corners, strict=True):
            assert observed.setdefault(index, point) == point
    assert observed.keys() == set(range(len(tile['vertices'])))
    ties, max_delta = 0, 0.
    for index, source in enumerate(tile['vertices']):
        east, north, up = source
        point = observed[index]
        for raw, nearest, actual in zip((east, up, north), native(source), point, strict=True):
            if actual != nearest:
                # The source JSON's binary64 parsers can land on opposite sides
                # of a midpoint between two adjacent binary32 values.
                a, b = unpack('<2I', pack('<2f', nearest, actual))
                assert abs(a - b) == 1 and abs(raw - (nearest + actual) / 2.) <= ulp(raw)
                max_delta = max(max_delta, abs(actual - nearest))
                ties += 1
    return [observed[index] for index in range(len(observed))], ties, max_delta


def verify_models(source, args, window_masks, sidewalk_shapes):
    manifest_file = args.editable / 'manifest.json'
    manifest = data(manifest_file)
    tsv = args.editable / 'placements.tsv'
    with tsv.open(newline='') as stream:
        rows = list(csv.DictReader(stream, delimiter='\t'))
    placements = {row['id']: row for row in rows}
    models = {row['name']: row for row in manifest['tiles']}
    expected = {tile['name']: tile for tile in source['tiles']}
    assert len(placements) == len(rows) == len(models) == len(manifest['tiles']) == len(expected) == len(source['tiles']) == 366
    assert placements.keys() == models.keys() == expected.keys()
    assert {path.name for path in (args.editable / 'models').iterdir()} == {f'{name}.p3d' for name in models}
    assert manifest['sourceManifestSha256'] == sha(args.source) and manifest['terrainSha256'] == source['terrainSha256']
    assert manifest['lods'] == ['Resolution 0', 'Geometry', 'Roadway'] and manifest['status'] == 'mlod_source_readback_only'
    hold_contacts = {key: {} for key in sidewalk_shapes}
    mask_contacts = {key: [] for key in window_masks}
    mask_interiors = {key: window.buffer(-0.002) for key, window in window_masks.items()}
    mask_interior_contacts = {key: [] for key in window_masks}
    by_kind, faces_by_kind = Counter(), Counter()
    max_serialized_anchor_delta = 0.
    rounding_ties, max_midpoint_delta = 0, 0.
    for key, tile in expected.items():
        record = models[key]
        row = placements[key]
        path = args.editable / record['file']
        assert record['file'] == f'models/{key}.p3d' and not path.is_symlink() and sha(path) == record['sha256']
        assert row['model'] == record['model'] == f"{manifest['modelPrefix']}/{key}.p3d"
        assert record['kind'] == tile['kind'] and record['originUtm'][:2] == tile['originUtm'][:2]
        assert [float(row[axis]) for axis in 'xyz'] == record['dayzXYZ']
        for field in ('dayzXYZ', 'originUtm'):
            for before, after in zip(tile[field], record[field], strict=True):
                delta = abs(before - after)
                assert delta <= ulp(before) and f32(before) == f32(after)
                max_serialized_anchor_delta = max(max_serialized_anchor_delta, delta)
        assert (row['yaw'], row['scale'], row['height']) == ('0', '1', '')
        render, geom, roadway = geometry_lods(path)
        assert render[0] == 0. and isclose(geom[0], 1e13, rel_tol=1e-7) and isclose(roadway[0], 3e15, rel_tol=1e-7)
        assert not geom[1] and not geom[2] and not render[2] and not roadway[2]
        faces = roadway[1]
        assert render[1] == faces and len(faces) == record['triangles']
        vertices, ties, max_delta = native_roundtrip(tile, faces)
        assert len(vertices) == record['vertices']
        rounding_ties += ties
        max_midpoint_delta = max(max_midpoint_delta, max_delta)
        by_kind[tile['kind']] += 1
        faces_by_kind[tile['kind']] += len(faces)

        x, _, z = record['dayzXYZ']

        def world(vertex):
            return FRAME[0] + f32(f32(x) + vertex[0]), FRAME[1] + f32(f32(z) + vertex[2])

        projected = [world(point) for point in vertices]
        e, n = zip(*projected, strict=True)
        envelope = box(min(e), min(n), max(e), max(n))
        nearby_masks = {name: window for name, window in window_masks.items() if window.intersects(envelope)}
        nearby_holds = {name: window for name, window in sidewalk_shapes.items()
                        if tile['kind'] == 'sidewalk' and window.intersects(envelope)}
        if nearby_masks or nearby_holds:
            triangles = [Polygon([projected[i] for i in face]) for face in tile['faces']]
            coverage = shapely.union_all([triangle for triangle in triangles if triangle.area > 0.])
            assert coverage.is_valid
            for name, window in nearby_masks.items():
                mask_contacts[name].append(coverage.intersection(window))
                mask_interior_contacts[name].append(coverage.intersection(mask_interiors[name]))
            for name, window in nearby_holds.items():
                area = coverage.intersection(window).area
                if area > 0.000001:
                    hold_contacts[name][key] = area
    assert sum(faces_by_kind.values()) == 107749
    masks = {key: {'physicalRoadwayOverlapM2': shapely.union_all(shapes).area,
                   'physicalRoadwayOverlapAfter2mmBoundaryInsetM2': shapely.union_all(mask_interior_contacts[key]).area}
             for key, shapes in mask_contacts.items()}
    assert all(row['physicalRoadwayOverlapAfter2mmBoundaryInsetM2'] <= 0.000001 for row in masks.values())
    return {'exportManifestSha256': sha(manifest_file), 'placementManifestSha256': sha(tsv),
            'editableMlodCountByLayer': dict(by_kind), 'identicalTrianglesInRenderAndRoadwayByLayer': dict(faces_by_kind),
            'maxSerializedAnchorFloat64DeltaM': max_serialized_anchor_delta, 'allNativeFloat32PlacementCoordinatesExact': True,
            'localCoordinateMidpointRoundingTies': rounding_ties, 'maxOneUlpLocalMidpointDeltaM': max_midpoint_delta,
            'maxWorldFloat32CoordinateErrorM': max(row['maxWorldCoordinateErrorM'] for row in models.values()),
            'withheldCarriagewayPhysicalReadback': masks, 'sidewalkContactAreasByFeatureAndModelM2': hold_contacts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('source', 'cohort', 'index', 'writer', 'editable', 'out'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    source, cohort = data(args.source), data(args.cohort)
    reviewed_path = PROOFS / 'berlin-5818-combined-street-source-proof.json'
    reviewed = data(reviewed_path)
    assert sha(args.source) == reviewed['sourceSurfaceOutputSha256']
    assert sha(args.cohort) == reviewed['sidewalkAuditSha256'] == source['sidewalkCohort']['proofSha256']
    assert source['boundsUtm'] == reviewed['tessellatedBoundsUtm'] and source['terrainSha256'] == reviewed['terrainSha256']
    assert len(source['sidewalkCohort']['appliedStreetFeatureIds']) == reviewed['appliedSidewalkTrims'] == 239
    sidewalks, sidewalk_shapes = survey_holds(source, cohort, args.index)
    lower_path = PROOFS / 'berlin-5818-charlottenburg-havel25-underpass-hold.json'
    lower = data(lower_path)
    assert sha(lower_path) == source['charlottenburgLowerRoadHold']['proofSha256']
    assert lower['officialTunnelId'] == source['charlottenburgLowerRoadHold']['tunnelStructureId']
    assert lower['absolutePavementMeasurementsProvided'] == 0 and not lower['lowerRoadMeshGenerated']
    window_masks = {
        'charlottenburgLowerRoad': mask(PROOFS / 'berlin-5818-charlottenburg-lower-road-hold.geojson',
                                       source['charlottenburgLowerRoadHold']['maskSha256']),
        'sybelstrasse15': mask(PROOFS / 'berlin-5818-sybelstrasse-15-occupied-carriageway-mask.geojson',
                             source['sybelstrasse15CarriagewayMask']['maskSha256']),
    }
    fields = verify_models(source, args, window_masks, sidewalk_shapes)
    held_paths = sorted({key for row in fields['sidewalkContactAreasByFeatureAndModelM2'].values() for key in row})
    report = {'format': 'berlin-charlottenburg-editable-road-source-readback-1', 'scope': 'Editable source; placement validation pending',
              'sourceSurveySha256': sha(args.source), 'combinedStreetProofSha256': sha(reviewed_path),
              'cohortSha256': sha(args.cohort), 'editableWriterSha256': sha(args.writer), 'terrainSha256': source['terrainSha256'],
              'sourceSurveyIndexSha256': source['streetIndexReceiptSha256'], 'boundsUtm': source['boundsUtm'],
              'holds': {'sidewalks': [{'roadFeature': key, 'state': row['state'], 'buildings': row['buildings'],
                                       'networkDecision': row.get('networkDecision')} for key, row in sorted(sidewalks.items())],
                        'sidewalkModelIdsWithPositiveAreaInHeldFeature': held_paths,
                        'deferredIndoorRoadwayDuplicate': reviewed['deferredSourceRetirements'],
                        'railUnderpass': {'proofSha256': sha(lower_path), 'structure': lower['officialTunnelId'],
                                          'lanesPendingAbsolutePavementHeights': lower['laneHoldAreasM2'],
                                          'retainingWallsPendingLowerGrade': sorted(lower['portalRetainingWallsAwaitingLowerGrade'])},
                        'sybelstrasseStructuralHold': source['sybelstrasse15CarriagewayMask']['roadFeature']},
              'worldModified': False, 'nativePackageBuilt': False, **fields}
    with args.out.open('x') as output:
        json.dump(report, output, indent=2, sort_keys=True)
        output.write('\n')
    print(f"Verified {sum(fields['editableMlodCountByLayer'].values())} exact editable MLODs; {len(held_paths)} sidewalk model IDs intersect held features")


if __name__ == '__main__':
    main()
