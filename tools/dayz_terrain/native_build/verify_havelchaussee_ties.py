#!/usr/bin/env python3
"""Read back Havelchaussee tie MLOD contacts, support depths, and inherited road joins."""

import argparse
from pathlib import Path
from struct import pack, unpack

from shapely import union_all
from shapely.geometry import LineString, Point, Polygon

from package_catalog import file_sha256, read_json, require_new, write_json
from prepare_havelchaussee_ties import CutGround, FRAME, ROLES, affected_ground, inputs, selected_faces
from prepare_havelchaussee_crossing import HIGHWAY, LOWER_AXIS, LOWER_ENDS, LOWER_ROADS, surveyed_road_midline
from prepare_huettenweg_crossing import axis, get_features, joined, local_frame
from prepare_potsdamer_survey import triangle_height
from stage_street_mask_patch import bridge_mask
from verify_city_wrp import IDENTITY, require
from verify_fischerhuettenweg_world import Surface, axis_point, binary_lods


def positioned(path, origin):
    e, n, z = origin
    pose = unpack('<12f', pack('<12f', *IDENTITY, e - FRAME[0], z, n - FRAME[1]))
    return binary_lods(path, pose)


def area(faces):
    return union_all([Polygon([p[:2] for p in face]) for face in faces])


def verify(args):
    wrp, patch, _, crossings, roads, poses = inputs(args)
    proof = read_json(args.ties / 'ties-proof.json')
    geometry_path = args.ties / 'ties-geometry.json'
    manifest_path = args.ties / 'mlod/manifest.json'
    geometry = read_json(geometry_path)
    manifest = read_json(manifest_path)
    require(proof['tiesGeometrySha256'] == file_sha256(geometry_path) and manifest['exactSourceMeshVerified'],
            'Expected the exported source geometry and its exact MLOD readback')
    path = args.ties / 'mlod/models' / f"{geometry['name']}.p3d"
    tied_lods = positioned(path, geometry['originUtm'])
    tie_count = len(tied_lods['roadway'])
    require(len(tied_lods['geometry']) == 5 * tie_count == 5 * proof['collisionComponents'],
            'Tie model must expose a closed 5-face collision prism for every Roadway triangle')
    tie_surface = Surface(tied_lods['roadway'])
    tie_area = area(tied_lods['roadway'])
    full_crossing = union_all([bridge_mask(p) for p in crossings])

    geometry_sources, crossing_roads, positioned_crossing = {}, {}, []
    independent = read_json(args.crossing / 'independent-proof.json')['models']
    for role, descriptor in zip(ROLES, crossings, strict=True):
        data = read_json(descriptor)
        asset = args.crossing / f'{role}-mlod/models' / f"{data['name']}.p3d"
        require(file_sha256(asset) == independent[role]['mlodSha256'], f'Changed crossing MLOD: {role}')
        geometry_sources[role] = data
        faces = positioned(asset, data['originUtm'])['roadway']
        crossing_roads[role] = Surface(faces)
        positioned_crossing.extend(faces)

    overlap = tie_area.intersection(area(positioned_crossing)).area
    require(overlap < .004, 'A float32-placed tie overlaps a native bridge or its lower passage')

    rows = patch['changedVertices']
    with CutGround(wrp, rows) as ground:
        influence = affected_ground(ground, rows)
        named = list(selected_faces(args, poses, roads, influence.union(full_crossing).buffer(4.)))
        old_faces = [face for _, _, _, faces in named for face in faces]
        old_surface = Surface(old_faces)
        expected = area(old_faces).intersection(influence).difference(full_crossing)
        missing, extra = expected.difference(tie_area).area, tie_area.difference(expected).area
        stable_missing = expected.difference(tie_area.buffer(.001)).area
        stable_extra = tie_area.difference(expected.buffer(.001)).area
        require(stable_missing < .010 and stable_extra < .004,
                f'Tie mask has solid gaps {stable_missing:.6f} m² or spill {stable_extra:.6f} m² after f32 placement')
        embedded, offset, old_error, measurements = float('inf'), 0., 0., 0
        for i, face in enumerate(tied_lods['roadway']):
            top, bottom = tied_lods['geometry'][5*i:5*i+2]
            require(len(face) == len(top) == len(bottom) == 3, 'Unexpected tie face topology')
            planar = [p[:2] for p in face]
            require(set(planar) == {p[:2] for p in top} == {p[:2] for p in bottom},
                    'Readback changed the plan shape of a tie collision prism')
            for e, n, z in face:
                before, distance = old_surface.contact((e, n))
                point = e, n
                old_error = max(old_error, abs(before - z))
                offset = max(offset, abs(z - triangle_height([v[:2] for v in top], [v[2] for v in top], *point) - .045))
                buried_z = triangle_height([v[:2] for v in bottom], [v[2] for v in bottom], *point)
                embedded = min(embedded, ground.height(*point) - buried_z)
                require(distance < .003, 'An original road triangle is missing under a tie')
                measurements += 1
        require(old_error < .004 and offset < .001 and embedded >= .079,
                f'Raw MLOD support or inherited height failed: old={old_error}, offset={offset}, base={embedded}')

        origin = geometry_sources['highway']['originUtm']
        center = Point(origin[:2])
        axes = get_features(args.survey / 'detailnetz.json')
        routes = [axis(axes, assignment[0]) for assignment in HIGHWAY]
        high = local_frame(center, routes[0])
        lower_axis = axes[f'c_strassenabschnitte.{LOWER_AXIS[0]}']
        low = local_frame(center, lower_axis)
        lower_area = joined(get_features(args.survey / 'cm_fahrbahn.json'), [f'cm_fahrbahn.{i}' for i in LOWER_ROADS])
        lower = surveyed_road_midline(low, lower_axis, lower_area)
        stations = [('lower-west', 'lower', low, lower, LOWER_ENDS[0], -1, (-1.35, 0., 1.35)),
                    ('lower-east', 'lower', low, lower, LOWER_ENDS[-1], 1, (-1.35, 0., 1.35))]
        for route, (ids, _, _, ends) in zip(routes, HIGHWAY, strict=True):
            for label, direction, station in (('south', -1, ends[0]), ('north', 1, ends[-1])):
                stations.append((f'a115-{ids[0]}-{label}', 'highway', high, route, station, direction, (-2., 0., 2.)))
        observations = []
        for name, role, frame, route, station, direction, offsets in stations:
            local_route = frame.local(route)
            for tangent in offsets:
                seam = axis_point(frame, local_route, station, tangent)
                _, lateral = frame.point(*seam)
                beyond = frame.world(station + .05 * direction, lateral)
                tied = tie_area.distance(Point(beyond)) < .003
                retained, prior_gap = (tie_surface if tied else old_surface).contact(seam)
                elevated, bridge_gap = crossing_roads[role].contact(seam)
                old, _ = old_surface.contact(seam)
                lowered = old - (ground.height(*seam) + .045)
                require(abs(retained - elevated) < .008 and prior_gap + bridge_gap < .004,
                        f'Discontinuous source join at {name}: {(retained-elevated):.6f} m')
                require(lowered < .004 or tied, f'No collision support at lowered join {name}')
                observations.append({'join': name, 'offsetM': tangent, 'utm': seam,
                                     'source': 'closed-tie' if tied else 'unchanged-road',
                                     'directTerrainRemeshStepM': lowered,
                                     'keptVerticalStepM': abs(retained-elevated),
                                     'measuredPlanarGapUpperBoundM': prior_gap+bridge_gap})

    return {'format': 'berlin-havelchaussee-tie-mlod-independent-readback-1', 'baselineWrpSha256': file_sha256(wrp),
            'tiesGeometrySha256': file_sha256(geometry_path), 'tiesMlodSha256': file_sha256(path),
            'tiesMlodManifestSha256': file_sha256(manifest_path), 'tiesProofSha256': file_sha256(args.ties / 'ties-proof.json'),
            'tieSurfacePlanMissingM2': missing, 'tieSurfacePlanExtraM2': extra, 'verifiedRoadwayReadbackVertices': measurements,
            'closedCollisionPrisms': tie_count, 'maximumDifferenceToInheritedRoadwayM': old_error,
            'maximumRoadwayToCollisionTopOffsetErrorM': offset, 'leastColliderProofDepthBelowCutM': embedded,
            'bridgeOverlapM2': overlap, 'joins': observations, 'evaluatedDayzFloat32Anchor': True,
            'tieSurfacePlanMissingBeyondOneMmM2': stable_missing, 'tieSurfacePlanExtraBeyondOneMmM2': stable_extra,
            'sourceGeometryOnly': True, 'nativeDriveTested': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('baseline', 'crossing', 'old-roads', 'native-assets', 'structures', 'survey', 'ties', 'out'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    require_new(args.out)
    write_json(args.out, verify(args))


if __name__ == '__main__':
    main()
