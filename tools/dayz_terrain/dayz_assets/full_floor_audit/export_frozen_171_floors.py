#!/usr/bin/env python3
"""Export the three verified frozen Berlin floor cohorts after an official-use check."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import fcntl
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from advance_entry_rooms import checkpoint_digest, filter_infrastructure
from export_audited_entry_rooms import checked_export
from sweep import SUCCESS, read_json, require, sha_file, write_json


AUDIT = Path(__file__).resolve().parent
PROOFS = [AUDIT / 'whole-floor-proof.json', AUDIT / 'collision-probe-proof.json',
          AUDIT / 'roof_evidence' / 'roof-sweep-proof.json']


@dataclass(frozen=True)
class SourceGeometry:
    audit: str
    path: Path
    sha256: str
    ids: frozenset[str]


def select_cohorts(run):
    main, collision, roof = (read_json(path) for path in PROOFS)
    source = main['source']
    main_run = run / 'sweep'
    merge_run = run / 'collision-merge-probe'
    roof_run = run / 'roof-evidence' / 'sweep'
    roof_progress = read_json(roof_run / 'progress.json')
    require(source == collision['source'] == roof['source'] == roof_progress['source']
            and sha_file(main_run / 'sweep-plan.json') == main['sweepPlanSha256']
            and sha_file(main_run / 'progress.json') == main['sealedProgressSha256']
            == collision['sourceFullFloorSweepSha256'] == roof['sourceFullFloorSweepSha256']
            and sha_file(merge_run / 'merge-proof.json') == sha_file(PROOFS[1])
            and sha_file(roof_run / 'progress.json') == roof['roofProgressSha256']
            and sha_file(roof_run / 'plan.json') == roof['roofPlanSha256'],
            'The three source cohorts do not bind the same frozen audit')

    by_tile = defaultdict(list)
    seen = set()
    counts = Counter()

    def add(tile, audit, path, digest, ids):
        if not ids:
            require(digest is None and not path.exists(), f'Unexpected empty source: {tile}')
            return
        require(len(ids) == len(set(ids)) and not seen.intersection(ids), f'Repeated building at {tile}')
        seen.update(ids)
        counts[audit] += len(ids)
        by_tile[tile].append(SourceGeometry(audit, path, digest, frozenset(ids)))

    for row in main['tiles']:
        tile = row['tile']
        base = main_run / tile
        require(sha_file(base / 'tile-result.json') == row['resultSha256'], f'Changed room receipt: {tile}')
        add(tile, 'existingEntrance', base / 'geometry.json', row['replacementGeometrySha256'],
            row['verifiedGroundFloorIDs'])

    for row in collision['rows']:
        if row['result'] == SUCCESS:
            tile = row['tile']
            name = f'{tile}.json'
            add(tile, 'collisionCompaction', merge_run / name, collision['replacementSha256'][name], [row['id']])

    for tile, row in roof['perTileMlodAudit'].items():
        progress = roof_progress['evidence'][tile]
        base = roof_run / tile
        require(not row['invalid'] and not row['repaired'] and row['valid'] == len(row['acceptedIds'])
                and row['sourceGeometrySha256'] == progress['replacementSha256']
                and set(row['acceptedIds']) == set(progress['buildingIds'])
                and sha_file(base / 'tile-result.json') == progress['resultSha256'], f'Changed measured roof receipt: {tile}')
        add(tile, 'measuredRoof', base / 'geometry.json', row['sourceGeometrySha256'], row['acceptedIds'])

    require(dict(counts) == {'existingEntrance': 731, 'collisionCompaction': 3, 'measuredRoof': 247},
            'Unexpected number of frozen, disjoint source approvals')
    return source, counts, dict(sorted(by_tile.items()))


def verified_source(parts, tile):
    records, by_id = [], {}
    header = None
    for part in parts:
        require(sha_file(part.path) == part.sha256, f'Changed source geometry: {part.path}')
        source = read_json(part.path)
        buildings = source.pop('buildings')
        if header is None:
            header = source
        require(source == header and len(buildings) == len(part.ids)
                and {record['cityGmlId'] for record in buildings} == part.ids
                and all(record['tile'] == tile for record in buildings), f'Changed geometry identity: {tile}')
        records.extend(buildings)
        by_id.update(dict.fromkeys(part.ids, part.audit))
    return header, records, by_id


def publish_tile(args, destination, tile, parts, official_sha):
    header, records, by_id = verified_source(parts, tile)
    retained, excluded = filter_infrastructure([{'id': uid} for uid in sorted(by_id)],
                                               args.cache / f'{tile}.zip', official_sha)
    eligible = {entry['id'] for entry in retained}
    records = sorted((record for record in records if record['cityGmlId'] in eligible),
                     key=lambda record: record['cityGmlId'])
    ids = {row['cityGmlId']: (row['name'], row['nativeModelPath']) for row in records}

    with TemporaryDirectory(prefix='.unsealed-', dir=args.output) as temp:
        stage = Path(temp) / tile
        stage.mkdir()
        receipt = {'tile': tile, 'cityArchiveSha256': official_sha, 'sourceGeometrySha256': [part.sha256 for part in parts],
                   'officialInfrastructureExcluded': excluded, 'audits': by_id,
                   'verifiedIds': [], 'exportError': None, 'manifestSha256': None}
        if ids:
            geometry = stage / 'geometry.json'
            write_json(geometry, {**header, 'buildings': records})
            build = stage / 'mlod'
            log = stage / 'writer.log'
            with log.open('wb') as stream:
                result = subprocess.run([args.writer, 'export', geometry, build], stdout=stream, stderr=subprocess.STDOUT)
            if result.returncode == 0:
                receipt['manifestSha256'] = checked_export(build, geometry, ids, tile)
                receipt['verifiedIds'] = list(ids)
            else:
                receipt['exportError'] = log.read_text().strip()
        write_json(stage / 'receipt.json', receipt)
        stage.rename(destination)


def verify_tile(path, tile, parts, official_sha):
    receipt = read_json(path / 'receipt.json')
    source_ids = {uid: part.audit for part in parts for uid in part.ids}
    excluded = {entry['id'] for entry in receipt['officialInfrastructureExcluded']}
    verified = set(receipt['verifiedIds'])
    require(receipt['tile'] == tile and receipt['cityArchiveSha256'] == official_sha
            and receipt['sourceGeometrySha256'] == [part.sha256 for part in parts]
            and receipt['audits'] == source_ids and excluded <= source_ids.keys()
            and (verified == source_ids.keys() - excluded or (receipt['exportError'] and not verified)),
            f'Changed export receipt: {tile}')
    if verified:
        geometry = path / 'geometry.json'
        header, records, _ = verified_source(parts, tile)
        records = sorted((row for row in records if row['cityGmlId'] in verified), key=lambda row: row['cityGmlId'])
        require(read_json(geometry) == {**header, 'buildings': records}, f'Changed selected geometry: {tile}')
        expected = {row['cityGmlId']: (row['name'], row['nativeModelPath']) for row in records}
        require(checked_export(path / 'mlod', geometry, expected, tile) == receipt['manifestSha256'], f'Changed model manifest: {tile}')
    return receipt


def export(args):
    require(args.max_new_tiles > 0, 'At least one new tile per run is required')
    source, counts, tiles = select_cohorts(args.legacy_run)
    batch = args.batch / 'batch-plan.json'
    require(sha_file(batch) == source['sourcePlanSha256'], 'Different city geometry plan')
    frozen = {}
    checkpoints = {}
    for row in read_json(batch)['tiles'][:171]:
        tile = row['id']
        checkpoint = args.batch / tile / 'tile-state.json'
        state = read_json(checkpoint)['tile']
        require(state['tile'] == tile and state['sourceUrl'] == row['url'] and state['bounds'] == row['bounds'],
                f'Changed frozen tile identity: {tile}')
        frozen[tile] = state['sourceSha256']
        checkpoints[tile] = sha_file(checkpoint)
    require(len(frozen) == 171 and tiles.keys() <= frozen.keys()
            and checkpoint_digest(checkpoints) == source['source171CheckpointsSha256'], 'The frozen 171-tile prefix changed')
    plan = {'format': 'berlin-frozen-171-floor-export-plan-1', 'source': source, 'writerSha256': sha_file(args.writer),
            'verifierSha256': sha_file(Path(__file__)), 'audits': counts, 'proofs': {path.name: sha_file(path) for path in PROOFS},
            'tiles': {tile: {'sourceArchiveSha256': frozen[tile], 'geometry': [
                {'audit': part.audit, 'sourceSha256': part.sha256, 'ids': sorted(part.ids)} for part in parts]}
                for tile, parts in tiles.items()}}
    args.output.mkdir(exist_ok=True)
    with (args.output / '.export.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        plan_file = args.output / 'plan.json'
        if plan_file.exists():
            require(read_json(plan_file) == plan, 'Export plan changed since it was sealed')
        else:
            write_json(plan_file, plan)
        if args.plan_only:
            print(f'Pinned {sum(counts.values())} frozen models across {len(tiles)} tiles: {plan_file}')
            return
        receipts = []
        added = 0
        for tile, parts in tiles.items():
            folder = args.output / tile
            if not folder.exists():
                if added == args.max_new_tiles:
                    break
                publish_tile(args, folder, tile, parts, frozen[tile])
                added += 1
            receipt = verify_tile(folder, tile, parts, frozen[tile])
            receipts.append({'tile': tile, 'receiptSha256': sha_file(folder / 'receipt.json'),
                             'verifiedEditableIds': receipt['verifiedIds'],
                             'officialInfrastructureExcluded': receipt['officialInfrastructureExcluded'],
                             'exportError': receipt['exportError']})
        report = {'format': 'berlin-frozen-171-floor-export-1', 'planSha256': sha_file(plan_file),
                  'tilesPlanned': len(tiles), 'tilesProcessed': len(receipts), 'complete': len(receipts) == len(tiles),
                  'sourceApprovedBuildings': sum(counts.values()),
                  'verifiedEditableFloors': sum(len(row['verifiedEditableIds']) for row in receipts),
                  'officialInfrastructureExcluded': sum(len(row['officialInfrastructureExcluded']) for row in receipts),
                  'runtimeCoverageVerified': False, 'tiles': receipts}
        temporary = args.output / '.progress.tmp'
        write_json(temporary, report)
        temporary.replace(args.output / 'progress.json')
        print(f"Verified {report['verifiedEditableFloors']} editable floors across {len(receipts)}/{len(tiles)} processed tiles")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('legacy_run', 'batch', 'cache', 'writer', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--max-new-tiles', type=int, default=6)
    parser.add_argument('--plan-only', action='store_true')
    export(parser.parse_args())
