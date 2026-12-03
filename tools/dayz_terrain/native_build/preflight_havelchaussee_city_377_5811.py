#!/usr/bin/env python3
"""Verify the LoD2_377_5811 source plan on the exact new Havelchaussee terrain."""

import argparse
from hashlib import sha256
from pathlib import Path

from shapely import STRtree, union_all
from shapely.affinity import translate
from shapely.geometry import Point, box, shape

from carry_fischerhuettenweg import grid_window, signed_context
from package_catalog import file_sha256, model_paths, read_json, require_new, write_json
from prepare_havelchaussee_ties import FRAME, affected_ground
from prepare_street_surfaces import NativeGround
from stage_street_mask_patch import bridge_mask, footprint
from verify_city_wrp import canonical, objects, prefix_end, require


TILE = 'LoD2_377_5811'
MIN_AREA = .00001


def placement_sources(args):
    p = lambda path: args.geometry / path
    geom = read_json(p('tile-state.json'))
    native = read_json(args.mlod / 'mlod-tile-state.json')
    manifest = read_json(args.mlod / 'manifest.json')
    placements = read_json(p('placements.json'))
    require(native['tile'] == geom['tile']['tile'] == placements['tile'] == TILE
            and native['sourceCheckpointSha256'] == file_sha256(p('tile-state.json'))
            and native['inputFiles'] == geom['sha256']
            and file_sha256(args.archive) == native['sourceArchiveSha256'] == geom['tile']['sourceSha256']
            and native['files']['manifest.json'] == file_sha256(args.mlod / 'manifest.json')
            and manifest['sourceGeometrySha256'] == geom['sha256']['geometry.json']
            and native['sourceIssues'] == 0 and native['nativeValidationPending']
            and all(file_sha256(p(key)) == crc for key, crc in geom['sha256'].items()),
            'Selected local MLOD source geometry or CityGML archive changed')
    bindings = {}
    for row in manifest['buildings']:
        file = args.mlod / row['file']
        path = canonical(row['nativeModelPath'])
        require(path not in bindings and native['files'][row['file']] == row['sha256'] == file_sha256(file),
                f'Changed exact unbinarized source MLOD or alias: {path}')
        with file.open('rb') as asset:
            require(asset.read(4) == b'MLOD', f'Expected native-ready source for {path}')
        bindings[path] = row
    require(len(bindings) == len(placements['buildings']) == native['models'] == 102,
            'MLOD and official placement inventory is incomplete')
    for row in placements['buildings']:
        model = canonical(row['model'])
        asset = bindings[model]
        require(row['id'] == asset['cityGmlId'] and row['className'] == asset['className']
                and row['name'] == asset['name'] and row['dayzXYZ'] == asset['dayzXYZ'],
                f'Native source placement identity differs: {row["id"]}')
    return placements['buildings'], bindings, geom


def road_sources(args, scope, active):
    replacements = read_json(args.trims / 'proof.json')
    new_tiles = {tile['name']: tile for tile in read_json(args.trims / 'mesh.json')['tiles']}
    require(replacements['meshSha256'] == file_sha256(args.trims / 'mesh.json'), 'Changed Havel road mask')
    old_assets = read_json(args.native_avus / 'proof.json')['roads']
    roads = {}
    for folder in sorted((args.avus / 'batch').glob('r????-c????')):
        receipt = read_json(folder / 'checkpoint.json')
        if not box(*receipt['boundsUtm']).intersects(scope):
            continue
        mesh = folder / 'mesh.json'
        require(file_sha256(mesh) == receipt['meshSha256'], f'Changed inherited road block {folder.name}')
        for original in read_json(mesh)['tiles']:
            name = original['name']
            alias = f'riffy/berlinfull/models/streets/{name}.p3d'
            if alias not in active:
                continue
            tile = new_tiles.get(name, original)
            e, n, _ = tile['originUtm']
            if not scope.intersects(box(e-48., n-48., e+48., n+48.)):
                continue
            native = old_assets[alias]
            require(native['model'] == alias, 'Street asset index disagreement')
            roads[alias] = (tile['kind'], translate(footprint(tile), e, n))
    files = [args.crossing / f'{role}-geometry.json' for role in ('highway', 'lower', 'railway')] + [args.ties / 'ties-geometry.json']
    require([file_sha256(path) for path in files] == replacements['maskSourceHashesSha256'], 'Changed installed crossing model scope')
    for path in files:
        shape_ = bridge_mask(path)
        asset = read_json(path)
        model = f'riffy/berlinfull/models/bridge/{asset["name"]}.p3d'
        require(model in active, f'Crossing source model is missing from this WRP: {model}')
        if shape_.intersects(scope):
            roads[model] = ('grade-separated', shape_)
    return roads


