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
[[ -d $build/output && -z $(ls -A -- "$build/output") && ! -e $result && ! -e $cohort/native-complete.json && ! -e $build/binarize-direct.exit ]]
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
    --private-key "$private_key" --public-key "$public_key" --max-tiles 2
python3 -B - "$result/proof.json" "$cohort/native-complete.json" "$build/inputs.sha256" <<'PYTHON'
from hashlib import file_digest
import json
from pathlib import Path
import sys

proof_path, marker, inputs = map(Path, sys.argv[1:])
proof = json.loads(proof_path.read_bytes())
expected = {"berlin_city_lod2_379_5809.pbo", "berlin_city_lod2_380_5809.pbo"}
if (set(proof["archivesSha256"]) != expected or proof["verifiedNativeModelCount"] != 1872
        or proof["exactPboMembersVerified"] != 1874 or proof["signatureVerifiedWithFixtureKey"] is not True):
    sys.exit("Signed result differs from the verified eastern two-tile cohort")

def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()

receipt = {"format": "berlin-wannsee-east-two-native-complete-1", "compilerInputsSha256": sha(inputs),
           "signedShardProofSha256": sha(proof_path), "archiveSha256": proof["archivesSha256"],
           "nativeModels": 1872, "nativePackageMembers": 1874}
pending = marker.with_suffix(".json.pending")
with pending.open("x", encoding="utf-8") as out:
    json.dump(receipt, out, sort_keys=True, indent=2)
    out.write("\n")
pending.rename(marker)
print("Two signed archives and 1,874 native members verified.")
PYTHON
