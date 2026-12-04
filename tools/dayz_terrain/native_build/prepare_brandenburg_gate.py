#!/usr/bin/env python3
"""Stage the audited Codriver Brandenburg Gate as bounded open-passage DayZ parts."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
import sys

import numpy as np
from pyproj import Transformer
from shapely import affinity
from shapely.geometry import MultiPoint, Polygon, box, mapping, shape
from shapely.ops import unary_union

TERRAIN_TOOLS = Path(__file__).resolve().parent.parent
REPO = TERRAIN_TOOLS.parents[1]
sys.path.insert(0, str(TERRAIN_TOOLS / 'dayz_assets'))
from native_ground import NativeGround

TILE = 'LoD2_389_5819'
CENTRAL_PARTS = ('mitte_sued', 'mitte_nord', 'mitte_fries', 'mitte_attika', 'mitte_quadriga')
PIVOTS = {**dict.fromkeys(CENTRAL_PARTS, (0, 0)), 'nord': (25, 5), 'sued': (-25, 5)}
PARTS = tuple(PIVOTS)
SOUTH_SEAM, NORTH_SEAM = -17.0375, 16.925
FRIEZE_TOP = 16.8
PEDESTAL_BASE = 19.76
# Conservative editable limits after the native compiler rejected 33,429 visual points.
MAX_VISUAL_POINTS = 12_000
MAX_VISUAL_CORNERS = 24_576
PUBLISHER = 'https://github.com/codriver-io/codriver-3d-assets'
SOURCE = PUBLISHER + '/tree/main/src/peregrine/landmarks/top-cities/brandenburg-gate'
PUBLISHER_TREE = 'e9619339dd3d74d81cb87302e4692082e0c3dbff'
PUBLISHER_BLOBS = {
    'geometry': '5f0bfec01fa95fe27d09b6655e6975f227b0144f',
    'config': '1cc6be8d3712e68f79ea9a9d3381718892aebe45',
    'footprint': '47828f7b2ba6d3c9d27567f0d5ac19497e206cdf',
}
PUBLISHER_MANIFEST_SHA = '886d228872c28114739d3f7525a3e00f02b53e1716df250f66445bceb6001c01'
SOURCE_GLB_SHA = '1483b99707550da8a076eaecaa9c105dff4f8816f1b70f5c93e93043c69cc095'
DECODED_GLB_SHA = '525efcb388792f85bc2dde13c1d8e1ec55e92823baed65819d4a6a642cdfa6fa'
OFFICIAL_ALKIS_SHA = '86084bf012830c373bbcb4ac1ca2814153430bb9a1eb6d8271b1f7fc8ccecd17'
OFFICIAL_PLACEMENTS_SHA = 'c396b9c633d3d090e512753202bed83e4f08bcacfb2e59d049edcf7a7b95b97f'
HERITAGE = 'https://denkmaldatenbank.berlin.de/daobj.php?obj_dok_nr=09065019'
LICENSE = 'https://creativecommons.org/licenses/by/4.0/'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_bytes())


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def pin_small_file(path, digest):
    raw = path.read_bytes()
    require(sha(raw) == digest, f'{path.name} has the wrong SHA-256')
    return raw


def glb_primitives(path, expected_sha):
    raw = pin_small_file(path, expected_sha)
    magic, version, byte_length, json_length, kind = struct.unpack_from('<4sIII4s', raw)
    bin_offset = 20 + json_length
    bin_length, bin_kind = struct.unpack_from('<I4s', raw, bin_offset)
    require((magic, version, byte_length, kind, bin_kind) == (b'glTF', 2, len(raw), b'JSON', b'BIN\0')
            and 28 + json_length + bin_length == len(raw), 'Invalid landmark GLB container')
    document = json.loads(raw[20:bin_offset])
    binary = memoryview(raw)[bin_offset + 8:]
    require(not document.get('extensionsRequired') and len(document['buffers']) == 1,
            'Expected the decoded self-contained GLB')

    def array(index):
        accessor = document['accessors'][index]
        view = document['bufferViews'][accessor['bufferView']]
        dtype = np.dtype({5121: 'u1', 5123: '<u2', 5125: '<u4', 5126: '<f4'}[accessor['componentType']])
        width = {'SCALAR': 1, 'VEC3': 3}[accessor['type']]
        base = accessor.get('byteOffset', 0)
        stride = view.get('byteStride', dtype.itemsize * width)
        require(view['buffer'] == 0 and not accessor.get('sparse') and not accessor.get('normalized')
                and base + (accessor['count'] - 1) * stride + dtype.itemsize * width <= view['byteLength'],
                'Unexpected external, quantized or invalid landmark accessor')
        return np.ndarray((accessor['count'], width), dtype=dtype, buffer=binary,
                          offset=view.get('byteOffset', 0) + base, strides=(stride, dtype.itemsize))

    def walk(index, scale, shift):
        node = document['nodes'][index]
        require('rotation' not in node and 'matrix' not in node, 'Unexpected local GLB rotation')
        shift = shift + scale * node.get('translation', [0, 0, 0])
        scale = scale * node.get('scale', [1, 1, 1])
        require(np.isfinite(scale).all() and (scale > 0).all(), 'Bad landmark scale')
        if 'mesh' in node:
            for primitive in document['meshes'][node['mesh']]['primitives']:
                require(primitive.get('mode', 4) == 4, 'Expected indexed landmark triangles')
                source = array(primitive['attributes']['POSITION']) * scale + shift
                faces = array(primitive['indices']).reshape(-1, 3)
                color = document['materials'][primitive['material']]['pbrMetallicRoughness']['baseColorFactor']
                require(np.isfinite(source).all() and faces.max() < len(source), 'Invalid landmark vertex index')
                yield source[:, [0, 2, 1]] * [1, -1, 1], faces, color
        for child in node.get('children', []):
            yield from walk(child, scale, shift)

    roots = document['scenes'][document['scene']]['nodes']
    require(len(roots) == 1, 'Expected the single publisher landmark scene')
    output = list(walk(roots[0], np.ones(3), np.zeros(3)))
    extra = document['nodes'][roots[0]]['extras']
    require(extra['landmark'] == 'brandenburg-gate' and extra['units'] == 'metres'
            and sum(len(faces) for _, faces, _ in output) == extra['triangles'] == 33936,
            'The converted inputs differ from the publisher triangles')
    return output, extra


def triangle_partitions(triangles):
    """Assign complete source faces once, keeping the five center pivots identical."""
    lane = triangles[:, :, 0].mean(axis=1)
    heights = triangles[:, :, 2]
    south_wing = lane < SOUTH_SEAM
    north_wing = lane > NORTH_SEAM
    central = ~(south_wing | north_wing)
    elevated = heights.min(axis=1) >= 13.48
    attic = heights.mean(axis=1) >= FRIEZE_TOP
    quadriga = heights.min(axis=1) >= 20.
    return {
        'mitte_sued': central & ~elevated & (lane < 0.),
        'mitte_nord': central & ~elevated & (lane >= 0.),
        'mitte_fries': central & elevated & ~attic,
        'mitte_attika': central & elevated & attic & ~quadriga,
        'mitte_quadriga': central & elevated & quadriga,
        'nord': north_wing,
        'sued': south_wing,
    }


def require_visual_budget(name, points, corners):
    require(0 < points <= MAX_VISUAL_POINTS and 0 < corners <= MAX_VISUAL_CORNERS,
            f'{name} visual LOD has {points} points and {corners} face corners; exceeds native input budget')


def authored_collision(columns):
    """Use each visible structural member’s metric coordinates, not its footprint fill."""
    solids = {part: [] for part in PARTS}

    def add(part, label, ring, low, high):
        solids[part].append((label, ring, (low, high)))

    def solid(part, label, u, d, width, depth, low, high):
        ring = list(box(u - width / 2, d - depth / 2, u + width / 2, d + depth / 2).exterior.coords)[:-1]
        add(part, label, ring, low, high)

    def column(part, label, u, d, radius, height, count=12):
        ring = [(u + radius * math.cos(a * math.tau / count), d + radius * math.sin(a * math.tau / count))
                for a in range(count)]
        add(part, label, ring, -0.2, height * .985)
        solid(part, label + '-abacus', u, d, radius * 2.55, radius * 2.55, height * .975, height * 1.005)

    for i, u in enumerate(columns):
        support = 'mitte_sued' if u < 0. else 'mitte_nord'
        solid(support, f'wall-{i}', u, 0, 2.5 if i in (0, 5) else 1.8, 6.9, -.2, 13.3)
        for depth in (-4.25, 4.25):
            column(support, f'column-{i}-{depth}', u, depth, .87, 13.5)
    solid('mitte_fries', 'architrave', 0, 0, 32.45, 11.9, 13.5, 14.3)
    solid('mitte_fries', 'frieze_and_cornice', 0, 0, 33.8, 12.7, 14.3, FRIEZE_TOP)
    for side in (-1, 1):
        solid('mitte_attika', f'attic-wing-{side}', side * 10.45 - .55, 0, 12.05, 6.55, FRIEZE_TOP, 19.2)
    # These adjoining volumes reproduce the original single attic/pedestal prism.
    solid('mitte_attika', 'attic_below_pedestal', -.55, 0, 9.3, 12.1, FRIEZE_TOP, PEDESTAL_BASE)
    solid('mitte_quadriga', 'pedestal', -.55, 0, 9.3, 12.1, PEDESTAL_BASE, 20.)
    for side, part in ((-1, 'sued'), (1, 'nord')):
        cx, left, gx = (24.85, 17.7, 25.15) if side > 0 else (-24.95, -32.05, -25.95)
        for k in range(5):
            for depth in (-4.35, 4.75):
                column(part, f'portico-{k}-{depth}', left + k * 3.56, depth, .44, 10)
        for u in (left, left + 14.24):
            for depth in (-1.3, 1.75):
                column(part, f'portico-end-{u}-{depth}', u, depth, .44, 10)
        solid(part, 'portico-roof-plate', cx, .12, 15.8, 10.65, 10, 10.94)
        solid(part, 'guardhouse-inner', gx, 14.9, 8.05, 13.2, -.2, 9.8)
        for u in (gx - 4.65, gx + 4.65):
            for k in range(5):
                column(part, f'guardhouse-col-{u}-{k}', u, 8.1 + k * 3.55, .44, 10)
        for u in (gx - 1.56, gx + 1.56):
            column(part, f'guardhouse-front-{u}', u, 22.3, .44, 10)
        solid(part, 'guardhouse-roof-plate', gx, 14.5, 11.3, 17.45, 10, 10.94)
    return solids


def compact_surface(vertices, faces, color, offset):
    indices, inverse = np.unique(faces, return_inverse=True)
    return {'color': color, 'kind': 'wall', 'vertices': (vertices[indices] - offset).tolist(),
            'faces': inverse.reshape(-1, 3).tolist()}


def prepare(args):
    require(not args.output.exists() and not args.output.is_symlink(), 'Choose a new output directory')
    for name, blob in PUBLISHER_BLOBS.items():
        data = (args.publisher_sources / f'{name}.js').read_bytes()
        require(hashlib.sha1(f'blob {len(data)}\0'.encode() + data).hexdigest() == blob,
                f'Unbound publisher collision source {name}')
    license_source = json.loads(pin_small_file(args.publisher_manifest, PUBLISHER_MANIFEST_SHA))
    require(license_source['licenseUrl'] == LICENSE and license_source['id'] == 'brandenburg-gate',
            'Expected the pinned CC BY Gate manifest')
    primitives, extras = glb_primitives(args.decoded_glb, DECODED_GLB_SHA)
    require(extras['origin'] == license_source['origin'], 'Publisher origin differs between metadata and mesh')
    columns = license_source['columns']
    require(columns == [-15.25, -9.85, -4.2, 3.25, 8.85, 15.25], 'Unexpected original dividing walls')
    angle = math.radians(license_source['axisDeg'])
    c, s = math.cos(angle), math.sin(angle)
    rotate = np.array([[c, s], [s, -c]])
    east, north = Transformer.from_crs('EPSG:4326', 'EPSG:25833', always_xy=True).transform(*extras['origin'])
    frame = read_json(REPO / 'DataSources/berlin_dayz_area.json')['bbox']
    readback = read_json(args.world_readback)
    require(readback['allUnrelatedWorldBytesMatch'] is True and
            len(bytes.fromhex(readback['editableWrpSha256'])) == 32, 'Need a sealed editable WRP readback')
    world_paths = set(pin_small_file(args.world_models, readback['worldModelsSha256']).decode().splitlines())
    surveyed = read_json(args.official_placements.parent / 'tile-state.json')
    require(surveyed['tile']['tile'] == TILE and surveyed['tile']['sourceSha256'] == OFFICIAL_ALKIS_SHA
            and surveyed['sha256']['placements.json'] == OFFICIAL_PLACEMENTS_SHA,
            'Expected the exact official LoD2 source tile placement checkpoint')
    pin_small_file(args.official_zip, OFFICIAL_ALKIS_SHA)
    placed = json.loads(pin_small_file(args.official_placements, OFFICIAL_PLACEMENTS_SHA))
    all_sites = placed['buildings']

    def distance(row):
        return math.hypot(row['dayzXYZ'][0] + frame[0] - east, row['dayzXYZ'][2] + frame[1] - north)

    nearby = sorted(all_sites, key=distance)
    require(nearby[0]['id'] == 'DEBE01YYK0001xqy' and distance(nearby[0]) < .5,
            'Publisher landmark failed exact official geographic placement check')
    solids = authored_collision(columns)
    model_surfaces = {part: [] for part in PARTS}
    envelopes = {part: [] for part in PARTS}
    all_triangles = []
    cross_partition = 0
    for vertices, faces, color in primitives:
        original_plan = vertices[:, :2] @ rotate
        u = original_plan[:, 0][faces]
        triangles = np.column_stack((original_plan, vertices[:, 2]))[faces]
        all_triangles.append(triangles)
        cross_partition += sum(np.count_nonzero((u.min(axis=1) < split) & (u.max(axis=1) > split))
                               for split in (SOUTH_SEAM, NORTH_SEAM))
        choose = triangle_partitions(triangles)
        require(np.all(np.sum(list(choose.values()), axis=0) == 1), 'Gate source face was lost or assigned twice')
        for part, selected in choose.items():
            selected_faces = faces[selected]
            if len(selected_faces):
                shift = [*(rotate @ PIVOTS[part]), 0]
                model_surfaces[part].append(compact_surface(vertices, selected_faces, color, shift))
                envelopes[part].append(vertices[np.unique(selected_faces), :2])
    require(cross_partition == 0, 'One or more visual triangles cross an outer-wing seam')

    def world(u, d):
        e, n = rotate @ (u, d)
        return east + float(e), north + float(n)

    with NativeGround(args.world, frame) as ground:
        def terrain(u, d):
            return ground.height(*world(u, d))

        def surface_intersection_heights(ring):
            polygon = Polygon(np.asarray(ring) @ rotate)
            cells = ground.floor_parts(polygon, (east, north, 0))
            return [ground.height(east + e, north + n) for cell in cells for e, n in cell.exterior.coords[:-1]]

        contacts = {part: [terrain(u, d) for _, ring, (low, _) in records if low < 0
                           for u, d in [*ring, tuple(np.mean(ring, axis=0))]]
                    for part, records in solids.items()}
        foot_samples = sum(contacts.values(), [])
        anchor_ground = terrain(0, 0)
        # Set the entire rigid plaza-context landmark to its lowest sampled structural contact.
        contact_vertices = {part: [h for _, ring, (low, _) in records if low < 0
                                   for h in surface_intersection_heights(ring)]
                            for part, records in solids.items()}
        height = min(min(heights) for heights in contact_vertices.values() if heights)
        triangles = np.concatenate(all_triangles)
        min_tri, max_tri = triangles.min(axis=1), triangles.max(axis=1)
        passage_tests = []
        for index, (left, right) in enumerate(zip(columns, columns[1:]), 1):
            u = (left + right) / 2
            points = [(u + lateral, d, terrain(u + lateral, d)) for d in range(-8, 9)
                      for lateral in (-.9, 0, .9)]
            prism_footprint = box(u - .9, -8, u + .9, 8)
            heights = surface_intersection_heights(prism_footprint.exterior.coords[:-1])
            low = [u - .9, -8, min(heights) - height + .02]
            high = [u + .9, 8, max(heights) - height + 2.2]
            visual_hits = int(np.count_nonzero(((max_tri >= low) & (min_tri <= high)).all(axis=1)))
            collision_hits = [label for records in solids.values() for label, ring, span in records
                              if span[1] >= low[2] and span[0] <= high[2]
                              and Polygon(ring).intersects(prism_footprint)]
            require(not (visual_hits or collision_hits), f'Obstructed editable passage {index}')
            waypoints = [[world(u, d)[0] - frame[0], terrain(u, d), world(u, d)[1] - frame[1]] for d in (-8, 0, 8)]
            passage_tests.append({'passage': index, 'playerPrismWidthM': 1.8, 'floorSampleCount': len(points),
                                  'exactGridIntersectionVertices': len(heights),
                                  'groundYRangeM': [min(heights), max(heights)],
                                  'protectedLocalBox': [low, high], 'visualTriangleAabbHits': visual_hits,
                                  'editableConvexHits': collision_hits, 'dayzXYZWaypoints': waypoints})

    feature_source, visual_size = {}, {}
    rows = []
    for part in PARTS:
        name = f'berlin_brandenburger_tor_{part}'
        points = sum(len(mesh['vertices']) for mesh in model_surfaces[part])
        corners = sum(len(face) for mesh in model_surfaces[part] for face in mesh['faces'])
        require_visual_budget(name, points, corners)
        visual_size[part] = (points, corners)
        path = f'riffy/berlinfull/models/city/{TILE.lower()}/{name}.p3d'
        require(path not in world_paths, f'Identical landmark P3D is already loaded: {path}')
        pe, pn = world(*PIVOTS[part])
        origin = [pe, pn, height]
        xyz = [pe - frame[0], height, pn - frame[1]]
        model_shift = rotate @ PIVOTS[part]
        rotated_solids = [(np.asarray(ring) @ rotate - model_shift).tolist() for _, ring, _ in solids[part]]
        moved = MultiPoint(np.concatenate(envelopes[part])).convex_hull
        envelope = affinity.translate(moved, east, north)
        rotated_solids = [list(reversed(ring)) for ring in rotated_solids]
        source_ref = sorted(({'id': r['id'], 'expectedModel': r['model'], 'distanceM': distance(r),
                              'visualEnvelopeIntersectM2': area, 'presentInLatestCustomModelList':
                              r['model'].lower().replace('\\', '/') in world_paths}
                             for r in nearby[:12] if (area := float(envelope.intersection(shape(r['footprintUtm'])).area)) > .01),
                            key=lambda row: -row['visualEnvelopeIntersectM2'])
        feature_source[part] = source_ref
        ground_bearing = [Polygon(ring) for ring, (_, _, span) in zip(rotated_solids, solids[part]) if span[0] < 0]
        footprint = affinity.translate(unary_union(ground_bearing or [Polygon(ring) for ring in rotated_solids]), pe, pn)
        footprint_basis = ('publisher_structural_ground_supports_not_surveyed_ALKIS_outline' if ground_bearing else
                           'elevated_member_projection_without_ground_support')
        rows.append({'name': name, 'tile': TILE, 'cityGmlId': f'codriver_brandenburg_gate_{part}',
                     'className': 'Land_' + name, 'nativeModelPath': path.replace('/', '\\'),
                     'dayzXYZ': xyz, 'originUtm': origin, 'visualSurfaces': model_surfaces[part],
                     'collisionBottom': min(span[0] for _, _, span in solids[part]),
                     'collisionTop': max(span[1] for _, _, span in solids[part]),
                     'collisionComponents': rotated_solids, 'collisionLimits': [span for _, _, span in solids[part]],
                     'footprintUtm': mapping(footprint), 'footprintAreaMetresSquared': footprint.area,
                     'footprintBasis': footprint_basis,
                     'groundHeightRangeM': max(foot_samples) - height,
                     'interior': {'status': 'exterior_only', 'reason': 'landmark_open_ground_passages'}})

    require(sum(len(surface['faces']) for row in rows for surface in row['visualSurfaces']) == extras['triangles'],
            'A visual triangle was lost in the split')
    geometry = {'crs': 'EPSG:25833', 'verticalCrs': 'DHHN2016', 'axes': 'x_east_y_north_z_up_metres',
                'originUtm': [east, north, height], 'attribution': 'Codriver (mesh, CC BY 4.0); '
                'Geographic footprint © OpenStreetMap contributors (ODbL 1.0); official placement '
                'comparison 3D-Gebäudemodelle LoD2, Geoportal Berlin, dl-de/zero-2-0',
                'license': LICENSE, 'buildings': rows}
    args.output.mkdir()
    geometry_path = args.output / 'geometry.json'
    geometry_path.write_text(json.dumps(geometry, separators=(',', ':'), ensure_ascii=False, allow_nan=False) + '\n')
    terrain_ceiling = max(max(values) for values in contact_vertices.values() if values)
    proof = {'format': 'berlin-brandenburg-gate-editable-source-2', 'geometrySha256': sha(geometry_path.read_bytes()),
             'publisher': {'repository': PUBLISHER, 'source': SOURCE, 'gitTreeSha': PUBLISHER_TREE,
                           'verifiedJsBlobs': PUBLISHER_BLOBS, 'manifestSha256': PUBLISHER_MANIFEST_SHA,
                           'publisherCompressedGlbSha256': SOURCE_GLB_SHA, 'glbSha256': DECODED_GLB_SHA,
                           'license': LICENSE, 'geographicAttribution': '© OpenStreetMap contributors',
                           'changes': ['Decoded compression and assigned complete faces to seven bounded parts',
                                       'Converted material base colors, axes and model pivots',
                                       'Authored simplified separate structural collision components']},
             'official': {'heritage': HERITAGE, 'sourceZipSha256': surveyed['tile']['sourceSha256'],
                          'placementFileSha256': surveyed['sha256']['placements.json'],
                          'gateBuildingId': nearby[0]['id'], 'gateAnchorDayzXYZ': nearby[0]['dayzXYZ'],
                          'gateAnchorOffsetM': distance(nearby[0]), 'intersectingLoD2PartsByVisualHull': feature_source},
             'world': {'wrpFile': args.world.name, 'editableWrpSha256FromSealedReadback':
                       readback['editableWrpSha256'], 'worldModelListSha256Verified': readback['worldModelsSha256'],
                       'sampling': 'read-only native 12 m terrain grid. No full model record or collision scan.',
                       'worldBaseDayzXYZ': [east - frame[0], height, north - frame[1]],
                       'gridHeightAtCenterM': anchor_ground, 'terrainContactRangeM': [height, terrain_ceiling],
                       'terrainContactSamples': len(foot_samples),
                       'perPartTerrainContactRangeM': {part: [min(values), max(values)]
                                                       for part, values in contacts.items() if values},
                       'exactFootprintToTerrainBounds': {part: {'vertices': len(heights),
                                                              'groundYRangeM': [min(heights), max(heights)]}
                                                          for part, heights in contact_vertices.items() if heights},
                       'commonGradeContactVariationAbove20cm': terrain_ceiling - height > .20},
             'placementApproval': False, 'nativeEngineVerified': False, 'releaseApproval': False,
             'visualTriangles': extras['triangles'], 'outerSeamTriangleCrossings': int(cross_partition),
             'nativeInputBudget': {'visualPoints': MAX_VISUAL_POINTS, 'visualFaceCorners': MAX_VISUAL_CORNERS},
             'sourceModelAxisDegBaked': license_source['axisDeg'], 'placementYawDeg': 0,
             'modelParts': [{'name': row['name'], 'dayzXYZ': row['dayzXYZ'], 'visualTriangles':
                             sum(len(m['faces']) for m in row['visualSurfaces']), 'visualPoints': visual_size[part][0],
                             'visualFaceCorners': visual_size[part][1], 'collisionParts':
                             [name for name, _, _ in solids[part]], 'nativeWorldPath': row['nativeModelPath']}
                            for row, part in zip(rows, PARTS)],
             'passages': passage_tests,
             'limits': ['Rendered source is a CC BY procedural interpretation with simplified carved details and bronze.',
                        'Geometry collision is a member-wise approximation; statue, pediments, and relief are decorative.',
                        'Plaza ground supplies the walk surface. No Roadway or loot class for the closed guardhouses.',
                        'Full current WRP object and native bounds overlap remains required before insert or replacement.',
                        'Verify ODOL conversion and native player/AI traversal and structural collision before release.']}
    (args.output / 'source-proof.json').write_text(json.dumps(proof, indent=2, ensure_ascii=False, allow_nan=False) + '\n')
    print(json.dumps({'models': len(rows), 'parts': {r['name']: len(r['collisionComponents']) for r in rows},
                      'sourceTriangles': extras['triangles'], 'clearPassages': len(passage_tests),
                      'nativeWorldBase': proof['world']['worldBaseDayzXYZ'],
                      'terrainRangeM': proof['world']['terrainContactRangeM']}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--decoded-glb', type=Path, required=True)
    parser.add_argument('--publisher-manifest', type=Path, required=True)
    parser.add_argument('--publisher-sources', type=Path, required=True, help='Directory holding geometry.js, config.js and footprint.js')
    parser.add_argument('--official-zip', type=Path, required=True)
    parser.add_argument('--official-placements', type=Path, required=True, help='Exact placements.json next to tile-state.json')
    parser.add_argument('--world', type=Path, required=True, help='Editable BerlinFull WRP')
    parser.add_argument('--world-readback', type=Path, required=True, help='Sealed editable WRP readback JSON')
    parser.add_argument('--world-models', type=Path, required=True, help='Model paths listed in the editable WRP readback')
    parser.add_argument('--output', type=Path, required=True, help='New directory for geometry and its source proof')
    prepare(parser.parse_args())


if __name__ == '__main__':
    main()
