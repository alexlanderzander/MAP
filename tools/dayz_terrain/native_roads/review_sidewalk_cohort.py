#!/usr/bin/env python3
"""Review complete surveyed sidewalk features against a sealed city placement cohort."""

import argparse
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

import shapely
from shapely.geometry import mapping, shape

from citygml import BLDG, GML, buildings
from prepare_street_surfaces import NativeGround, digest, json_file, write_mesh
from review_city_sidewalk_trim import AREA_TOLERANCE, native_mesh, route_check
from street_index import FRAME, StreetIndex


SEPARATE_STRUCTURES = {'51009_1610', '51009_1700', '53001_1800'}


def require(condition, label):
    if not condition:
        raise ValueError(label)


def authenticated_terrain(args, preflight):
    ancestor = args.reviewed_world / 'verified-world.json'
    successor = args.world / 'verified-world.json'
    earlier, current = json_file(ancestor), json_file(successor)
    earlier_sha = earlier['editableWrpSha256']
    current_sha = current['editableWrpSha256']
    terrain = args.world / 'berlinfull.wrp'
    require(digest(ancestor) == preflight['baseWorldProofSha256']
            and earlier_sha == preflight['baseWrpSha256'] == digest(args.reviewed_world / 'berlinfull.wrp')
            and current_sha == digest(terrain), 'The reviewed or current editable world changed')
    if current_sha != earlier_sha:
        require(current['sourceWrpSha256'] == earlier_sha and current['previousWorldProofSha256'] == digest(ancestor)
                and current['terrainAndMaterialPrefixSha256'] == earlier['terrainAndMaterialPrefixSha256'],
                'The current world is not the authenticated direct successor on the same terrain')
    return terrain, current_sha, digest(successor)


def classified_structures(source_archive, wanted, archive_sha):
    require(digest(source_archive) == archive_sha, 'The official CityGML archive changed')
    checked = {}
    for building in buildings(source_archive):
        identifier = building.get(GML + 'id')
        if identifier in wanted:
            require(identifier not in checked, f'Repeated CityGML identity in {source_archive}: {identifier}')
            actual = {element.text for field in ('class', 'function', 'usage') for element in building.findall(BLDG + field)}
            checked[identifier] = actual & SEPARATE_STRUCTURES
    require(checked.keys() == wanted, 'Some surveyed placement identities have no CityGML record')
    return {identifier: sorted(codes) for identifier, codes in checked.items() if codes}


def candidate_trim(feature, sidewalk, cases, footprints, identifiers, footprint_index, structures, carriageway_ids, ground):
    by_id = {identifiers[offset]: footprints[offset] for offset in footprint_index.query(sidewalk, predicate='intersects')}
    matches = {name: area for name, footprint in by_id.items()
               if (area := sidewalk.intersection(footprint).area) >= AREA_TOLERANCE}
    require(cases.keys() == matches.keys() and all(abs(cases[name] - area) <= AREA_TOLERANCE for name, area in matches.items()),
            f'Surveyed overlap set or area changed: {feature}')
    occupied = shapely.union_all([by_id[name] for name in sorted(matches)])
    record = {'roadFeature': feature, 'buildings': sorted(matches), 'beforeAreaM2': sidewalk.area,
              'stripOverlapM2': sidewalk.intersection(occupied).area}
    separate = {name: structures[name] for name in matches if name in structures}
    needs_grade = sorted(matches.keys() & carriageway_ids)
    if separate or needs_grade:
        return {**record, 'state': 'hold_for_level_or_structure', 'measuredStructures': separate,
                'buildingsWithCarriagewayOverlap': needs_grade}, None
    try:
        trimmed = sidewalk.difference(occupied)
        require(trimmed.is_valid, 'The trimmed sidewalk is geometrically invalid')
        clearance = route_check(sidewalk, trimmed)
        mesh = native_mesh(trimmed, occupied, ground)
    except (ValueError, shapely.GEOSException) as error:
        return {**record, 'state': 'hold_for_clearance_or_mesh', 'reason': str(error)}, None
    return {**record, 'state': 'verified_offline_trim', 'retainedAreaM2': trimmed.area,
            'clearanceBeforeAndAfter': clearance, 'nativeMesh': mesh}, {
                'type': 'Feature', 'geometry': mapping(trimmed),
                'properties': {'roadFeature': feature, 'reviewedBuildingIds': sorted(matches)},
            }


