#!/usr/bin/env python3
"""Replay an editable road placement using the newly verified native model centres."""

import argparse
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from append_verified_roads import ROAD_PREFIX, verify_append
from package_catalog import BuildError, read_json, require_new, write_json
from stage_reviewed_city_world import require, sha
from stage_wannsee_water_world import WORLD


def verify(base, draft, authored, build, native_proof, importer, output):
    require_new(output)
    source_world = base / WORLD
    prepared_world = draft / "berlinfull.wrp"
    stage_file = base / "stage-proof.json"
    draft_file = draft / "proof.json"
    authored_file = authored / "mlod" / "manifest.json"
    compile_manifest = build / "src" / "manifest.json"
    stage, proposed, source, native = map(read_json, (stage_file, draft_file, authored_file, native_proof))
    require(proposed["format"] == "berlin-measured-road-source-world-1" and proposed["baseStageSha256"] == sha(stage_file)
            and proposed["baseEditableWrpSha256"] == stage["editableWrpSha256"] == sha(source_world)
            and proposed["editableWrpSha256"] == sha(prepared_world)
            and proposed["roadSourceManifestSha256"] == sha(authored_file)
            and native["format"] == "berlin-street-native-odol-1"
            and native["status"] == "verified_exact_native_road_models" and native["world"] == "berlinfull"
            and native["terrainSha256"] == source["terrainSha256"]
            and native["sourceManifestSha256"] == sha(compile_manifest)
            and native["compilerInputsSha256"] == sha(build / "inputs.sha256")
            and native["compilerOutputsSha256"] == sha(build / "output.sha256")
            and native["windowsCompilerExit"] == 0 and native["protonExit"] in (0, 247),
            "The reviewed world and the complete native Roadway receipts must agree")
    if native["protonExit"] == 247:
        marks = list(build.glob("binarize-native.*"))
        require(len(marks) == 1 and marks[0].read_bytes() == b"0\r\n"
                and native["nativeCompletion"]["nativeCompletionMarkerSha256"] == sha(marks[0]),
                "A recovered native road build needs its original Windows completion marker")
    original_rows = {row["model"]: row for row in source["tiles"]}
    observed = sorted(native["models"], key=lambda row: row["model"])
    require(len(observed) == native["verifiedModelCount"] == len(original_rows) == len(source["tiles"])
            and {row["model"] for row in observed} == original_rows.keys() == set(proposed["roadPaths"]),
            "The compiled road model set differs from the editable placement")
    with TemporaryDirectory(prefix="measured-road-native-replay-", dir=output.parent) as temp:
        scratch = Path(temp)
        root = scratch / "assets"
        paths = root / ROAD_PREFIX
        paths.mkdir(parents=True)
        for row in observed:
            model = row["model"]
            authored_row = original_rows[model]
            require(model == f"{ROAD_PREFIX}/{authored_row['name']}.p3d"
                    and row["dayzXYZ"] == authored_row["dayzXYZ"]
                    and row["modelCenter"] == proposed["expectedNativeModelCentreXYZ"]
                    and row["roadwayFaces"] == row["resolution0Faces"] == authored_row["triangles"]
                    and row["geometryFaces"] == 0 and row["mlodSha256"] == authored_row["sha256"],
                    f"The compiled road origin or collision differs from authored source: {model}")
            filename = Path(model).name
            native_file = build / "output" / filename
            require(sha(native_file) == row["odolSha256"], f"Changed native model: {model}")
            copyfile(native_file, paths / filename)
        placements = scratch / "placements.tsv"
        copyfile(authored / "mlod" / "placements.tsv", placements)
        plan = scratch / "plan.json"
        write_json(plan, {"version": 1, "source_wrp_sha256": stage["editableWrpSha256"],
                          "placements": [placements.name], "remove_ids": []})
        replay = scratch / "berlinfull.wrp"
        subprocess.run([importer, "compose", source_world, plan, root, replay], check=True)
        require(sha(replay) == proposed["editableWrpSha256"], "Native ODOL placement did not reproduce the editable WRP")
        verify_append(source_world, replay, [(row, None) for row in observed], stage["editableObjectCount"])
        write_json(output, {
            "format": "berlin-measured-road-native-placement-replay-1", "draftProofSha256": sha(draft_file),
            "nativeRoadProofSha256": sha(native_proof), "editableWrpSha256": proposed["editableWrpSha256"],
            "compiledRoadModelHashes": {row["model"]: row["odolSha256"] for row in observed},
            "preservedObjectCountExact": stage["editableObjectCount"], "nativePlacementReplayByteIdentical": True,
            "vehicleRuntimeVerified": False,
        })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "draft", "authored", "build", "native-proof", "importer", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    args = parser.parse_args()
    try:
        verify(args.base, args.draft, args.authored, args.build, args.native_proof, args.importer, args.output)
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Cannot replay the native Roadway placement: {error}\n")
    print(args.output)


if __name__ == "__main__":
    main()
