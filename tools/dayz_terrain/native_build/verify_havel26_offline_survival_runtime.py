#!/usr/bin/env python3
"""Bind the actual water audit and a staged native loot batch to the exact signed package."""

import argparse
from pathlib import Path

from package_catalog import BuildError, read_json, write_json
from prepare_havel26_offline_survival_batch import SELECTED_BATCH, scope
from verify_city_wrp import canonical, digest, require


MISSION = Path('mpmissions/berlinSurvival.berlinfull')


def verify(args):
    world, combined, package = scope(args)
    source = read_json(args.focused_source/'focused-source-proof.json')
    water, earlier = (read_json(path) for path in (args.water_audit, args.previous_water_proof))
    pilot = earlier['sharedPhysicalPilot']
    archives = package['archives_sha256']
    terrain = archives['berlinfull.pbo']
    require(water['format'] == 'riffy-wannsee-signed-water-deployment-audit-v1'
            and water['publicSignatureVerified'] and water['explicitDzWaterDependency']
            and water['signedArchiveSha256'] == terrain
            and water['signedMembers']['berlinfull.wrp']['sha256'] == package['wrp_sha256']
            and water['editableWrpSha256'] == world['editableWrpSha256']
            and water['staticModelInventory']['objectCount'] == world['editableObjectCount']
            and water['staticModelInventory']['stockLakeObjectCount'] == 1
            and water['staticModelInventory']['wannseeExactStockPlacements'] == [pilot['exactSamePlacement']]
            and water['stockPondOdolSha256'] == pilot['stockOdolSha256']
            and water['surveyedBed'] == pilot['bed'], 'The Wannsee audit does not bind the exact Havel-26 package and stock probe')
    batch_path = args.focused_source/SELECTED_BATCH
    require(digest(batch_path) == source['mergedPlacementBatchSha256']
            and source['terrainPboSha256'] == terrain and source['bakedWrpSha256'] == package['wrp_sha256']
            and source['editableWrpSha256'] == world['editableWrpSha256']
            and source['packageProofSha256'] == digest(args.release/'package/package-proof.json'),
            'Focused source batch differs from the signed diagnostic world')
    plan, focused = read_json(args.plan), read_json(batch_path)
    require(plan['format'] == 'berlin-native-loot-batch-1'
            and plan['terrainSha256'] == terrain and plan['modelPbos'] == {n:s for n,s in archives.items() if n != 'berlinfull.pbo'}
            and plan['bakedWrpSha256'] == package['wrp_sha256'] and plan['sourceWrpSha256'] == world['editableWrpSha256'],
            'Native planner did not bind the batch to the exact signed terrain and all 26 model archives')
    reviewed = {row['id']: row for row in focused['buildings']}
    placements = read_json(args.world/'placement-readback.json')['appendedModelPlacements']
    ids = {row['name']:row['wrpId'] for row in placements}
    ids.update({name: row['wrpId'] for name,row in combined['updatedFloorsWithPreservedRecords'].items()})
    planned = {row['id']: row for row in plan['buildings']}
    require(planned.keys() == reviewed.keys() and len(plan['buildings']) == len(planned) == 181,
            'Native planner omitted or duplicated a diagnostic building')
    point_count = 0
    for uid, entry in planned.items():
        expected = reviewed[uid]
        name = canonical(expected['model'])
        points = {slot['id']:slot['dayzXYZ'] for slot in entry['points']}
        require(canonical(entry['model']) == name and entry['wrpId'] == ids[name]
                and entry['className'] == 'Land_'+expected['name'] and entry['origin'] == expected['dayzXYZ']
                and len(points) == len(entry['points'])
                and points == {slot['id']:slot['dayzXYZ'] for slot in expected['interior']['lootSlots']},
                f'Native diagnostic anchor or floor points changed: {uid}')
        point_count += len(points)
    require(point_count == 5432, 'The focused native diagnostic floor count changed')

    runtime = args.runtime
    mission = runtime/MISSION
    plan_sha = digest(args.plan)
    game = read_json(mission/'cfggameplay.json')
    init = (mission/'init.c').read_text(encoding='utf-8')
    signed_tree = runtime/'signed-content.sha256'
    manifest = {}
    for line in signed_tree.read_text(encoding='utf-8').splitlines():
        value, name = line.split('  ', 1)
        require(name not in manifest, f'Repeated staged checksum: {name}')
        manifest[name] = value
    for name,value in archives.items():
        require(manifest[f'@berlinfull/addons/{name}'] == value, f'Staged runtime pins a different package: {name}')
    require(digest(mission/'berlin-survey-loot-plan.json') == plan_sha
            and manifest[f'{MISSION}/berlin-survey-loot-plan.json'] == plan_sha
            and 'BerlinSurveyLootBatch.Run' in init and f'"{plan_sha}", "{terrain}"' in init
            and game['WorldsData']['objectSpawnersArr'] == []
            and not (mission/'berlin_city_water.json').exists()
            and not (mission/'berlin-city-loot.sqlite3').exists()
            and not (runtime/'profiles/berlin-survey-loot-results.json').exists()
            and not list(mission.glob('storage_*')),
            'The staged runtime contains changed boot inputs, mission overlays or generated state')
    write_json(args.out, {
        'format':'berlin-havel26-wannsee-and-offline-survival-runtime-1', 'scope':'Actual signed static water and isolated loot diagnostic inputs',
        'diagnosticOnly':True, 'releaseApproval':False, 'nativeGameRun':False,
        'sourceWrpSha256':world['editableWrpSha256'], 'bakedWrpSha256':package['wrp_sha256'],
        'terrainPboSha256':terrain, 'packageProofSha256':digest(args.release/'package/package-proof.json'),
        'offlineDiagnosticPackageProofSha256':digest(args.release/'offline-diagnostic-package-proof.json'),
        'staticWaterAuditSha256':digest(args.water_audit), 'stockWaterObjectId':pilot['exactSamePlacement']['objectId'],
        'waterModelFootprintM2':pilot['bed']['stockFootprintM2'], 'exactSurveyedBedSamples':len(pilot['bed']['samples']),
        'nativeBuildCityModelArchives':len(plan['modelPbos']), 'realBuildingAnchorsVerified':len(planned),
        'nativeFloorPointsVerified':point_count, 'signedChangedHavelFloors':source['southBuildings'],
        'signedNewCharlottenburgBuildings':source['northBuildings'],
        'focusedSourceProofSha256':digest(args.focused_source/'focused-source-proof.json'),
        'stagedSignedContentManifestSha256':digest(signed_tree), 'stagedNativeLootPlanSha256':plan_sha,
        'missionSpawnerOverlays':0, 'generatedRuntimeStatePresent':False,
    })
    print(args.out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('world','release','stage','focused-source','plan','runtime','water-audit','previous-water-proof','out'):
        parser.add_argument('--'+field, type=lambda path: Path(path).resolve(), required=True)
    try:
        verify(parser.parse_args())
    except (BuildError, KeyError, OSError, TypeError, ValueError, StopIteration) as error:
        parser.exit(1, f'Havel-26 staged diagnostic verification: {error}\n')


if __name__=='__main__':
    main()
