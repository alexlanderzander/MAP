#!/usr/bin/env python3
"""Extend two native Haus Huth creepers over surveyed masonry without covering openings."""

import argparse
import csv
from hashlib import sha256
from mmap import ACCESS_READ, mmap
from pathlib import Path

from shapely import union_all
from shapely.geometry import box

from prepare_huth_facade_ivy import MODEL_ROOT, facade_panel, ivy_panel_box, ivy_patch, stock_box
from package_catalog import read_json, require_new, write_json
from street_index import LAYERS, StreetIndex
from verify_city_wrp import digest, objects, odol_bounds, prefix_end, require


DESIGN = (
    # Each row follows weathering above a ground-level anchor. Small leaves fill joints.
    ((0.25, 2.45, .68), (-0.38, 4.65, .71), (0.50, 6.85, .58), (-0.90, 8.75, .48),
     (-1.20, .30, .39), (1.42, 1.22, .45), (-1.10, 3.20, .39), (1.48, 5.96, .37)),
    ((-.30, 2.00, .69), (0.10, 4.25, .75), (0.48, 6.55, .62), (-.10, 8.68, .47),
     (1.62, .60, .41), (-1.48, 1.23, .42), (1.60, 3.40, .37), (-1.45, 5.30, .39)),
)


def verified_scene(args):
    staged, proof = read_json(args.world_proof), read_json(args.ivy_proof)
    require(staged['releaseApproval'] is False and digest(args.world) == staged['editableWrpSha256']
            and proof['format'] == 'berlin-haus-huth-facade-ivy-append-1'
            and digest(args.facade) == proof['authoredFacadeMlodSha256']
            and digest(args.photo) == proof['photoOpeningProofSha256'],
            'An editable world, surveyed facade or opening survey differs from its stage proof')
    plants = proof['newObjects']
    existing = {row['worldObjectId']: row for row in plants}
    require(len(existing) == len(DESIGN), 'The proven creeper cluster anchors changed')
    wanted = {proof['huthObjectId'], *existing}
    with args.world.open('rb') as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as wrp:
        found = {ident: (model, pose, sha256(raw).hexdigest())
                 for ident, model, pose, raw in objects(wrp, prefix_end(wrp)) if ident in wanted}
    require(found.keys() == wanted, 'The facade or its two native ivy anchors are absent')
    for ident, row in existing.items():
        require(found[ident] == (row['model'], tuple(row['wrpTransform']), row['worldRecordSha256']),
                f'The inherited ivy placement changed: {ident}')
    facade, pose, facade_sha = found[proof['huthObjectId']]
    require(Path(facade).name.casefold() == args.facade.name.casefold(),
            'The placed facade is a different building from the approved mesh')
    bounds = {}
    for name in ('ivy_a', 'ivy_c2'):
        model = f'{MODEL_ROOT}/{name}.p3d'
        asset = args.ivy_proof.parent / 'model-root' / model
        require(digest(asset) == proof['stockAssetsSha256'][model], f'The installed foliage changed: {model}')
        bounds[name] = odol_bounds(asset)
    return staged, proof, pose, facade_sha, bounds


def design(street, panel, origin, tangent, outward, base_y, bounds, original):
    occupied = [box(*row['facadeAlongHeightBounds']) for row in original]
    original_area = union_all(occupied).area
    placed = []
    for cluster, (seed, layout) in enumerate(zip(original, DESIGN, strict=True), start=1):
        middle = box(*seed['facadeAlongHeightBounds']).centroid.x
        for index, (along_offset, height, scale) in enumerate(layout):
            name = 'ivy_a' if index % 3 == 2 else 'ivy_c2'
            for offset in (0, -.42, .42, -.85, .85):
                along = middle + along_offset + offset
                area = ivy_panel_box(bounds[name], scale, along, height)
                if (not panel.covers(area)
                        or any(area.intersection(prior).area > area.area * .14 for prior in occupied)
                        or area.distance(occupied[cluster-1]) > height - 1 + .6):
                    continue
                row = ivy_patch(name, scale, along, height, panel, origin, tangent, outward, base_y, bounds[name])
                footprint, _, _ = stock_box(*bounds[name][:2], row['nativeBasisAndAnchor'])
                if any(footprint.intersects(polygon) for key, layer in LAYERS if key != 'sidewalk'
                       for _, polygon in street.features(layer, footprint.bounds)):
                    continue
                row.update(id=f'haus_huth_cluster_{cluster:02d}_{index+1:02d}', cluster=cluster)
                occupied.append(area)
                placed.append(row)
                break
    require(all(sum(row['cluster'] == cluster for row in placed) >= 3 for cluster in (1, 2)),
            'Insufficient opening-safe coverage around a ground-level anchor')
    return placed, original_area, union_all(occupied).area


def plan(args):
    require_new(args.output)
    staged, prior, pose, facade_sha, bounds = verified_scene(args)
    panel, origin, tangent, outward = facade_panel(read_json(args.photo), args.facade, pose)
    with StreetIndex(args.streets) as street:
        placed, start_area, finish_area = design(
            street, panel, origin, tangent, outward, pose[10], bounds, prior['newObjects'])
    args.output.mkdir()
    table = args.output / 'placements.tsv'
    with table.open('x', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream, delimiter='\t', lineterminator='\n')
        writer.writerow(('id','model','x','y','z','yaw','scale','pitch','roll','height'))
        writer.writerows((row['id'], row['model'], *row['anchorDayzXYZ'], row['yaw'], row['scale'], row['pitch'], 0, '')
                         for row in placed)
    write_json(args.output / 'import-plan.json', {'version': 1, 'source_wrp_sha256': staged['editableWrpSha256'],
                                                 'placements': [table.name], 'remove_ids': []})
    write_json(args.output / 'proof.json', {
        'format': 'berlin-haus-huth-original-ivy-clusters-1', 'parentEditableWrpSha256': staged['editableWrpSha256'],
        'initialIvyProofSha256': digest(args.ivy_proof), 'photoOpeningProofSha256': digest(args.photo),
        'facadeModelSha256': digest(args.facade), 'facadeObjectRecordSha256': facade_sha,
        'stockAssetsSha256': prior['stockAssetsSha256'], 'stockCfgPatch': prior['stockCfgPatch'],
        'originalPlacementCount': len(prior['newObjects']), 'additionalPlacementCount': len(placed),
        'originalPanelEnvelopeAreaM2': start_area, 'totalPanelEnvelopeAreaM2': finish_area,
        'footprintsExcludeMappedRoadsAndCycleways': True, 'surveyedOpeningsBufferM': .35,
        'placementsSha256': digest(table), 'newObjects': placed,
        'nativePlacementVerified': False, 'nativeVisualAppearanceVerified': False, 'releaseApproval': False,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('world', 'world-proof', 'ivy-proof', 'photo', 'facade', 'streets', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    try:
        plan(parser.parse_args())
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f'Haus Huth ivy clusters: {error}\n')


if __name__ == '__main__':
    main()
