#!/usr/bin/env python3
"""Verify complete, sealed waypoint vehicle telemetry without inferring success from a status."""
import argparse
from itertools import product
from math import acos, cos, dist, isfinite
from pathlib import Path
import re

from shapely.geometry import LineString, MultiPoint, Point

from stage_probe import TAG, require, read_json, file_sha256, BuildError, PROBE_PBO, MISSION


NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
VECTOR = rf"[<\[(]?\s*({NUMBER})[, ]+\s*({NUMBER})[, ]+\s*({NUMBER})\s*[>\])]?"
BOOL = r"(true|false|1|0)"
GROUND = re.compile(rf"GROUND id=(\w+) i=(\d+) y=({NUMBER})")
IGNITION = re.compile(rf"IGNITION id=(\w+) requirements=(\d+) fuel=({NUMBER}) battery={BOOL} igniter={BOOL}", re.I)
START = re.compile(rf"START id=(\w+) hook=(\d+) wheels=(\d+) rpm=({NUMBER}) idle=({NUMBER})")
TICK = re.compile(
    rf"TICK id=(\w+) i=(\d+) station=({NUMBER}) wheels=(\d+) right={VECTOR} up={VECTOR} "
    rf"forward={VECTOR} position={VECTOR} hook=(\d+) speed=({NUMBER}) gear=(-?\d+) throttle=({NUMBER}) "
    rf"rpm=({NUMBER}) idle=({NUMBER}) brake=({NUMBER}) handbrake=({NUMBER}) steer=({NUMBER}) "
    rf"frontL=({NUMBER}) frontR=({NUMBER})")
WHEEL = re.compile(rf"WHEEL id=(\w+) i=(\d+) n=(\d+) xyz={VECTOR} terrain=({NUMBER})")
RESULT = re.compile(r"RESULT id=(\w+) outcome=(REPORTED_TRAVERSED|HELD_[A-Z_]+)")
PROBE_NOSE_SAFE_TOLERANCE_M = .006
WHEEL_HORIZONTAL_TOLERANCE_M = .005


def clamp(value, lower, upper):
    return min(max(value, lower), upper)


def finite_float(value):
    out = float(value)
    require(isfinite(out), "Nonfinite native position or telemetry")
    return out


def vector(values):
    return tuple(map(finite_float, values))


def dot(first, last):
    return sum(a * b for a,b in zip(first,last,strict=True))


def cross(first,last):
    a,b,c=first
    x,y,z=last
    return b*z-c*y, c*x-a*z, a*y-b*x


def parse_tick(groups):
    tag,index,station,wheels,*rest=groups
    basis = tuple(vector(rest[i:i+3]) for i in (0,3,6))
    position = vector(rest[9:12])
    hook,speed,gear,throttle,rpm,idle,brake,handbrake,steer,left,right = map(finite_float,rest[12:])
    require(all(abs(dot(axis,axis)-1.) <= .025 for axis in basis)
            and all(abs(dot(basis[a],basis[b])) <= .025 for a,b in ((0,1),(0,2),(1,2)))
            and dot(cross(basis[0],basis[1]),basis[2]) >= .975,
            "The native vehicle transform is not an orthonormal right-handed basis")
    return {"id":tag,"tick":int(index),"station":finite_float(station),"wheelCount":int(wheels),
            "basis":basis,"position":position,"hook":int(hook),"speed":speed,"gear":int(gear),
            "throttle":throttle,"rpm":rpm,"idle":idle,"brake":brake,"handbrake":handbrake,
            "steer":steer,"left":left,"right":right,"wheels":{}}


def body_points(row, body_bounds):
    pos,basis=row["position"],row["basis"]
    return [(pos[0]+sum(axis[0]*part for axis,part in zip(basis,corner,strict=True)),
             pos[2]+sum(axis[2]*part for axis,part in zip(basis,corner,strict=True)))
            for corner in product(*zip(*body_bounds,strict=True))]


def axis_height(route, station):
    for a,b in zip(route,route[1:]):
        if a["station"]-.0001<=station<=b["station"]+.0001:
            t=clamp((station-a["station"])/(b["station"]-a["station"]),0.,1.)
            return a["xyz"][1]+t*(b["xyz"][1]-a["xyz"][1])
    raise BuildError(f"Native trace projects beyond the signed route at {station}m")


