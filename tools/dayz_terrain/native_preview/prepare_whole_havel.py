#!/usr/bin/env python3
"""Read the authenticated Havel-25 map and stage compact, editable Blender inputs."""

import argparse
from collections import Counter, defaultdict
import json
from math import atan2, isfinite
from mmap import mmap, ACCESS_READ
from pathlib import Path
import struct
import subprocess
import sys


FRAME = (368000, 5796000, 417152, 5845152)
GRID = 4096
CELL = 12
STRIDE = 8
CENTER = (FRAME[2] - FRAME[0]) / 2
PALETTE = {
    (125, 139, 99): (176, 154, 104),
    (68, 96, 71): (108, 126, 80),
    (171, 162, 146): (177, 154, 132),
    (212, 202, 182): (207, 183, 145),
    (79, 125, 146): (67, 124, 149),
}
STOCK_BUILDINGS = {
    'house_1w03.p3d': (7., 8., 5.),
    'houseblock_2f1.p3d': (12., 11., 9.),
    'houseblock_3f1.p3d': (13., 15., 13.),
    'workshop3.p3d': (15., 11., 6.),
}


def make_palette(source, output):
    from PIL import Image

    with Image.open(source) as image:
        if image.size != (8192, 8192):
            raise ValueError(f'Unexpected archived land-cover dimensions: {image.size}')
        small = image.resize((2048, 2048), Image.Resampling.NEAREST).convert('RGB')
    colors = small.getcolors(256)
    if colors is None or any(rgb not in PALETTE for _, rgb in colors):
        raise ValueError('Expected the five classes in the archived Berlin land-cover palette')
    ordered = list(PALETTE)
    palette = Image.new('P', (1, 1))
    palette.putpalette([channel for rgb in ordered + [ordered[0]] * (256 - len(ordered)) for channel in rgb])
    result = small.quantize(palette=palette, dither=Image.Dither.NONE)
    styled = [PALETTE[rgb] for rgb in ordered]
    result.putpalette([channel for rgb in styled + [styled[0]] * (256 - len(styled)) for channel in rgb])
    result.save(output)


