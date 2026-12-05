#!/usr/bin/env bash
# Compile a new editable Berlin WRP into a signed @BerlinFull release, reusing the current build's
# compiler stage, city model archives and terrain data. Writes only into OUT (must not exist).
#
# Usage: build_successor.sh NATIVE_DIR NEW_EDITABLE_WRP OUT
set -euo pipefail
native=$(realpath -- "$1"); wrp=$(realpath -- "$2"); out=$(realpath -m -- "$3")
[[ ! -e "$out" ]] || { echo "OUT exists: $out" >&2; exit 2; }
[[ $(head -c 4 -- "$wrp") == 1WZD ]] || { echo "not an editable 1WZD world: $wrp" >&2; exit 2; }
current=$(realpath -- "$native/CURRENT-BUILD")
old_stage="$current/terrain-combined-stage"
old_release="$current/terrain-combined-signed/release/@BerlinFull"
old_terrain="$current/terrain-combined-signed/compiled/terrain"
keys="$native/staging/potsdamer-full-tile-package.AMPf1v"
dayzmake="$native/dayzmake-3.2.1/binary/dayzmake-v3.2.1-debian-trixie-x86_64/dayzmake"
py="$native/survival-input/.geo-venv/bin/python"
tools="$native/MAP/tools/dayz_terrain"
stage="$out/stage"

mkdir -p "$out"
echo "== 1. compiler stage"
cp -a --reflink=auto -- "$old_stage" "$stage"
rm -rf -- "$stage/output" "$stage/output.sha256" "$stage"/binarize-direct.* "$stage"/binarize-native.* \
          "$stage/binarize-world-class-errors.txt" "$stage/receipts" "$stage/outbound"
cp --reflink=auto -- "$wrp" "$stage/project/riffy/berlinfull/berlinfull.wrp"

echo "== 2. stock building classes"
"$py" "$tools/footprint_fit/add_stock_classes.py" "$wrp" "$native/lan-server-306097" "$dayzmake" \
    "$old_stage/project/riffy-world-classes/config.cpp" "$stage/project/riffy-world-classes/config.cpp"

echo "== 3. input manifest"
sed "s#  $old_stage/#  $stage/#" "$old_stage/inputs.sha256" | awk '{print substr($0, 67)}' |
    while IFS= read -r path; do [[ -e "$path" ]] && printf '%s\0' "$path"; done |
    xargs -0 sha256sum -- > "$stage/inputs.sha256"
grep -c . "$stage/inputs.sha256"

echo "== 4. binarize world (Proton, DayZ Tools)"
RIFFY_PROTON_HOST=1 bash "$tools/native_build/binarize-linux.sh" "$stage" || {
    status=$?
    if [[ $status == 247 ]] && grep -Fxq 'Windows compiler exit: 0' "$stage/binarize-direct.log"; then
        echo "Proton wrapper exit 247 with compiler exit 0: accepted"
    else
        echo "binarize failed ($status), see $stage/binarize-direct.log" >&2; exit "$status"
    fi
}
[[ $(head -c 4 -- "$stage/output/berlinfull.wrp") == OPRW ]]

echo "== 5. pack + sign terrain pbo"
terrain="$out/terrain"
cp -a --reflink=auto -- "$old_terrain" "$terrain"
cp -- "$stage/output/berlinfull.wrp" "$terrain/berlinfull.wrp"
printf 'riffy\\berlinfull' > "$terrain/\$PBOPREFIX\$"
release="$out/release/@BerlinFull"
mkdir -p "$release"
cp -a --reflink=auto -- "$old_release/." "$release/"
rm -f -- "$release/addons/berlinfull.pbo" "$release"/addons/berlinfull.pbo.*.bisign
"$dayzmake" pack -f "$terrain" "$release/addons/berlinfull.pbo"
"$dayzmake" sign -f "$keys/private/berlintilefixture.biprivatekey" "$release/addons/berlinfull.pbo"
ls "$release/addons" | grep -c '\.pbo$'
"$dayzmake" verify "$release/keys/berlintilefixture.bikey" "$release/addons/berlinfull.pbo" \
    "$release/addons/berlinfull.pbo.berlintilefixture.bisign"
find "$release" -iname '*private*' | grep -q . && { echo "private key leaked into release" >&2; exit 3; }
echo "release ready: $release"
