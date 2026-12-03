#!/usr/bin/env python3
"""Compose the surveyed Havelchaussee scopes into a fresh sealed editable WRP."""

import argparse
from hashlib import sha256
from mmap import ACCESS_READ, mmap
from pathlib import Path
from shutil import copyfile
from struct import pack, unpack, unpack_from
import subprocess
from tempfile import TemporaryDirectory

from shapely.geometry import Point, box

from carry_fischerhuettenweg import grid_window, signed_context, terrain_window, tile_scope
from city_shards import check_magic, digest
from compose_fischerhuettenweg_corridor import place, source_bridge
from compose_huettenweg_corridor import FRAME, terrain_replacements, unchanged_except
from package_catalog import model_paths, read_json, require_new, write_json
from prepare_havelchaussee_ties import BLOCK, BLOCK_NAME, ROLES, affected_ground
from prepare_street_surfaces import NativeGround
from street_index import block_bounds
from verify_city_wrp import IDENTITY, canonical, objects, prefix_end, require


BASE_WRP = '9d5500f7870b33098672b4f72b30c53b6302a4d5bd5c4c308a586d4b6c482b70'
BASE_PROOF = 'b548291a4760188c65af10647f1a2f49aba81dc86e79ce715d4aa4171fc79d5e'
MODEL_ROOT = 'riffy/berlinfull/models'
RETIRED_IDS = {33849428, 33849479}
REPLACED_IDS = {33849427, 33849431, 33849432, 33849434, 33849458}


def as_f32(xyz):
    return unpack('<3f', pack('<3f', *xyz))


def source_material(args):
    manifests = {
        'havelchausseeCrossingReadbackSha256': args.crossing / 'independent-proof.json',
        'havelchausseeTieReadbackSha256': args.ties / 'independent-anchor-proof.json',
        'havelchausseeRoadSourceProofSha256': args.roads / 'proof.json',
        'havelchausseeRoadMlodManifestSha256': args.roads / 'mlod/manifest.json',
        'havelchausseeHeightPatchSha256': args.crossing / 'terrain-height-patch.json',
    }
    bindings = {key: digest(path) for key, path in manifests.items()}
    crossing, ties, roads, street_manifest, patch = (read_json(path) for path in manifests.values())
    require(patch['baseWrpSha256'] == crossing['baselineWrpSha256'] == digest(args.survey_terrain)
            and ties['baselineWrpSha256'] == roads['baselineWrpSha256'] == BASE_WRP
            and roads['nativeBlock'] == BLOCK_NAME and crossing['priorPatchValuesPreserved'] == 73
            and roads['tiesIndependentReadbackSha256'] == bindings['havelchausseeTieReadbackSha256']
            and roads['newModelReadbackManifestSha256'] == bindings['havelchausseeRoadMlodManifestSha256']
            and roads['meshSha256'] == street_manifest['sourceManifestSha256'] == digest(args.roads / 'mesh.json')
            and roads['combinedSourceJoinReadback']['innerJoinSamples'] == 18
            and roads['combinedSourceJoinReadback']['outerJoinSamples'] == 160
            and ties['evaluatedDayzFloat32Anchor'], 'Source geometry, terrain, or assembled MLOD proof does not match')

    geometry_files = [args.crossing / f'{role}-geometry.json' for role in ROLES] + [args.ties / 'ties-geometry.json']
    require([digest(path) for path in geometry_files] == roads['maskSourceHashesSha256']
            and roads['maskSourceHashesSha256'] == [crossing['models'][role]['geometrySha256'] for role in ROLES]
            + [ties['tiesGeometrySha256']], 'The ordinary-road exclusions reference different source models')
    additions = []
    for role, descriptor in zip((*ROLES, 'ties'), geometry_files, strict=True):
        folder = args.ties / 'mlod' if role == 'ties' else args.crossing / f'{role}-mlod'
        bound = ties if role == 'ties' else crossing['models'][role]
        manifest_path = folder / 'manifest.json'
        source = read_json(manifest_path)
        asset = source_bridge(folder, source, bound['tiesMlodSha256'] if role == 'ties' else bound['mlodSha256'])
        expected = read_json(descriptor)
        require(digest(manifest_path) == bound['tiesMlodManifestSha256' if role == 'ties' else 'mlodManifestSha256']
                and source['originUtm'] == expected['originUtm']
                and source['name'] == expected['name'] and digest(asset[2]) == asset[3]
                and source['fileSha256'][asset[2].name] == asset[3], f'Changed verified MLOD for {role}')
        additions.append(asset)

    replacement = {row['model']: row for row in roads['replacements']}
    retirements = {row['model']: row for row in roads['retirements']}
    require(len(replacement) == len(street_manifest['tiles']) == 5 and len(retirements) == 2
            and {row['id'] for row in replacement.values()} == REPLACED_IDS
            and {row['id'] for row in retirements.values()} == RETIRED_IDS
            and replacement.keys().isdisjoint(retirements) and len(roads['retainedByteExactOldModels']) == 56,
            'Unexpected ordinary-road model or WRP ID scope')
    assets = {}
    for row in street_manifest['tiles']:
        model = canonical(row['model'])
        evidence = replacement[model]
        require(model.startswith(f'{MODEL_ROOT}/streets/') and row['file'] == evidence['replacementRelativeFile']
                == f'models/{Path(model).name}' and evidence['replacementMlodSha256'] == row['sha256']
                and as_f32(row['dayzXYZ']) == tuple(evidence['dayzXYZ']), f'Replacement Roadway anchor or asset changed: {model}')
        assets[model] = (args.roads / 'mlod' / row['file'], row['sha256'])
    assets.update({path: (file, checksum) for path, _, file, checksum in additions})
    return additions, replacement, retirements, assets, bindings, patch, roads


