#!/usr/bin/env python3
"""Prepare, explicitly run, or verify a traversal probe for the exact signed Gate world."""

import argparse
from contextlib import contextmanager
import math
from pathlib import Path
import signal
import subprocess
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from package_catalog import MANIFEST, MODEL_LIST, TERRAIN, require_new, write_json
from prepare_brandenburg_gate_replacement import ARCHIVE, confirm_digest, read_json, require
from verify_city_wrp import digest


MISSION = 'brandenburgGateProbe.berlinfull'
RECEIPT = 'gate-probe-input-proof.json'
TEMPLATE = HERE / 'BerlinGateTraversalProbe.c'
TAG = '[Berlin Gate Probe] '
DONE = f'{TAG}result=PROBE_DONE'
WRONG = f'{TAG}result=WRONG_WORLD'


def vector(values):
    return 'Vector(' + ', '.join(f'{number:.6f}' for number in values) + ')'


def exercise(source, signed):
    angle = math.radians(source['sourceModelAxisDegBaked'])
    ca, sa = math.cos(angle), math.sin(angle)
    x, y, z = source['world']['worldBaseDayzXYZ']
    origin = (x, y, z)
    lateral = (ca, 0., sa)
    lanes = []
    actors = []
    for number, passage in enumerate(source['passages'], 1):
        start, middle, finish = passage['dayzXYZWaypoints']
        width = passage['playerPrismWidthM']
        first, last = passage['protectedLocalBox']
        require(passage['passage'] == number and width == 1.8 and first[1] == -8 and last[1] == 8
                and abs(math.hypot(finish[0] - start[0], finish[2] - start[2]) - 16.) < .002
                and first[2] < last[2] and not passage['visualTriangleAabbHits'] and not passage['editableConvexHits'],
                f'Gate lane {number} is no longer bound to the proven survey')
        lanes.append({'id': f'passage{number}', 'widthM': width, 'lengthM': 16., 'waypoints': [start, middle, finish],
                      'scenerySupportCount': 27, 'openRayCount': 48, 'surveyAnchorCount': 3})
        actors.extend([{'id': f'passage{number}_{which}', 'from': start_at, 'to': end_at,
                        'midpointProgressM': 8., 'wallControl': False}
                       for which, start_at, end_at in (('west_east', start, finish), ('east_west', finish, start))])
    require(len(lanes) == 5 and len(actors) == 10, 'Expected exactly five surveyed passages and ten directions')
    part, = (row for row in source['modelParts'] if row['name'] == 'berlin_brandenburger_tor_mitte_sued')
    require('wall-2' in part['collisionParts'], 'Expected the inspected inner solid wall')
    # The wall at u=-4.2 has a 1.8 m thickness. At d=0 the center ray starts
    # one metre south of its face, inside the adjacent surveyed opening.
    a, b = [x - 6.1 * ca, origin[1], z - 6.1 * sa], [x - 2.3 * ca, origin[1], z - 2.3 * sa]
    wall = {'id': 'middle_wall', 'from': a, 'to': b, 'midpointProgressM': 1.15, 'wallControl': True,
            'expectedGeometryClass': 'Land_berlin_brandenburger_tor_mitte_sued', 'expectedFirstContactM': 1.,
            'minRayDistanceM': 0.82, 'maxRayDistanceM': 1.16}
    actors.append(wall)
    hashes = signed['archives_sha256']
    identity = f"world=berlinfull terrain={hashes[TERRAIN]} wrp={signed['wrp_sha256']} gate={hashes[ARCHIVE]} actors=11"
    return lanes, actors, lateral, identity


