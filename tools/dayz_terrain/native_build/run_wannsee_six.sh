#!/usr/bin/env bash
set -euo pipefail

usage() {
    printf 'Usage: %s --check|--compile-sign STAGED_COHORT\n' "$0" >&2
    exit 2
}

[[ $# == 2 ]] || usage
mode=$1
[[ $mode == --check || $mode == --compile-sign ]] || usage
cohort=$(realpath -- "$2")
tools=$(dirname -- "$(realpath -- "$0")")
workspace=$(realpath -- "$cohort/../..")
fixture="$workspace/staging/potsdamer-full-tile-package.AMPf1v"
verifier="$workspace/staging/potsdamer-full-tile-physics.uz4uhT/verify_city_odol"
dayzmake="$workspace/dayzmake-3.2.1/binary/dayzmake-v3.2.1-debian-trixie-x86_64/dayzmake"
build="$cohort/compile-input"
result="$cohort/native-signed-shards"
private_key="$fixture/private/berlintilefixture.biprivatekey"
public_key="$fixture/berlintilefixture.bikey"

sha256sum --strict --quiet --check "$cohort/execution.sha256"
[[ -x $dayzmake && -x $verifier && -s $private_key && -s $public_key && -s $build/compat/pfx/system.reg ]]
[[ -d $build/output && -z $(ls -A -- "$build/output") && ! -e $result && ! -e $build/binarize-direct.exit ]]
if [[ $mode == --check ]]; then
    printf '%s\n' 'Pinned tools and inputs are ready for a separate compiler run.'
    exit 0
fi

exec 9>"$cohort/compile-sign.lock"
flock -n 9 || { printf '%s\n' 'This cohort already has an active launcher.' >&2; exit 1; }
for unit in riffy-berlin-survival.service dayz-lan.service riffy-wannsee-survey-native.service \
    riffy-wannsee-bridge-recovered-city-world.service riffy-wannsee-world-direct-process.service \
    riffy-wannsee-west-city-shards.service riffy-wannsee-west-promoted-city-shards.service; do
    if systemctl --user is-active --quiet "$unit"; then
        printf 'The scheduled %s job is still active.\n' "$unit" >&2
        exit 1
    fi
done

RIFFY_PROTON_HOST=${RIFFY_PROTON_HOST:-0} bash "$tools/binarize-linux.sh" --city-batch "$build"
python3 -B "$tools/sign_staged_city_shards.py" "$build/batch.json" "$result" \
    --dayzmake "$dayzmake" --verifier "$verifier" \
    --private-key "$private_key" --public-key "$public_key" --max-tiles 6
python3 -B - "$result/proof.json" <<'PY'
import json
from pathlib import Path
import sys

proof = json.loads(Path(sys.argv[1]).read_bytes())
expected = {f"berlin_city_lod2_{column}_5809.pbo" for column in range(375, 381)}
if (set(proof["archivesSha256"]) != expected or proof["verifiedNativeModelCount"] != 4449
        or proof["exactPboMembersVerified"] != 4455 or proof["signatureVerifiedWithFixtureKey"] is not True):
    sys.exit("Signed result differs from the verified six-tile cohort")
print("Six signed archives and 4,455 native members verified.")
PY
