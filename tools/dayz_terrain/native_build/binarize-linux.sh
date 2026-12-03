#!/usr/bin/env bash
set -euo pipefail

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
else
    printf 'Usage: %s STAGED_BERLIN_BUILD\n       %s --bridge STAGED_BERLIN_BUILD MODEL.p3d\n       %s --city-model STAGED_BERLIN_BUILD lod2_EEE_NNNN MODEL.p3d\n' "$0" "$0" "$0" >&2
    exit 2
fi

steam="${BERLIN_STEAM_DIR:-$HOME/.local/share/Steam}"
common="$steam/steamapps/common"
dayz_tools="$common/DayZ Tools"
proton="$common/Proton - Experimental/proton"
runtime="$common/SteamLinuxRuntime_4/run"
project="$build/project"
prefix="$build/compat/pfx"
source_asset="$project/$source_folder/$asset"
output="$build/output/$asset"
launcher=("$runtime" -- "$proton")
if [[ ${RIFFY_PROTON_HOST:-0} == 1 ]]; then
    launcher=("$proton")
fi

if [[ ! -x "${launcher[0]}" || ! -x "$proton" || ! -s "$prefix/system.reg" ||
      ! -s "$source_asset" || -e "$output" || ! -s "$build/inputs.sha256" ]]; then
    printf 'Expected a staged Berlin build, a prepared Proton prefix and a new output file.\n' >&2
    exit 2
fi
[[ $(head -c 4 -- "$source_asset") == "$source_magic" ]]
sha256sum --strict --quiet --check "$build/inputs.sha256"
ln -sfn -- "$build" "$prefix/dosdevices/z:"
ln -sfn -- "$project" "$prefix/dosdevices/p:"

cd -- "$project"
status=0
env SteamAppId=830640 SteamGameId=830640 STEAM_COMPAT_APP_ID=830640 \
    STEAM_COMPAT_CLIENT_INSTALL_PATH="$steam" STEAM_COMPAT_INSTALL_PATH="$dayz_tools" \
    STEAM_COMPAT_LIBRARY_PATHS="$steam/steamapps" STEAM_COMPAT_DATA_PATH="$build/compat" \
    PROTON_USE_WINED3D=1 PROTON_USE_XALIA=0 WINEDEBUG="${RIFFY_WINEDEBUG:--all}" \
    "${launcher[@]}" runinprefix cmd.exe /d /s /c \
    "cd /d P:\\ && cd && Z:\\Binarize\\binarize.exe -norecurse -always -maxProcesses=0 $exe_input Z:\\output $asset" \
    > "$build/binarize-direct.log" 2>&1 || status=$?
printf '%s\n' "$status" > "$build/binarize-direct.exit"
if [[ ${RIFFY_PROTON_HOST:-0} == 1 ]]; then
    wineserver="$(dirname -- "$proton")/files/bin/wineserver"
    if [[ -x "$wineserver" ]]; then
        WINEPREFIX="$prefix" "$wineserver" -k
    fi
fi
if [[ ! -s "$output" || $(head -c 4 -- "$output") != "$output_magic" ]]; then
    printf 'Binarize did not produce %s. See %s/binarize-direct.log.\n' "$output_magic" "$build" >&2
    exit 1
fi
sha256sum -- "$output" | tee "$build/output.sha256"
if (( status != 0 )); then
    printf 'Binarize returned %s. Verify the complete %s before using it.\n' "$status" "$output_magic" >&2
    exit "$status"
fi
