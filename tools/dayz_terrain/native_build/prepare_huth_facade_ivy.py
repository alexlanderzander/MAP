#!/usr/bin/env python3
"""Place stock ivy against the surveyed, opening-checked Haus Huth street facade."""

import argparse
import csv
from hashlib import sha256
from math import atan2, degrees
from mmap import ACCESS_READ, mmap
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from shapely import union_all
from shapely.geometry import Polygon, box

from audit_measured_wall_placement import stock_box
from carry_reviewed_wannsee_recenter import record_by_id
from package_catalog import MODEL_LIST, model_paths, read_json, require_new, write_json
from street_index import LAYERS, StreetIndex
from verify_city_wrp import IDENTITY, digest, objects, odol_bounds, prefix_end, require
from verify_fischerhuettenweg_world import FRAME, binary_lods


MODEL_ROOT = 'dz/plants_bliss/building'
PATCHES = (('ivy_c2', 0.62, 5.2, 0.13), ('ivy_a', 0.68, 15.5, 0.28))


def facade_panel(photo, mlod, pose):
    origin = photo['wallEndpointsUtmEpsg25833'][0]
    tangent = photo['wallTangentEastNorth']
    outward = photo['wallOutwardEastNorth']

    def project(point):
        delta = [point[0] - origin[0], point[1] - origin[1]]
        return (sum(a*b for a, b in zip(delta, tangent, strict=True)),
                sum(a*b for a, b in zip(delta, outward, strict=True)), point[2] - pose[10])

    shapes = []
    for face in binary_lods(mlod, pose, include_visual=True)['visual']:
        projected = [project(point) for point in face]
        if all(abs(point[1]) <= 0.08 for point in projected):
            polygon = Polygon([(point[0], point[2]) for point in projected])
            if polygon.area > 1e-6:
                shapes.append(polygon)
    panel = union_all(shapes)
    require(panel.area > 25 and panel.is_valid, 'Missing the solid authored Haus Huth facade plane')
    cutouts = union_all([Polygon(value['wallAlongHeightM']).buffer(0.35)
                         for value in photo['photoEstimatedOpenings'].values()])
    return panel.difference(cutouts).buffer(-0.02), origin, tangent, outward


def ivy_panel_box(native, scale, along, lower):
    low, high, _ = native
    return box(along + low[0]*scale, lower, along + high[0]*scale, lower + (high[2]-low[2])*scale)


def ivy_patch(name, scale, along, lower, panel, origin, tangent, outward, building_y, native):
    low, _, centre = native
    require(centre == (0, 0, 0), f'Unexpected stock ivy origin: {name}')
    projected = ivy_panel_box(native, scale, along, lower)
    require(panel.covers(projected), f'Ivy {name} overlaps an opening or leaves the surveyed wall')
    # Stock ivy lies along local X/Z. Pitch it up and align X with the facade.
    # Its innermost leaves reach the facade, while its Geometry LOD stays empty.
    offset = -low[1]*scale - 0.022
    x = origin[0] + tangent[0]*along + outward[0]*offset - FRAME[0]
    z = origin[1] + tangent[1]*along + outward[1]*offset - FRAME[1]
    y = building_y + lower - low[2]*scale
    yaw = degrees(atan2(-tangent[1], tangent[0]))
    matrix = tuple(value*scale for value in (tangent[0], 0, tangent[1], outward[0], 0, outward[1], 0, 1, 0))
    return {'id': f'haus_huth_{name}', 'model': f'{MODEL_ROOT}/{name}.p3d', 'anchorDayzXYZ': [x,y,z],
            'yaw': yaw, 'scale': scale, 'pitch': 90, 'facadeAlongHeightBounds': list(projected.bounds),
            'nativeBasisAndAnchor': matrix + (x,y,z)}


def verify_append(parent, successor, additions):
    with (parent.open('rb') as a, successor.open('rb') as b,
          mmap(a.fileno(), 0, access=ACCESS_READ) as left, mmap(b.fileno(), 0, access=ACCESS_READ) as right,
          memoryview(left) as before, memoryview(right) as after):
        at = len(left)-56
        require(before[:at] == after[:at] and left[-56:] == right[-56:], 'The inherited editable terrain or objects changed')
        inherited = [key for key, _, _, _ in objects(left, prefix_end(left))]
        require(len(inherited) == len(set(inherited)), 'The parent contains duplicate world IDs')
        expected = max(inherited) + 1
        readback = list(objects(right, at))
        require(len(readback) == len(additions), 'Ivy append count differs')
        for (key, model, transform, raw), row in zip(readback, additions, strict=True):
            require(key == expected and row['model'] == model,
                    'Wrong native WRP ivy placement identity')
            require(max(abs(a-b) for a,b in zip(transform, row['nativeBasisAndAnchor'], strict=True)) <= 0.002,
                    f'Ivy native orientation or anchor differs: {row["id"]}')
            expected += 1
            row.update({'worldObjectId': key, 'worldRecordSha256': sha256(raw).hexdigest(), 'wrpTransform': transform})
    return len(inherited)


