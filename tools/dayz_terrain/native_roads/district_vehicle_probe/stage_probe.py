#!/usr/bin/env python3
"""Stage an isolated waypoint mission and server-only Sarka input addon. No game launch."""
import argparse
from hashlib import sha256
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "native_build"))
from package_catalog import BuildError, TERRAIN, command, file_sha256, pbo_members, pbo_prefix, read_json, require_new, write_json

ROOT = Path(__file__).resolve().parent
MOD = "@RiffyDistrictVehicleProbe"
PROBE_PBO = f"{MOD}/addons/riffy_district_vehicle_probe.pbo"
MISSION = "berlinDistrictVehicleProbe.berlinfull"
TAG = "[Berlin District Drive] "
PLAN_SHA = "d2ace777c61e13cf6b568d2747fc72e8a61c648f867dada333558c6cc1c3aa2d"
STOCK_ODOL_SHA = "582bbce9431e1614e3ab8e6d0e847c8565c3b85d0054ba846bad2ce0fb8c4436"
STOCK_MEMBER = "hatchback_02/hatchback_02.p3d"
DISTRICTS = {"Pankow": "pankow", "Neukölln": "neukoelln"}
MARKERS = {
    "forward": ((18., "core_entry"), (82.5, "core_mid"), (147., "core_exit")),
    "reverse": ((18., "core_entry"), (82.5, "core_mid"), (147., "core_exit")),
}
STOCK_CONFIG = r'''
class CfgPatches
{
    class Riffy_DistrictVehicleProbe
    {
        units[] = {};
        weapons[] = {};
        requiredVersion = 0.1;
        requiredAddons[] = {"DZ_Data", "DZ_Scripts", "DZ_Vehicles_Wheeled"};
    };
};
class CfgMods
{
    class Riffy_DistrictVehicleProbe
    {
        dir = "riffy_district_vehicle_probe";
        name = "Riffy private district vehicle probe";
        type = "mod";
        dependencies[] = {"World"};
        class defs
        {
            class worldScriptModule
            {
                value = "";
                files[] = {"riffy_district_vehicle_probe/scripts/4_world"};
            };
        };
    };
};
'''


def require(ok, message):
    if not ok:
        raise BuildError(message)


def pbo_member(archive, member, prefix):
    with archive.open("rb") as stream:
        require(pbo_prefix(stream) == prefix, f"Unexpected PBO namespace: {archive.name}")
        members = list(pbo_members(stream))
        offset = stream.tell()
        size = archive.stat().st_size
        for stored, method, count in members:
            require(0 <= count and offset + count <= size, f"Invalid member offset: {archive.name}")
            if stored.lower().replace("\\", "/") == member:
                require(method == 0 and 0 < count <= 2_000_000, f"Cannot read bounded stored member: {member}")
                stream.seek(offset)
                data = stream.read(count)
                require(len(data) == count, f"Truncated member: {member}")
                return data
            offset += count
    raise BuildError(f"Missing member: {member}")


def stock_model(server):
    archive = server / "addons/vehicles_wheeled.pbo"
    asset = pbo_member(archive, STOCK_MEMBER, "dz/vehicles/wheeled")
    require(asset[:4] == b"ODOL" and sha256(asset).hexdigest() == STOCK_ODOL_SHA,
            "The installed stock Sarka model no longer matches the measured native Geometry")
    return {"class": "Hatchback_02", "member": STOCK_MEMBER, "nativeOdolSha256": STOCK_ODOL_SHA,
            # True native Geometry bounds measured from this asset, rounded outward.
            "measuredGeometryBoundsXYZ": [[-.868234, .164037, -2.098787], [.868234, 1.544796, 1.918481]],
            "horizontalAndVerticalPaddingM": .025}


def point_at(points, station):
    for first, last in zip(points, points[1:]):
        if first["stationM"] <= station <= last["stationM"]:
            t = (station - first["stationM"]) / (last["stationM"] - first["stationM"])
            return [a + (b-a)*t for a,b in zip(first["expectedTerrainDayzXYZ"],
                                             last["expectedTerrainDayzXYZ"], strict=True)]
    raise BuildError(f"No source waypoint interval at {station}m")


def prepare_legs(plan):
    require(len(plan["cases"]) == 2 and {case["district"] for case in plan["cases"]} == DISTRICTS.keys(),
            "Expected both preserved official district routes")
    legs, stations = [], {}
    for case in plan["cases"]:
        require(case["factoryStockVehicle"] == "Hatchback_02" and case["support"] == "native_terrain"
                and case["verifiedVehicleCorridorHalfWidthM"] == 1.65 and case["completeRouteLengthM"] == 165.,
                "Unexpected verified stock vehicle route")
        forward, reverse = case["forwardWaypoints"], case["reverseWaypoints"]
        require([point["expectedTerrainDayzXYZ"] for point in forward]
                == [point["expectedTerrainDayzXYZ"] for point in reversed(reverse)], "Reverse ground controls changed")
        for direction, path in (("forward", forward), ("reverse", reverse)):
            require(30 <= len(path) <= 400 and path[0]["stationM"] == 0 and path[-1]["stationM"] == 165
                    and all(first["stationM"] < last["stationM"] for first,last in zip(path,path[1:])),
                    "Route chainage is not a continuous ordered leg")
            tag = DISTRICTS[case["district"]] + "_" + direction
            # Reserve enough measured end corridor for the 2.10 m stock body overhang.
            begin, stop = 2.5, 162.5
            legs.append({"id": tag, "path": [{"station": row["stationM"], "xyz": row["expectedTerrainDayzXYZ"]}
                                              for row in path],
                         "spawn": point_at(path, begin), "start": begin, "stop": stop, "centreGuard": .75})
            stations[tag] = [{"stationM": distance, "role": label, "expectedTerrainDayzXYZ": point_at(path, distance)}
                             for distance,label in MARKERS[direction]]
    return legs, stations


