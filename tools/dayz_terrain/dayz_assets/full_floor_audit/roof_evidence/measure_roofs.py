"""Measure unmatched indoor roof outlines against the exact cached Berlin LoD2 sources."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

import shapely
from shapely import affinity
from shapely.geometry import Polygon, shape

from citygml import BLDG, GML, buildings, rings
from city_interiors import WALL_THICKNESS
from expand import read_json, sha_file, write_json
from native_room_fit import PLANAR_AREA_TOLERANCE


def union(polygons):
    return shapely.union_all(polygons)


def project(points, holes=()):
    polygon = Polygon([tuple(point[:2]) for point in points], [[tuple(point[:2]) for point in ring] for ring in holes])
    return polygon if polygon.is_valid and polygon.area > 0 else None


def area(value):
    return round(value, 9)


def xysize(geometry):
    if geometry.is_empty:
        return 0
    candidate = shapely.maximum_inscribed_circle(geometry, tolerance=.00005)
    return round(candidate.length, 6)


def measure(source_model, building):
    oe, on, oh = source_model['originUtm']
    room = affinity.translate(shape(source_model['footprintUtm']), xoff=-oe, yoff=-on).buffer(-WALL_THICKNESS, join_style=2)
    patches, filtered = [], []
    for mesh in source_model['visualSurfaces']:
        if mesh.get('kind') != 'roof':
            continue
        for face in mesh['faces']:
            patch = project(mesh['vertices'][i] for i in face)
            if patch is not None:
                patches.append(patch)
                fragment =  patch.intersection(room)
                if fragment.area > PLANAR_AREA_TOLERANCE and patch.area * 2 > PLANAR_AREA_TOLERANCE:
                    filtered.append(fragment)
    mesh_union = union(patches)
    mesh_gap = room.difference(mesh_union)
    original_query_gap = room.difference(union(filtered))
    by_kind, excluded, counts = defaultdict(list), Counter(), Counter()
    for elem in building.iter():
        if not elem.tag.startswith(BLDG) or not elem.tag.endswith('Surface'):
            continue
        kind = elem.tag.removeprefix(BLDG)
        for poly in elem.iter(GML + 'Polygon'):
            raw = [tuple((e-oe, n-on, up-oh) for e,n,up in ring) for ring in rings(poly)]
            if not raw:
                continue
            outline = project(raw[0], raw[1:])
            if outline is None:
                excluded[kind] += 1
                continue
            counts[kind] += 1
            by_kind[kind].append(outline)
    roof = union(by_kind['RoofSurface'])
    raw_gap = room.difference(roof)
    relative_gap = raw_gap.area / room.area
    return {'bufferedRoomAreaM2': area(room.area), 'frozenMeshOriginalFilterGapM2': area(original_query_gap.area),
            'frozenMeshAllPositiveGapM2': area(mesh_gap.area), 'originalRoofGapM2': area(raw_gap.area),
            'originalRoomGapFraction': round(relative_gap,10), 'largestOpenRoofGapRadiusM': xysize(raw_gap),
            'originalRoofWithinOneMillimetre': roof.buffer(.001).covers(room),
            'officialRoofCoverageInsideFrozenGapM2': area(mesh_gap.intersection(roof).area),
            'missingRoofCoverageByOtherSourceSemanticsM2': {kind: area(raw_gap.intersection(union(parts)).area)
                                                           for kind,parts in sorted(by_kind.items()) if kind not in ('RoofSurface','GroundSurface')},
            'nondegenerateSourceProjections': dict(counts), 'excludedPlanarOrInvalidSourceProjections': dict(excluded),
            'class': ('filteredPositiveMeshFaces' if mesh_gap.area <= PLANAR_AREA_TOLERANCE else
                      'rawRoofComplete' if raw_gap.area <= PLANAR_AREA_TOLERANCE else
                      'rawRoofNarrowArtifact' if raw_gap.area <= .1 and xysize(raw_gap) <= .00005 else
                      'genuineUnprovenRoofRegion')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('batch', 'cache', 'sweep', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--sample', type=int, default=24)
    args = parser.parse_args()
    report = read_json(args.sweep / 'progress.json')
    assert report['progress']['finished']
    groups = defaultdict(list)
    cohort = []
    for tile, source in report['evidence'].items():
        path = args.sweep / tile / 'tile-result.json'
        assert sha_file(path) == source['resultSha256']
        cohort.extend(row for row in read_json(path)['buildings'] if row['result']=='surveyed_roof_evidence_incomplete')
    assert len(cohort) == 348
    for row in sorted(cohort, key=lambda row: hashlib.sha256(row['id'].encode()).digest())[:args.sample]:
        groups[row['tile']].append(row)
    output = []
    for tile, rows in sorted(groups.items()):
        folder = args.batch / tile
        geometry_file = folder / 'geometry.json'
        geometry_sha = sha_file(geometry_file)
        assert all(row['sourceGeometrySha256'] == geometry_sha for row in rows)
        archive = args.cache / f'{tile}.zip'
        source_receipt = read_json(folder / 'tile-state.json')
        assert source_receipt['sha256']['geometry.json'] == geometry_sha
        archive_sha = sha_file(archive)
        assert source_receipt['tile']['sourceSha256'] == archive_sha
        selected = {row['id']: row for row in rows}
        models = {model['cityGmlId']: model for model in read_json(geometry_file)['buildings']
                  if model['cityGmlId'] in selected}
        seen = set()
        for building in buildings(archive):
            city_id = building.get(GML + 'id')
            if city_id in selected:
                assert city_id not in seen
                seen.add(city_id)
                output.append({**selected[city_id], **measure(models[city_id], building), 'originalArchiveSha256': archive_sha})
        assert seen == selected.keys() == models.keys()
        print(f'{len(output)}/{min(len(cohort), args.sample)} official roof records checked', flush=True)
    result = {'source': report['source'], 'fullFloorSweepSha256': sha_file(args.sweep / 'progress.json'),
              'sourceCount': len(cohort), 'tested': len(output), 'classes': Counter(row['class'] for row in output),
              'rows': output}
    write_json(args.output, result)
    print(json.dumps({key: value for key, value in result.items() if key != 'rows'}, indent=2))


if __name__ == '__main__':
    main()
