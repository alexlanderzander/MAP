#!/usr/bin/env python3
"""Combine the hash-bound Berlin doorway probe missions into one startup."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory


FORMAT = "riffy-berlin-signed-city-native-route-probe-1"
COMBINED_GROUP = "navrouteall"
CHECKSUM = re.compile(r"[0-9a-f]{64}")
IDENTIFIER = re.compile(r"[A-Za-z0-9_]+")
DECIMAL = rb"-?[0-9]+\.[0-9]{8}"
VECTOR = rb"Vector\(" + rb", ".join([DECIMAL] * 3) + rb"\)"
CALL_NAME = b"BerlinSignedPathProbe_Case("
CALL_START = b"    " + CALL_NAME
CALL = re.compile(
    re.escape(CALL_START) + rb'ai, filter, "([A-Za-z0-9_]+)", '
    + rb", ".join([VECTOR] * 3 + [rb"[0-9]+\.[0-9]{6}", VECTOR, VECTOR]) + rb"\);\n"
)
FILTER = b"    PGFilter filter = BerlinSignedPathProbe_Filter();\n"
DONE = b'    Print("[Berlin Signed Nav] result=PROBE_DONE");\n'
HEADER_MARKER = b"[Berlin Signed Nav] batch="


def require(condition, message):
    if not condition:
        raise ValueError(message)


def checksum(data):
    return sha256(data).hexdigest()


def open_exact(path, expected):
    require(CHECKSUM.fullmatch(expected) is not None, f"Invalid SHA-256 pin for {path.name}")
    contents = path.read_bytes()
    require(checksum(contents) == expected, f"SHA-256 mismatch for {path}")
    return contents


def unique_fields(pairs):
    values = dict(pairs)
    require(len(values) == len(pairs), "A source route plan JSON field is repeated")
    return values


def header(group, count, terrain, wrp):
    return (f'    Print("[Berlin Signed Nav] batch={group} cases={count} '
            f'base_terrain_pbo={terrain} wrp={wrp}");\n').encode("ascii")


def read_group(document, group, terrain, wrp):
    name = group["group"]
    lines = document.splitlines(keepends=True)
    positions = [number for number, line in enumerate(lines) if line.startswith(CALL_START)]
    expected_header = header(name, len(group["ids"]), terrain, wrp)
    require(bool(positions) and lines.count(expected_header) == 1 and document.count(HEADER_MARKER) == 1,
            f"Missing or extra case calls or header in {name}")
    first, after = positions[0], positions[-1] + 1
    marker = lines.index(expected_header)
    require(0 < first < after < marker and positions == list(range(first, after))
            and lines[first - 1] == FILTER and lines[after] == DONE and lines.count(DONE) == 1,
            f"The case calls in {name} must form the original run block")
    calls = lines[first:after]
    matches = [CALL.fullmatch(line) for line in calls]
    require(all(matches) and [match[1].decode("ascii") for match in matches] == group["ids"],
            f"The case calls in {name} differ from their ordered plan IDs")
    shared = b"".join(lines[:first]), b"".join(lines[after:marker]), b"".join(lines[marker + 1:])
    require(b"".join(shared).count(CALL_NAME) == 1,
            f"An unexpected case call or declaration appears outside the run block in {name}")
    return shared, calls


def stage(source, expected_plan, output):
    require(not output.exists() and not output.is_symlink() and not output.is_relative_to(source),
            "Write the combined probe to a new directory outside the source probes")
    contents = open_exact(source / "route-plan.json", expected_plan)
    plan = json.loads(contents, object_pairs_hook=unique_fields)
    require(plan["format"] == FORMAT and plan["releaseApproval"] is False
            and plan["engineRun"] is False and plan["navigationCaptureRun"] is False
            and "combinedProbe" not in plan, "Expected the original diagnostic route plan")
    terrain, wrp = plan["terrainPboSha256"], plan["compiledWrpSha256"]
    require(CHECKSUM.fullmatch(terrain) is not None and CHECKSUM.fullmatch(wrp) is not None
            and plan["signedArchiveDigests"]["berlinfull.pbo"] == terrain,
            "Inconsistent signed terrain and WRP pins")
    groups = plan["captureGroups"]
    group_names = [f"navroute{number:02}" for number in range(1, len(groups) + 1)]
    require(groups and plan["rangeCount"] == len(groups) and [group["group"] for group in groups] == group_names,
            "Expected all original numbered capture groups in plan order")
    case_ids = [case["id"] for case in plan["cases"]]
    case_count = len(case_ids)
    grouped_ids = [ident for group in groups for ident in group["ids"]]
    require(all(isinstance(group["ids"], list) and group["ids"] for group in groups)
            and all(IDENTIFIER.fullmatch(ident) is not None for ident in case_ids)
            and plan["signedEntranceCount"] == plan["testedRouteGeometryCount"] == case_count
            == len(set(case_ids)) == len(grouped_ids) == len(set(grouped_ids))
            and set(case_ids) == set(grouped_ids), "Capture groups must cover all distinct planned cases exactly")

    template = None
    all_calls = []
    for group in groups:
        name = group["group"]
        init = source / "mpmissions" / f"{name}.berlinfull" / "init.c"
        common, calls = read_group(open_exact(init, group["initSha256"]), group, terrain, wrp)
        require(template is None or common == template, f"The common mission code differs in {name}")
        template = common
        all_calls.extend(calls)
    prefix, middle, suffix = template
    mission = prefix + b"".join(all_calls) + middle + header(COMBINED_GROUP, case_count, terrain, wrp) + suffix
    combined = {
        "group": COMBINED_GROUP,
        "initSha256": checksum(mission),
        "groupOrder": group_names,
        "sourcePlanSha256": expected_plan,
    }
    with TemporaryDirectory(prefix=".berlin-combined-probe-", dir=output.parent) as temp:
        target = Path(temp) / "combined"
        init = target / "mpmissions" / f"{COMBINED_GROUP}.berlinfull" / "init.c"
        init.parent.mkdir(parents=True)
        init.write_bytes(mission)
        with (target / "route-plan.json").open("x", encoding="utf-8") as stream:
            json.dump(plan | {"combinedProbe": combined}, stream, indent=2, sort_keys=True, allow_nan=False)
            stream.write("\n")
        require(not output.exists() and not output.is_symlink(), "The combined probe output already exists")
        target.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="directory containing the original route plan and missions")
    parser.add_argument("output", type=Path, help="new directory for the combined route plan and mission")
    parser.add_argument("--source-plan-sha256", required=True, help="independent pin for the original route-plan.json")
    args = parser.parse_args()
    try:
        output = args.output.parent.resolve(strict=True) / args.output.name
        stage(args.source.resolve(strict=True), args.source_plan_sha256, output)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(1, f"Cannot stage the combined Berlin doorway probe: {error}\n")
    print(output / "route-plan.json")


if __name__ == "__main__":
    main()
