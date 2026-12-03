#!/usr/bin/env bash
# Stage exact dependencies for the next editable world build. This command never starts Binarize.
set -euo pipefail
shopt -s nullglob

if [[ $# != 5 ]]; then
    printf 'Usage: %s PREVIOUS_WORLD_BUILD VERIFIED_WORLD_DIR VERIFIED_TILE_DIR CITY_IMPORTER NEW_STAGE\n' "$0" >&2
    exit 2
fi

base=$(realpath -- "$1")
world=$(realpath -- "$2")
tile=$(realpath -- "$3")
importer=$(realpath -- "$4")
stage=$(realpath -m -- "$5")
index="$tile/shard/city-model-index.json"
report="$world/verified-world.json"
proof="$tile/proof.json"

verify_sha() {
    printf '%s  %s\n' "$1" "$2" | sha256sum --strict --quiet --check
}

sha256sum --strict --quiet --check "$base/inputs.sha256"
verify_sha "$(jq -er .editableWrpSha256 "$report")" "$world/berlinfull.wrp"
verify_sha "$(jq -er .cityModelIndexSha256 "$proof")" "$index"
verify_sha "$(jq -er .modelIndexSha256 "$report")" "$index"
jq -e '.signatureVerifiedWithFixtureKey == true' "$proof" >/dev/null
tile_name=$(jq -er '.tiles | select(length == 1) | first.tile | ascii_downcase' "$index")
[[ $tile_name =~ ^lod2_[0-9]{3}_[0-9]{4}$ ]]
archive="berlin_city_$tile_name.pbo"
archive_path="$tile/verified/$archive"
verify_sha "$(jq -er .archiveSha256 "$proof")" "$archive_path"
signatures=("$archive_path".*.bisign)
[[ ${#signatures[@]} == 1 ]]
signature=${signatures[0]}
name=${signature#"$archive_path".}
key="$tile/${name%.bisign}.bikey"
[[ -s $key ]]

mkdir -- "$stage"
cp -a --reflink=auto -- "$base/Binarize" "$base/compat" "$base/project" "$stage"
mkdir -- "$stage/output" "$stage/dependency-artifacts"
ln -sfn -- "$stage/Binarize" "$stage/project/binarize"
ln -sfn -- "$stage" "$stage/compat/pfx/dosdevices/z:"
ln -sfn -- "$stage/project" "$stage/compat/pfx/dosdevices/p:"

project="$stage/project"
project_world="$project/riffy/berlinfull"
destination="$project_world/models/city/$tile_name"
mkdir -p -- "$destination"
cp -a --reflink=auto --remove-destination -- "$world/berlinfull.wrp" "$project_world/berlinfull.wrp"
cp -a --reflink=auto --remove-destination -- "$tile/shard/compiled/city/$tile_name/." "$destination/"
cp -a --reflink=auto -- "$archive_path" "$signature" "$key" "$index" "$proof" "$report" "$stage/dependency-artifacts"

"$importer" world-models "$project_world/berlinfull.wrp" "$stage/world-models.txt"
python3 - "$project" "$stage/world-models.txt" "$index" <<'PY'
from hashlib import file_digest
import json
from pathlib import Path
import sys

root, references, index = map(Path, sys.argv[1:])
models = {row["path"]: row["odolSha256"]
          for tile in json.loads(index.read_bytes())["tiles"] for row in tile["models"]}
for name in references.read_text(encoding="utf-8").splitlines():
    with (root / name).open("rb") as model:
        if model.read(4) != b"ODOL":
            raise SystemExit(f"Expected compiled model {name}")
        if name in models:
            model.seek(0)
            if file_digest(model, "sha256").hexdigest() != models.pop(name):
                raise SystemExit(f"Changed verified city mesh {name}")
if models:
    raise SystemExit(f"Verified package contains models not placed in the world: {sorted(models)}")
PY

{
    find -L "$project_world" "$project/DZ" "$stage/Binarize" "$stage/dependency-artifacts" -type f -print0
    printf '%s\0' "$stage/compat/pfx/system.reg" "$stage/compat/pfx/user.reg" \
        "$stage/compat/pfx/userdef.reg" "$stage/world-models.txt"
} | LC_ALL=C sort -z | xargs -0 sha256sum -- > "$stage/inputs.pending"
[[ -s "$stage/inputs.pending" && -z $(ls -A -- "$stage/output") ]]
mv -- "$stage/inputs.pending" "$stage/inputs.sha256"
printf 'Ready for offline Binarize. No compiler has run.\n' > "$stage/status.txt"