def existing_binding(identifier, pose, raw, expected, model):
    require(identifier == expected['id'] and pose == (*IDENTITY, *expected['dayzXYZ']),
            f'Existing surveyed WRP record changed: {model} ({identifier})')
    return {'wrpId': identifier, 'storedDayzXYZ': pose[9:], 'originalWrpRecordSha256': sha256(raw).hexdigest(),
            'previousMlodSha256': expected['mlodSha256'], 'previousOdolSha256': expected['odolSha256']}


def write_world(base, output, patch, additions, replacement, retirements):
    placed, reissued, removed = {}, {}, {}
    amount = maximum = 0
    with (base.open('rb') as original, mmap(original.fileno(), 0, access=ACCESS_READ) as source,
          memoryview(source) as content, output.open('xb') as world):
        start = prefix_end(source)
        changes = terrain_replacements(patch, source)
        require(len(changes) == 28, 'The independently measured Havelchaussee patch must contain 28 heights')
        cursor = 0
        for offset, raw in sorted(changes.items()):
            world.write(content[cursor:offset])
            world.write(raw)
            cursor = offset + 4
        world.write(content[cursor:start])
        for identifier, model, pose, raw in objects(source, start):
            amount += 1
            maximum = max(maximum, identifier)
            if model in retirements or identifier in RETIRED_IDS:
                require(model not in removed and model in retirements, f'Unexpected retirement alias {model}')
                removed[model] = {'path': model, **existing_binding(identifier, pose, raw, retirements[model], model)}
                continue
            if model in replacement or identifier in REPLACED_IDS:
                require(model not in reissued and model in replacement, f'Unexpected replacement alias {model}')
                expected = replacement[model]
                reissued[model] = {**existing_binding(identifier, pose, raw, expected, model),
                                   'mlodSha256': expected['replacementMlodSha256']}
            world.write(raw)
        require(amount == 299439 and removed.keys() == retirements.keys() and reissued.keys() == replacement.keys(),
                'The Fischer descendant is missing scoped ordinary-road placements')
        for identifier, record in enumerate(additions, maximum + 1):
            name, coords, _, checksum = record
            require(identifier <= 0xffffffff and name not in placed, f'New model name or WRP ID collides: {name}')
            data = place(record, identifier)
            world.write(data)
            placed[name] = {'wrpId': identifier, 'dayzXYZ': coords, 'storedDayzXYZ': as_f32(coords),
                            'mlodSha256': checksum, 'rawRecordSha256': sha256(data).hexdigest()}
        world.write(content[-56:])
    return placed, reissued, removed