def stage(args):
    require_new(args.output)
    plan = read_json(args.binding)
    recipe = plan["verifiedSignedRuntime"]
    proof_file = args.package / "package-proof.json"
    package = read_json(proof_file)
    require(file_sha256(args.binding) == PLAN_SHA and plan["requiresWaypointAwareObserver"] is True
            and plan["nativeGameRun"] is False and plan["nativeDrivePassed"] is False
            and file_sha256(proof_file) == recipe["packageProofSha256"]
            and package["nativeObjectCount"] == recipe["worldObjectCount"] == 306097
            and package["archives_sha256"][TERRAIN] == recipe["terrainArchiveSha256"]
            and package["wrp_sha256"] == recipe["compiledWrpSha256"]
            and recipe["terrainArchiveSignatureVerified"] is True
            and package["archives_sha256"] == {TERRAIN:recipe["terrainArchiveSha256"],
                                               **recipe["expectedModelArchivesSha256"]},
            "Waypoint stage requires the exact sealed 306097 package binding")
    archive = args.package / "release/@BerlinFull/addons" / TERRAIN
    require(file_sha256(archive) == recipe["terrainArchiveSha256"], "Mounted terrain has changed after binding")
    car = stock_model(args.server)
    legs, stations = prepare_legs(plan)
    with TemporaryDirectory(prefix="district-vehicle-probe-", dir=args.output.parent) as temp:
        ready = Path(temp, "ready")
        ready.mkdir()
        mission = ready / "mpmissions" / MISSION
        mission.mkdir(parents=True)
        controller = ROOT / "RiffyDistrictVehicleInput.c"
        template = ROOT / "BerlinDistrictVehicleMission.c"
        text = template.read_text()
        placeholder = "__RIFFY_BOUND_TERRAIN_SHA256__"
        require(text.count(placeholder) == 1, "Mission terrain binding marker changed")
        (mission / "init.c").write_text(text.replace(placeholder, recipe["terrainArchiveSha256"]))
        write_json(mission / "drive-controls.json", {"format": "riffy-berlin-district-waypoint-engine-input-1", "legs": legs})
        module = Path(temp, "riffy_district_vehicle_probe")
        (module / "scripts/4_world").mkdir(parents=True)
        script = module / "scripts/4_world/RiffyDistrictVehicleInput.c"
        shutil.copyfile(controller, script)
        config = Path(temp, "config.cpp")
        config.write_text(STOCK_CONFIG)
        command(args.dayzmake, "rapify", config, module / "config.bin")
        companion = ready / PROBE_PBO
        companion.parent.mkdir(parents=True)
        command(args.dayzmake, "pack", "-e", "prefix=riffy_district_vehicle_probe", module, companion)
        member = "scripts/4_world/riffydistrictvehicleinput.c"
        require(pbo_member(companion, member, "riffy_district_vehicle_probe") == controller.read_bytes()
                and pbo_member(companion, "config.bin", "riffy_district_vehicle_probe") == (module/"config.bin").read_bytes(),
                "The vehicle addon does not contain the exact staged Enforce and config bytes")
        with companion.open("rb") as stream:
            pbo_prefix(stream)
            require({name.lower().replace("\\","/") for name,_,_ in pbo_members(stream)} == {"config.bin",member},
                    "Unexpected addon content")
        write_json(ready / "stage-proof.json", {
            "format": "riffy-berlin-306097-district-waypoint-vehicle-stage-1", "mission": MISSION,
            "roadControlsBindingSha256": file_sha256(args.binding), "packageProofSha256": recipe["packageProofSha256"],
            "terrainArchiveSha256": recipe["terrainArchiveSha256"], "compiledWrpSha256": recipe["compiledWrpSha256"],
            "expectedModelArchivesSha256": recipe["expectedModelArchivesSha256"], "stockCar": car,
            "stockDayzServerSha256": file_sha256(args.server/"DayZServer"),
            "sourceAddonControllerSha256": file_sha256(controller), "sourceMissionTemplateSha256": file_sha256(template),
            "stageFileSha256": {file.relative_to(ready).as_posix():file_sha256(file)
                                for file in (mission/"init.c",mission/"drive-controls.json",companion)},
            "verificationStations": stations, "nativeGameRun": False, "nativeDrivePassed": False, "releaseApproval": False,
        })
        require_new(args.output)
        ready.rename(args.output)
    print(args.output/"stage-proof.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("binding","package","server","dayzmake","output"):
        parser.add_argument("--"+name,type=lambda path: Path(path).resolve(),required=True)
    try:
        stage(parser.parse_args())
    except (BuildError, KeyError, TypeError, OSError, ValueError) as error:
        parser.exit(2, f"Berlin district vehicle stage: {error}\n")


if __name__=="__main__":
    main()
