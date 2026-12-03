#!/usr/bin/env python3
"""Append the checked 360-road Charlottenburg subset to an isolated Havel-26 draft."""

import argparse
import os
from pathlib import Path
from shutil import copyfile
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory

from append_verified_roads import compose, road_models
from pack_charlottenburg_road_fixture import ARCHIVE
from package_catalog import (BuildError, command, file_sha256, inventory, model_paths, read_json,
                             require_new, verify_archive, write_json)
from stage_road_group import PREFIX


PREFLIGHT = Path(__file__).parent / 'proofs/berlin-charlottenburg-havel26-road-placement-preflight.json'
HELD_PATHS = 6
FULL_MODELS = 366


def require(value, message):
    if not value:
        raise BuildError(message)


def select_models(preflight, staged_manifest, stage_hold, native):
    reviewed = {row['model']: row for row in preflight['rows']}
    authored = {row['model']: row for row in staged_manifest['tiles']}
    compiled = {row['model']: row for row in native['models']}
    require(len(reviewed) == len(preflight['rows']) == len(authored) == len(staged_manifest['tiles'])
            == len(compiled) == len(native['models']) == FULL_MODELS
            and reviewed.keys() == authored.keys() == compiled.keys(), 'Native, editable and reviewed road membership differs')
    blocked = set(preflight['blockedSidewalkPaths'])
    require(len(blocked) == len(stage_hold['blockedFromPlacementModelPaths']) == HELD_PATHS
            and blocked == set(stage_hold['blockedFromPlacementModelPaths']) and not stage_hold['placementApprovedModelPaths'],
            'Road placement holds differ from the prepared source')
    selected = []
    for path in sorted(reviewed):
        review, source, model = reviewed[path], authored[path], compiled[path]
        require(review['dayzXYZ'] == source['dayzXYZ'] == model['dayzXYZ']
                and review['mlodSha256'] == source['sha256'] == model['mlodSha256']
                and review['roadwayFaces'] == source['triangles'] == model['roadwayFaces'] == model['resolution0Faces']
                and review['yaw'] == 0 and review['scale'] == 1
                and model['geometryFaces'] == 0 and model['modelCenter'] == [0., 0., 0.], f'Physical road or placement input changed: {path}')
        if path in blocked:
            require(review['placementGate'] == 'blocked_sidewalk_source' and source['kind'] == 'sidewalk',
                    f'Road hold no longer matches sidewalk evidence: {path}')
        else:
            require(review['placementGate'] == 'terrain_anchor_verified_native_and_world_placement_pending',
                    f'World candidate is outside the positively measured set: {path}')
            selected.append(model)
    require(len(selected) == FULL_MODELS - HELD_PATHS == 360, 'Expected exactly 360 non-held roads')
    return selected, sorted(blocked)


