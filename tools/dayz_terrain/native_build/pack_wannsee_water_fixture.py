#!/usr/bin/env python3
"""Package the verified Wannsee pond models as a signed diagnostic tile."""

import argparse
import csv
import json
import os
from pathlib import Path
import re
from shutil import copyfile
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

from package_catalog import (
    BuildError, checked_file, checked_signing_keys, command, file_sha256,
    inventory, members_file, read_json, require_new, verify_archive, write_json,
)


ARCHIVE = "berlin_water_wannsee_adjacent.pbo"
PREFIX = "riffy/berlinfull/models/water/wannsee_adjacent"
PACKAGE = {"archive": ARCHIVE, "prefix": PREFIX, "source": "water/wannsee_adjacent"}
MODEL = re.compile(r"berlin_water_wannsee_adjacent_[0-9]{4}_[0-9]{4}\.p3d")
PATCH = "Riffy_Berlin_Water_WannseeAdjacent"
CONFIG = f"""class CfgPatches {{
    class {PATCH} {{
        units[] = {{}};
        weapons[] = {{}};
        requiredVersion = 0.1;
        requiredAddons[] = {{"DZ_Water"}};
    }};
}};
"""


def require(condition, message):
    if not condition:
        raise BuildError(message)


def sha(path):
    return file_sha256(checked_file(path))


def verified_models(build, verifier, audit_path, world_proof):
    world = read_json(world_proof)
    audit = read_json(audit_path)
    require(world["format"] == "berlin-wannsee-cohort-world-1"
            and world["nativeWaterAuditSha256"] == sha(audit_path)
            and world["nativeWorldBuildAndWaterAcceptancePending"] is True
            and world["terrainMaterialsAndExistingObjectsByteIdentical"] is True
            and audit["format"] == "berlin-water-native-odol-1"
            and audit["windowsCompilerExit"] == audit["protonExit"] == 0
            and audit["geometryClass"] == "pond"
            and audit["nativeWaterAcceptancePending"] is True
            and (audit["renderTexture"], audit["renderMaterial"], audit["roadwayTexture"]) == (
                "dz/data/data/normalmap1_dxt5.paa", "dz/water/ponds/data/water_lake.rvmat",
                "dz/surfaces/data/roadway/water_ext.paa"),
            "Expected the exact Wannsee candidate and its native water audit")
    live = json.loads(subprocess.check_output([checked_file(verifier), build]))
    require(live == audit, "Native model verification no longer reproduces the pinned audit")
    files = {}
    for row in audit["models"]:
        name = Path(row["model"]).name
        path = build / "output" / name
        require(MODEL.fullmatch(name) and row["model"] == f"{PREFIX}/{name}"
                and name not in files and row["modelCenter"] == [0, 0, 0]
                and row["memoryPointCount"] == 4
                and row["roadwayDirectedFaceCount"] == row["renderDirectedFaceCount"] > 0
                and row["nativeSha256"] == sha(path),
                f"Wrong, duplicate or changed native water model: {name}")
        files[name] = (path, row["nativeSha256"])
    placed = [row["model"] for row in world["newObjects"].values()]
    custom = [path for path in placed if path.startswith(PREFIX + "/")]
    require(len(files) == len(custom) == audit["verifiedModels"] == 13
            and sorted(custom) == sorted(f"{PREFIX}/{name}" for name in files)
            and len(placed) == 37 and placed.count("dz/water/ponds/lake_50x50.p3d") == 24
            and {path.name for path in (build / "output").iterdir()} == set(files),
            "The native, world placement or compiler output cohort differs")
    return files, world


def pack_fixture(args):
    target = args.output.parent.resolve(strict=True) / args.output.name
    require_new(target)
    files, world = verified_models(args.build.resolve(strict=True), args.verifier,
                                  args.native_audit, args.world_proof)
    try:
        checked_signing_keys(args.private_key, args.public_key)
    except (BuildError, OSError):
        raise BuildError("Invalid fixture signing key pair") from None

    with TemporaryDirectory(prefix=".wannsee-water-", dir=target.parent) as temp:
        temporary = Path(temp)
        output = temporary / "fixture"
        compiled = temporary / "compiled"
        output.mkdir()
        compiled.mkdir()
        members = {}
        for name, (path, digest) in sorted(files.items()):
            model = compiled / name
            copyfile(path, model)
            require(sha(model) == digest, f"Model changed while copying for packaging: {name}")
            members[name] = (digest, model.stat().st_size)
        source = output / "config.cpp"
        source.write_text(CONFIG, encoding="utf-8", newline="\n")
        config = compiled / "config.bin"
        command(args.dayzmake, "rapify", source, config)
        members[config.name] = (sha(config), config.stat().st_size)
        # Keep pack input timestamps deterministic across independent replays.
        for file in compiled.iterdir():
            os.utime(file, (0, 0))

        archive = output / ARCHIVE
        signature = archive.with_name(f"{ARCHIVE}.{args.public_key.stem}.bisign")
        command(args.dayzmake, "pack", "-e", "prefix=" + PREFIX.replace("/", "\\"), compiled, archive)
        with inventory(temporary / "members.sqlite") as index:
            index.executemany(
                "INSERT INTO files(archive,path,virtual,sha,size) VALUES(?,?,?,?,?)",
                [(ARCHIVE, name, f"{PREFIX}/{name}", checksum, size)
                 for name, (checksum, size) in sorted(members.items())],
            )
            verify_archive(args.dayzmake, archive, PACKAGE, index, temporary)
        if subprocess.run([args.dayzmake, "sign", args.private_key, archive, signature],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            raise BuildError("Fixture water archive signing failed")
        command(args.dayzmake, "verify", args.public_key, archive, signature)
        copyfile(args.public_key, output / args.public_key.name)
        member_path = members_file(output, ARCHIVE)
        with member_path.open("x", encoding="utf-8", newline="\n") as stream:
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerows((name, checksum, size) for name, (checksum, size) in sorted(members.items()))
        descriptor = output / "package.json"
        write_json(descriptor, {**PACKAGE, "files_sha256": sha(member_path)})
        write_json(output / "proof.json", {
            "format": "berlin-wannsee-signed-water-fixture-1", "diagnosticOnly": True,
            "releaseApproval": False, "nativeWaterAcceptancePending": True,
            "packageDescriptorSha256": sha(descriptor), "cfgPatches": PATCH,
            "configSourceSha256": sha(source), "configBinSha256": members[config.name][0],
            "archiveSha256": sha(archive), "signatureSha256": sha(signature),
            "signatureVerifiedWithFixtureKey": True, "publicKeySha256": sha(args.public_key),
            "verifiedPboMembers": len(members), "verifiedNativeWaterModels": len(files),
            "assetReferences": [f"{PREFIX}/{name}" for name in sorted(files)],
            "stockAssetsPackaged": False, "nativeWaterAuditSha256": sha(args.native_audit),
            "worldCandidateProofSha256": sha(args.world_proof),
            "terrainAuditSha256": world["terrainAuditSha256"],
            "candidateEditableWrpSha256": world["editableWrpSha256"],
        })
        require_new(target)
        output.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("build", "verifier", "native_audit", "world_proof", "output"):
        parser.add_argument(name, type=Path)
    for flag in ("dayzmake", "public-key", "private-key"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    try:
        pack_fixture(args)
    except (BuildError, KeyError, OSError, TypeError, ValueError, sqlite3.Error,
            subprocess.CalledProcessError) as error:
        parser.exit(1, f"Wannsee water fixture: {error}\n")
    print(args.output / "proof.json")


if __name__ == "__main__":
    main()