def compare(args):
    base, target = args.source_wrp, args.world / 'berlinfull.wrp'
    current_proof = read_json(args.world / 'verified-world.json')
    source_manifest = read_json(args.source_manifest)
    models = set(model_paths(args.world / 'world-models.txt'))
    require(file_sha256(base) == source_manifest['terrainWrpSha256'] and file_sha256(target) == current_proof['editableWrpSha256']
            and file_sha256(args.world / 'world-models.txt') == current_proof['worldModelsSha256'],
            'Expected the exact source terrain and latest checked Havelchaussee WRP')
    signed, signed_tiles, city_models = signed_context(current_proof)
    rows, bound, checkpoint = placement_sources(args)
    require(TILE.lower() not in signed_tiles and models.isdisjoint(bound), 'Candidate is already carried in this WRP')
    signed_ids, signed_classes = set(), set()
    for shard in signed:
        for tile in read_json(Path(shard['index']['path']))['tiles']:
            for row in tile['models']:
                signed_ids.add(row['cityGmlId'])
                signed_classes.add(row['className'].lower())
    duplicate_city = [row['id'] for row in rows if row['id'] in signed_ids or row['className'].lower() in signed_classes]

    plans = read_json(args.plan / 'import-plan.json')
    require(plans['source_wrp_sha256'] == current_proof['editableWrpSha256'], 'Stock proxy plan belongs to a different world')
    retire = set(plans['remove_ids'])
    footprints = [shape(row['footprintUtm']) for row in rows]
    tree = STRtree(footprints)
    envelope = union_all(footprints).envelope
    city_scope = box(*checkpoint['tile']['bounds']).union(envelope).envelope
    road_shapes = road_sources(args, envelope, models)
    road_labels = list(road_shapes)
    road_tree = STRtree([value[1] for value in road_shapes.values()])
    road_hits, official_overlap, anchors_left, raw_proxies = [], [], [], []
    for i, geom in enumerate(footprints):
        for j in tree.query(geom, predicate='intersects'):
            if j <= i:
                continue
            area = geom.intersection(footprints[j]).area
            if area > MIN_AREA:
                official_overlap.append({'first': rows[i]['id'], 'second': rows[j]['id'], 'overlapM2': area})
        for k in road_tree.query(geom, predicate='intersects'):
            label = road_labels[k]
            kind, road = road_shapes[label]
            area = geom.intersection(road).area
            if area > MIN_AREA:
                road_hits.append({'id': rows[i]['id'], 'road': label, 'kind': kind, 'overlapM2': area})

    cell_diffs, doors, anchors = [], [], []
    with NativeGround(base, FRAME) as original, NativeGround(target, FRAME) as native:
        west, south, east, north = grid_window(city_scope.bounds)
        for j in range(south, north + 1):
            for i in range(west, east + 1):
                previous, now = original._vertex(i, j), native._vertex(i,j)
                if previous != now:
                    cell_diffs.append({'utm': [FRAME[0]+12*i, FRAME[1]+12*j], 'oldMnhn': previous, 'newMnhn': now})
        influence = affected_ground(original, cell_diffs)
        minimum_separation = min(geom.distance(influence) for geom in footprints) if cell_diffs else None
        any_wall_changes = [row['id'] for row, geom in zip(rows, footprints, strict=True) if geom.intersects(influence)]
        for row in rows:
            x, _, z = row['dayzXYZ']
            e, n = FRAME[0]+x, FRAME[1]+z
            anchors.append(native.height(e,n)-original.height(e,n))
            door = row['interior'].get('entrance')
            if door:
                u, v, _ = door['localXYZ']
                doors.append(native.height(e+u,n+v)-original.height(e+u,n+v))
        west, south, east, north = envelope.bounds
        for ident, model, transform, raw in objects(native.wrp, prefix_end(native.wrp)):
            if ident in retire:
                require(model.startswith('dz/'), f'Only exact stock proxies can be retired: {model}')
                raw_proxies.append({'id': ident, 'model': model, 'recordSha256': sha256(raw).hexdigest()})
                continue
            e, n = FRAME[0]+transform[9], FRAME[1]+transform[11]
            if west <= e <= east and south <= n <= north and not model.startswith('riffy/berlinfull/models/streets/'):
                here = Point(e,n)
                for i in tree.query(here, predicate='within'):
                    anchors_left.append({'id': ident, 'model': model, 'buildingId': rows[i]['id'], 'utm': [e,n]})
        require(len(raw_proxies) == len(retire), 'A proposed stock proxy retirement is absent from the source WRP')
    return {'format': 'berlin-havelchaussee-city-source-preflight-1', 'candidateTile': TILE,
            'sourceMlodManifestSha256': file_sha256(args.mlod / 'manifest.json'),
            'sourceMlodReadyReceiptSha256': file_sha256(args.mlod / 'mlod-tile-state.json'),
            'sourceCityGeometrySha256': checkpoint['sha256']['geometry.json'], 'placementSha256': checkpoint['sha256']['placements.json'],
            'officialCityGmlArchiveSha256': checkpoint['tile']['sourceSha256'], 'sourceGroundWrpSha256': source_manifest['terrainWrpSha256'],
            'existingWrpSha256': current_proof['editableWrpSha256'], 'existingWorldProofSha256': file_sha256(args.world / 'verified-world.json'),
            'retirementPlanSha256': file_sha256(args.plan / 'import-plan.json'),
            'stockModelHashes': read_json(args.stock / 'stock-source-hashes.json'),
            'newModelCount': len(bound), 'newModelCityIdentityConflicts': duplicate_city, 'existingSignedCityModelCount': len(city_models),
            'proposedStockProxyRetirements': raw_proxies, 'unresolvedOtherModelAnchors': anchors_left,
            'currentAvusRoadModelsChecked': len(road_labels), 'currentAvusRoadOverlap': road_hits,
            'officialFootprintsOverlap': official_overlap, 'nonmatchingGridVerticesInTileWindow': cell_diffs,
            'candidateWallsIntersectingHeightChange': any_wall_changes, 'minimumBuildingDistanceToTerrainHeightChangeM': minimum_separation,
            'exactBuildingAnchorSamples': len(anchors), 'exactDoorwaySamples': len(doors),
            'maximumAnchorTerrainDeltaM': max(map(abs, anchors), default=0),
            'maximumDoorwayTerrainDeltaM': max(map(abs, doors), default=0),
            'nativeCompiledModelAvailable': False, 'signedNativeArchiveAvailable': False, 'wrpComposed': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('geometry', 'mlod', 'archive', 'source-wrp', 'source-manifest', 'world', 'avus', 'native-avus', 'crossing', 'ties', 'trims', 'stock', 'plan', 'out'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    require_new(args.out)
    write_json(args.out, compare(args))


if __name__ == '__main__':
    main()