def checked_native(args, ready, hold, work):
    fixture_path = args.fixture / 'fixture-proof.json'
    fixture = read_json(fixture_path)
    physical_path = args.fixture / 'physical-readback.json'
    physical = read_json(physical_path)
    require(fixture['format'] == 'berlin-charlottenburg-signed-road-fixture-1' and fixture['fixtureSignatureVerified'] is True
            and fixture['verifiedNativeRoadModels'] == fixture['exactOdolPackageMembers'] == FULL_MODELS
            and fixture['worldModified'] is False
            and fixture['compilerInputsSha256'] == physical['compilerInputsSha256'] == ready['inputLedgerSha256']
            and fixture['physicalReadbackSha256'] == file_sha256(physical_path)
            and fixture['placementHoldManifestSha256'] == ready['placementHoldManifestSha256']
            == file_sha256(args.fixture / 'road-placement-holds.json')
            and read_json(args.fixture / 'road-placement-holds.json') == hold, 'Signed road fixture provenance differs')
    require(physical['format'] == 'berlin-street-native-odol-1' and physical['status'] == 'verified_exact_native_road_models'
            and physical['world'] == 'berlinfull' and physical['verifiedModelCount'] == len(physical['models']) == FULL_MODELS
            and physical['windowsCompilerExit'] == physical['protonExit'] == 0
            and physical['sourceManifestSha256'] == ready['stagedSourceManifestSha256']
            and physical['terrainSha256'] == ready['terrainSha256']
            and physical['binarizeSha256'] == ready['binarizeSha256'], 'Expected the complete independently verified native road set')
    archive = args.fixture / ARCHIVE
    trusted_name = args.trusted_key.name.lower()
    supplied = args.fixture / trusted_name
    signature = args.fixture / f'{archive.name}.{args.trusted_key.stem.lower()}.bisign'
    require(file_sha256(args.trusted_key) == file_sha256(supplied)
            and file_sha256(archive) == fixture['archiveSha256'] and file_sha256(signature) == fixture['signatureSha256'],
            'Signed road fixture or trusted public key changed')
    command(args.dayzmake, 'verify', args.trusted_key, archive, signature)
    candidate_output = args.compiler_stage / 'output'
    models = road_models(physical, candidate_output, set())
    require({path.name for _, path in models} == {path.name for path in candidate_output.iterdir()},
            'Compiler output inventory differs from the signed road model set')
    with inventory(work / 'fixture-members.sqlite') as index:
        index.executemany('INSERT INTO files(archive,path,virtual,sha,size) VALUES(?,?,?,?,?)',
                          [(ARCHIVE, path.name, row['model'], row['odolSha256'], path.stat().st_size) for row, path in models])
        verify_archive(args.dayzmake, archive, {'archive': ARCHIVE, 'prefix': PREFIX}, index, work)
        require(index.execute('SELECT count(*) FROM files WHERE seen=1').fetchone()[0] == FULL_MODELS,
                'Signed fixture member list is incomplete')
    return physical, {'fixtureProofSha256': file_sha256(fixture_path), 'physicalReadbackSha256': file_sha256(physical_path),
                      'fixtureArchiveSha256': fixture['archiveSha256'], 'fixtureSignatureSha256': fixture['signatureSha256'],
                      'fixtureKeySha256': file_sha256(supplied)}


def checked_sources(args):
    preflight = read_json(args.preflight)
    base_proof = args.base / 'verified-world.json'
    base = read_json(base_proof)
    ready_path = args.compiler_stage / 'ready.json'
    manifest_path = args.compiler_stage / 'src/manifest.json'
    hold_path = args.compiler_stage / 'road-placement-holds.json'
    ready, authored, hold = map(read_json, (ready_path, manifest_path, hold_path))
    ancestry = preflight['base']
    require(preflight['format'] == 'berlin-charlottenburg-havel26-road-placement-rehearsal-1'
            and preflight['approval']['wrpWritten'] is False and preflight['approval']['approvedNativePlacementCount'] == 0
            and preflight['verifiedTerrainAnchors'] == FULL_MODELS and preflight['verifiedSourceTriangles'] == ready['roadwayTriangles']
            and file_sha256(args.base / 'world-models.txt') == ancestry['worldModelsSha256'] == base['worldModelsSha256']
            and file_sha256(base_proof) == ancestry['worldReceiptSha256'] and ancestry['editableWrpSha256'] == base['editableWrpSha256']
            and ancestry['existingEditableObjects'] == base['editableObjectCount']
            and ancestry['terrainAndMaterialPrefixSha256'] == base['terrainAndMaterialPrefixSha256']
            and ancestry['surveyTerrainWrpSha256'] == ready['terrainSha256']
            and preflight['compilerInputProofSha256'] == file_sha256(ready_path)
            and ready['inputLedgerSha256'] == file_sha256(args.compiler_stage / 'inputs.sha256')
            and ready['stagedSourceManifestSha256'] == file_sha256(manifest_path)
            and ready['placementHoldManifestSha256'] == file_sha256(hold_path), 'Havel terrain or compiler stage differs from the exact placement preflight')
    scan = preflight['worldOverlapScan']
    require(not (scan['approvedStockRoadRetirements'] or scan['wholeWorldStockRoadOrRailCandidates']
                 or scan['surveyedRoadFootprintContactsWithinWindow'] or preflight['existingSurveyedRoadOverlapPathsPending'])
            and preflight['noAlreadyPlacedModelPaths'] is True, 'World requires a road retirement or unresolved placement overlap')
    previous_roads = {path for path in model_paths(args.base / 'world-models.txt') if path.startswith(PREFIX + '/')}
    require(len(previous_roads) == scan['existingSurveyedRoadModelPaths'] == scan['existingSurveyedRoadPlacements']
            and not previous_roads.intersection(row['model'] for row in authored['tiles']), 'Existing road namespace or placement count changed')
    compatibility = {**base, 'preservedTerrainAndMaterialPrefixSha256': ancestry['terrainAndMaterialPrefixSha256'],
                     'surveyedRoadModels': len(previous_roads), 'originalHavel26WorldProofSha256': ancestry['worldReceiptSha256'],
                     'charlottenburgPlacementPreflightSha256': file_sha256(args.preflight),
                     'havel26SignedDiagnosticProofSha256': ancestry['signedDiagnosticProofSha256']}
    return preflight, ready, authored, hold, compatibility


