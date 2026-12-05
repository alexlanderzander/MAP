#!/usr/bin/env bash
# Final release: fitted WRP (+ Fernsehturm), city models with skirt + inner faces, all archives signed.
# Usage: build_final.sh NATIVE_DIR PREV_BUILD WRP CITY_ODOL_TREE TOWER_ODOL OUT
#   PREV_BUILD = footprint-fit/build-city-v2 (its stage, terrain folder and release are reused)
set -euo pipefail
native=$(realpath -- "$1"); prev=$(realpath -- "$2"); wrp=$(realpath -- "$3"); odol=$(realpath -- "$4")
tower=$(realpath -- "$5"); out=$(realpath -m -- "$6")
[[ ! -e "$out" ]] || { echo "OUT exists" >&2; exit 2; }
dayzmake="$native/dayzmake-3.2.1/binary/dayzmake-v3.2.1-debian-trixie-x86_64/dayzmake"
key="$native/staging/potsdamer-full-tile-package.AMPf1v/private/berlintilefixture.biprivatekey"
tools="$native/MAP/tools/dayz_terrain"
stage="$out/stage"
mkdir -p "$out"

echo "== 1. compiler stage with new city models, tower and world"
cp -a --reflink=auto -- "$prev/stage" "$stage"
rm -rf -- "$stage/output" "$stage/output.sha256" "$stage"/binarize-direct.* "$stage"/binarize-native.* "$stage/binarize-world-class-errors.txt"
proj="$stage/project/riffy/berlinfull"
rm -rf -- "$proj/models/city"
cp -a --reflink=auto -- "$odol" "$proj/models/city"
mkdir -p "$proj/models/bridge"
cp -- "$tower" "$proj/models/bridge/berlin_fernsehturm.p3d"
cp --reflink=auto -- "$wrp" "$proj/berlinfull.wrp"
( find "$stage/project" "$stage/Binarize" "$stage/compat" -type f -print0 2>/dev/null | sort -z | xargs -0 sha256sum -- ) > "$stage/inputs.sha256"
grep -c . "$stage/inputs.sha256"

echo "== 2. binarize world"
RIFFY_PROTON_HOST=1 bash "$tools/native_build/binarize-linux.sh" "$stage" || {
    s=$?; [[ $s == 247 ]] && grep -Fxq 'Windows compiler exit: 0' "$stage/binarize-direct.log" || { echo "world binarize failed $s" >&2; exit $s; }; }
[[ $(head -c 4 -- "$stage/output/berlinfull.wrp") == OPRW ]]

echo "== 3. terrain archive (world + tower)"
release="$out/release/@BerlinFull"
mkdir -p "$release"
cp -a --reflink=auto -- "$prev/release/@BerlinFull/." "$release/"
terrain="$out/terrain"
cp -a --reflink=auto -- "$prev/terrain" "$terrain"
cp -- "$stage/output/berlinfull.wrp" "$terrain/berlinfull.wrp"
mkdir -p "$terrain/models/bridge"
cp -- "$tower" "$terrain/models/bridge/berlin_fernsehturm.p3d"
rm -f -- "$release/addons/berlinfull.pbo" "$release"/addons/berlinfull.pbo.*.bisign
"$dayzmake" pack -f "$terrain" "$release/addons/berlinfull.pbo"
"$dayzmake" sign -f "$key" "$release/addons/berlinfull.pbo"

echo "== 4. city archives with skirt + inner faces"
work="$out/city-pbo"
for tiledir in "$odol"/*/; do
    tile=$(basename "$tiledir")
    pbo="$release/addons/berlin_city_$tile.pbo"
    [[ -f "$pbo" ]] || { echo "no previous archive for $tile" >&2; exit 4; }
    src="$work/$tile"; mkdir -p "$src"
    cp -- "$tiledir"*.p3d "$src/"
    "$dayzmake" cat "$pbo" config.bin "$src/config.bin"
    printf 'riffy\\berlinfull\\models\\city\\%s' "$tile" > "$src/\$PBOPREFIX\$"
    rm -f -- "$pbo" "$pbo".*.bisign
    "$dayzmake" pack -f "$src" "$pbo" >/dev/null
    "$dayzmake" sign -f "$key" "$pbo" >/dev/null
done

echo "== 5. verify every signature"
bikey=$(ls "$release"/keys/*.bikey)
n=0
for p in "$release"/addons/*.pbo; do
    "$dayzmake" verify "$bikey" "$p" "$p.berlintilefixture.bisign" >/dev/null || { echo "BAD SIGNATURE $p" >&2; exit 5; }
    n=$((n + 1))
done
find "$release" -iname '*private*' | grep -q . && { echo "private key in release" >&2; exit 6; }
echo "verified $n archives; release: $release ($(du -sh "$release" | cut -f1))"