def prepare(args):
    import numpy as np
    from shapely.geometry import shape

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'native_build'))
    from package_catalog import pbo_members, pbo_prefix, read_json, file_sha256, require_new, write_json
    from verify_city_wrp import objects, prefix_end, require

    require_new(args.output)
    wrp_path = args.world / 'berlinfull.wrp'
    world_proof = args.world / 'verified-world.json'
    world = read_json(world_proof)
    package_proof = args.package / 'package-proof.json'
    package = read_json(package_proof)
    frame = read_json(args.terrain / 'manifest.json')
    require(frame['bbox'] == list(FRAME) and frame['terrainGrid'] == GRID and frame['cellMeters'] == CELL,
            'Land-cover source does not cover the expected native frame')
    require(world['editableWrpSha256'] == file_sha256(wrp_path), 'Changed editable world')
    addons = args.package / 'release/@BerlinFull/addons'
    signed_assets, signed_tiles, archive_sizes = {}, [], {}
    for group in world['signedTileIndexes']:
        index_sha = group['index']['sha256']
        receipt = args.package / 'catalog' / f'city-model-index-{index_sha}.json'
        require(file_sha256(receipt) == index_sha, 'Changed accepted city tile index')
        for tile in read_json(receipt)['tiles']:
            name = tile['tile']
            pkg = tile['package']
            pbo = addons / pkg['archive']
            expected = {Path(row['path']).name: row for row in tile['models']}
            require(len(expected) == len(tile['models']) == group['tiles'][name]['models']
                    and package['archives_sha256'][pbo.name] == group['tiles'][name]['archiveSha256'] == file_sha256(pbo),
                    f'Wrong accepted city tile PBO or inventory: {name}')
            with pbo.open('rb') as index, pbo.open('rb') as payload:
                require(pbo_prefix(index) == pkg['prefix'], f'Wrong package namespace: {name}')
                entries = list(pbo_members(index))
                offset = index.tell()
                for member, method, size in entries:
                    if member in expected:
                        row = expected.pop(member)
                        require(method == 0 and size > 512 and row['path'] not in signed_assets,
                                f'Unexpected ODOL member storage or duplication: {member}')
                        payload.seek(offset)
                        header = payload.read(512)
                        magic, version, lods = struct.unpack_from('<4sII', header)
                        require(magic == b'ODOL' and version == 56 and 1 <= lods <= 64,
                                f'Expected DayZ ODOL v56: {member}')
                        low, high = [struct.unpack_from('<3f', header, 108 + lods * 4 + delta)
                                     for delta in (-24, -12)]
                        extent = [hi - lo for lo, hi in zip(low, high, strict=True)]
                        require(all(isfinite(d) and 0 <= d < 3000 for d in extent), f'Invalid native model size: {member}')
                        size_xyz = tuple(max(extent[i], .15) for i in (0, 2, 1))
                        centre = tuple((lo + hi) / 2 for lo, hi in zip(low, high, strict=True))
                        signed_assets[row['path']] = size_xyz, centre
                    offset += size
                require(not expected, f'Incomplete signed index: {name}')
            signed_tiles.append(name)
            archive_sizes[pbo.name] = pbo.stat().st_size
    require(len(signed_tiles) == len(set(signed_tiles)) == 25, 'Expected exactly 25 signed Havel-25 city tiles')

    records = defaultdict(list)
    histogram = Counter()
    all_ids, observed_models = set(), set()
    with wrp_path.open('rb') as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as wrp:
        index = prefix_end(wrp)
        axis = np.arange(0, GRID + 1, STRIDE, dtype=np.int32)
        native_axis = np.minimum(axis, GRID - 1)
        heights = np.ndarray((GRID, GRID), dtype='<f4', buffer=wrp, offset=24)
        ground = heights[np.ix_(native_axis, native_axis)].copy()
        del heights
        for uid, model, pose, _ in objects(wrp, index):
            require(uid not in all_ids, f'Repeated native placement ID {uid}')
            all_ids.add(uid)
            x, elevation, north = pose[9:12]
            native_centre = (x, elevation, north)
            yaw = atan2(pose[2], pose[0])
            basename = Path(model).name
            if model in signed_assets:
                category = 'verified'
                dimensions, local_centre = signed_assets[model]
                observed_models.add(model)
                origin_east, origin_elevation, origin_north = native_centre
                x, elevation, north = (origin_east + sum(pose[i] * local_centre[i//3] for i in (0, 3, 6)),
                                       origin_elevation + sum(pose[i] * local_centre[i//3] for i in (1, 4, 7)),
                                       origin_north + sum(pose[i] * local_centre[i//3] for i in (2, 5, 8)))
            elif model.startswith('riffy/berlinfull/models/city/'):
                raise ValueError(f'Custom city model without a signed index: {model}')
            elif basename in STOCK_BUILDINGS:
                category, dimensions = 'buildings', STOCK_BUILDINGS[basename]
            elif model.startswith('dz/plants/tree/'):
                pine = 'pinus' in basename
                category = 'conifers' if pine else 'leafy'
                height = (12. if pine else 9.) + (uid % 7) * .5
                dimensions = (6., 6., height)
            elif model.startswith('riffy/berlinfull/models/streets/'):
                category, dimensions = 'roads', (20., 20., .6)
            elif model.startswith('riffy/berlinfull/models/bridge/'):
                category, dimensions = 'bridges', (14., 14., 3.)
            elif model.startswith('riffy/berlinfull/models/pilot/'):
                category, dimensions = 'special', (13., 13., 10.)
            elif model.startswith('dz/water/ponds/'):
                category, dimensions = 'water', (20., 20., 1.)
            else:
                raise ValueError(f'Unclassified model in Havel-25: {model}')
            if category != 'verified':
                elevation += dimensions[2] / 2
            records[category].append((x - CENTER, north - CENTER, elevation, *dimensions, yaw, *native_centre, uid))
            histogram[category] += 1
    require(len(all_ids) == world['editableObjectCount'] == 300368 and observed_models == signed_assets.keys()
            and np.isfinite(ground).all(), 'Missing native objects, signed models or valid terrain')
    districts = []
    for feature in read_json(args.districts)['features']:
        zone = shape(feature['geometry'])
        require(zone.is_valid and not zone.is_empty, 'Invalid Berlin district outline')
        reference = zone.representative_point()
        districts.append({'name': feature['properties']['name'], 'shape': feature['geometry'],
                          'label': [reference.x, reference.y]})
    require(len(districts) == 12, 'Expected the twelve official Berlin boroughs')
    args.output.mkdir(parents=True)
    axis = axis.astype(np.float32) * CELL - CENTER
    # Object ID is a separate integer attribute so Blender retains every native identifier exactly.
    data = {'terrain_height': ground, 'terrain_axis': axis}
    for group, rows in records.items():
        data[group] = np.asarray([row[:-1] for row in rows], dtype=np.float32)
        data[f'{group}_id'] = np.asarray([row[-1] for row in rows], dtype=np.int32)
    np.savez(args.output / 'scene-data.npz', **data)
    write_json(args.output / 'guide-data.json', {'districts': districts, 'signedTiles': sorted(signed_tiles)})
    texture = args.terrain / 'satellite_lco.png'
    palette = args.output / 'land-cover.png'
    subprocess.run([args.image_python, Path(__file__).resolve(), '--palette', texture, palette], check=True)
    write_json(args.output / 'source-proof.json', {
        'format': 'berlin-havel25-whole-blender-source-1', 'scope': 'Exact editable Havel-25 world data in a stylized Blender overview',
        'frameEpsg25833': list(FRAME), 'frameSizeM': 49152, 'nativeEditableWrpSha256': world['editableWrpSha256'],
        'verifiedWorldSha256': file_sha256(world_proof), 'signedWorldPackageProofSha256': file_sha256(package_proof),
        'signedWorldBakedWrpSha256': package['wrp_sha256'], 'signedCityTiles': sorted(signed_tiles),
        'verifiedCityModelPaths': len(signed_assets), 'verifiedSignedCityArchiveBytes': sum(archive_sizes.values()),
        'wrpObjects': len(all_ids), 'placementsByLayer': histogram, 'nativeTerrainCellM': CELL,
        'previewTerrainCellM': CELL * STRIDE, 'farEdgeExtensionM': CELL,
        'BerlinDistricts': len(districts), 'districtsSourceSha256': file_sha256(args.districts),
        'liteLandCoverSourceSha256': file_sha256(texture), 'styledLandCoverSha256': file_sha256(palette),
        'landCoverAttribution': frame['osmAttribution'] + ' · modified palette',
        'terrainAttribution': frame['elevationAttribution'],
        'signedHouses': 'Visual proxies use the signed ODOL envelope at the actual WRP transform. Original WRP centres are retained as point attributes.',
        'stockObjects': 'Visual proxies use schematic sizes above the stored WRP centre. Original WRP centres are retained as point attributes.',
        'surfaceScope': 'Archived land-cover palette remapping. The map colors depict land cover and water outlines.',
        'sceneDataSha256': file_sha256(args.output / 'scene-data.npz'),
        'guideDataSha256': file_sha256(args.output / 'guide-data.json'),
    })
    print(args.output / 'source-proof.json', flush=True)


def main():
    if len(sys.argv) == 4 and sys.argv[1] == '--palette':
        make_palette(Path(sys.argv[2]), Path(sys.argv[3]))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('world', 'package', 'terrain', 'districts', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--image-python', type=Path, default=Path('/usr/bin/python3'))
    prepare(parser.parse_args())


if __name__ == '__main__':
    main()