def generate(template, lanes, actors, lateral, identity):
    lines = [template.rstrip(), '', 'void BerlinGateBegin()', '{']
    for row in lanes:
        start, middle, finish = map(vector, row['waypoints'])
        lines.append(f'    BerlinGateCheckLane("{row["id"]}", {start}, {middle}, {finish}, {vector(lateral)});')
    wall = actors[-1]
    a, b = map(vector, (wall['from'], wall['to']))
    lines += [f'    vector wallStart = {a};', f'    vector wallEnd = {b};',
              '    bool hitGeometry = BerlinGateKnownWall(wallStart, wallEnd, ObjIntersectGeom);',
              '    bool hitFire = BerlinGateKnownWall(wallStart, wallEnd, ObjIntersectFire);',
              f'    Print(string.Format("{TAG}WALL id=middle_wall geometry=%1 fire=%2", hitGeometry, hitFire));']
    for row in actors:
        blocked = 'true' if row['wallControl'] else 'false'
        lines.append(f'    g_BerlinGateRoutes.Insert(new BerlinGateRoute("{row["id"]}", {vector(row["from"])}, '
                     f'{vector(row["to"])}, {row["midpointProgressM"]:.2f}, {blocked}));')
    lines += ['    g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(BerlinGateNext, 500, true);', '}', '',
             'void main()', '{', '    string name = g_Game.GetWorldName();', '    name.ToLower();',
             '    World world = g_Game.GetWorld();', '    if (!world || name != "berlinfull" || world.GetWorldSize() != 49152)',
             '    {', f'        Print("{WRONG}");', '        return;', '    }', f'    Print("{TAG}HEADER {identity}");',
             '    g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(BerlinGateBegin, 2500, false);', '}', '']
    return '\n'.join(lines)


def stage(args):
    require(args.output.name == MISSION, f'Name the new mission {MISSION}')
    require_new(args.output)
    package_path, stage_path = args.signed / 'package-proof.json', args.native_build / 'stage-proof.json'
    current_scene = args.native_build / 'receipts/gate-editable-world.json'
    signed, native, scene, preflight, routes = map(read_json, (package_path, stage_path, current_scene, args.preflight, args.source))
    confirm_digest(stage_path, signed['compilerStageProofSha256'])
    confirm_digest(current_scene, signed['gateReplacementProofSha256'])
    confirm_digest(args.preflight, scene['preflightSha256'])
    confirm_digest(args.source, preflight['verifiedInputSha256']['gateSource'])
    confirm_digest(args.signed / 'catalog' / MANIFEST, signed['catalog_sha256'])
    confirm_digest(args.signed / 'catalog' / MODEL_LIST, native['worldModelsSha256'])
    require(signed['format'] == 'berlin-brandenburg-gate-diagnostic-signed-package-1'
            and signed['releaseApproval'] is signed['gameplayVerified'] is False
            and signed['nativeObjectCount'] == native['editableObjectCount'] == scene['editableObjectCount'] == 301688
            and scene['readback']['unrelatedObjectBytesIdentical'] is True
            and signed['editableWrpSha256'] == scene['editableWrpSha256'] == native['editableWrpSha256']
            and signed['retiredStockRecordId'] == scene['readback']['removed']['id'] == 33672217
            and signed['addedGateNativeModels'] == len(scene['nativeModelHashes']) == 7,
            'Expected the physically verified signed Gate successor')
    addon = args.signed / 'release/@BerlinFull'
    hashes = signed['archives_sha256']
    confirm_digest(addon / 'addons' / ARCHIVE, hashes[ARCHIVE])
    require((addon / 'addons' / TERRAIN).is_file() and len(hashes) == 57, 'Signed Gate archive inventory is incomplete')
    lanes, actors, lateral, identity = exercise(routes, signed)
    args.output.mkdir()
    init = args.output / 'init.c'
    init.write_text(generate(TEMPLATE.read_text(encoding='utf-8'), lanes, actors, lateral, identity), encoding='utf-8')
    write_json(args.output / RECEIPT, {
        'format': 'berlin-brandenburg-gate-traversal-probe-1', 'mission': MISSION, 'world': 'berlinfull', 'worldSizeM': 49152,
        'signedPackageProofSha256': digest(package_path), 'signedCatalogSha256': signed['catalog_sha256'],
        'terrainArchiveSha256': hashes[TERRAIN], 'compiledWrpSha256': signed['wrp_sha256'],
        'modelArchivesSha256': {name: value for name, value in hashes.items() if name != TERRAIN},
        'gateCityArchiveSha256': hashes[ARCHIVE], 'editableReplacementProofSha256': digest(current_scene),
        'surveyedGateSourceSha256': digest(args.source), 'templateSha256': digest(TEMPLATE), 'initSha256': digest(init),
        'header': identity, 'lanes': lanes, 'actorCases': actors,
        'authoringEvidence': 'Surveyed walk volumes and editable physics were checked before the signed native world build.',
        'positiveControls': {'groundSupport': 'Stock GetSurface scenery and SurfaceY agree with the surveyed anchors.',
                             'wall': 'Both native geometry layers hit the known southern dividing wall. Actor progresses and stops at it.'},
        'groundOnlyRayDiagnostic': 'Uses ground contact position only; object contact normal is unavailable for ground hits.',
        'nativeTraversalObserved': False, 'humanClientTraversalObserved': False, 'nativeGameRun': False,
    })
    print(args.output / RECEIPT)


