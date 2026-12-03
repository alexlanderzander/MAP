#!/usr/bin/env python3
"""Stage one verified Berlin water MLOD cohort in an isolated compiler project."""

import argparse
from pathlib import Path, PurePosixPath
import re
import shutil
from tempfile import TemporaryDirectory

from city_shards import check_magic, digest
from package_catalog import BuildError, ROOT, canonical, checked_file, read_json, require_new, write_json
from stage_city_batch import reflink_file


def stage(source, models, stock, seed, output, *, reflink=False):
    require_new(output)
    source_sha = digest(checked_file(source))
    manifest_path = models / "mlod-proof.json"
    manifest = read_json(manifest_path)
    surface = read_json(source)
    if (manifest["world"] != "berlinfull" or manifest["status"] != "mlod_source_readback_only"
            or manifest["sourceManifestSha256"] != source_sha or manifest["geometryClass"] != "pond"
            or manifest["lods"] != ["Resolution 1", "Geometry", "Memory", "Roadway"]):
        raise BuildError("Water source and model proof do not match")

    planned = {record["model"]: record for record in surface["tiles"]}
    paths = [record["model"] for record in manifest["tiles"]]
    if not paths or len(paths) != len(planned) or len(planned) != len(surface["tiles"]) or set(paths) != set(planned):
        raise BuildError("The editable water models differ from the planned surface cohort")
    inputs = {}
    folder = None
    for model in manifest["tiles"]:
        name = model["model"]
        path = PurePosixPath(canonical(name))
        parent = path.parent
        if (parent.parent.as_posix() != ROOT + "/models/water"
                or not re.fullmatch(r"[a-z0-9_]+", parent.name)
                or not re.fullmatch(r"berlin_water_[a-z0-9_]+\.p3d", path.name)
                or (folder is not None and parent.name != folder)
                or model["dayzXYZ"] != planned[name]["dayzXYZ"]
                or model["triangles"] != planned[name]["triangles"]):
            raise BuildError(f"Unexpected water model or placement {name}")
        folder = parent.name
        file = checked_file(models / "models" / path.name)
        if digest(file) != model["sourceMlodSha256"]:
            raise BuildError(f"Editable water model changed: {path.name}")
        check_magic(file, b"MLOD")
        inputs[Path("project") / path] = (file, model["sourceMlodSha256"])

    for field in ("renderMaterial", "renderTexture", "roadwayTexture"):
        virtual = PurePosixPath(canonical(manifest[field]))
        if virtual.parts[0] != "dz" or virtual.suffix not in (".paa", ".rvmat"):
            raise BuildError(f"Unexpected stock material reference {virtual}")
        relative = Path("DZ", *virtual.parts[1:])
        file = checked_file(stock / relative)
        inputs[Path("project") / relative] = (file, digest(file))

    inputs[Path("source-surface.json")] = (source, source_sha)
    inputs[Path("source-models.json")] = (manifest_path, digest(manifest_path))
    checked_file(seed / "Binarize/binarize.exe")
    checked_file(seed / "compat/pfx/system.reg")
    copy = reflink_file if reflink else shutil.copy2
    with TemporaryDirectory(prefix=".water-compiler-", dir=output.parent) as temp:
        build = Path(temp) / "build"
        build.mkdir()
        for directory in ("Binarize", "compat"):
            shutil.copytree(seed / directory, build / directory, symlinks=True, copy_function=copy)
        (build / "output").mkdir()
        hashes = {}
        for target, (original, checksum) in inputs.items():
            destination = build / target
            destination.parent.mkdir(exist_ok=True, parents=True)
            copy(original, destination)
            if digest(destination) != checksum:
                raise BuildError(f"Input changed during staging: {target}")
            hashes[target] = checksum
        (build / "project/binarize").symlink_to("../Binarize", target_is_directory=True)
        for path in (build / "Binarize").rglob("*"):
            if path.is_file():
                hashes[path.relative_to(build)] = digest(checked_file(path))
        with (build / "inputs.sha256").open("x", encoding="utf-8") as receipt:
            for path, checksum in sorted(hashes.items()):
                receipt.write(f"{checksum}  {output / path}\n")
        write_json(build / "water-compiler-input.json", {
            "format": "berlin-water-compiler-input-1", "waterFolder": folder,
            "sourceSurfaceSha256": source_sha, "sourceModelProofSha256": inputs[Path("source-models.json")][1],
            "models": len(paths), "nativeCompilationPending": True,
        })
        require_new(output)
        build.rename(output)
    return folder, len(paths)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("surface_manifest", "editable_models", "stock_workdrive", "compiler_seed", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--reflink", action="store_true", help="Use copy-on-write clones")
    args = parser.parse_args()
    try:
        output = args.output.parent.resolve(strict=True) / args.output.name
        folder, count = stage(args.surface_manifest.resolve(strict=True), args.editable_models.resolve(strict=True),
                              args.stock_workdrive.resolve(strict=True), args.compiler_seed.resolve(strict=True),
                              output, reflink=args.reflink)
    except (BuildError, ValueError, KeyError, TypeError, OSError) as error:
        parser.exit(1, f"stage-water-group: {error}\n")
    print(f"Staged {count} water models under {folder} in {output}")


if __name__ == "__main__":
    main()
