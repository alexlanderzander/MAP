#!/usr/bin/env python3
"""Reconcile the frozen 438-tile editable-floor receipts without reopening P3Ds."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOF = HERE / 'roof_evidence'
BASELINE = HERE.parent / 'proofs' / 'berlin-438-tile-verified-source-floors.json'
SUCCESS = 'expanded_full_ground_floor'
ROOF_HOLD = 'surveyed_roof_evidence_incomplete'
COLLISION_HOLD = 'collision_component_budget'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path, expected=None):
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    require(expected is None or digest == expected, f'Changed receipt: {path}')
    return json.loads(raw), digest


def tracked_copy(local, tracked):
    _, digest = read(tracked)
    return read(local, digest)


def by_id(rows, key='id'):
    result = {row[key]: row for row in rows}
    require(len(result) == len(rows), f'Repeated building identity in {key} rows')
    return result


class Ledger:
    def __init__(self):
        self.buildings = {}
        self.cohorts = []

    def export(self, cohort, tile, metadata, path, digest, geometry_digest):
        manifest, _ = read(path, digest)
        models = by_id(manifest['buildings'], 'cityGmlId')
        require(manifest['sourceGeometrySha256'] == geometry_digest, f'Manifest geometry changed: {path}')
        require(models.keys() == metadata.keys(), f'Manifest identity membership changed: {path}')
        require(not self.buildings.keys() & metadata.keys(), f'Overlapping editable receipt: {path}')
        for uid, model in models.items():
            source = metadata[uid]
            require(source['tile'] == model['tile'] == tile, f'Wrong source tile: {uid}')
            require(model['file'] == f"models/{model['name']}.p3d", f'Unexpected editable model path: {uid}')
            self.buildings[uid] = {
                'tile': tile, 'district': source['district'], 'cohort': cohort,
                'manifest': str(path), 'manifestSha256': digest,
                'sourceGeometrySha256': geometry_digest, 'file': model['file'],
                'p3dSha256': model['sha256'], 'nativeModelPath': model['nativeModelPath'],
                'dayzXYZ': model['dayzXYZ'],
            }
        return models

    def seal(self, name, count, **proofs):
        rows = [uid for uid, value in self.buildings.items() if value['cohort'] == name]
        require(len(rows) == count, f'{name} has {len(rows)} models instead of {count}')
        digest = hashlib.sha256(('\n'.join(sorted(rows)) + '\n').encode()).hexdigest()
        self.cohorts.append({'name': name, 'editableModels': count, 'sortedIdsSha256': digest, **proofs})


def collect_primary(ledger, base, paths):
    require(len(paths) == len(base['cohorts']), 'Supply all four primary audit/export pairs in order')
    candidates = {}
    for bounds, (audit, export) in zip(base['cohorts'], paths, strict=True):
        progress, audit_sha = read(audit / 'progress.json', bounds['sourceAuditSha256'])
        proof, export_sha = read(export / 'proof.json', bounds['editableExportProofSha256'])
        require(proof['progressSha256'] == audit_sha, f'Primary manifest has a different audit: {export}')
        name = 'primary-' + '-'.join(map(str, bounds['checkpointRange']))
        entries = {row['tile']: row for row in proof['entries']}
        expected_tiles = {row['tile'] for row in progress['tiles'] if row['verifiedModels']}
        require(len(entries) == len(proof['entries']) and entries.keys() == expected_tiles,
                f'Primary manifest tiles differ from audit: {export}')
        for row in progress['tiles']:
            tile = row['tile']
            receipt, _ = read(audit / tile / 'tile-result.json', row['resultSha256'])
            models = by_id(receipt['buildings'])
            require(receipt['tile'] == tile and not candidates.keys() & models.keys(), f'Repeated primary source: {tile}')
            candidates.update(models)
            if tile in entries:
                entry = entries[tile]
                accepted = {uid: value for uid, value in models.items() if value['result'] == SUCCESS}
                require(len(accepted) == entry['exported'] == row['verifiedModels']
                        and entry['sourceGeometrySha256'] == receipt['replacementGeometrySha256'],
                        f'Primary export changed: {tile}')
                ledger.export(name, tile, accepted, export / tile / 'manifest.json',
                              entry['manifestSha256'], entry['sourceGeometrySha256'])
        ledger.seal(name, bounds['verifiedEditableModels'], sourceAuditSha256=audit_sha, exportProofSha256=export_sha)
    return candidates


def collect_frozen(ledger, frozen, prior):
    name = 'frozen-1-171'
    progress, digest = tracked_copy(frozen / 'progress.json', HERE / 'cohorts/berlin-frozen-171-complete-editable.json')
    plan, plan_digest = read(frozen / 'plan.json', progress['planSha256'])
    require(progress['complete'] and progress['tilesProcessed'] == len(plan['tiles']) == len(progress['tiles']),
            'Frozen export is incomplete')
    source, _ = read(HERE / 'whole-floor-proof.json', plan['proofs']['whole-floor-proof.json'])
    collision, _ = read(HERE / 'collision-probe-proof.json', plan['proofs']['collision-probe-proof.json'])
    roof, _ = read(ROOF / 'roof-sweep-proof.json', plan['proofs']['roof-sweep-proof.json'])
    roof_run = prior / 'roof-evidence/sweep'
    roof_progress, _ = read(roof_run / 'progress.json', roof['roofProgressSha256'])
    legacy = by_id([row for row in collision['rows'] if row['result'] == SUCCESS])
    for row in source['tiles']:
        if row['verifiedGroundFloorIDs']:
            receipt, _ = read(prior / 'sweep' / row['tile'] / 'tile-result.json', row['resultSha256'])
            ids = set(row['verifiedGroundFloorIDs'])
            legacy.update({uid: value for uid, value in by_id(receipt['buildings']).items()
                           if uid in ids and value['result'] == SUCCESS})
    for tile, row in roof['perTileMlodAudit'].items():
        evidence = roof_progress['evidence'][tile]
        receipt, _ = read(roof_run / tile / 'tile-result.json', evidence['resultSha256'])
        ids = set(row['acceptedIds'])
        legacy.update({uid: value for uid, value in by_id(receipt['buildings']).items()
                       if uid in ids and value['result'] == SUCCESS})
    require(len(legacy) == progress['sourceApprovedBuildings'], 'Frozen source approval scope changed')
    for row in progress['tiles']:
        tile = row['tile']
        path = frozen / tile
        receipt, _ = read(path / 'receipt.json', row['receiptSha256'])
        ids = set(row['verifiedEditableIds'])
        require(receipt['tile'] == tile and ids == set(receipt['verifiedIds']),
                f'Frozen editable identities changed: {tile}')
        if ids:
            manifest = path / 'mlod/manifest.json'
            data, _ = read(manifest, receipt['manifestSha256'])
            ledger.export(name, tile, {uid: legacy[uid] for uid in ids},
                          manifest, receipt['manifestSha256'], data['sourceGeometrySha256'])
    ledger.seal(name, progress['verifiedEditableFloors'], progressSha256=digest, planSha256=plan_digest,
                officialInfrastructureExcluded=progress['officialInfrastructureExcluded'])


def check_source_hold(entry, source, status):
    uid = entry['id']
    require(uid in source, f'Unknown primary hold: {uid}')
    original = source[uid]
    require(original['result'] == status and original['tile'] == entry['tile']
            and original['district'] == entry['district']
            and original['sourceGeometrySha256'] == entry['sourceGeometrySha256'],
            f'Identity is not the expected original held building: {uid}')


def collect_collision(ledger, primary, pilot, complete):
    proofs = {}
    expected_ids = set()
    for path, suffix in [(pilot, ''), (complete, '-complete')]:
        name = 'collision-391-419'
        proof, digest = tracked_copy(path / 'collision-budget-sample-proof.json',
                                     ROOF / f'collision-391-419-near-cap{suffix}-proof.json')
        proofs['completionProofSha256' if suffix else 'pilotProofSha256'] = digest
        if suffix:
            require(proof['inputs']['priorNearCapProofSha256'] == proofs['pilotProofSha256'],
                    'Collision continuation has a different pilot')
        for tile, row in proof['sampleTiles'].items():
            folder = path / tile
            receipt, _ = read(folder / 'tile-result.json', row['tileReceiptSha256'])
            accepted = by_id([value for value in receipt['buildings'] if value['result'] == SUCCESS])
            verified = by_id([value for value in proof['rows'] if value['tile'] == tile and value['result'] == SUCCESS])
            require(accepted == verified and len(accepted) == row['verifiedEditableFloors'],
                    f'Collision tile receipt changed: {tile}')
            for value in accepted.values():
                check_source_hold(value, primary, COLLISION_HOLD)
            if accepted:
                ledger.export(name, tile, accepted, folder / 'editable/manifest.json',
                              row['editableManifestSha256'], row['replacementSha256'])
                expected_ids.update(accepted)
    exact = proof['completeNearCapCoverage']
    require(expected_ids == set(exact['acceptedIds']), 'Near-cap proof does not cover the expected editable IDs')
    ledger.seal(name, exact['editableFloors'], **proofs)


def collect_roofs(ledger, primary, path, name, tracked):
    progress, digest = tracked_copy(path / 'progress.json', ROOF / tracked)
    read(path / 'plan.json', progress['planSha256'])
    for tile, row in progress['tiles'].items():
        folder = path / tile
        receipt, _ = read(folder / 'tile-result.json', row['roofReceiptSha256'])
        export, _ = read(folder / 'editable-result.json', row['editableReceiptSha256'])
        require(export == {key: value for key, value in row.items()
                           if key not in ('roofReceiptSha256', 'editableReceiptSha256')}
                and receipt['replacementSha256'] == export['sourceGeometrySha256'],
                f'Roof source and export receipts disagree: {tile}')
        ids = set(export['editableIds'])
        if ids:
            audit, _ = read(folder / 'mlod-audit.json', row['mlodAuditSha256'])
            accepted = by_id([value for value in receipt['buildings'] if value['result'] == SUCCESS])
            rejects = {value['cityGmlId'] for value in audit['invalid'] + audit['repaired']}
            require(ids == accepted.keys() - rejects and len(ids) == row['editableModels'],
                    f'Roof Rust audit and editable identities disagree: {tile}')
            for uid in ids:
                check_source_hold(accepted[uid], primary, ROOF_HOLD)
            ledger.export(name, tile, {uid: accepted[uid] for uid in ids}, folder / 'editable/manifest.json',
                          row['manifestSha256'], row['sourceGeometrySha256'])
    ledger.seal(name, progress['verifiedEditableFloors'], progressSha256=digest,
                auditedHolds=progress['checkedRoofHolds'], totalHolds=progress['totalRoofHolds'],
                complete=progress['finished'], wholeCohortP3DReadback=progress['allEditableModelBytesReopened'])
    require({uid for uid, row in ledger.buildings.items() if row['cohort'] == name}
            == set(progress['verifiedEditableIds']), f'Roof progress identity set changed: {name}')
    return progress, digest


def collect_exact_roof(ledger, primary, path, successor_path, successor, successor_digest):
    name = 'roof-359-419-exact-visual-omission'
    proof, digest = tracked_copy(path / 'physical-readback.json', ROOF / f'{name}.json')
    model = proof['exactWholeFloorModel']
    tile, uid = proof['tile'], model['cityGmlId']
    row = successor['tiles'][tile]
    require(proof['completeRoofProgressSha256'] == successor_digest
            and proof['roofReceiptSha256'] == row['roofReceiptSha256']
            and proof['oldRustAuditSha256'] == row['mlodAuditSha256'],
            'Exact visual omission has a different source roof proof')
    folder = successor_path / tile
    old_audit, _ = read(folder / 'mlod-audit.json', row['mlodAuditSha256'])
    audit, _ = read(path / 'audit.json', proof['newRustAuditSha256'])
    receipt, _ = read(folder / 'tile-result.json', row['roofReceiptSha256'])
    source = by_id(receipt['buildings'])[uid]
    check_source_hold(source, primary, ROOF_HOLD)
    require(source['district'] == proof['district'] and source['result'] == SUCCESS
            and [row['cityGmlId'] for row in old_audit['invalid']] == [uid]
            and old_audit['requested'] == audit['requested'] == audit['valid'] == old_audit['valid'] + 1
            and not audit['invalid'] and len(audit['repaired']) == 1
            and audit['sourceGeometrySha256'] == proof['sourceGeometrySha256'],
            'Exact visual omission does not recover the one original held model')
    repair = audit['repaired'][0]
    faces = [{key: value for key, value in face.items() if key != 'localSourceVertices'}
             for face in model['sourceFaceAndNativeF32AreaExactlyZero']]
    require(repair['cityGmlId'] == uid and repair['omittedDegenerateVisualFaces'] == faces
            and not repair['coveredDegenerateCollision'] and not repair['normalizedCollisionWinding'],
            'Rust audit differs from the physically verified zero-area visual omissions')
    models = ledger.export(name, tile, {uid: source}, path / 'editable/manifest.json',
                           proof['exportManifestSha256'], proof['sourceGeometrySha256'])
    require(models[uid]['sha256'] == model['physicalModelSha256'], 'Exact physical P3D readback changed')
    ledger.seal(name, 1, physicalReadbackSha256=digest)


def coverage(base, base_sha, ledger):
    primary = Counter(row['district'] for row in ledger.buildings.values() if row['cohort'].startswith('primary-'))
    supplemental = Counter(row['district'] for row in ledger.buildings.values() if not row['cohort'].startswith('primary-'))
    require(set(primary) | set(supplemental) <= {row['id'] for row in base['districts']}, 'Unknown district')
    require(len(base['districts']) == 12, 'Expected twelve district records')

    def after(eligible, before, extra):
        total = before + extra
        require(0 <= total <= eligible, 'Reconciled floor count exceeds the eligible footprint count')
        return {
            'supplementalEditableSources': extra,
            'wholeFloorCandidatesAfterSourceReplacements': total,
            'sourceWholeFloorCandidateFraction': round(total / eligible, 8) if eligible else None,
            'shortOf90PercentOnThisSourceScope': max(0, (9 * eligible + 9) // 10 - total) if eligible else None,
        }

    districts = []
    for row in base['districts']:
        district = row['id']
        require(primary[district] == row['verifiedReplacementSources'], f'Primary district count changed: {district}')
        districts.append({
            'id': district, 'name': row['name'], 'eligibleFootprints': row['eligibleFootprints'],
            'existingWholeFloorCandidates': row['baselineWholeFloorCandidates'],
            'primaryEditableSources': primary[district],
            **after(row['eligibleFootprints'], row['wholeFloorCandidatesAfterSourceReplacements'], supplemental[district]),
        })

    require(primary.total() == base['verifiedReplacementSources'], 'Primary count changed')
    return {
        'format': 'berlin-combined-verified-source-floor-coverage-1',
        'scope': base['scope'], 'priorCoverageSha256': base_sha, 'districtReportSha256': base['districtReportSha256'],
        'eligibleFootprints': base['eligibleFootprints'], 'existingWholeFloorCandidates': base['existingWholeFloorCandidates'],
        'primaryEditableSources': primary.total(), 'distinctEditableReplacements': len(ledger.buildings),
        **after(base['eligibleFootprints'], base['wholeFloorCandidatesAfterSourceReplacements'], supplemental.total()),
        'districts': districts, 'cohorts': ledger.cohorts, 'runtimeCoverageVerified': False,
        'evidenceScope': 'Pinned source audits and editable MLOD manifests. Native OPRW placement, ODOL packages and in-game traversal require separate proof.',
    }


def write(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--primary', nargs=2, action='append', type=Path, required=True, metavar=('AUDIT', 'EXPORT'))
    for option in ('frozen', 'frozen-audit', 'collision-pilot', 'collision-complete', 'successor-roofs',
                   'older-roofs', 'exact-roof', 'output'):
        parser.add_argument(f'--{option}', type=Path, required=True)
    parser.add_argument('--export-index', type=Path, help='Optional local per-model manifest/transform handoff index')
    args = parser.parse_args()
    base, digest = read(BASELINE)
    ledger = Ledger()
    primary = collect_primary(ledger, base, args.primary)
    collect_frozen(ledger, args.frozen, args.frozen_audit)
    collect_collision(ledger, primary, args.collision_pilot, args.collision_complete)
    successor, successor_digest = collect_roofs(ledger, primary, args.successor_roofs, 'roof-359-419',
                                               'roof-359-419-complete-progress.json')
    collect_exact_roof(ledger, primary, args.exact_roof, args.successor_roofs, successor, successor_digest)
    collect_roofs(ledger, primary, args.older_roofs, 'roof-172-358-initial', 'roof-172-358-initial-progress.json')
    report = coverage(base, digest, ledger)
    write(args.output, report)
    if args.export_index:
        write(args.export_index, {'format': 'berlin-verified-editable-floor-export-index-1',
                                  'coverageSha256': read(args.output)[1],
                                  'buildings': ledger.buildings, 'runtimeCoverageVerified': False})


if __name__ == '__main__':
    main()
