#!/usr/bin/env bash
set -euo pipefail
shopt -s nullglob

group=false
batch=false
if [[ $# == 1 ]]; then
    build=$(realpath -- "$1")
    asset=berlinfull.wrp
    source_folder=riffy/berlinfull
    exe_input='P:\riffy\berlinfull'
    source_magic=1WZD
    output_magic=OPRW
elif [[ $# == 3 && $1 == --bridge && $3 =~ ^[a-z0-9_]+\.p3d$ ]]; then
    build=$(realpath -- "$2")
    asset=$3
    source_folder=riffy/berlinfull/models/bridge
    exe_input='P:\riffy\berlinfull\models\bridge'
    source_magic=MLOD
    output_magic=ODOL
elif [[ $# == 4 && $1 == --city-model && $3 =~ ^lod2_[0-9]{3}_[0-9]{4}$ && $4 =~ ^[a-z0-9_]+\.p3d$ ]]; then
    build=$(realpath -- "$2")
    asset=$4
    source_folder=riffy/berlinfull/models/city/$3
    exe_input="P:\\riffy\\berlinfull\\models\\city\\$3"
    source_magic=MLOD
    output_magic=ODOL
elif [[ $# == 3 && $1 == --city-group && $3 =~ ^lod2_[0-9]{3}_[0-9]{4}$ ]]; then
    build=$(realpath -- "$2")
    asset='*.p3d'
    source_folder=riffy/berlinfull/models/city/$3
    exe_input="P:\\riffy\\berlinfull\\models\\city\\$3"
    source_magic=MLOD
    output_magic=ODOL
    group=true
elif [[ $# == 2 && $1 == --city-batch ]]; then
    build=$(realpath -- "$2")
    asset='*.p3d'
    source_magic=MLOD
    output_magic=ODOL
    group=true
    batch=true
elif [[ $# == 2 && ( $1 == --street-group || $1 == --bridge-group ) ]]; then
    build=$(realpath -- "$2")
    asset='*.p3d'
    kind=streets
    if [[ $1 == --bridge-group ]]; then
        kind=bridge
    fi
    source_folder=riffy/berlinfull/models/$kind
    exe_input="P:\\riffy\\berlinfull\\models\\$kind"
    source_magic=MLOD
    output_magic=ODOL
    group=true
elif [[ $# == 3 && $1 == --water-group && $3 =~ ^[a-z0-9_]+$ ]]; then
    build=$(realpath -- "$2")
    asset='*.p3d'
    source_folder="riffy/berlinfull/models/water/$3"
    exe_input="P:\\riffy\\berlinfull\\models\\water\\$3"
    source_magic=MLOD
    output_magic=ODOL
    group=true
else
    printf 'Usage: %s STAGED_BERLIN_BUILD\n       %s --bridge STAGED_BERLIN_BUILD MODEL.p3d\n       %s --city-model STAGED_BERLIN_BUILD lod2_EEE_NNNN MODEL.p3d\n       %s --city-group STAGED_BERLIN_BUILD lod2_EEE_NNNN\n       %s --city-batch STAGED_BERLIN_BUILD\n       %s --street-group STAGED_BERLIN_BUILD\n       %s --bridge-group STAGED_BERLIN_BUILD\n' "$0" "$0" "$0" "$0" "$0" "$0" "$0" >&2
    printf '       %s --water-group STAGED_BERLIN_BUILD WATER_MODEL_FOLDER\n' "$0" >&2
    exit 2
fi

steam="${BERLIN_STEAM_DIR:-$HOME/.local/share/Steam}"
common="$steam/steamapps/common"
dayz_tools="$common/DayZ Tools"
proton="$common/Proton - Experimental/proton"
runtime="$common/SteamLinuxRuntime_4/run"
project="$build/project"
prefix="$build/compat/pfx"
launcher=("$runtime" -- "$proton")
if [[ ${RIFFY_PROTON_HOST:-0} == 1 ]]; then
    launcher=("$proton")
fi

if [[ ! -x "${launcher[0]}" || ! -x "$proton" || ! -s "$prefix/system.reg" || ! -s "$build/inputs.sha256" ]]; then
    printf 'Expected a staged Berlin build, a prepared Proton prefix and a new output file.\n' >&2
    exit 2
fi
output_root="$build/output"
source_folders=()
exe_inputs=()
output_suffixes=()
if $batch; then
    shopt -s dotglob
    previous_outputs=("$output_root"/*)
    if [[ ! -d "$output_root" || -L "$output_root" || ${#previous_outputs[@]} -ne 0 ]]; then
        printf 'Use an empty output directory for the city batch.\n' >&2
        exit 2
    fi
    for folder in "$project/riffy/berlinfull/models/city/"*; do
        tile=${folder##*/}
        if [[ ! -d "$folder" || -L "$folder" || ! "$tile" =~ ^lod2_[0-9]{3}_[0-9]{4}$ ]]; then
            printf 'Unexpected entry in the city batch: %s\n' "$folder" >&2
            exit 2
        fi
        source_folders+=("${folder#"$project/"}")
        exe_inputs+=("P:\\riffy\\berlinfull\\models\\city\\$tile")
        output_suffixes+=("$tile")
    done
else
    source_folders+=("$source_folder")
    exe_inputs+=("$exe_input")
    output_suffixes+=('')
fi
[[ ${#source_folders[@]} -gt 0 ]] || { printf 'The city batch is empty.\n' >&2; exit 2; }
sha256sum --strict --quiet --check "$build/inputs.sha256"
world_classes_option=
if [[ $asset == berlinfull.wrp && -d "$project/riffy-world-classes" ]]; then
    world_classes="$project/riffy-world-classes/config.cpp"
    if [[ ! -s "$world_classes" ]] || ! expected="$(sha256sum -- "$world_classes")" ||
        ! grep -Fxq -- "$expected" "$build/inputs.sha256"; then
        printf 'The world compiler class config must be in the pinned input manifest.\n' >&2
        exit 2
    fi
    world_classes_option='-addon=riffy-world-classes '
fi
declare -A pinned_inputs=()
if $group; then
    while IFS= read -r row; do
        if [[ $row =~ ^[0-9a-f]{64}\ \ (/.*)$ ]]; then
            pinned_inputs["${BASH_REMATCH[1]}"]=1
        fi
    done < "$build/inputs.sha256"
fi
outputs=()
for i in "${!source_folders[@]}"; do
    source="$project/${source_folders[i]}"
    destination="$output_root${output_suffixes[i]:+/}${output_suffixes[i]}"
    if $batch; then
        sources=("$source"/*)
    elif $group; then
        sources=("$source/"*.p3d)
    else
        sources=("$source/$asset")
    fi
    [[ ${#sources[@]} -gt 0 ]] || { printf 'The model group is empty: %s\n' "$source" >&2; exit 2; }
    for source_asset in "${sources[@]}"; do
        name=${source_asset##*/}
        output="$destination/$name"
        if [[ ! -f "$source_asset" || ! -s "$source_asset" ||
              -e "$output" || -L "$output" || $(head -c 4 -- "$source_asset") != "$source_magic" ]]; then
            printf 'Expected a fresh output and valid source for %s.\n' "$name" >&2
            exit 2
        fi
        if $group &&
           [[ ! "$name" =~ ^[a-z0-9_]+\.p3d$ || -z ${pinned_inputs["$source_asset"]+present} ]]; then
            printf 'Model group has an unpinned or noncanonical input %s.\n' "$name" >&2
            exit 2
        fi
        if $batch && [[ -L "$source_asset" ]]; then
            printf 'City batch input must be a regular file: %s\n' "$source_asset" >&2
            exit 2
        fi
        outputs+=("$output")
    done
done
ln -sfn -- "$build" "$prefix/dosdevices/z:"
ln -sfn -- "$project" "$prefix/dosdevices/p:"

native_status=$(mktemp "$build/binarize-native.XXXXXX")
{
    printf '%s\r\n' '@echo off' 'cd /d P:\ || exit /b 2' 'cd'
    for i in "${!exe_inputs[@]}"; do
        target='Z:\output'
        if $batch; then
            tile=${output_suffixes[i]}
            mkdir -- "$output_root/$tile"
            target+="\\$tile"
            printf '%s\r\n' "echo Binarizing $tile"
        fi
        printf '%s\r\n' \
            "Z:\\Binarize\\binarize.exe -silent -norecurse -always -maxProcesses=0 ${world_classes_option}${exe_inputs[i]} $target $asset" \
            'set "RIFFY_BUILD_EXIT=%errorlevel%"' \
            'if not "%RIFFY_BUILD_EXIT%"=="0" goto record_status'
    done
    printf '%s\r\n' ':record_status' ">Z:\\${native_status##*/} echo %RIFFY_BUILD_EXIT%" 'exit /b %RIFFY_BUILD_EXIT%'
} > "$build/binarize-direct.cmd"

cd -- "$project"
status=0
env SteamAppId=830640 SteamGameId=830640 STEAM_COMPAT_APP_ID=830640 \
    STEAM_COMPAT_CLIENT_INSTALL_PATH="$steam" STEAM_COMPAT_INSTALL_PATH="$dayz_tools" \
    STEAM_COMPAT_LIBRARY_PATHS="$steam/steamapps" STEAM_COMPAT_DATA_PATH="$build/compat" \
    PROTON_USE_WINED3D=1 PROTON_USE_XALIA=0 WINEDEBUG="${RIFFY_WINEDEBUG:--all},+debugstr" \
    "${launcher[@]}" runinprefix cmd.exe /d /s /c 'Z:\binarize-direct.cmd' \
    > "$build/binarize-direct.log" 2>&1 || status=$?
printf '%s\n' "$status" > "$build/binarize-direct.exit"
{
    printf 'Proton exit: %s\n' "$status"
    if [[ -s "$native_status" ]]; then
        printf 'Windows compiler exit: '
        tr -d '\r' < "$native_status"
    else
        printf 'Windows command did not record a compiler exit.\n'
    fi
} >> "$build/binarize-direct.log"
world_class_errors="$build/binarize-world-class-errors.txt"
# Binarize writes the same diagnostics to its GUI console and OutputDebugString.
# Proton's debug channel preserves the latter even when child stdout is empty.
LC_ALL=C awk '
    /:debugstr:OutputDebugString/ && /config class .*missing|Unrecognized CfgVehicles simulation/ {
        sub(/^.*:debugstr:OutputDebugString[AW] L?"/, "")
        sub(/^[0-9:.[:space:]]+ENTITY[[:space:]]+\(W\): /, "")
        sub(/\\n"[[:space:]]*$/, "")
        count[$0]++
    }
    END { for (record in count) printf "%8d %s\n", count[record], record }
' "$build/binarize-direct.log" | LC_ALL=C sort -rn > "$world_class_errors"
if [[ ${RIFFY_PROTON_HOST:-0} == 1 ]]; then
    wineserver="$(dirname -- "$proton")/files/bin/wineserver"
    if [[ -x "$wineserver" ]]; then
        if ! WINEPREFIX="$prefix" "$wineserver" -k; then
            printf 'The isolated wineserver was unavailable during cleanup.\n' >> "$build/binarize-direct.log"
        fi
    fi
fi
for output in "${outputs[@]}"; do
    if [[ ! -s "$output" || $(head -c 4 -- "$output") != "$output_magic" ]]; then
        printf 'Binarize did not produce %s for %s. See %s/binarize-direct.log.\n' "$output_magic" "${output##*/}" "$build" >&2
        exit 1
    fi
done
if [[ $asset == berlinfull.wrp ]]; then
    if ! grep -Eq ':debugstr:OutputDebugString[AW] L?"Binarize started\\n"' "$build/binarize-direct.log"; then
        printf 'The world compiler diagnostics were not captured in %s/binarize-direct.log.\n' "$build" >&2
        exit 1
    fi
    if [[ -s "$world_class_errors" ]]; then
        printf 'Binarize could not resolve a building class or its simulation type. See %s. WRP retained for diagnosis.\n' "$world_class_errors" >&2
        exit 1
    fi
fi
printf '%s\0' "${outputs[@]}" | xargs -0 sha256sum -- | tee "$build/output.sha256"
if (( status != 0 )); then
    printf 'Binarize returned %s. Verify the complete %s before using it.\n' "$status" "$output_magic" >&2
    exit "$status"
fi