def readback(args, base, candidate, prior, patch, placed, reissued, removed, tiles):
    prior_rows = [*read_json(args.huettenweg_patch)['changedVertices'], *read_json(args.fischer_patch)['changedVertices']]
    require(len(prior_rows) == 73 and len({row['byteOffset'] for row in prior_rows}) == 73,
            'Previous surveyed terrain patch scope changed')
    city_windows, road_windows, prior_raw = {}, {}, {}
    road_bindings = prior['preservedPriorNativeRoadBindings']
    retained_anchors, maximum_anchor_delta, preserved = 0, 0., 0
    with (NativeGround(base, FRAME) as old, NativeGround(candidate, FRAME) as new,
          NativeGround(args.survey_terrain, FRAME) as surveyed,
          memoryview(old.wrp) as before, memoryview(new.wrp) as after):
        start = prefix_end(old.wrp)
        require(prefix_end(new.wrp) == start and after[-56:] == before[-56:], 'Changed 1WZD prefix or terminator extent')
        edits = terrain_replacements(patch, old.wrp)
        unchanged_except(before, after, edits, start)
        require(sha256(before[:start]).hexdigest() == prior['terrainAndMaterialPrefixSha256'], 'Wrong inherited terrain')
        alignment = terrain_window(surveyed.wrp, old.wrp, grid_window(block_bounds(*BLOCK)))
        require(all(row['byteOffset'] not in edits and unpack_from('<f', old.wrp, row['byteOffset'])[0]
                    == unpack_from('<f', new.wrp, row['byteOffset'])[0] == row['newMnhn'] for row in prior_rows),
                'Earlier sparse heights at Hüttenweg or Fischerhüttenweg changed')
        influence = affected_ground(old, patch['changedVertices'])
        for tile in tiles:
            extent = tile_scope(tile)
            require(not extent.intersects(influence), f'The local edit reaches signed city tile {tile}')
            city_windows[tile] = terrain_window(old.wrp, new.wrp, grid_window(extent.bounds))
        for model, authority in road_bindings.items():
            x, _, z = authority['storedDayzXYZ']
            e, n = FRAME[0] + x, FRAME[1] + z
            tile = box(e - 48., n - 48., e + 48., n + 48.)
            require(not tile.intersects(influence), f'The local edit reaches an inherited road overlay: {model}')
            road_windows[model] = terrain_window(old.wrp, new.wrp, grid_window(tile.bounds))
        read = objects(new.wrp, start)
        west, south, east, north = influence.bounds
        for identifier, model, pose, raw in objects(old.wrp, start):
            if model in removed:
                require(identifier == removed[model]['wrpId'] and sha256(raw).hexdigest() == removed[model]['originalWrpRecordSha256'],
                        f'Different retirement record {identifier}')
                continue
            now = next(read)
            require(now[3] == raw, f'An unrelated WRP record was modified or reordered: {identifier}')
            preserved += 1
            if model in reissued:
                require(identifier == reissued[model]['wrpId'] and sha256(now[3]).hexdigest() == reissued[model]['originalWrpRecordSha256'],
                        f'An ordinary replacement anchor was modified: {model}')
            if model in road_bindings:
                authority = road_bindings[model]
                original_sha = sha256(raw).hexdigest()
                require(identifier == authority['wrpId'] and pose[9:] == tuple(authority['storedDayzXYZ'])
                        and original_sha == authority['originalWrpRecordSha256'], f'An inherited compiled-road anchor changed: {model}')
                prior_raw[model] = original_sha
            e, n = pose[9] + FRAME[0], pose[11] + FRAME[1]
            if (not model.startswith(MODEL_ROOT + '/streets/') and west <= e <= east and south <= n <= north
                    and influence.covers(Point(e, n))):
                retained_anchors += 1
                maximum_anchor_delta = max(maximum_anchor_delta, abs(old.height(e, n) - new.height(e, n)))
        require(preserved == 299437 and prior_raw.keys() == road_bindings.keys() and maximum_anchor_delta < .005,
                'Preserved record count, inherited road proofs, or local non-road grounding changed')
        for actual, (model, expected) in zip(read, placed.items(), strict=True):
            identifier, actual_model, pose, raw = actual
            require(actual_model == model and identifier == expected['wrpId'] and pose == (*IDENTITY, *expected['storedDayzXYZ'])
                    and sha256(raw).hexdigest() == expected['rawRecordSha256'], f'Placed model transform differs: {model}')
        return {
            'preservedObjectCountExact': preserved, 'preservedEarlierTerrainValues': len(prior_rows),
            'nativeTerrainHeightEdits': patch['changedVertices'], 'terrainAndMaterialPrefixSha256': sha256(after[:start]).hexdigest(),
            'terrainSupportUtmBounds': influence.bounds, 'preservedObjectTerminatorSha256': sha256(after[-56:]).hexdigest(),
            'surveyBaselineBlockHeightMatch': alignment, 'signedCityTerrainWindows': city_windows,
            'inheritedNativeRoadTerrainWindows': road_windows, 'inheritedNativeRoadRecordHashes': prior_raw,
            'nonRoadAnchorsWithinInfluence': retained_anchors, 'maximumNonRoadAnchorGroundDeltaM': maximum_anchor_delta,
        }


