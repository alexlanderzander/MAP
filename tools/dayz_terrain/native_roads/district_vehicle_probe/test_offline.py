#!/usr/bin/env python3
"""Exercise the native-drive evidence contract with synthetic traces. No engine is used."""
import argparse
from math import hypot
from pathlib import Path
import re

from stage_probe import MISSION, read_json, file_sha256, write_json
from verify_probe import results, BuildError


def position_at(path, station):
    for first, last in zip(path, path[1:]):
        if first["station"] - 1e-8 <= station <= last["station"] + 1e-8:
            fraction = (station-first["station"])/(last["station"]-first["station"])
            return [a+(b-a)*fraction for a,b in zip(first["xyz"],last["xyz"],strict=True)]
    raise AssertionError(station)


def encoded(point):
    return "<"+",".join(f"{value:.8f}" for value in point)+">"


def synthetic_lines(stage, plan):
    lines = ["HEADER terrain="+stage["terrainArchiveSha256"]]
    for leg in plan["legs"]:
        identifier=leg["id"]
        path=leg["path"]
        lines.extend(f"GROUND id={identifier} i={index} y={entry['xyz'][1]:.8f}"
                     for index,entry in enumerate(path))
        lines.append(f"IGNITION id={identifier} requirements=0 fuel=.95 battery=true igniter=true")
        lines.append(f"START id={identifier} hook=25 wheels=4 rpm=920 idle=920")
        latest=leg["stop"]
        start=leg["start"]
        stations=[start+.5*i for i in range(round(2*(latest-start))+1)] + [latest]*5
        for index,station in enumerate(stations,1):
            x,y,z=position_at(path,station)
            a=position_at(path,station-.25)
            b=position_at(path,station+.25)
            dx,dz=b[0]-a[0],b[2]-a[2]
            length=hypot(dx,dz)
            fx,fz=dx/length,dz/length
            right=(fz,0.,-fx)
            forward=(fx,0.,fz)
            hook=25+index*3
            stopped=index>len(stations)-5
            values="speed=.2 gear=2 throttle=0 rpm=910 idle=920 brake=.78" if stopped else                 "speed=12 gear=2 throttle=.32 rpm=2350 idle=920 brake=0"
            lines.append(f"TICK id={identifier} i={index} station={station:.8f} wheels=4 "
                         f"right={encoded(right)} up=<0,1,0> forward={encoded(forward)} "
                         f"position={encoded((x,y+.16,z))} hook={hook} {values} handbrake=0 steer=.03 "
                         f"frontL={'.1' if stopped else '3.2'} frontR={'.1' if stopped else '3.2'}")
            for wheel,(side,longitudinal) in enumerate(((-.70,1.05),(.70,1.05),(-.70,-1.05),(.70,-1.05))):
                point=(x+right[0]*side+fx*longitudinal,y,z+right[2]*side+fz*longitudinal)
                lines.append(f"WHEEL id={identifier} i={index} n={wheel} xyz={encoded(point)} terrain={y:.8f}")
        lines.append(f"RESULT id={identifier} outcome=REPORTED_TRAVERSED")
    return [*lines,"PROBE_DONE"]


def run(stage_dir, output):
    stage=read_json(stage_dir/"stage-proof.json")
    plan=read_json(stage_dir/"mpmissions"/MISSION/"drive-controls.json")
    trace=synthetic_lines(stage,plan)
    good=results(trace,stage,plan)
    assert good["allFourNativeDirectionsVerified"],good
    first_case=plan["legs"][0]["id"]
    hits=[]
    def tested_changed(label, mutated, cause=None):
        evaluated=results(mutated,stage,plan)
        assert not evaluated["allFourNativeDirectionsVerified"],label
        if cause:
            assert cause in evaluated["nativeLegs"][0]["failures"],evaluated
        hits.append(label)
    motion=re.compile(rf"^(TICK id={first_case} i=110 .*?position=<)([^>]+)(>.*)$")
    shifted=[]
    for line in trace:
        if found:=motion.fullmatch(line):
            x,y,z=map(float,found[2].split(','))
            line=found[1]+f"{x+1.98:.8f},{y:.8f},{z+1.98:.8f}"+found[3]
        shifted.append(line)
    tested_changed("stock_body_and_waypoint_deviation",shifted,"stock_collision_body_left_verified_corridor")

    wheel_prefix=f"WHEEL id={first_case} i=125 n=2 "
    tested_changed("missing_native_wheel_sample",[line for line in trace if not line.startswith(wheel_prefix)],
                   "incomplete_or_invalid_native_wheel_telemetry")

    powerless=[line.replace("throttle=.32 rpm=2350","throttle=0 rpm=920")
               if line.startswith(f"TICK id={first_case} ") else line for line in trace]
    tested_changed("coasted_or_mock_powerless_trace","\n".join(powerless).splitlines(),
                   "insufficient_physical_first_gear_progress")

    no_stop=[line.replace("brake=.78","brake=0") if line.startswith(f"TICK id={first_case} ") else line
             for line in trace]
    tested_changed("no_supported_terminal_brake",no_stop,"missing_five_terminal_service_brake_samples")

    wrong_terrain=[trace[0][:-64]+"0"*64,*trace[1:]]
    counts={}
    for label,untested in (("bad_terrain_binding",wrong_terrain),("truncated_reverse_route",trace[:-2]+trace[-1:])):
        try:
            results(untested,stage,plan)
        except BuildError:
            counts[label]="rejected"
        else:
            raise AssertionError(label)

    if output:
        write_json(output,{"format":"riffy-berlin-waypoint-probe-synthetic-checks-1",
                           "stagedProbeSha256":file_sha256(stage_dir/"stage-proof.json"),
                           "positiveSimulatedTraceVerified":True,"positiveDirections":len(good["nativeLegs"]),
                           "negativeSyntheticScenariosRejected":hits,"malformedRejected":counts,
                           "nativeGameRun":False,"nativePhysicalDriveEvidence":False})
    print(f"PASS: four synthetic waypoint legs, {len(hits)} failure scenarios and {len(counts)} malformed traces")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage",type=Path,required=True)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    run(args.stage,args.output)
