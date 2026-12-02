#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 ]]; then
    printf 'Usage: %s STAGED_BERLIN_BUILD\n' "$0" >&2
    exit 2
fi

build=$(realpath -- "$1")
steam="${BERLIN_STEAM_DIR:-$HOME/.local/share/Steam}"
common="$steam/steamapps/common"
dayz_tools="$common/DayZ Tools"
proton="$common/Proton - Experimental/proton"
runtime="$common/SteamLinuxRuntime_4/run"
project="$build/project"
prefix="$build/compat/pfx"
source_wrp="$project/riffy/berlinfull/berlinfull.wrp"
output="$build/output/berlinfull.wrp"

if [[ ! -x "$runtime" || ! -x "$proton" || ! -s "$prefix/system.reg" ||
      ! -s "$source_wrp" || -e "$output" || ! -s "$build/inputs.sha256" ]]; then
    printf 'Expected a staged Berlin build, a prepared Proton prefix and a new output file.\n' >&2
    exit 2
fi
[[ $(head -c 4 -- "$source_wrp") == 1WZD ]]
sha256sum --strict --quiet --check "$build/inputs.sha256"
ln -sfn -- "$build" "$prefix/dosdevices/z:"
ln -sfn -- "$project" "$prefix/dosdevices/p:"

cd -- "$project"
status=0
env SteamAppId=830640 SteamGameId=830640 STEAM_COMPAT_APP_ID=830640 \
    STEAM_COMPAT_CLIENT_INSTALL_PATH="$steam" STEAM_COMPAT_INSTALL_PATH="$dayz_tools" \
    STEAM_COMPAT_LIBRARY_PATHS="$steam/steamapps" STEAM_COMPAT_DATA_PATH="$build/compat" \
    PROTON_USE_WINED3D=1 PROTON_USE_XALIA=0 WINEDEBUG="${RIFFY_WINEDEBUG:--all}" \
    "$runtime" -- "$proton" runinprefix cmd.exe /d /s /c \
    'cd /d P:\ && cd && Z:\Binarize\binarize.exe -norecurse -always -maxProcesses=0 P:\riffy\berlinfull Z:\output berlinfull.wrp' \
    > "$build/binarize-direct.log" 2>&1 || status=$?
printf '%s\n' "$status" > "$build/binarize-direct.exit"
if [[ ! -s "$output" || $(head -c 4 -- "$output") != OPRW ]]; then
    printf 'Binarize did not produce OPRW. See %s/binarize-direct.log.\n' "$build" >&2
    exit 1
fi
sha256sum -- "$output" | tee "$build/output.sha256"
if (( status != 0 )); then
    printf 'Binarize returned %s. Verify the complete OPRW before using it.\n' "$status" >&2
    exit "$status"
fi
