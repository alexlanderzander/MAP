#!/usr/bin/env python3
"""Run the staged waypoint probe in the existing isolated single native slot."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

from stage_probe import (BuildError, MISSION, MOD, PROBE_PBO, TAG, TERRAIN, file_sha256,
                         read_json, require, require_new, stock_model)
import verify_probe

DEPLOY = Path(__file__).resolve().parents[5] / "riffy/outputs/berlin/native_deploy"


def read_stage(args):
    stage_file = args.stage / "stage-proof.json"
    stage = read_json(stage_file)
    package = args.package / "package-proof.json"
    require(stage["format"] == "riffy-berlin-306097-district-waypoint-vehicle-stage-1"
            and stage["mission"] == MISSION and file_sha256(package) == stage["packageProofSha256"]
            and stage["nativeGameRun"] is False and stage["releaseApproval"] is False
            and stock_model(args.server) == stage["stockCar"],
            "Expected the exact private successor, staged mission and stock Sarka")
    members = {PROBE_PBO, f"mpmissions/{MISSION}/init.c", f"mpmissions/{MISSION}/drive-controls.json"}
    require(stage["stageFileSha256"].keys() == members
            and all(file_sha256(args.stage / name) == digest for name,digest in stage["stageFileSha256"].items()),
            "The exact staged vehicle probe files changed")
    return stage


def exact_mounts(console, stock, archives, tools, engine):
    loaded, mounted, companion = set(), [], 0
    berlin_root = f"{engine.ROOT}/@berlinfull/addons".casefold()
    server_root = f"{engine.ROOT}/{PROBE_PBO}".casefold()
    expected = set(archives)
    if stock:
        expected.add("riffy_survivors.pbo")
    for line in console.splitlines():
        payload = tools.TIMESTAMP.sub("",line,count=1).rstrip()
        if match:=tools.PBO.fullmatch(payload):
            path = match[1].casefold().replace("\\","/")
            if path in {server_root,server_root.removesuffix(".pbo")}:
                companion += 1
            base,_, archive = path.rpartition("/")
            scoped = {berlin_root}
            if stock:
                scoped.add(f"{engine.ROOT}/@riffysurvivors/addons".casefold())
            if base in scoped:
                if not archive.endswith(".pbo"):
                    archive += ".pbo"
                require(archive in expected and archive not in loaded,"Unexpected private archive in mounted probe")
                loaded.add(archive)
        if match:=tools.MOUNT.fullmatch(payload):
            mounted.append(match[1])
    require(companion==1 and loaded==expected and mounted==[f"{engine.ROOT}/mpmissions/{MISSION}"],
            "The native engine did not mount the exact district vehicle diagnostic")


def execute(args):
    stage=read_stage(args)
    if args.check_stage:
        print("Exact private stage files and stock car checked. Engine not started.")
        return 0
    require_new(args.output)
    sys.path.insert(0,str(args.runtime_tools))
    import run_reviewed_encounter_probe as mounts
    import run_surveyed_water_swim_probe as engine
    args.addon=args.package/"release/@BerlinFull"
    args.public_key=args.addon/"keys/berlintilefixture.bikey"
    args.mission=args.stage/"mpmissions"/MISSION
    from_mission={name:stage["stageFileSha256"][f"mpmissions/{MISSION}/{name}"]
                  for name in ("init.c","drive-controls.json")}
    expected={"terrain_archive_sha256":stage["terrainArchiveSha256"],"wrp_sha256":stage["compiledWrpSha256"],
              "model_archives_sha256":stage["expectedModelArchivesSha256"]}
    with engine.native_test_slot():
        for unit in ("dayz-lan.service","riffy-berlin-survival.service"):
            state=subprocess.check_output(("systemctl","--user","show","-p","ActiveState","--value",unit),text=True).strip()
            require(state in ("inactive","failed"),f"The live server slot is unavailable: {unit} ({state})")
        runtime,binary,survivors,mods=engine.snapshot_runtime(args,expected,args.mission/"init.c",
                                                            from_mission["init.c"],mission_files=from_mission)
        require(binary==stage["stockDayzServerSha256"],"The stock DayZ server binary changed")
        companion=runtime/PROBE_PBO
        companion.parent.mkdir(parents=True)
        shutil.copyfile(args.stage/PROBE_PBO,companion)
        require(file_sha256(companion)==stage["stageFileSha256"][PROBE_PBO],"Changed private server-only addon")
        config=runtime/"berlin-district-waypoint-drive.cfg"
        engine.write_config(config,"Berlin private district waypoint drive",MISSION)
        launch={"format":"riffy-berlin-district-waypoint-drive-launch-1",
                "stageSha256":file_sha256(args.stage/"stage-proof.json"),"packageProofSha256":stage["packageProofSha256"],
                "wholeStageFilesSha256":stage["stageFileSha256"],"networkIsolated":True,
                "dayzServerSha256":binary,"runtimeArchiveSha256":expected,"survivorsArchiveSha256":survivors}
        engine.write_proof(args.output/"launch.json",launch)
        command=(*engine.isolated_command(runtime,config.name,mods),f"-serverMod={MOD}")
        outcome=engine.monitor(args.output,command,args.timeout,done=(TAG+"PROBE_DONE").encode(),
                               wrong=(TAG+"INVALID_PLAN").encode(),result_format="riffy-berlin-district-waypoint-process-1")
    if outcome!="probe_reported_done":
        return 2
    exact_mounts((args.output/"engine.log").read_text(errors="replace"),survivors,
                  {TERRAIN, *expected["model_archives_sha256"]},mounts,engine)
    return verify_probe.verify(SimpleNamespace(stage=args.stage,run=args.output,
                                               output=args.output/"drive-verification.json"))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("stage","server","package"):
        parser.add_argument("--"+name,type=lambda path: Path(path).resolve(),required=True)
    for name in ("dayzmake","output","survivors"):
        parser.add_argument("--"+name,type=lambda path: Path(path).resolve())
    parser.add_argument("--runtime-tools",type=lambda path: Path(path).resolve(),default=DEPLOY)
    parser.add_argument("--timeout",type=int,default=760)
    parser.add_argument("--check-stage",action="store_true")
    args=parser.parse_args()
    if not args.check_stage and not all((args.dayzmake,args.output,args.timeout>0)):
        parser.error("A native run requires --dayzmake, a fresh --output and a positive timeout")
    try:
        raise SystemExit(execute(args))
    except (BuildError,KeyError,TypeError,OSError,ValueError,subprocess.SubprocessError) as error:
        parser.exit(2,f"Berlin district vehicle probe: {error}\n")


if __name__=="__main__":
    main()
