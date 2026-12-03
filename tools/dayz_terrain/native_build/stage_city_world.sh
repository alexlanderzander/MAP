#!/usr/bin/env bash
# Stage exact dependencies for the next editable world build. This command never starts Binarize.
set -euo pipefail

if [[ $# -lt 5 ]]; then
    printf 'Usage: %s PREVIOUS_WORLD_BUILD VERIFIED_WORLD_DIR VERIFIED_TILE_DIR CITY_IMPORTER NEW_STAGE [VERIFIED_TILE_DIR ...]\n' "$0" >&2
    exit 2
fi

base=$(realpath -- "$1")
world=$(realpath -- "$2")
tile=$(realpath -- "$3")
importer=$(realpath -- "$4")
stage=$(realpath -m -- "$5")
script_dir=$(dirname -- "$(realpath -- "$0")")
shift 5

sha256sum --strict --quiet --check "$base/inputs.sha256"
python3 -B - "$script_dir" "$base" "$world" "$importer" "$stage" "$tile" "$@" <<'PYTHON'
from hashlib import file_digest
from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0, sys.argv[1])
from package_catalog import (
    BuildError, CITY, CITY_MODEL_INDEX_FORMAT, CITY_TILE, HASH,
    canonical, checked_file, file_sha256, model_paths, model_reference,
    pbo_members, pbo_prefix, read_json,
)

base, world, importer, stage, *shards = map(Path, sys.argv[2:])
project = stage / "project"
project_world = project / "riffy/berlinfull"
dependencies = stage / "dependency-artifacts"


def copy_to(destination, *sources):
    subprocess.run(["cp", "-a", "--reflink=auto", "--remove-destination", "--",
                    *sources, destination], check=True)


def digest(path, expected, magic=None):
    if not isinstance(expected, str) or not HASH.fullmatch(expected):
        raise BuildError(f"Invalid checksum for {path}")
    with checked_file(path).open("rb") as stream:
        if magic is not None:
            if stream.read(len(magic)) != magic:
                raise BuildError(f"Unexpected native header for {path}")
            stream.seek(0)
        if file_digest(stream, "sha256").hexdigest() != expected:
            raise BuildError(f"Changed verified file: {path}")


def receipt_archives(document, tiles):
    archives = document.get("archivesSha256")
    single = document.get("archiveSha256")
    expected = {f"berlin_city_{tile['tile']}.pbo" for tile in tiles}
    if archives is None and len(expected) == 1 and single is not None:
        archives = {next(iter(expected)): single}
    if (not isinstance(archives, dict) or set(archives) != expected
            or (single is not None and list(archives.values()) != [single])):
        raise BuildError("Shard proof must cover exactly the city index archives")
    return archives


def load_shards(roots, world_proof):
    wanted_indexes = world_proof.get("modelIndexSha256s", [world_proof.get("modelIndexSha256")])
    if (not isinstance(wanted_indexes, list) or not wanted_indexes
            or len(set(wanted_indexes)) != len(wanted_indexes)
            or ("modelIndexSha256" in world_proof
                and wanted_indexes != [world_proof["modelIndexSha256"]])):
        raise BuildError("Invalid model index checksum list in world receipt")
    indexes = {}
    tiles = {}
    model_paths_seen = set()
    classes = set()
    buildings = set()
    shared_key = None
    for root in roots:
        index = root / "shard/city-model-index.json"
        proof_file = root / "proof.json"
        proof = read_json(proof_file)
        index_hash = file_sha256(checked_file(index))
        if (proof["cityModelIndexSha256"] != index_hash or index_hash in indexes
                or proof.get("signatureVerifiedWithFixtureKey") is not True):
            raise BuildError(f"Changed, repeated or unsigned city index: {index}")
        indexes[index_hash] = (index, proof_file)
        data = read_json(index)
        if data["format"] != CITY_MODEL_INDEX_FORMAT or not data["tiles"]:
            raise BuildError(f"Invalid city model index: {index}")
        archive_hashes = receipt_archives(proof, data["tiles"])
        for tile in data["tiles"]:
            name = tile["tile"]
            prefix = f"{CITY}/{name}"
            archive = f"berlin_city_{name}.pbo"
            if (not CITY_TILE.fullmatch(name) or name in tiles
                    or tile["package"] != {"archive": archive, "prefix": prefix, "source": f"city/{name}"}):
                raise BuildError(f"Wrong or repeated city shard for {name}")
            expected = {"config.bin": tile["configSha256"]}
            for model in tile["models"]:
                path = model_reference(model["path"])
                folder, _, filename = path.rpartition("/")
                class_name = model["className"]
                building = model["cityGmlId"]
                if (path != model["path"] or folder != prefix or path in model_paths_seen
                        or class_name != f"Land_{filename[:-4]}" or class_name in classes
                        or not building or building in buildings):
                    raise BuildError(f"Wrong or repeated model, class or building ID: {path}")
                expected[filename] = model["odolSha256"]
                model_paths_seen.add(path)
                classes.add(class_name)
                buildings.add(building)
            if len(expected) == 1:
                raise BuildError(f"Empty city index for {name}")
            pbo = root / "verified" / archive
            signatures = list(pbo.parent.glob(archive + ".*.bisign"))
            if len(signatures) != 1:
                raise BuildError(f"Expected one verified signature for {archive}")
            signature = checked_file(signatures[0])
            signer = signature.name[len(archive) + 1:-len(".bisign")]
            key = checked_file(root / f"{signer}.bikey")
            identity = (key.name, file_sha256(key))
            if shared_key is not None and shared_key != identity:
                raise BuildError(f"Different public signing key for {archive}")
            shared_key = identity
            compiled = root / "shard/compiled/city" / name
            if (compiled.is_symlink() or not compiled.is_dir()
                    or {child.name for child in compiled.iterdir()} != set(expected)):
                raise BuildError(f"Compiler outputs differ from verified city index for {name}")
            tiles[name] = (index_hash, compiled, expected, pbo, signature, key, archive_hashes[archive])
    if set(wanted_indexes) != set(indexes):
        raise BuildError("Editable WRP receipt does not cover exactly the supplied city model indexes")
    return indexes, tiles, model_paths_seen


def stage_world():
    report = world / "verified-world.json"
    world_file = world / "berlinfull.wrp"
    world_proof = read_json(report)
    digest(world_file, world_proof["editableWrpSha256"])
    indexes, tiles, expected_models = load_shards(shards, world_proof)

    stage.mkdir()
    copy_to(stage, *(base / name for name in ("Binarize", "compat", "project")))
    (stage / "output").mkdir()
    dependencies.mkdir()
    for link, target in ((project / "binarize", stage / "Binarize"),
                         (stage / "compat/pfx/dosdevices/z:", stage),
                         (stage / "compat/pfx/dosdevices/p:", project)):
        link.unlink(missing_ok=True)
        link.symlink_to(target, target_is_directory=True)
    city = project / CITY
    for directory in (project, project / "riffy", project_world, project_world / "models", city):
        if directory.is_symlink():
            raise BuildError(f"Linked native destination: {directory}")
        directory.mkdir(exist_ok=True)
    copy_to(project_world / "berlinfull.wrp", world_file)
    copy_to(dependencies, report)
    artifacts = {}
    for sha, files in sorted(indexes.items()):
        destination = dependencies if len(indexes) == 1 else dependencies / "by-index" / sha
        destination.mkdir(parents=True, exist_ok=True)
        copy_to(destination, *files)
        artifacts[sha] = destination

    for name, (sha, compiled, expected, pbo, signature, key, pbo_hash) in sorted(tiles.items()):
        destination = city / name
        if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
            raise BuildError(f"Invalid native destination: {destination}")
        if destination.is_dir():
            shutil.rmtree(destination)
        copy_to(destination, compiled)
        for filename, checksum in sorted(expected.items()):
            digest(destination / filename, checksum, b"\x00raP" if filename == "config.bin" else b"ODOL")
        target = artifacts[sha]
        copy_to(target, pbo, signature, key)
        staged_pbo = target / pbo.name
        digest(staged_pbo, pbo_hash)
        with staged_pbo.open("rb") as stream:
            prefix = pbo_prefix(stream)
            members = [canonical(member) for member, _, _ in pbo_members(stream)]
        if prefix != f"{CITY}/{name}" or sorted(members) != sorted(expected):
            raise BuildError(f"PBO prefix or members differ from city index: {pbo.name}")

    references = stage / "world-models.txt"
    subprocess.run([importer, "world-models", project_world / "berlinfull.wrp", references], check=True)
    actual_city = set()
    for path in model_paths(references):
        if path.startswith(CITY + "/"):
            actual_city.add(path)
        with (project / path).open("rb") as stream:
            if stream.read(4) != b"ODOL":
                raise BuildError(f"Expected compiled model {path}")
    missing = expected_models - actual_city
    unexpected = actual_city - expected_models
    if missing or unexpected:
        raise BuildError(f"City model references disagree with the verified indexes. "
                         f"Missing: {len(missing)} ({min(missing, default='')}); "
                         f"unexpected: {len(unexpected)} ({min(unexpected, default='')})")


try:
    stage_world()
except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError) as error:
    raise SystemExit(f"Cannot stage city world: {error}") from None
PYTHON

project="$stage/project"
project_world="$project/riffy/berlinfull"
{
    find -L "$project_world" "$project/DZ" "$stage/Binarize" "$stage/dependency-artifacts" -type f -print0
    printf '%s\0' "$stage/compat/pfx/system.reg" "$stage/compat/pfx/user.reg" \
        "$stage/compat/pfx/userdef.reg" "$stage/world-models.txt"
} | LC_ALL=C sort -z | xargs -0 sha256sum -- > "$stage/inputs.pending"
[[ -s "$stage/inputs.pending" && -z $(ls -A -- "$stage/output") ]]
mv -- "$stage/inputs.pending" "$stage/inputs.sha256"
printf 'Ready for offline Binarize. No compiler has run.\n' > "$stage/status.txt"