def prepare(args):
    require_new(args.output)
    parent, prior = args.world / 'berlinfull.wrp', args.world / 'proof.json'
    base, huth, photo, door, stock = map(read_json, (prior, args.huth_proof, args.photo, args.door_proof, args.stock_proof))
    require(digest(parent) == base['editableWrpSha256'] and digest(args.facade) == door['source_mlod_sha256']
            and photo['cityGmlId'] == huth['cityGmlId'] and stock['dependOnCfgPatch'] == 'DZ_Plants_Bliss',
            'Invalid staged Berlin world, facade, or installed ivy proof')
    model, raw = record_by_id(parent, huth['wrpObjectId'])
    require(model == huth['model'] and sha256(raw).hexdigest() == huth['wrpRecordSha256'],
            'The native Haus Huth record differs from the verified original facade')
    panel, origin, tangent, outward = facade_panel(photo, args.facade, IDENTITY + tuple(huth['exactDayzXYZ']))
    assets = stock['observed']
    with TemporaryDirectory(prefix='berlin-ivy-append-', dir=args.output.parent) as temp:
        output = Path(temp) / 'candidate'
        model_root = output / 'model-root'
        model_root.mkdir(parents=True)
        stock_hashes = {}
        additions, footprints = [], []
        for name, scale, along, lower in PATCHES:
            model_path = f'{MODEL_ROOT}/{name}.p3d'
            server, client = (assets[version]['members'][model_path] for version in ('server', 'client'))
            require(all(entry['geometryLOD'] == {'vertices': 0, 'faces': 0, 'mass': 0.0}
                        and entry['autocenterZeroObserved'] for entry in (server, client))
                    and server['nativeHeaderBoundsXYZ'] == client['nativeHeaderBoundsXYZ'], f'{name} has unverified visual-only bounds')
            dest = model_root / model_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run((args.dayzmake, 'cat', assets['server']['installedPbo'], server['pboMember'], dest), check=True)
            require(digest(dest) == server['memberSha256'], f'Changed installed ivy model: {name}')
            native = odol_bounds(dest)
            require([list(value) for value in native] == server['nativeHeaderBoundsXYZ'] + [server['nativeHeaderCenterXYZ']],
                    f'Changed installed ivy bounds: {name}')
            stock_hashes[model_path] = server['memberSha256']
            row = ivy_patch(name, scale, along, lower, panel, origin, tangent, outward, huth['exactDayzXYZ'][1], native)
            footprints.append(stock_box(*native[:2], row['nativeBasisAndAnchor'])[0])
            additions.append(row)
        with StreetIndex(args.streets) as street:
            road_layers = [source for key, source in LAYERS if key != 'sidewalk']
            for row, footprint in zip(additions, footprints, strict=True):
                require(not any(footprint.intersects(polygon) for layer in road_layers
                                for _, polygon in street.features(layer, footprint.bounds)),
                        f'Ivy overlaps a carriageway or cycleway: {row["id"]}')
        table = output / 'placements.tsv'
        with table.open('x', newline='', encoding='utf-8') as stream:
            writer = csv.writer(stream, delimiter='\t', lineterminator='\n')
            writer.writerow(('id','model','x','y','z','yaw','scale','pitch','roll','height'))
            writer.writerows((row['id'], row['model'], *row['anchorDayzXYZ'], row['yaw'], row['scale'], row['pitch'], 0, '')
                             for row in additions)
        plan = output / 'import-plan.json'
        write_json(plan, {'version': 1, 'source_wrp_sha256': base['editableWrpSha256'],
                          'placements': ['placements.tsv'], 'remove_ids': []})
        result = output / 'berlinfull.wrp'
        subprocess.run((args.importer, 'compose', parent, plan, model_root, result), check=True)
        original_count = verify_append(parent, result, additions)
        listing = output / MODEL_LIST
        subprocess.run((args.importer, 'world-models', result, listing), check=True)
        require(set(model_paths(listing)) == set(model_paths(args.world / MODEL_LIST)), 'The stock ivy changed the custom model list')
        write_json(output / 'proof.json', {
            'format': 'berlin-haus-huth-facade-ivy-append-1', 'parentEditableWrpSha256': base['editableWrpSha256'],
            'parentPlacementProofSha256': digest(prior), 'editableWrpSha256': digest(result),
            'editableObjectCount': original_count + len(additions), 'worldModelsSha256': digest(listing),
            'retainedObjectRecordsByteExact': original_count, 'terrainAndMaterialsByteExact': True,
            'stockAssetsSha256': stock_hashes, 'stockAssetsReceiptSha256': digest(args.stock_proof),
            'stockCfgPatch': 'DZ_Plants_Bliss', 'huthObjectId': huth['wrpObjectId'],
            'photoOpeningProofSha256': digest(args.photo), 'authoredFacadeMlodSha256': digest(args.facade),
            'newObjects': additions, 'nativeSuccessorCompilationPending': True, 'releaseApproval': False,
        })
        require_new(args.output)
        output.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ('world','huth-proof','photo','door-proof','facade','stock-proof','streets','dayzmake','importer','output'):
        parser.add_argument('--' + argument, type=Path, required=True)
    args = parser.parse_args()
    try:
        prepare(args)
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f'Cannot stage verified ivy placements: {error}\n')


if __name__ == '__main__':
    main()
