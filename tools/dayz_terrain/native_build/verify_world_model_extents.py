#!/usr/bin/env python3
"""Bind every model referenced by an editable Berlin world to pinned native bounds."""

import argparse
from collections import Counter
from hashlib import sha256
from math import isfinite
from mmap import ACCESS_READ, mmap
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs
from package_catalog import BuildError, checked_file, read_json, require_new, write_json
from stage_reviewed_city_world import RECEIPT, require, sha
from stage_wannsee_water_world import WORLD
from verify_city_wrp import canonical, objects, odol_header_bounds, prefix_end


FORMAT = "berlin-world-native-model-extents-1"
PROJECT = Path("project")


def pinned_models(pins):
    models = {}
    for path, digest in pins.items():
        if not path.is_relative_to(PROJECT) or path.suffix.casefold() != ".p3d":
            continue
        name = canonical(path.relative_to(PROJECT).as_posix())
        require(name not in models, f"Case-ambiguous compiler model path: {name}")
        models[name] = path, digest
    return models


def bound_asset(stage, relative, expected):
    path = stage / relative
    try:
        with checked_file(path).open("rb") as stream:
            header = stream.read(512)
            digest = sha256(header)
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except (BuildError, OSError):
        return None, "unreadable_pinned_model"
    if digest.hexdigest() != expected:
        return None, "changed_pinned_model_bytes"
    try:
        low, high, center = odol_header_bounds(header, relative)
        if any(lo > hi for lo, hi in zip(low, high, strict=True)):
            raise ValueError("inverted model bounds")
    except (ValueError, struct.error):
        return None, "unverified_odol_bounding_header"
    return {"bounds": (low, high, center), "sha256": expected,
            "compilerPath": relative.as_posix()}, None


def index_world(stage, target, *, package=None, reuse_atlas=None):
    require_new(target)
    require(not target.is_relative_to(stage), "Write the extent proof outside the compiler inputs")
    stage_proof = read_json(stage / "stage-proof.json")
    pins = compiler_inputs(stage)
    ledger_sha = sha(stage / "inputs.sha256")
    wrp = stage / WORLD
    wrp_sha = sha(wrp)
    require(stage_proof["releaseApproval"] is False
            and stage_proof["compilerInputCount"] == len(pins)
            and stage_proof["compilerInputLedgerSha256"] == ledger_sha
            and stage_proof["editableWrpSha256"] == pins.get(WORLD) == wrp_sha,
            "The reviewed editable world differs from the sealed compiler stage")
    if package is None:
        require(stage_proof["format"] == RECEIPT, "Supply the signed package for this compiler receipt")
    else:
        signed = read_json(package / "package-proof.json")
        require(signed["releaseApproval"] is False and signed["compilerStageProofSha256"] == sha(stage / "stage-proof.json")
                and signed["editableWrpSha256"] == wrp_sha and signed["nativeObjectCount"] == stage_proof["editableObjectCount"]
                and signed["physicalCheckOutput"], "The signed package does not match the reviewed editable world")
    baseline = {}
    if reuse_atlas is not None:
        atlas = read_json(reuse_atlas)
        require(atlas["globalModelBoundsComplete"] is True and not atlas["unresolvedModels"],
                "Only a complete native model atlas may supply reusable bounds")
        baseline = atlas["models"]
    with checked_file(wrp).open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as data:
        by_model = Counter(model for _, model, _, _ in objects(data, prefix_end(data)))
    require(sum(by_model.values()) == stage_proof["editableObjectCount"]
            and len(by_model) == stage_proof["nativeReferencesIncludingStock"],
            "The editable world model inventory differs from the reviewed placement proof")
    declarations = pinned_models(pins)
    models, unresolved, reused = {}, {}, 0
    # Read in compiler-path order so models in a shard stay together on disk.
    for name in sorted(by_model, key=lambda model: str(declarations[model][0]) if model in declarations else model):
        if name in declarations:
            relative, digest = declarations[name]
            old = baseline.get(name)
            if old and old["sha256"] == digest:
                bounds = old["bounds"]
                require(len(bounds) == 3 and all(len(row) == 3 and all(map(isfinite, row)) for row in bounds)
                        and all(lower <= upper for lower, upper in zip(bounds[0], bounds[1], strict=True)),
                        f"Invalid cached native model bounds: {name}")
                value, error = {"bounds": bounds, "sha256": digest, "compilerPath": relative.as_posix()}, None
                reused += 1
            else:
                value, error = bound_asset(stage, relative, digest)
        else:
            value, error = None, "no_pinned_compiler_model"
        count = by_model[name]
        if error is None:
            models[name] = {**value, "instances": count}
        else:
            unresolved[name] = {"reason": error, "instances": count}
    complete = not unresolved
    result = {
        "format": FORMAT, "diagnosticOnly": True, "releaseApproval": False,
        "editableWrpSha256": wrp_sha, "compilerStageProofSha256": sha(stage / "stage-proof.json"),
        "compilerInputLedgerSha256": ledger_sha,
        "signedPackageProofSha256": sha(package / "package-proof.json") if package else None,
        "reusedAtlasSha256": sha(reuse_atlas) if reuse_atlas else None,
        "globalModelBoundsComplete": complete,
        "counts": {"worldObjects": sum(by_model.values()), "referencedModels": len(by_model),
                   "verifiedModels": len(models), "unresolvedModels": len(unresolved),
                   "reusedByteIdenticalModels": reused,
                   "unresolvedWorldObjects": sum(row["instances"] for row in unresolved.values())},
        "models": models, "unresolvedModels": unresolved,
    }
    with TemporaryDirectory(prefix="world-model-extents-", dir=target.parent) as temp:
        output = Path(temp) / "index"
        output.mkdir()
        write_json(output / "proof.json", result)
        require_new(target)
        output.rename(target)
    return result["counts"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--package", type=Path)
    parser.add_argument("--reuse-atlas", type=Path)
    args = parser.parse_args()
    try:
        target = args.output.parent.resolve(strict=True) / args.output.name
        stats = index_world(args.stage.resolve(strict=True), target, package=args.package, reuse_atlas=args.reuse_atlas)
    except (BuildError, KeyError, TypeError, ValueError, OSError, struct.error) as error:
        parser.exit(1, f"Cannot index native Berlin model extents: {error}\n")
    print(f"{stats['verifiedModels']}/{stats['referencedModels']} pinned native models: {target / 'proof.json'}")


if __name__ == "__main__":
    main()