def evaluate(leg, case, verified_stations, stock):
    path=leg["path"]
    axis=LineString([(p["xyz"][0],p["xyz"][2]) for p in path])
    stages={item["role"]:item["stationM"] for item in verified_stations}
    require(stages=={"core_entry":18.,"core_mid":82.5,"core_exit":147.},
            "Unexpected native ingress, core or egress controls")
    require(len(case["ground"])==len(path),f"Incomplete native terrain measurements: {leg['id']}")
    terrain_error=max(abs(point["xyz"][1]-measured) for point,measured in zip(path,case["ground"],strict=True))
    clearance=[]; powered=[]; stop=[]; recorded={}; failures=[]
    if terrain_error>.086:
        failures.append("terrain_support_changed")
    bounds=stock["measuredGeometryBoundsXYZ"]
    pad=stock["horizontalAndVerticalPaddingM"]
    body=([x-pad for x in bounds[0]],[x+pad for x in bounds[1]])
    longitudinal_bound=max(dist((0.,0.,0.),corner) for corner in product(*zip(*body,strict=True)))
    route=axis.buffer(1.65+PROBE_NOSE_SAFE_TOLERANCE_M)
    wheel_guard=axis.buffer(1.65+WHEEL_HORIZONTAL_TOLERANCE_M)
    previous=None
    expanded_area_max=0.
    ignition=case["ignition"]
    startup=case["start"]
    if case["outcome"]=="REPORTED_TRAVERSED" and not (
        ignition and ignition[0]==0 and 0.<ignition[1]<=1. and ignition[2] and ignition[3]
        and startup and startup[0]>=20 and startup[1]==4 and abs(startup[2]-startup[3])<=120
    ):
        failures.append("missing_verified_stock_ignition_or_settle")
    wheels_observed=0
    progress=[]
    for row in case["ticks"]:
        local=Point(row["position"][0],row["position"][2])
        station=axis.project(local)
        progress.append(station)
        if abs(row["station"]-station)>.11 or row["speed"]>24 or row["speed"]<0 or abs(row["steer"])>.3205:
            failures.append("native_station_speed_or_steering_outside_guard")
        points=body_points(row,body)
        clearance.append(route.covers(MultiPoint(points).convex_hull))
        if previous is not None:
            move=dist((previous["position"][0],previous["position"][2]),(row["position"][0],row["position"][2]))
            if move>.85 or station<progress[-2]-.30 or row["hook"]<previous["hook"]:
                failures.append("unsupported_gap_or_backtracking_in_observed_route")
            trace=sum(dot(first,last) for first,last in zip(previous["basis"],row["basis"],strict=True))
            angle=acos(clamp((trace-1.)/2.,-1.,1.))
            # Include the chord-to-arc sagitta of the physical body for the sampled rotation.
            rotation_padding=longitudinal_bound*(1.-cos(angle/2.))
            envelope=MultiPoint(points+body_points(previous,body)).convex_hull
            if rotation_padding>0:
                envelope=envelope.buffer(rotation_padding)
            outside=envelope.difference(route).area
            expanded_area_max=max(expanded_area_max,outside)
            if outside>1e-6:
                failures.append("sampled_swept_stock_body_left_the_verified_corridor")
        if row["wheelCount"]!=len(row["wheels"]) or any(value not in range(4) for value in row["wheels"]):
            failures.append("incomplete_or_invalid_native_wheel_telemetry")
        for point,terrain in row["wheels"].values():
            if not wheel_guard.covers(Point(point[0],point[2])) or abs(point[1]-terrain)>.20:
                failures.append("wheel_contact_outside_the_surveyed_terrain_corridor")
        supported=row["wheelCount"]>=3
        wheels_observed+=int(supported)
        if supported and row["gear"]==2 and row["throttle"]>=.12 and row["rpm"]>=row["idle"]+300 \
                and row["brake"]<.1 and row["handbrake"]<.1 and row["speed"]>=2 \
                and min(abs(row["left"]),abs(row["right"]))>.25:
            powered.append(station)
        for marker,wanted in stages.items():
            if marker not in recorded and station>=wanted:
                if supported and row["speed"]>=1. and clearance[-1] and station<=wanted+.85:
                    recorded[marker]={"stationM":station,"ticks":row["tick"],"nativeWheelContacts":row["wheelCount"]}
                else:
                    failures.append("missing_supported_ordered_waypoint_crossing")
        if supported and row["brake"]>=.70 and row["handbrake"]<.10 and row["throttle"]<=.03 \
                and row["speed"]<=.6 and leg["stop"]-.85<=station<=leg["stop"]+.50:
            stop.append(row["tick"])
        previous=row
    count=len(case["ticks"])
    if not clearance or not all(clearance):
        failures.append("stock_collision_body_left_verified_corridor")
    if startup is None or count<40 or case["ticks"][-1]["hook"]-startup[0]<100:
        failures.append("insufficient_independent_native_input_observations")
    if not progress or not leg["start"]-.85<=progress[0]<=leg["start"]+.85 or set(recorded)!=stages.keys():
        failures.append("incomplete_ingress_core_and_egress_progress")
    if count==0 or wheels_observed/count<.80:
        failures.append("insufficient_sustained_native_wheel_support")
    powered_span=max(powered)-min(powered) if powered else 0.
    if len(powered)<8 or powered_span<12.:
        failures.append("insufficient_physical_first_gear_progress")
    if count<5 or stop[-5:]!=list(range(count-4,count+1)):
        failures.append("missing_five_terminal_service_brake_samples")
    return {"id":leg["id"],"missionOutcome":case["outcome"],"nativeTerrainMaxErrorM":terrain_error,
            "nativeInputAndMotionSamples":count,"supportedSamples":wheels_observed,
            "poweredSamples":len(powered),"measuredPoweredSpanM":powered_span,
            "maxSampledSweptEnvelopeOutsideAreaM2":expanded_area_max,
            "orderedNativeWaypointControls":recorded,"maxNativeProgressM":max(progress,default=0.),
            "failures":sorted(set(failures)), "passed":case["outcome"]=="REPORTED_TRAVERSED" and not failures}


