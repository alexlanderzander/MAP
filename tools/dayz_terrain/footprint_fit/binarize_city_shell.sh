#!/usr/bin/env bash
# Binarize the post-processed city MLODs (skirt + inner faces) with DayZ Tools, then assemble per-tile ODOL
# folders: new ODOLs where a source was found, the previous ODOL for models whose source was not found.
#
# Usage: binarize_city_shell.sh NATIVE_DIR BASE_STAGE MLOD_ROOT OUT
set -euo pipefail
native=$(realpath -- "$1"); base=$(realpath -- "$2"); mlod=$(realpath -- "$3"); out=$(realpath -m -- "$4")
[[ ! -e "$out" ]] || { echo "OUT exists" >&2; exit 2; }
stage="$out/stage"
mkdir -p "$out"
cp -a --reflink=auto -- "$base" "$stage"
rm -rf -- "$stage/output" "$stage/output.sha256" "$stage"/binarize-direct.* "$stage"/binarize-native.* "$stage/binarize-world-class-errors.txt"
city="$stage/project/riffy/berlinfull/models/city"
mv -- "$city" "$out/previous-odol"          # keep the old ODOLs for the merge step
mkdir -p "$city"
cp -a --reflink=auto -- "$mlod/." "$city/"
# pin every input file again (city entries now point at the MLOD sources)
( cd "$stage" && grep -v "  $base/project/riffy/berlinfull/models/city/" "$base/inputs.sha256" |
    sed "s#  $base/#  $stage/#" | awk '{print substr($0, 67)}' |
    while IFS= read -r p; do [[ -e "$p" ]] && printf '%s\0' "$p"; done | xargs -0 sha256sum -- ) > "$stage/inputs.sha256.new"
find "$city" -type f -print0 | sort -z | xargs -0 sha256sum -- >> "$stage/inputs.sha256.new"
mv -- "$stage/inputs.sha256.new" "$stage/inputs.sha256"
mkdir -p "$stage/output"
echo "== binarize $(find "$city" -name '*.p3d' | wc -l) city models in $(ls "$city" | wc -l) tiles"
RIFFY_PROTON_HOST=1 bash "$native/MAP/tools/dayz_terrain/native_build/binarize-linux.sh" --city-batch "$stage" || {
    s=$?; [[ $s == 247 ]] && grep -Fxq 'Windows compiler exit: 0' "$stage/binarize-direct.log" || { echo "binarize failed $s" >&2; exit $s; }; }
echo "== merge with previous ODOLs"
merged="$out/odol"
cp -a --reflink=auto -- "$out/previous-odol" "$merged"
for tile in "$stage/output"/*/; do
    t=$(basename "$tile")
    for f in "$tile"*.p3d; do
        [[ $(head -c 4 -- "$f") == ODOL ]] || { echo "not ODOL: $f" >&2; exit 3; }
        cp -- "$f" "$merged/$t/"
    done
done
echo "replaced $(find "$stage/output" -name '*.p3d' | wc -l) models; merged tree: $merged"