def review(args):
    require(not args.output.exists() and not args.output.is_symlink(), f'Output already exists: {args.output}')
    preflight, source = map(json_file, (args.preflight, args.placements))
    require(preflight['format'] == 'berlin-repaired-city-havel-24-source-preflight-1'
            and preflight['tile'] == source['tile'] and preflight['placementManifestSha256'] == digest(args.placements),
            'The building placement scope differs from its surveyed review')
    terrain, terrain_sha, world_proof_sha = authenticated_terrain(args, preflight)
    rows = source['buildings']
    identifiers = [row['id'] for row in rows]
    require(len(identifiers) == len(set(identifiers)) and len(identifiers) == preflight['buildingCount'],
            'A building identity was repeated or lost')
    footprints = [shape(row['footprintUtm']) for row in rows]
    require(all(g.is_valid and g.area > 0 for g in footprints), 'Invalid original surveyed ground shape')
    union = shapely.union_all(footprints)
    footprint_index = shapely.STRtree(footprints)
    cases = defaultdict(dict)
    non_sidewalk = []
    for row in preflight['officialFutureRoadOverlap']:
        if row['kind'] == 'sidewalk':
            feature, owner = row['roadFeature'], row['id']
            require(owner not in cases[feature], f'Repeated sidewalk overlap row: {feature} / {owner}')
            cases[feature][owner] = row['intersectionAreaM2']
        else:
            non_sidewalk.append(row)
    structures = classified_structures(args.citygml, set(identifiers), preflight['officialSourceArchiveSha256'])
    carriageway_ids = {row['id'] for row in non_sidewalk}
    results, features = [], []
    with StreetIndex(args.street_index) as index, NativeGround(terrain, FRAME) as ground:
        require(index.metadata == preflight['officialStreetIndexMetadata'], 'The street source index changed')
        details = dict(index.features('road_sidewalks', union.bounds))
        observed = {key for key, polygon in details.items() if polygon.intersection(union).area >= AREA_TOLERANCE}
        unlisted = observed - cases.keys()
        require(all(details[name].intersection(footprints[i]).area < AREA_TOLERANCE for name in unlisted
                    for i in footprint_index.query(details[name], predicate='intersects')),
                'The surveyed sidewalk overlap list omitted a feature')
        for feature in sorted(cases):
            entry, resolved = candidate_trim(feature, details[feature], cases[feature], footprints, identifiers,
                                             footprint_index, structures, carriageway_ids, ground)
            results.append(entry)
            if resolved is not None:
                features.append(resolved)
        index_sha = index.receipt_sha256
    with TemporaryDirectory(prefix='berlin-sidewalk-cohort-', dir=args.output.parent) as temp:
        staged = Path(temp) / 'review'
        staged.mkdir()
        geometry = staged / 'verified-trims-epsg25833.geojson'
        write_mesh(geometry, {'type': 'FeatureCollection', 'features': features,
                              'crs': {'type': 'name', 'properties': {'name': 'urn:ogc:def:crs:EPSG::25833'}}})
        write_mesh(staged / 'proof.json', {
            'format': 'berlin-city-sidewalk-cohort-review-1', 'tile': source['tile'],
            'placementPreflightSha256': digest(args.preflight), 'placementsSha256': digest(args.placements),
            'reviewedWrpSha256': preflight['baseWrpSha256'], 'currentEditableWrpSha256': terrain_sha,
            'currentWorldProofSha256': world_proof_sha, 'streetIndexReceiptSha256': index_sha,
            'verifiedTrimGeojsonSha256': digest(geometry), 'recheckedSidewalkRows': sum(map(len, cases.values())),
            'verifiedFeatureCount': len(features), 'remainingSidewalkCount': len(results) - len(features),
            'nonSidewalkConflicts': non_sidewalk, 'features': results,
            'scope': 'Per-feature horizontal clearance and native terrain tessellation, before network and in-game tests.',
        })
        require(not args.output.exists() and not args.output.is_symlink(), f'Output already exists: {args.output}')
        staged.rename(args.output)
    print(f'Verified {len(features)} of {len(results)} sidewalk features. Separate transport conflicts: {len(non_sidewalk)}.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('preflight', 'placements', 'citygml', 'street-index', 'reviewed-world', 'world', 'output'):
        parser.add_argument('--' + key, type=Path, required=True)
    try:
        review(parser.parse_args())
    except (OSError, KeyError, ValueError, shapely.GEOSException) as error:
        parser.exit(1, f'Review sidewalk cohort: {error}\n')


if __name__ == '__main__':
    main()