@contextmanager
def suspend_geometry(unit):
    owned = False
    try:
        if unit and subprocess.run(['systemctl', '--user', 'is-active', '--quiet', unit], check=False).returncode == 0:
            state = subprocess.check_output(['systemctl', '--user', 'show', '-p', 'FreezerState', '--value', unit], text=True)
            if state.strip() == 'running':
                owned = True
                subprocess.run(['systemctl', '--user', 'freeze', unit], check=True)
        yield
    finally:
        if owned:
            subprocess.run(['systemctl', '--user', 'thaw', unit], check=True)


def terminate_probe(signum, _frame):
    raise SystemExit(128 + signum)


def parent_runtime_state(unit):
    observed = subprocess.check_output(['systemctl', '--user', 'show', '-p', 'LoadState', '-p', 'ActiveState',
                                        '-p', 'MainPID', unit], text=True)
    state = dict(line.split('=', 1) for line in observed.splitlines() if line)
    require(state.get('LoadState') in ('loaded', 'not-found') and state.get('ActiveState') == 'inactive'
            and state.get('MainPID') == '0', f'The parent runtime {unit} is not confirmed inactive: {state}')
    return state


def run(args):
    # Reuse the stock snapshot, package signature validation, process monitor, and native slot lock.
    sys.path.insert(0, str(args.runtime_tools))
    import run_surveyed_water_swim_probe as engine

    launch_input = args.mission / RECEIPT
    plan = read_json(launch_input)
    require(args.mission.name == plan['mission'] == MISSION and args.timeout > 0
            and plan['format'] == 'berlin-brandenburg-gate-traversal-probe-1' and plan['nativeGameRun'] is False,
            'Expected the sealed Gate probe and a positive timeout')
    init = args.mission / 'init.c'
    confirm_digest(init, plan['initSha256'])
    require_new(args.output)
    expect = {'terrain_archive_sha256': plan['terrainArchiveSha256'], 'wrp_sha256': plan['compiledWrpSha256'],
              'model_archives_sha256': plan['modelArchivesSha256']}
    args.survivors = None
    previous_handler = signal.signal(signal.SIGTERM, terminate_probe)
    try:
        with engine.native_test_slot():
            units = {unit: parent_runtime_state(unit) for unit in ('dayz-lan.service', 'riffy-berlin-survival.service')}
            print(f'Observed inactive parent services: {units}', flush=True)
            with suspend_geometry(args.geometry_unit):
                runtime, binary, _, mods = engine.snapshot_runtime(args, expect, init, plan['initSha256'])
                cfg = runtime / 'gate-probe.cfg'
                engine.write_config(cfg, 'Berlin Isolated Gate Probe', MISSION)
                write_json(args.output / 'launch.json', {
                    'format': 'berlin-brandenburg-gate-traversal-launch-1', 'evidenceKind': 'native_engine',
                    'mission': MISSION, 'gateProbeInputProofSha256': digest(launch_input), 'observedAddon': expect,
                    'configurationSha256': digest(cfg), 'dayzServerSha256': binary, 'networkIsolated': True,
                    'mods': mods, 'observedInactiveParentServices': units,
                })
                outcome = engine.monitor(args.output, engine.isolated_command(runtime, cfg.name, mods), args.timeout,
                                         done=DONE.encode(), wrong=WRONG.encode(), result_format='berlin-brandenburg-gate-traversal-result-1')
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
    return outcome == 'probe_reported_done'


def record(line):
    kind, *items = line.split()
    try:
        pairs = [item.split('=', 1) for item in items]
        fields = dict(pairs)
    except ValueError:
        raise ValueError(f'Invalid Gate probe record {kind}') from None
    require(len(fields) == len(items), 'Repeated Gate probe field')
    return kind, fields


