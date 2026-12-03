#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 ]]; then
    printf 'Usage: %s RIFFY_BERLIN_CITY_BIN CACHE\n' "$0" >&2
    exit 2
fi

importer=$(realpath -- "$1")
cache=$(realpath -m -- "$2")
test -x "$importer"
mkdir -p -- "$cache"
exec 9>"$cache/.city-fetch.lock"
flock -n 9 || { printf 'Berlin sources are already downloading into %s\n' "$cache" >&2; exit 1; }

"$importer" fetch "$cache" \
    --only road_curbs --only road_tram_tracks --only road_clearances \
    --only urban_structure_2024 --only building_age --only building_heights \
    --only water_depth_lines --only water_depth_areas --only water_bank_structure
"$importer" fetch "$cache" --only TrueDOP2026
"$importer" fetch "$cache" --only ALS
