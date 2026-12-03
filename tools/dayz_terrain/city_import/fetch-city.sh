#!/usr/bin/env bash
set -euo pipefail

mode=${3:-all}
if [[ $# != 2 && ( $# != 3 || ( $mode != --rasters-only && $mode != --als-only ) ) ]]; then
    printf 'Usage: %s RIFFY_BERLIN_CITY_BIN CACHE [--rasters-only|--als-only]\n' "$0" >&2
    exit 2
fi

importer=$(realpath -- "$1")
cache=$(realpath -m -- "$2")
test -x "$importer"
mkdir -p -- "$cache"
exec 9>"$cache/.city-fetch.lock"
flock -n 9 || { printf 'Berlin sources are already downloading into %s\n' "$cache" >&2; exit 1; }

if [[ $# == 2 ]]; then
    "$importer" fetch "$cache" \
        --only road_curbs --only road_tram_tracks --only road_clearances \
        --only urban_structure_2024 --only building_age --only building_heights \
        --only water_depth_lines --only water_depth_areas --only water_bank_structure
fi
if [[ $mode != --als-only ]]; then
    "$importer" fetch "$cache" --only TrueDOP2026
fi
"$importer" fetch "$cache" --only ALS