def results(lines, stage, plan):
    require(lines and lines[0]=="HEADER terrain="+stage["terrainArchiveSha256"]
            and lines[-1]=="PROBE_DONE", "No complete native run for the bound terrain")
    lanes=plan["legs"]
    require(len(lanes)==4 and len({leg["id"] for leg in lanes})==4, "Expected four ordered bound directions")
    cases=[]
    case={"ground":[],"ignition":None,"start":None,"ticks":[]}
    for line in lines[1:-1]:
        require(len(cases)<len(lanes),"Unexpected native telemetry after the final leg")
        leg=lanes[len(cases)]
        if match:=GROUND.fullmatch(line):
            identity,index,height=match.groups()
            require(identity==leg["id"] and not case["ignition"] and int(index)==len(case["ground"]),
                    "Unexpected, duplicate or out of order terrain control")
            case["ground"].append(finite_float(height))
        elif match:=IGNITION.fullmatch(line):
            identity,requirement,fuel,battery,igniter=match.groups()
            require(identity==leg["id"] and case["ignition"] is None and not case["ticks"],"Repeated or misbound ignition")
            case["ignition"]=(int(requirement),finite_float(fuel),battery.lower() in ("1","true"),igniter.lower() in ("1","true"))
        elif match:=START.fullmatch(line):
            identity,hook,wheels,rpm,idle=match.groups()
            require(identity==leg["id"] and case["ignition"] and case["start"] is None and not case["ticks"],"Repeated or misbound start")
            case["start"]=(int(hook),int(wheels),finite_float(rpm),finite_float(idle))
        elif match:=TICK.fullmatch(line):
            tick=parse_tick(match.groups())
            require(case["start"] and tick["id"]==leg["id"] and tick["tick"]==len(case["ticks"])+1,
                    "Unexpected, repeated or out of order vehicle state")
            case["ticks"].append(tick)
        elif match:=WHEEL.fullmatch(line):
            identity,index,wheel,*coords=match.groups()
            wheel=int(wheel)
            require(case["ticks"] and identity==leg["id"] and int(index)==len(case["ticks"])
                    and wheel not in case["ticks"][-1]["wheels"],"Unexpected, repeated or misbound wheel contact")
            case["ticks"][-1]["wheels"][wheel]=(vector(coords[:3]),finite_float(coords[3]))
        elif match:=RESULT.fullmatch(line):
            identity,outcome=match.groups()
            require(identity==leg["id"],"Result belongs to another route")
            case["outcome"]=outcome
            cases.append(evaluate(leg,case,stage["verificationStations"][identity],stage["stockCar"]))
            case={"ground":[],"ignition":None,"start":None,"ticks":[]}
        else:
            raise BuildError(f"Unrecognized native waypoint telemetry: {line[:160]}")
    require(len(cases)==len(lanes),"Missing final native leg result")
    return {"nativeLegs":cases,"allFourNativeDirectionsVerified":all(case["passed"] for case in cases)}


def verify(args):
    stage_file=args.stage/"stage-proof.json"
    stage=read_json(stage_file)
    runtime=read_json(args.run/"launch.json")
    result=read_json(args.run/"result.json")
    console=args.run/"engine.log"
    plan=read_json(args.stage/"mpmissions"/MISSION/"drive-controls.json")
    require(runtime["format"]=="riffy-berlin-district-waypoint-drive-launch-1"
            and runtime["stageSha256"]==file_sha256(stage_file)
            and runtime["packageProofSha256"]==stage["packageProofSha256"]
            and runtime["wholeStageFilesSha256"]==stage["stageFileSha256"]
            and runtime["networkIsolated"] is True
            and result["outcome"]=="probe_reported_done"
            and result["launchSha256"]==file_sha256(args.run/"launch.json")
            and result["logSha256"]["engine.log"]==file_sha256(console),"Unsealed or different native waypoint run")
    report=results([line.split(TAG,1)[1].strip() for line in console.read_text(errors="replace").splitlines() if TAG in line],
                   stage,plan)
    from stage_probe import write_json
    write_json(args.output,{"format":"riffy-berlin-district-waypoint-native-verification-1",
                            "engineLogSha256":result["logSha256"]["engine.log"],"launchSha256":result["launchSha256"],
                            "packageProofSha256":stage["packageProofSha256"],"releaseApproval":False,**report})
    return 0 if report["allFourNativeDirectionsVerified"] else 1


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("stage","run","output"):
        parser.add_argument("--"+name,type=lambda path: Path(path).resolve(),required=True)
    try:
        raise SystemExit(verify(parser.parse_args()))
    except (BuildError,KeyError,TypeError,OSError,ValueError) as error:
        parser.exit(2,f"Berlin district vehicle verification: {error}\n")


if __name__=="__main__":
    main()
