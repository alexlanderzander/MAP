#!/usr/bin/env python3
"""Read back signed Charlottenburg placements before the street and bridge holds are cleared."""

import argparse
from collections import Counter
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from compose_havel_signed_city import inspect_composition, read_plan, signed_group, verified_havel_source
from package_catalog import BuildError, model_paths, read_json, require_new, write_json
from verify_city_wrp import canonical, digest, require


TILE = 'lod2_384_5818'
SOURCE_TILE = 'LoD2_384_5818'


def rehearsal(args):
    require_new(args.output)
    source, terrain, parent_receipt, *_ = verified_havel_source(args.world, args.asset_base)
    wrp = args.world / 'berlinfull.wrp'
    group, models = signed_group(args.shard)
    binding_file = args.binding / 'proof.json'
    plan_path = args.binding / 'import-plan.json'
    table_path = args.binding / 'models.tsv'
    binding = read_json(binding_file)
    require(binding['format'] == 'berlin-havel-25-placement-plan-revalidation-1'
            and binding['placementRun'] is False
            and binding['currentWrpSha256'] == source['editableWrpSha256']
            and binding['havel25WorldReceiptSha256'] == parent_receipt
            and binding['terrainAndMaterialPrefixSha256'] == source['terrainAndMaterialPrefixSha256']
            and binding['reboundPlanSha256'] == digest(plan_path)
            and binding['modelsTsvSha256'] == digest(table_path)
            and binding['signedModelIndexSha256'] == group['index']['sha256']
            and list(group['tiles']) == [TILE]
            and binding['boundCityModelPaths'] == len(models) == 713,
            'The signed Charlottenburg placement rehearsal differs from its surveyed binding')
    measured = args.measured
    preflight_path = measured / f'{SOURCE_TILE}-preflight.json'
    seal_path = measured / '5818-raised-interface-welded-source' / SOURCE_TILE / 'raised-interface-native-source-seal.json'
    locations_path = measured / '5818-cie-gabled-canopy-geometry/placements.json'
    preflight, seal, locations = (read_json(path) for path in (preflight_path, seal_path, locations_path))
    index = read_json(Path(group['index']['path']))['tiles'][0]
    require(digest(seal_path) == binding['compiledSourceSealSha256']
            and seal['unchangedPlacementFileSha256'] == digest(locations_path)
            and seal['sealedManifestSha256'] in {row['manifestSha256'] for row in index['exports']}
            and preflight['baseWrpSha256'] == binding['sourceWrpSha256'] == source['sourceWrpSha256']
            and preflight['baseWorldProofSha256'] == source['previousWorldProofSha256']
            and preflight['buildingAnchorCount'] == len(models)
            and all(preflight[flag] in (0, []) for flag in (
                'heightGridDifferencesInWindow', 'buildingFootprintsIntersectingHeightChanges',
                'maximumBuildingAnchorTerrainDeltaM', 'maximumDoorwayTerrainDeltaM', 'remainingAnchorOverlaps',
                'activeRoadOrCityObjectsWithin125mOfCandidateBounds', 'priorSignedIdentityOrClassConflicts')),
            'Exact surveyed building, terrain, doorway or native geometry evidence changed')
    plan, targets = read_plan(plan_path, models, len(models), source['editableWrpSha256'])
    locations_by_model = {canonical(row['model']): row for row in locations['buildings']}
    require(len(locations_by_model) == len(locations['buildings']) == len(targets)
            and locations_by_model.keys() == targets.keys()
            and all(row['id'] == locations_by_model[name]['id'] and row['dayzXYZ'] == locations_by_model[name]['dayzXYZ']
                    for name, row in targets.items()), 'The importer table differs from the measured transforms')
    retired = {row['id']: {**row, 'recordSha256': row['rawRecordSha256']}
               for row in preflight['proposedExactStockRetirements']}
    require(len(retired) == binding['verifiedUnchangedRetirementRecords'] == 252
            and retired.keys() == set(plan['remove_ids']), 'The importer proposes additional stock retirements')

    original_model_paths = set(model_paths(args.world / 'world-models.txt'))
    require(models.keys().isdisjoint(original_model_paths), 'A rehearsal asset already exists in the source WRP')
    with TemporaryDirectory(prefix='berlin-5818-placement-', dir=args.output.parent) as temp:
        stage = Path(temp) / 'rehearsal'
        stage.mkdir()
        copied_assets = stage / 'signed-model-root'
        compiled = args.shard / 'shard/compiled/city' / TILE
        for name, model in models.items():
            destination = copied_assets / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            copyfile(compiled / destination.name, destination)
            require(digest(destination) == model['odolSha256'], f'An archived model changed: {name}')
        candidate = stage / 'berlinfull-rehearsal.wrp'
        subprocess.run([args.importer, 'compose', wrp, plan_path, copied_assets, candidate], check=True)
        listing = stage / 'world-models.txt'
        subprocess.run([args.importer, 'world-models', candidate, listing], check=True)
        require(set(model_paths(listing)) == original_model_paths | models.keys(), 'Unexpected imported model paths')
        readback = inspect_composition(wrp, candidate, terrain, source, retired, targets, dict(models), copied_assets)
        added = readback['appendedModelPlacements']
        count = readback['preservedObjectCountExact'] + len(added)
        require(len(added) == len(models) and count == source['editableObjectCount'] - len(retired) + len(models),
                'The rehearsal object counts changed')
        write_json(stage / 'placement-readback.json', readback)
        write_json(stage / 'proof.json', {
            'format': 'berlin-5818-editable-placement-rehearsal-1', 'scope': 'Isolated editable WRP placement; no release approval',
            'sourceWrpSha256': source['editableWrpSha256'], 'sourceWorldReceiptSha256': parent_receipt,
            'rehearsalWrpSha256': digest(candidate), 'placementBindingSha256': digest(binding_file),
            'placementReadbackSha256': digest(stage / 'placement-readback.json'), 'worldModelsSha256': digest(listing),
            'surveyPreflightSha256': digest(preflight_path), 'sourcePlacementGeometrySha256': digest(locations_path),
            'signedGroup': group, 'appendedSignedBuildings': len(added), 'retiredStockRecords': len(retired),
            'preservedOriginalObjectsExact': readback['preservedObjectCountExact'], 'editableObjects': count,
            'maximumAnchorErrorM': max(max(row['axisErrorM']) for row in added),
            'terrainAndMaterialPrefixSha256': source['terrainAndMaterialPrefixSha256'],
            'preservedHavelHeightValues': readback['preservedHavelHeightValues'],
            'preservedEarlierHeightValues': readback['preservedEarlierHeightValues'],
            'sourceCoverageHoldsByReason': dict(Counter(row['reason'] for row in preflight['sourceCoverageHolds'])),
            'streetAndInfrastructureIntegrationPending': True, 'nativeWorldCompilePending': True, 'enginePlaytestPending': True,
        })
        require_new(args.output)
        stage.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('world', 'asset-base', 'importer', 'shard', 'binding', 'measured', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    try:
        rehearsal(parser.parse_args())
    except (BuildError, KeyError, OSError, TypeError, ValueError, StopIteration, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Rehearse signed Charlottenburg placements: {error}\n')


if __name__ == '__main__':
    main()
