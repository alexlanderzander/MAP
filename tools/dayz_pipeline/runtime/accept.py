"""Stage an asset-specific DayZ mission or run it against an installed isolated server."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import time


HERE = Path(__file__).resolve().parent
STEPS = ["WORLD", "PLACED", "CLOSED_BLOCKED", "ROADWAY_SUPPORTED", "OPEN_CLEAR", "RECLOSED_BLOCKED", "PASS"]


def sha(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def stage_probe_pbo(pbo, target):
    """Bind the engine receipt to the bytes actually staged for the server."""
    expected = sha(pbo)
    shutil.copyfile(pbo, target)
    staged = sha(target)
    if staged != expected:
        raise ValueError("Staged PBO bytes differ from the audited input")
    return staged


def test_stage_probe_pbo():
    from unittest.mock import patch
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "input.pbo"
        target = Path(directory) / "staged.pbo"
        source.write_bytes(b"audited input")
        if stage_probe_pbo(source, target) != sha(source) or sha(target) != sha(source):
            raise AssertionError("Receipt must identify the exact staged bytes")
        def corrupt(src, dst):
            dst.write_bytes(b"different bytes")
        with patch.object(shutil, "copyfile", side_effect=corrupt):
            try:
                stage_probe_pbo(source, target)
            except ValueError:
                pass
            else:
                raise AssertionError("Changed staged PBO was accepted")
    print("Mission staged PBO regression: 2 cases passed")


def vector(point):
    if len(point) != 3 or not all(math.isfinite(x) for x in point):
        raise ValueError("Expected a finite three-dimensional point")
    return '"' + " ".join(f"{n:.6f}" for n in point) + '"'


def validated_roadway_triangles(roadway):
    """Validate source east/north/up triangles before any engine probe is staged."""
    vertices = roadway["vertices"]
    triangles = []
    for face in roadway["faces"]:
        if len(face) != 3 or any(type(i) is not int or not 0 <= i < len(vertices) for i in face):
            raise ValueError("Invalid source Roadway triangle indices")
        a, b, c = triangle = [vertices[i] for i in face]
        for p in triangle:
            vector(p)
        det = (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
        if not math.isfinite(det) or det <= 1e-10:
            raise ValueError("Source Roadway triangle is degenerate or not upward-wound")
        triangles.append(triangle)
    if not triangles:
        raise ValueError("Source Roadway has no triangles")
    return triangles


def supported_roadway(point, triangles, tolerance=.001):
    """Check a point on a source Roadway triangle using XY barycentric weights."""
    vector(point)
    x, y, z = point
    for a, b, c in triangles:
        ux, uy = b[0]-a[0], b[1]-a[1]
        vx, vy = c[0]-a[0], c[1]-a[1]
        det = ux*vy-uy*vx
        if det <= 1e-10:
            continue
        w1 = ((x-a[0])*vy-(y-a[1])*vx)/det
        w2 = (ux*(y-a[1])-uy*(x-a[0]))/det
        if min(1-w1-w2,w1,w2) < -1e-7:
            continue
        if abs(a[2]+w1*(b[2]-a[2])+w2*(c[2]-a[2])-z) <= tolerance:
            return True
    return False


def roadway_segment_supported(start, end, triangles, tolerance=.001):
    """Cover the entire 3D segment by the union of upward Roadway triangles.

    Barycentric coordinates and vertical error are affine along a straight
    segment. Clip its parameter interval against each triangle's inequalities,
    then merge the covered intervals. No finite sampling grid can establish this.
    """
    vector(start)
    vector(end)
    covered = []
    for a, b, c in triangles:
        ux, uy = b[0]-a[0], b[1]-a[1]
        vx, vy = c[0]-a[0], c[1]-a[1]
        det = ux*vy-uy*vx
        if det <= 1e-10:
            continue

        def margins(p):
            x, y, z = p
            w1 = ((x-a[0])*vy-(y-a[1])*vx)/det
            w2 = (ux*(y-a[1])-uy*(x-a[0]))/det
            dz = a[2]+w1*(b[2]-a[2])+w2*(c[2]-a[2])-z
            return (1-w1-w2+1e-7, w1+1e-7, w2+1e-7,
                    tolerance+dz, tolerance-dz)

        lo, hi = 0., 1.
        for m0, m1 in zip(margins(start), margins(end)):
            if m0 < 0 and m1 < 0:
                lo, hi = 1., 0.
                break
            if m0 < 0:
                lo = max(lo, -m0/(m1-m0))
            elif m1 < 0:
                hi = min(hi, m0/(m0-m1))
            if lo > hi:
                break
        if lo <= hi:
            covered.append((lo, hi))
    reached = 0.
    for lo, hi in sorted(covered):
        if lo > reached + 1e-10:
            return False
        reached = max(reached, hi)
        if reached >= 1.-1e-10:
            return True
    return False


def test_continuous_roadway():
    def strip(lo, hi, height=0.):
        a,b,c,d = [[x,y,height] for x,y in
                   ((lo,0.),(hi,0.),(hi,1.),(lo,1.))]
        return [[a,b,c],[a,c,d]]

    start, end = [0.,.5,0.], [1.,.5,0.]
    full = strip(0.,.5)+strip(.5,1.)
    gap = strip(0.,.2)+strip(.3,1.)
    if not all(supported_roadway(p,gap) for p in (start,[.5,.5,0.],end)):
        raise AssertionError("Gap fixture must fool the old half-metre sampling")
    if roadway_segment_supported(start,end,gap):
        raise AssertionError("Unsampled 10 cm Roadway gap was accepted")
    if not roadway_segment_supported(start,end,full):
        raise AssertionError("Adjacent triangles must cover a continuous route")
    if not roadway_segment_supported(end,start,full[::-1]):
        raise AssertionError("Coverage must be independent of route and triangle order")
    if roadway_segment_supported(start,end,strip(0.,.5)+strip(.5,1.,.01)):
        raise AssertionError("Wrong-elevation Roadway must not cover the route")
    ramp = [[[0.,0.,0.],[1.,0.,.27],[1.,1.,.27]],
            [[0.,0.,0.],[1.,1.,.27],[0.,1.,0.]]]
    if not roadway_segment_supported(start,[1.,.5,.27],ramp):
        raise AssertionError("A sloped continuous Roadway must cover its inclined route")
    if roadway_segment_supported(start,end,[]):
        raise AssertionError("Empty Roadway must not cover the route")
    print("Mission continuous Roadway regression: 6 cases passed")


def test_source_roadway():
    vertices = [[0, 0, 0], [1, 0, .3], [0, 1, 0]]
    triangles = validated_roadway_triangles({"vertices": vertices, "faces": [[0, 1, 2]]})
    if not supported_roadway([.5, .25, .15], triangles):
        raise AssertionError("Upward staircase ramp must support interpolated point")
    if supported_roadway([.5, .25, .15], [triangles[0][::-1]]):
        raise AssertionError("Downward staircase ramp cannot support a probe")
    for faces in ([[0, 2, 1]], [[0, 1, 1]], [[0, 1, -1]], [[0, 1, 3]], [[0, 1, 2, 0]], [[0, 1, True]], []):
        try:
            validated_roadway_triangles({"vertices": vertices, "faces": faces})
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid source Roadway accepted: {faces}")
    try:
        validated_roadway_triangles({"vertices": [*vertices[:2], [0, 1, float("nan")]], "faces": [[0, 1, 2]]})
    except ValueError:
        pass
    else:
        raise AssertionError("Nonfinite Roadway vertex accepted")
    print("Mission Roadway regression: 10 cases passed")


def ground_roadway_elevation(model):
    """Use the declared entry-floor height, never the height of an arbitrary upper LOD."""
    elevation = model["interior"].get("groundFloor", {}).get("floor_top_m")
    if elevation is None and model["cityGmlId"] != "DEBE01YYK00006AF":
        return None  # Older generic houses have no declared fitout elevation.
    if type(elevation) not in (int, float) or not math.isfinite(elevation):
        raise ValueError("Invalid or missing ground-floor Roadway elevation")
    return elevation


def ground_roadway_probe(model, triangles):
    elevation = ground_roadway_elevation(model)
    ground = [t for t in triangles if elevation is None or all(abs(p[2]-elevation) <= .001 for p in t)]
    if not ground:
        raise ValueError("No horizontal source Roadway at ground-floor elevation")
    if "walkableProbeXYZ" in model["interior"]:
        centre = model["interior"]["walkableProbeXYZ"]
        vector(centre)
        if (elevation is not None and abs(centre[2]-elevation) > .001) or not supported_roadway(centre, ground):
            raise ValueError("Interior walkable probe does not lie on ground-floor source Roadway")
        return centre
    # Prefer the interior of the largest ground triangle, not an upper floor.
    def area(t):
        a, b, c = t
        return abs((b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]))
    return [sum(values)/3 for values in zip(*max(ground, key=area))]


def upper_roadway_samples(model, triangles):
    """Sample the source-checked staircase route at no more than 0.5 m intervals.

    The complete source segment must be supported before generating engine
    probes. Neither proves actual player traversal.
    Older generic houses without a detailed route keep the ground-only probe.
    """
    upper = model["interior"].get("upperFloors", [])
    routes = [floor for floor in upper if "route_local_xyz" in floor]
    if model["cityGmlId"] == "DEBE01YYK00006AF" and len(routes) != 1:
        raise ValueError("Reference house requires its staircase acceptance route")
    samples = []
    for floor in routes:
        route = floor["route_local_xyz"]
        if len(route) < 2:
            raise ValueError("Incomplete upper Roadway route")
        for point in route:
            vector(point)
        elevation = ground_roadway_elevation(model)
        upper_elevation = floor.get("floor_top_m")
        if type(upper_elevation) not in (int, float) or not math.isfinite(upper_elevation):
            raise ValueError("Invalid or missing upper-floor Roadway elevation")
        if (elevation is not None and abs(route[0][2]-elevation) > .001
                or abs(route[-1][2]-upper_elevation) > .001
                or route[-1][2]-route[0][2] < 2):
            raise ValueError("Staircase route does not connect lower and upper levels")
        if model["cityGmlId"] == "DEBE01YYK00006AF":
            upper_probe = floor.get("upper_probe_local_xyz")
            if upper_probe is None:
                raise ValueError("Reference house requires its upper landing probe")
            vector(upper_probe)
            if math.dist(route[-1], upper_probe) > .001:
                raise ValueError("Staircase route does not reach its declared upper landing")
            upper_triangles = [t for t in triangles
                               if all(abs(p[2]-upper_elevation) <= .001 for p in t)]
            if (abs(route[-2][2]-upper_elevation) > .001
                    or not roadway_segment_supported(route[-2],route[-1],upper_triangles)):
                raise ValueError("Staircase route must finish on a horizontal upper-floor landing")
        for a,b in zip(route,route[1:]):
            distance = math.dist(a,b)
            if distance < 1e-6 or distance > 30:
                raise ValueError("Invalid staircase route segment")
            horizontal = math.hypot(b[0]-a[0], b[1]-a[1])
            if horizontal < 1e-6 or abs(b[2]-a[2])/horizontal > .280001:
                raise ValueError("Staircase route exceeds the source walking grade")
            if not roadway_segment_supported(a,b,triangles):
                raise ValueError("Staircase route crosses an unsupported source Roadway interval")
            intervals = math.ceil(distance/.5)
            for i in range(intervals):
                sample = [p+(q-p)*i/intervals for p,q in zip(a,b)]
                samples.append(sample)
        samples.append(route[-1])
    if len(samples) > 256 or any(not supported_roadway(p,triangles) for p in samples):
        raise ValueError("Upper route has unsupported source Roadway samples")
    return samples


def test_ground_roadway_probe():
    ground = [[0, 0, .04], [1, 0, .04], [0, 1, .04]]
    upper = [[0, 0, 3.84], [4, 0, 3.84], [0, 4, 3.84]]
    ramp = [[0, 0, .04], [14, 0, 3.84], [0, 1, .04]]
    landing = [[14, 0, 3.84], [16, 0, 3.84], [14, 1, 3.84]]
    model = {"cityGmlId": "DEBE01YYK00006AF", "interior": {
        "groundFloor": {"floor_top_m": .04}, "upperFloors": []}}
    if abs(ground_roadway_probe(model, [upper, ground])[2]-.04) > 1e-9:
        raise AssertionError("Larger upper floor must not replace ground probe")
    model["interior"]["walkableProbeXYZ"] = [.2, .2, .04]
    if ground_roadway_probe(model, [upper, ground]) != [.2, .2, .04]:
        raise AssertionError("Explicit supported ground probe must be retained")
    def rejected(call):
        try:
            call()
        except ValueError:
            return
        raise AssertionError("Invalid ground-floor acceptance probe was accepted")
    model["interior"]["walkableProbeXYZ"] = [.2, .2, 3.84]
    rejected(lambda: ground_roadway_probe(model, [upper, ground]))
    del model["interior"]["walkableProbeXYZ"]
    rejected(lambda: ground_roadway_probe(model, [upper]))
    floor = {"floor_top_m": 3.84, "upper_probe_local_xyz": [15, 0, 3.84],
             "route_local_xyz": [[0, 0, .04], [14, 0, 3.84], [15, 0, 3.84]]}
    model["interior"]["upperFloors"] = [floor]
    if not upper_roadway_samples(model, [ramp, landing]):
        raise AssertionError("Valid ramp and upper landing must be sampled")
    rejected(lambda: upper_roadway_samples(model, [ramp]))
    floor["floor_top_m"] = float("nan")
    rejected(lambda: upper_roadway_samples(model, [ramp, landing]))
    floor["floor_top_m"] = 3.84
    floor["upper_probe_local_xyz"] = [15.1, 0, 3.84]
    rejected(lambda: upper_roadway_samples(model, [ramp, landing]))
    floor["upper_probe_local_xyz"] = [15, 0, 3.84]
    floor["route_local_xyz"] = [[0, 0, .04], [4, 0, 3.84], [5, 0, 3.84]]
    floor["upper_probe_local_xyz"] = [5, 0, 3.84]
    steep = [[0, 0, .04], [4, 0, 3.84], [0, 1, .04]]
    steep_landing = [[4, 0, 3.84], [6, 0, 3.84], [4, 1, 3.84]]
    rejected(lambda: upper_roadway_samples(model, [steep, steep_landing]))
    floor["route_local_xyz"] = [[0, 0, .04], [14, 0, 3.84]]
    floor["upper_probe_local_xyz"] = [14, 0, 3.84]
    rejected(lambda: upper_roadway_samples(model, [ramp, landing]))
    floor["route_local_xyz"] = [[1, 0, .99], [14, 0, 3.84], [15, 0, 3.84]]
    floor["upper_probe_local_xyz"] = [15, 0, 3.84]
    rejected(lambda: upper_roadway_samples(model, [ramp, landing]))
    del model["interior"]["groundFloor"]
    rejected(lambda: ground_roadway_probe(model, [ground]))
    print("Mission ground/upper-level regression: 12 cases passed")


def mission(asset, prefix):
    plan = json.loads((asset / "door-plan.json").read_bytes())
    model, = json.loads((asset / "geometry.json").read_bytes())["buildings"]
    obj, = json.loads((asset / "berlin-building-spawner.json").read_bytes())["Objects"]
    if (not re.fullmatch(r"Land_[A-Za-z0-9_]+", obj["name"]) or obj["name"] != plan["className"]
            or obj["pos"] != plan["dayzXYZ"] or obj["scale"] != 1 or obj["ypr"] != [0, 0, 0]
            or model["cityGmlId"] != plan["id"] or sha(asset / "geometry.json") != plan["baseGeometrySha256"]):
        raise ValueError("Asset, door plan and Object Spawner placement disagree")
    x, y, z = obj["pos"]
    entry = model["interior"]["entrance"]
    nx, nz = entry["inwardXY"]
    corners = plan["slabCornersHorizontal"]
    door = [x + sum(c[0] for c in corners) / 4, y + sum(plan["bounds"]) / 2, z + sum(c[1] for c in corners) / 4]
    triangles = validated_roadway_triangles(model["roadway"])
    centre = ground_roadway_probe(model, triangles)
    points = {"POS": obj["pos"], "DOOR": door, "FLOOR": [x+centre[0], y+centre[2], z+centre[1]],
              "OUTSIDE": [door[0]-nx*.44, door[1], door[2]-nz*.44],
              "INSIDE": [door[0]+nx*.44, door[1], door[2]+nz*.44]}
    upper_points = upper_roadway_samples(model, triangles)
    for i, p in enumerate(upper_points):
        points[f"UPPER_{i:03d}"] = [x+p[0], y+p[2], z+p[1]]
    controls = [f'const string PROBE_CLASS = "{obj["name"]}";', f'const string PROBE_PREFIX = "{prefix}";',
                "const bool PROBE_HAS_UPPER = " + ("true;" if upper_points else "false;")]
    controls += [f"const vector PROBE_{key} = {vector(point)};" for key, point in points.items()]
    upper_checks = ["bool BerlinProbeUpperRoadways()", "{"]
    for i in range(len(upper_points)):
        upper_checks.append(f"    if (!BerlinProbeRoadwayAt(PROBE_UPPER_{i:03d})) return false;")
    upper_checks += ["    return true;", "}"]
    return ("\n".join(controls) + "\n\n" + (HERE / "MappedBuildingProbe.c").read_text()
            + "\n" + "\n".join(upper_checks) + "\n"), obj, points


def observed(profiles, prefix):
    # DayZ may mirror Print() into multiple files. Require the complete sequence in one fresh log.
    best = []
    for log in (*profiles.glob("*.RPT"), *profiles.glob("*.rpt"), *profiles.glob("script*.log")):
        text = log.read_bytes().decode("utf-8", errors="replace")
        # A running server can be observed between writes of a single event.
        # Never interpret a partial trailing record as an out-of-order event.
        if text and not text.endswith(("\n", "\r")):
            text = text[:max(text.rfind("\n"), text.rfind("\r")) + 1]
        events = []
        for line in text.splitlines():
            if prefix not in line:
                continue
            # Print emits exactly one event per record. A valid-looking
            # prefix of a malformed record (e.g. PASS-FAIL) is not evidence.
            if line.count(prefix) != 1:
                return ["FAIL_LOG_RECORD"]
            payload = line.split(prefix, 1)[1].strip()
            if not re.fullmatch(r"[A-Z_]+", payload):
                return ["FAIL_LOG_RECORD"]
            events.append(payload)
        if any(event.startswith("FAIL_") for event in events):
            return events
        # Mirrored fresh logs may lag, but their observations must agree.
        # A longer successful log must not hide a contradictory shorter log.
        shared = min(len(events), len(best))
        if events[:shared] != best[:shared]:
            return ["FAIL_LOG_SEQUENCE"]
        if len(events) > len(best):
            best = events
    return best


def test_observed_partial_log():
    """Run a deterministic log-reader regression without launching a server."""
    with tempfile.TemporaryDirectory() as directory:
        profiles = Path(directory)
        prefix = "[MappedBuilding:regression] "
        log = profiles / "DayZServer.RPT"
        log.write_bytes((prefix+"WORLD\n"+prefix+"PLACED\n"+prefix+"CLOSED_B").encode())
        if observed(profiles, prefix) != ["WORLD", "PLACED"]:
            raise AssertionError("Partial trailing event must not fail the probe")
        log.write_bytes((prefix+"WORLD\r\n"+prefix+"PLACED\r\n"+prefix+"CLOSED_BLOCKED\r\n").encode())
        expected = ["WORLD", "PLACED", "CLOSED_BLOCKED"]
        if observed(profiles, prefix) != expected:
            raise AssertionError("Complete CRLF event must be observed")
        other = profiles / "script.log"
        other.write_bytes((prefix+"FAIL_CLO").encode())
        if observed(profiles, prefix) != expected:
            raise AssertionError("Incomplete failure event must not override complete observations")
        other.write_bytes((prefix+"FAIL_CLOSED\n").encode())
        if observed(profiles, prefix) != ["FAIL_CLOSED"]:
            raise AssertionError("Complete failure event must override other logs")

        complete = STEPS
        log.write_text("".join(prefix + event + "\n" for event in complete), encoding="utf-8")
        other.write_text("".join(prefix + event + "\n" for event in complete[:2]), encoding="utf-8")
        if observed(profiles, prefix) != complete:
            raise AssertionError("A lagging mirrored log may be a valid prefix")
        other.write_text(prefix + "WORLD\n" + prefix + "OPEN_CLEAR\n", encoding="utf-8")
        if observed(profiles, prefix) != ["FAIL_LOG_SEQUENCE"]:
            raise AssertionError("A contradictory shorter log must veto apparent success")
        other.write_text("".join(prefix + event + "\n" for event in complete[:-1] + ["PLACED"]), encoding="utf-8")
        if observed(profiles, prefix) != ["FAIL_LOG_SEQUENCE"]:
            raise AssertionError("Equal-length contradictory logs must veto apparent success")
        other.write_text("".join(prefix + event + "\n" for event in complete), encoding="utf-8")
        if observed(profiles, prefix) != complete:
            raise AssertionError("Identical mirrored logs must not duplicate events")
        for malformed in ("PASS-FAIL", "PASS extra", "PASS123", "", "PASS " + prefix + "PASS"):
            log.write_text("".join(prefix + event + "\n" for event in complete[:-1])
                           + prefix + malformed + "\n", encoding="utf-8")
            # A second log with the full successful sequence must not hide a
            # malformed record in the first log.
            if observed(profiles, prefix) != ["FAIL_LOG_RECORD"]:
                raise AssertionError(f"Malformed event record accepted: {malformed!r}")
        log.write_text("".join("12:34:56 SCRIPT : " + prefix + event + "  \n"
                               for event in complete), encoding="utf-8")
        if observed(profiles, prefix) != complete:
            raise AssertionError("Timestamped event records with trailing spaces must work")
        print("Mission log regression: 14 cases passed")


def run(args):
    if args.prepare_only:
        test_stage_probe_pbo()
        test_observed_partial_log()
        test_source_roadway()
        test_continuous_roadway()
        test_ground_roadway_probe()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    prefix = "[MappedBuilding:" + secrets.token_hex(8) + "] "
    script, obj, points = mission(args.asset_dir, prefix)
    artifact = out / "init.c"
    artifact.write_text(script, encoding="utf-8")
    steps = list(STEPS)
    upper_count = sum(key.startswith("UPPER_") for key in points)
    if upper_count:
        steps.insert(steps.index("ROADWAY_SUPPORTED")+1,"UPPER_ROADWAY_SUPPORTED")
    report = dict(status="prepared", checks=steps[:-1], classname=obj["name"], points=points,
                  upper_roadway_sample_count=upper_count,
                  mission_sha256=sha(artifact), object_spawner_sha256=sha(args.asset_dir / "berlin-building-spawner.json"))
    status = out / "engine-result.json"
    def save():
        status.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.unavailable_reason:
        report.update(status="not_run", reason=args.unavailable_reason)
    save()
    if args.prepare_only:
        return
    report["status"] = "failed"
    try:
        server = args.server.resolve(strict=True)
        pbo = args.pbo.resolve(strict=True)
        terrain = args.terrain_mod.resolve(strict=True)
        if not any((terrain / name).is_dir() for name in ("addons", "Addons")) or terrain.name.find(";") >= 0:
            raise ValueError("Expected an installed @BerlinFull mod directory")
        report.update(server_sha256=sha(server))
        with tempfile.TemporaryDirectory(prefix="mapped_probe_", suffix=".berlinfull", dir=server.parent / "mpmissions") as path:
            staged = Path(path)
            shutil.copyfile(artifact, staged / "init.c")
            profiles = staged / "profiles"
            profiles.mkdir()
            addon = staged / "@MappedBuilding"
            (addon / "addons").mkdir(parents=True)
            report["pbo_sha256"] = stage_probe_pbo(pbo, addon / "addons" / pbo.name)
            config = staged / "serverDZ.cfg"
            config.write_text('hostname="Mapped building CI"; password="' + secrets.token_hex(12) + '";\n'
                              'maxPlayers=1; verifySignatures=2; forceSameBuild=1; disableVoN=1;\n'
                              f'class Missions {{ class Probe {{ template="{staged.name}"; }}; }};\n', encoding="utf-8")
            command = [str(server), f"-config={config}", f"-profiles={profiles}", f"-mod={terrain};{addon}",
                       "-ip=127.0.0.1", f"-port={args.port}", "-dologs", "-adminlog"]
            proc = subprocess.Popen(command, cwd=server.parent, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + args.timeout
                while time.monotonic() < deadline:
                    events = observed(profiles, prefix)
                    report["observed"] = events
                    if events == steps:
                        break
                    if events != steps[:len(events)]:
                        raise RuntimeError("DayZ reported a failed or out-of-order observation: " + str(events))
                    if proc.poll() is not None:
                        raise RuntimeError(f"DayZ server exited with code {proc.returncode} before completing the probe")
                    time.sleep(1)
                else:
                    raise TimeoutError("DayZ did not emit all observations within the deadline")
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
        report["status"] = "passed"
    except Exception as error:
        report["status"] = "failed"
        report["reason"] = str(error)
        raise
    finally:
        save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asset-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--server", type=Path)
    parser.add_argument("--pbo", type=Path)
    parser.add_argument("--terrain-mod", type=Path)
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--unavailable-reason", help="Record a missing dependency with --prepare-only")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--port", type=int, default=2462)
    args = parser.parse_args()
    if not args.prepare_only and not all((args.pbo, args.server, args.terrain_mod)):
        parser.error("engine run needs --server, --pbo and --terrain-mod")
    run(args)
