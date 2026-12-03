#!/usr/bin/env python3
"""Resolve selected Charlottenburg sidewalk holds against the signed building physics."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import shapely
from shapely.geometry import MultiPoint, Polygon, box, mapping

from compose_havel_signed_city import signed_group
from prepare_street_surfaces import NativeGround, OFFSET, digest, json_file, triangulated, write_mesh
from review_city_sidewalk_trim import AREA_TOLERANCE, native_mesh, route_check
from review_repaired_berlin_city_overlaps import clip_linear, flat_height, solid_parts
from street_index import FRAME, StreetIndex
from verify_city_wrp import require


STANDING_HEIGHT = 2.18
SURFACE_WINDOW = (383875., 5817875., 385125., 5819125.)


def nearby_collision(models, sidewalks):
    parts = []
    for model in models:
        e, n, z = model['originUtm']
        local = [p for ring in model['collisionComponents'] for p in ring]
        local.extend(p[:2] for slab in model.get('roofCollisionSlabs', []) for p in slab['top'])
        raised = model.get('raisedInterfacePrisms', [])
        local.extend(p[:2] for solid in raised for p in solid['vertices'])
        if not local:
            continue
        x, y = zip(*local, strict=True)
        if not box(e + min(x), n + min(y), e + max(x), n + max(y)).intersects(sidewalks):
            continue
        solids = solid_parts(model)
        for mesh in raised:
            vertices = mesh['vertices']
            outline = MultiPoint([(e + dx, n + dy) for dx, dy, _ in vertices]).convex_hull
            if outline.area > 1e-8:
                # The prism's enclosing height interval makes this a conservative clearance test.
                lo, hi = min(v[2] for v in vertices), max(v[2] for v in vertices)
                solids.append((outline, flat_height(z + lo), flat_height(z + hi)))
        parts.extend((outline, low, high, model['cityGmlId']) for outline, low, high in solids
                     if outline.intersects(sidewalks))
    return parts


def body_projection(sidewalk, ground, parts, index):
    def floor(p):
        return ground.height(*p) + OFFSET

    blocked = {}
    for piece in ground.floor_parts(sidewalk, (0, 0, 0)):
        for corners in triangulated(piece):
            triangle = Polygon(corners)
            for idx in index.query(triangle, predicate='intersects'):
                solid, low, high, owner = parts[idx]
                common = triangle.intersection(solid)
                below_head = clip_linear(common, lambda p: floor(p) + STANDING_HEIGHT - low(p))
                contact = clip_linear(below_head, lambda p: high(p) - floor(p))
                if contact.area > 1e-9:
                    blocked.setdefault(owner, []).append(contact)
    per_owner = {k: shapely.union_all(v) for k, v in blocked.items()}
    obstruction = shapely.union_all(list(per_owner.values()))
    return obstruction, {k: g.area for k, g in per_owner.items()}


def height_review(case, sidewalk, ground, parts, index):
    blockage, contacts = body_projection(sidewalk, ground, parts, index)
    details = {'bodyHeightM': STANDING_HEIGHT, 'bodyBlockedM2': blockage.area, 'bodyBlockedByModelM2': contacts}
    removed = blockage.area > AREA_TOLERANCE
    retained = sidewalk.difference(blockage) if removed else sidewalk
    try:
        details['clearanceBeforeAndAfter'] = route_check(sidewalk, retained) if removed else []
        details['nativeMesh'] = native_mesh(retained, blockage, ground)
    except (ValueError, shapely.GEOSException) as error:
        return {**case, **details, 'heightHold': str(error)}, None
    state = 'verified_offline_trim' if removed else 'verified_same_level_clear'
    updated = {**case, **details, 'state': state, 'retainedAreaM2': retained.area}
    feature = {'type': 'Feature', 'geometry': mapping(retained), 'properties': {
        'roadFeature': case['roadFeature'], 'reviewedBuildingIds': case['buildings']}}
    return updated, feature if removed else None


def extend(args):
    require(not args.output.exists() and not args.output.is_symlink(), f'Output exists: {args.output}')
    proof_file = args.cohort / 'proof.json'
    trimmed_file = args.cohort / 'verified-trims-epsg25833.geojson'
    proof = json_file(proof_file)
    trimmed = json_file(trimmed_file)
    terrain_sha = digest(args.terrain)
    require(proof['format'] == 'berlin-city-sidewalk-cohort-review-1' and proof['tile'] == 'LoD2_384_5818'
            and proof['currentEditableWrpSha256'] == terrain_sha and proof['verifiedTrimGeojsonSha256'] == digest(trimmed_file),
            'The original sidewalk audit, trimmed layers or Havel-25 terrain changed')
    geometry_file = args.source / 'geometry.json'
    sealed = args.source / 'LoD2_384_5818'
    seal_file = sealed / 'raised-interface-native-source-seal.json'
    source_seal = json_file(seal_file)
    require(digest(geometry_file) == source_seal['sourceGeometryAfterRaisedInterfacesSha256']
            and digest(sealed / 'manifest.json') == source_seal['sealedManifestSha256'],
            'The geometry differs from the sealed MLOD models')
    group, native = signed_group(args.signed)
    index = json_file(Path(group['index']['path']))
    require(list(group['tiles']) == ['lod2_384_5818']
            and source_seal['sealedManifestSha256'] in {row['manifestSha256'] for row in index['tiles'][0]['exports']},
            'The reviewed building physics differs from its signed PBO')
    models = json_file(geometry_file)['buildings']
    require({model['cityGmlId'] for model in models} == {row['cityGmlId'] for row in native.values()}
            and len(models) == len(native) == 713, 'A signed building is missing from the height check')
    cases = {case['roadFeature']: case for case in proof['features'] if case['state'] == 'hold_for_level_or_structure'}
    require(len(cases) == 10, 'The planned Charlottenburg height cases changed')

    with StreetIndex(args.index) as streets, NativeGround(args.terrain, FRAME) as ground:
        sidewalks = {name: shape for name, shape in streets.features('road_sidewalks', SURFACE_WINDOW) if name in cases}
        require(streets.receipt_sha256 == proof['streetIndexReceiptSha256'] and sidewalks.keys() == cases.keys(),
                'The road index changed or a reviewed sidewalk is absent')
        parts = nearby_collision(models, shapely.union_all(list(sidewalks.values())))
        tree = shapely.STRtree([r[0] for r in parts])
        audited = {}
        extra_trims = []
        for name in sorted(cases):
            audited[name], feature = height_review(cases[name], sidewalks[name], ground, parts, tree)
            if feature is not None:
                extra_trims.append(feature)

    updates = [audited.get(case['roadFeature'], case) for case in proof['features']]
    all_trims = sorted([*trimmed['features'], *extra_trims], key=lambda feature: feature['properties']['roadFeature'])
    unchanged_clear = sum(row['state'] == 'verified_same_level_clear' for row in audited.values())
    require(len(all_trims) == sum(row['state'] == 'verified_offline_trim' for row in updates),
            'The merged proof has a verified sidewalk without an exact shape')
    with TemporaryDirectory(prefix='berlin-5818-sidewalk-heights-', dir=args.output.parent) as temp:
        stage = Path(temp) / 'review'
        stage.mkdir()
        updated_trim = stage / trimmed_file.name
        write_mesh(updated_trim, {**trimmed, 'features': all_trims})
        write_mesh(stage / 'proof.json', {**proof, 'features': updates,
            'verifiedTrimGeojsonSha256': digest(updated_trim), 'verifiedFeatureCount': len(all_trims),
            'remainingSidewalkCount': len(updates) - len(all_trims) - unchanged_clear,
            'heightAudit': {'baseAuditSha256': digest(proof_file), 'geometrySha256': digest(geometry_file),
                'geometrySealSha256': digest(seal_file), 'signedIndexSha256': group['index']['sha256'],
                'signedArchiveSha256': group['tiles']['lod2_384_5818']['archiveSha256'],
                'cases': sorted(audited), 'proposedTrims': len(extra_trims), 'clearUnchanged': unchanged_clear,
                'scope': 'Continuous standing-height band at native terrain grade; complete road network and runtime pending'},
        })
        require(not args.output.exists() and not args.output.is_symlink(), f'Output exists: {args.output}')
        stage.rename(args.output)
    print(f'{len(extra_trims)} trimmed and {unchanged_clear} unchanged clear of {len(audited)} height cases')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('cohort', 'source', 'terrain', 'signed', 'index', 'output'):
        parser.add_argument('--' + key, type=Path, required=True)
    try:
        extend(parser.parse_args())
    except (OSError, KeyError, ValueError, shapely.GEOSException) as error:
        parser.exit(1, f'Review sidewalk clearance at terrain grade: {error}\n')


if __name__ == '__main__':
    main()