def verify(args):
    require_new(args.output)
    plan, launch, result = map(read_json, (args.mission / RECEIPT, args.run / 'launch.json', args.run / 'result.json'))
    require(launch['format'] == 'berlin-brandenburg-gate-traversal-launch-1'
            and launch['mission'] == plan['mission'] == MISSION and launch['mods'] == ['@berlinfull']
            and launch['evidenceKind'] == 'native_engine' and launch['networkIsolated'] is True
            and launch['gateProbeInputProofSha256'] == digest(args.mission / RECEIPT)
            and launch['observedAddon'] == {'terrain_archive_sha256': plan['terrainArchiveSha256'],
                'wrp_sha256': plan['compiledWrpSha256'], 'model_archives_sha256': plan['modelArchivesSha256']}
            and result['format'] == 'berlin-brandenburg-gate-traversal-result-1'
            and result['launchSha256'] == digest(args.run / 'launch.json') and result['outcome'] == 'probe_reported_done',
            'Incomplete or mismatched native Gate run')
    confirm_digest(args.run / 'runtime/gate-probe.cfg', launch['configurationSha256'])
    log, = (relative for relative in result['logSha256'] if relative.startswith('runtime/profiles/script_'))
    log_path = args.run / log
    confirm_digest(log_path, result['logSha256'][log])
    events = [line.partition(TAG)[2] for line in log_path.read_text(encoding='utf-8', errors='strict').splitlines() if TAG in line]
    require(len(events) == 19 and events[0] == f"HEADER {plan['header']}" and events[-1] == 'result=PROBE_DONE',
            'Incomplete, duplicated or wrong-world Gate markers')
    lanes, actors = [], []
    for event, expected in zip(events[1:6], plan['lanes'], strict=True):
        kind, data = record(event)
        require(kind == 'LANE' and data['id'] == expected['id'], 'Wrong Gate lane marker or order')
        support_count = expected.get('scenerySupportCount', expected.get('surfaceRayCount'))
        lanes.append({**data, 'nativeSurfaceAndSweepsPassed': int(data['supports']) == support_count
                      and int(data['clearRays']) == expected['openRayCount'] and int(data['surveyPoints']) == expected['surveyAnchorCount']})
    kind, control = record(events[6])
    require(kind == 'WALL' and control['id'] == 'middle_wall', 'Missing exact stock physics wall positive control')
    hit_wall = all(control[layer] in ('1', 'true') for layer in ('geometry', 'fire'))
    for event, expected in zip(events[7:-1], plan['actorCases'], strict=True):
        kind, data = record(event)
        require(kind == 'ACTOR' and data['id'] == expected['id'], 'Wrong Gate actor case or order')
        progress, step, drift = (float(data[key]) for key in ('progress', 'maxStep', 'maxDrift'))
        good_limits = all(map(math.isfinite, (progress, step, drift))) and 0 <= step <= .85 and 0 <= drift <= .82
        if expected['wallControl']:
            passed = (data['result'] == 'BLOCKED_AS_EXPECTED' and .23 <= progress <= 1.15 and data['midpoint'] == '0'
                      and int(data['onFoot']) > 6 and 24 <= int(data['samples']) <= 155)
        else:
            passed = (data['result'] == 'PHYSICALLY_CROSSED' and 15.55 <= progress <= 16.4 and data['midpoint'] == '1'
                      and int(data['onFoot']) > 8 and 18 <= int(data['samples']) <= 155)
        actors.append({**data, 'nativeMovementVerified': good_limits and passed})
    geometry = hit_wall and all(row['nativeSurfaceAndSweepsPassed'] for row in lanes)
    traversal = all(row['nativeMovementVerified'] for row in actors)
    write_json(args.output, {'format': 'berlin-brandenburg-gate-traversal-verification-1', 'launchSha256': digest(args.run / 'launch.json'),
                            'nativeLogSha256': result['logSha256'][log], 'nativeSurfaceAndCollisionPassed': geometry,
                            'nativeActorTraversedAllDirections': traversal, 'lanes': lanes, 'positiveWallNativeRays': control,
                            'actors': actors, 'humanClientTraversalVerified': False, 'releaseApproval': False})
    return geometry and traversal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='operation', required=True)
    commands = {stage: ('signed', 'native-build', 'preflight', 'source', 'output'),
                run: ('runtime-tools', 'server', 'addon', 'public-key', 'dayzmake', 'mission', 'output'),
                verify: ('mission', 'run', 'output')}
    for action, options in commands.items():
        option = modes.add_parser(action.__name__)
        for name in options:
            option.add_argument('--' + name, type=lambda raw: Path(raw).resolve(), required=True)
        if action is run:
            option.add_argument('--timeout', type=int, default=540)
            option.add_argument('--geometry-unit')
        option.set_defaults(action=action)
    args = parser.parse_args()
    if args.action(args) is False:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
