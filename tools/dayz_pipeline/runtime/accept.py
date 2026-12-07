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


def vector(point):
    if len(point) != 3 or not all(math.isfinite(x) for x in point):
        raise ValueError("Expected a finite three-dimensional point")
    return '"' + " ".join(f"{n:.6f}" for n in point) + '"'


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
    # The largest roadway triangle's centroid is strictly inside the navigable polygon.
    floor = model["roadway"]
    triangles = [[floor["vertices"][i] for i in f] for f in floor["faces"]]
    def area(t):
        a, b, c = t
        return abs((b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]))
    centre = [sum(values)/3 for values in zip(*max(triangles, key=area))]
    # A furnished floor may have furniture above a large triangle centroid.
    # Use the separately checked clear corridor point, when supplied.
    if "walkableProbeXYZ" in model["interior"]:
        centre = model["interior"]["walkableProbeXYZ"]
        vector(centre)
        if not any(all(abs(p[2]-centre[2])<.001 for p in t) and
                   abs(sum(area([centre,t[i],t[(i+1)%3]]) for i in range(3))-area(t))<.0001
                   for t in triangles):
            raise ValueError("Interior walkable probe does not lie on a source Roadway triangle")
    points = {"POS": obj["pos"], "DOOR": door, "FLOOR": [x+centre[0], y+centre[2], z+centre[1]],
              "OUTSIDE": [door[0]-nx*.44, door[1], door[2]-nz*.44],
              "INSIDE": [door[0]+nx*.44, door[1], door[2]+nz*.44]}
    controls = [f'const string PROBE_CLASS = "{obj["name"]}";', f'const string PROBE_PREFIX = "{prefix}";']
    controls += [f"const vector PROBE_{key} = {vector(point)};" for key, point in points.items()]
    return "\n".join(controls) + "\n\n" + (HERE / "MappedBuildingProbe.c").read_text(), obj, points


def observed(profiles, prefix):
    # DayZ may mirror Print() into multiple files. Require the complete sequence in one fresh log.
    best = []
    for log in (*profiles.glob("*.RPT"), *profiles.glob("*.rpt"), *profiles.glob("script*.log")):
        text = log.read_bytes().decode("utf-8", errors="replace")
        events = re.findall(re.escape(prefix) + r"([A-Z_]+)\b", text)
        if any(event.startswith("FAIL_") for event in events):
            return events
        if len(events) > len(best):
            best = events
    return best


def run(args):
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    prefix = "[MappedBuilding:" + secrets.token_hex(8) + "] "
    script, obj, points = mission(args.asset_dir, prefix)
    artifact = out / "init.c"
    artifact.write_text(script, encoding="utf-8")
    report = dict(status="prepared", checks=STEPS[:-1], classname=obj["name"], points=points,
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
        report.update(pbo_sha256=sha(pbo), server_sha256=sha(server))
        with tempfile.TemporaryDirectory(prefix="mapped_probe_", suffix=".berlinfull", dir=server.parent / "mpmissions") as path:
            staged = Path(path)
            shutil.copyfile(artifact, staged / "init.c")
            profiles = staged / "profiles"
            profiles.mkdir()
            addon = staged / "@MappedBuilding"
            (addon / "addons").mkdir(parents=True)
            shutil.copyfile(pbo, addon / "addons" / pbo.name)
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
                    if events == STEPS:
                        report["status"] = "passed"
                        break
                    if events != STEPS[:len(events)]:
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
    except Exception as error:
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