def build(args):
    base, parent_proof = args.baseline / 'berlinfull.wrp', args.baseline / 'verified-world.json'
    inventory = args.baseline / 'world-models.txt'
    prior = read_json(parent_proof)
    require(digest(base) == prior['editableWrpSha256'] == BASE_WRP and digest(parent_proof) == BASE_PROOF
            and digest(inventory) == prior['worldModelsSha256'] and prior['editableObjectCount'] == 299439,
            'Expected the exact Fischer descendant sealed against the corrected carriageway assets')
    inherited_terrain = args.baseline / 'terrain-equivalence-proof.json'
    require(digest(inherited_terrain) == prior['scopedTerrainEquivalenceSha256'],
            'Changed inherited Fischer terrain scope receipt')
    signed, tiles, city_models = signed_context(prior)
    additions, replacement, retirements, assets, bindings, patch, roads = source_material(args)
    names = {row[0] for row in additions}
    current_models = set(model_paths(inventory))
    touched = names | replacement.keys() | retirements.keys()
    require(len(names) == 4 and len(touched) == 11 and names.isdisjoint(current_models)
            and replacement.keys() | retirements.keys() <= current_models and city_models <= current_models
            and touched.isdisjoint(city_models | prior['preservedPriorNativeRoadBindings'].keys()
                                   | prior['addedPlacements'].keys() | prior['roadAssetHashes'].keys()),
            'A new or retired path collides with existing city, road or Fischer model authority')
    inherited = prior['roadAssetHashes'] | {name: row['mlodSha256'] for name, row in prior['addedPlacements'].items()}
    assets.update({name: (args.baseline / 'source-models' / name, checksum) for name, checksum in inherited.items()})
    require_new(args.out)
    with TemporaryDirectory(prefix='havelchaussee-editable.', dir=args.out.parent) as temp:
        stage = Path(temp, 'world')
        stage.mkdir()
        candidate = stage / 'berlinfull.wrp'
        placed, reissued, removed = write_world(base, candidate, patch, additions, replacement, retirements)
        physical = readback(args, base, candidate, prior, patch, placed, reissued, removed, tiles)
        model_output = stage / 'world-models.txt'
        subprocess.run([args.importer, 'world-models', candidate, model_output], check=True)
        references = set(model_paths(model_output))
        require(references == current_models - removed.keys() | placed.keys(), 'Independent Rust model inventory has unexpected paths')
        for name, (source, checksum) in assets.items():
            check_magic(source, b'MLOD')
            destination = stage / 'source-models' / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            copyfile(source, destination)
            require(digest(destination) == checksum, f'Changed MLOD while staging {name}')
        wrp_sha = digest(candidate)
        terrain_path = stage / 'terrain-equivalence-proof.json'
        write_json(terrain_path, {
            'format': 'berlin-havelchaussee-descendant-scoped-terrain-equivalence-1', 'sourceWrpSha256': BASE_WRP,
            'editableWrpSha256': wrp_sha, 'sourceTerrainEquivalenceSha256': prior['scopedTerrainEquivalenceSha256'],
            'previousTerrainAndMaterialPrefixSha256': prior['terrainAndMaterialPrefixSha256'],
            'heightPatchSha256': bindings['havelchausseeHeightPatchSha256'], **physical,
        })
        world = dict(prior)
        world.update({
            'format': 'berlin-charlottenburg-havelchaussee-editable-world-1', 'sourceWrpSha256': BASE_WRP,
            'previousWorldProofSha256': BASE_PROOF, 'editableWrpSha256': wrp_sha, 'editableObjectCount': 299441,
            'signedTileIndexes': signed, 'worldModelsSha256': digest(model_output), 'preservedObjectCountExact': 299437,
            'previousTerrainAndMaterialPrefixSha256': prior['terrainAndMaterialPrefixSha256'],
            'terrainAndMaterialPrefixSha256': physical['terrainAndMaterialPrefixSha256'],
            'scopeTerrainProofVersion': 'berlin-havelchaussee-descendant-scoped-terrain-equivalence-1',
            'previousScopedTerrainEquivalenceSha256': prior['scopedTerrainEquivalenceSha256'],
            'scopedTerrainEquivalenceSha256': digest(terrain_path), 'previousTerrainPatchSha256': prior['terrainPatchSha256'],
            'terrainPatchSha256': bindings['havelchausseeHeightPatchSha256'],
            'havelchausseeRoadBlock': BLOCK_NAME, 'havelchausseeAddedPlacements': placed,
            'havelchausseeRoadReplacementPlacements': reissued, 'havelchausseeRetiredOrdinaryRoadObjects': list(removed.values()),
            'havelchausseeModifiedExistingRawObjectCount': 0,
            'havelchausseeNewHeightValues': len(physical['nativeTerrainHeightEdits']),
            'havelchausseePreservedPriorHeightValues': physical['preservedEarlierTerrainValues'],
            'addedPlacements': prior['addedPlacements'] | placed,
            'roadReplacementPlacements': prior['roadReplacementPlacements'] | reissued,
            'roadAssetHashes': prior['roadAssetHashes'] | {name: row['mlodSha256'] for name, row in reissued.items()},
            'removedOrdinaryRoadObjects': prior['removedOrdinaryRoadObjects'] + list(removed.values()),
            'nativeWorldCompilePending': True, 'enginePlaytestPending': True,
            **bindings,
        })
        proof = stage / 'verified-world.json'
        write_json(proof, world)
        write_json(stage / 'placed-readback.json', {
            'format': 'berlin-havelchaussee-placed-editable-world-readback-1', 'wrpProofSha256': digest(proof),
            'sourceWrpSha256': BASE_WRP, 'editableWrpSha256': wrp_sha, 'editableObjectCount': 299441,
            'scopedTerrainEquivalenceSha256': digest(terrain_path),
            'signedCityModelCount': len(city_models), 'signedTileCount': len(tiles), 'worldModelsCount': len(references),
            'havelchausseeAddedPlacements': placed, 'havelchausseeRoadReplacementPlacements': reissued,
            'havelchausseeRetiredOrdinaryRoadObjects': list(removed.values()),
            'matchingPhysicalSourceJoinReadback': roads['combinedSourceJoinReadback'],
            'physicalSourceJoinCoordinateBasis': 'WRP float32 anchors match the independently reopened MLOD sources',
            'preservedSourceModelHashes': inherited, **bindings, **physical,
        })
        require_new(args.out)
        stage.rename(args.out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('baseline', 'survey-terrain', 'crossing', 'ties', 'roads', 'huettenweg-patch', 'fischer-patch', 'importer', 'out'):
        parser.add_argument('--' + name, type=Path, required=True)
    build(parser.parse_args())


if __name__ == '__main__':
    main()