def draft(args):
    target = args.output.parent.resolve(strict=True) / args.output.name
    require_new(target)
    preflight, ready, authored, hold, compatible = checked_sources(args)
    with TemporaryDirectory(prefix='.charlottenburg-road-compose-', dir=target.parent) as temp:
        work = Path(temp)
        physical, fixture_hashes = checked_native(args, ready, hold, work)
        models, blocked = select_models(preflight, authored, hold, physical)
        base = work / 'base'
        base.mkdir()
        for name in ('berlinfull.wrp', 'world-models.txt'):
            os.link(args.base / name, base / name)
        compatible.update({'charlottenburgHeldRoadModelPaths': blocked, 'charlottenburgNativeRoadFixture': fixture_hashes,
                           'diagnosticOnly': True, 'releaseApproval': False, 'nativeWorldCompilePending': True})
        write_json(base / 'verified-world.json', compatible)
        proof = work / 'selected-road-models.json'
        write_json(proof, {**physical, 'models': models, 'verifiedModelCount': len(models),
                           'sourceFullNativeReadbackSha256': fixture_hashes['physicalReadbackSha256'],
                           'excludedPlacementModelPaths': blocked})
        child = work / 'draft'
        compose(argparse.Namespace(base=base, road_terrain=args.survey_terrain, road_proof=proof,
                                   road_models=args.compiler_stage / 'output', output=child, importer=args.importer,
                                   mask_patch=None, road_source_manifest=None))
        child_receipt = read_json(child / 'verified-world.json')
        child_paths = set(model_paths(child / 'world-models.txt'))
        require(child_receipt['editableObjectCount'] == compatible['editableObjectCount'] + len(models)
                and child_receipt['surveyedRoadModels'] == compatible['surveyedRoadModels'] + len(models)
                and child_receipt['previousWorldProofSha256'] == file_sha256(base / 'verified-world.json')
                and child_receipt['verifiedAdditionalRoadModelsSha256'] == file_sha256(proof)
                and not child_paths.intersection(blocked), 'Composed world failed exact candidate or hold checks')
        copyfile(base / 'verified-world.json', child / 'append-compatible-base-receipt.json')
        copyfile(proof, child / 'verified-road-subset-proof.json')
        write_json(child / 'charlottenburg-road-draft-readback.json', {
            'format': 'berlin-charlottenburg-road-draft-readback-1', 'baseEditableWrpSha256': compatible['editableWrpSha256'],
            'editableWrpSha256': child_receipt['editableWrpSha256'], 'draftWorldReceiptSha256': file_sha256(child / 'verified-world.json'),
            'surveyTerrainPrefixSha256': compatible['terrainAndMaterialPrefixSha256'], 'nativeFixture': fixture_hashes,
            'exactOriginalObjectRecordsPreserved': compatible['editableObjectCount'], 'retiredObjectIds': [],
            'newSurveyedRoadPlacements': len(models), 'newRoadwayFaces': sum(row['roadwayFaces'] for row in models),
            'excludedPlacementModelPaths': blocked, 'openRailAndRoadGradeHolds': hold['sourceHolds']['railUnderpass'],
            'openSybelstrasseHold': hold['sourceHolds']['sybelstrasseStructuralHold'],
            'neighborJoinsByWindowEdge': preflight['neighborJoinsByWindowEdge'], 'diagnosticOnly': True,
            'nativeWorldCompiled': False, 'releaseApproval': False, 'enginePlaytestPending': True})
        require_new(target)
        child.rename(target)
    print(target / 'charlottenburg-road-draft-readback.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('base', 'survey_terrain', 'compiler_stage', 'fixture', 'trusted_key', 'dayzmake', 'importer', 'output'):
        parser.add_argument(key, type=Path)
    parser.add_argument('--preflight', type=Path, default=PREFLIGHT)
    args = parser.parse_args()
    try:
        draft(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, CalledProcessError) as error:
        parser.exit(1, f'Charlottenburg road draft: {error}\n')


if __name__ == '__main__':
    main()
