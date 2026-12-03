#!/usr/bin/env python3
"""Stage road MLOD blocks with exact source hashes for one offline compiler run."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from shutil import copyfile
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory

from assemble_staged_city_world import copy_tree
from city_shards import check_magic, digest
from package_catalog import BuildError, read_json, require_new, write_json


PREFIX = "riffy/berlinfull/models/streets"
BLOCK = re.compile(r"r[0-9]{4}-c[0-9]{4}")
NAME = re.compile(r"berlin_road_[a-z0-9_]+")


def stage(seed, output, blocks):
    require_new(output)
    source_manifests, tiles, common = {}, {}, None
    with TemporaryDirectory(prefix="berlin-road-compiler-", dir=output.parent) as temp:
        work = Path(temp) / "build"
        work.mkdir()
        for folder in ("Binarize", "compat"):
            copy_tree(seed / folder, work / folder)
        (work / "output").mkdir()
        project = work / "project" / PREFIX
        source = work / "src" / "models"
        project.mkdir(parents=True)
        source.mkdir(parents=True)
        for block in sorted(blocks):
            manifest = block / "manifest.json"
            record = read_json(manifest)
            header = {key: value for key, value in record.items() if key not in ("tiles", "sourceManifestSha256")}
            if (not BLOCK.fullmatch(block.name) or block.name in source_manifests
                    or header["format"] != "berlin-street-native-mlod-1" or header["modelPrefix"] != PREFIX
                    or header["status"] != "mlod_source_readback_only" or header["world"] != "berlinfull"
                    or (common is not None and header != common)):
                raise BuildError(f"Invalid, repeated or incompatible road block: {block}")
            common = header
            source_manifests[block.name] = digest(manifest)
            for tile in record["tiles"]:
                name = tile["name"]
                filename = f"{name}.p3d"
                if (not NAME.fullmatch(name) or name in tiles or tile["file"] != f"models/{filename}"
                        or tile["model"] != f"{PREFIX}/{filename}"):
                    raise BuildError(f"Invalid or repeated road model: {name}")
                original = block / "models" / filename
                check_magic(original, b"MLOD")
                for destination in (source, project):
                    path = destination / filename
                    copyfile(original, path)
                    if digest(path) != tile["sha256"]:
                        raise BuildError(f"Model changed during staging: {original}")
                tiles[name] = {**tile, "sourceBlock": block.name, "sourceMeshSha256": record["sourceManifestSha256"]}
        if not tiles:
            raise BuildError("No road models in the compiler group")
        receipt_hash = sha256(json.dumps(source_manifests, sort_keys=True).encode()).hexdigest()
        manifest = work / "src" / "manifest.json"
        provenance = work / "road-cohort-sources.json"
        write_json(manifest, {**common, "sourceManifestSha256": receipt_hash,
                              "tiles": [tiles[name] for name in sorted(tiles)]})
        write_json(provenance, source_manifests)
        files = [path for path in (work / "Binarize").rglob("*") if path.is_file()]
        files += list(project.glob("*.p3d")) + [manifest, provenance]
        with (work / "inputs.sha256").open("x", encoding="utf-8") as out:
            for path in sorted(files):
                out.write(f"{digest(path)}  {output / path.relative_to(work)}\n")
        require_new(output)
        work.rename(output)
    return len(tiles)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler_seed", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("blocks", nargs="+", type=Path)
    args = parser.parse_args()
    try:
        output = args.output.parent.resolve(strict=True) / args.output.name
        count = stage(args.compiler_seed, output, args.blocks)
    except (BuildError, ValueError, KeyError, TypeError, OSError, CalledProcessError) as error:
        parser.exit(1, f"Cannot stage native roads: {error}\n")
    print(f"Staged {count} editable roads in {len(args.blocks)} blocks at {output}")


if __name__ == "__main__":
    main()
