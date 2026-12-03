#!/usr/bin/env bash
set -euo pipefail
cohort=$(dirname -- "$(realpath -- "$0")")
workspace=$(realpath -- "$cohort/../..")
tools="$cohort/native-tools"
build="$cohort/compile-input"
result="$cohort/native-signed-shards"
verifier="$workspace/staging/potsdamer-full-tile-physics.uz4uhT/verify_city_odol"
fixture="$workspace/staging/potsdamer-full-tile-package.AMPf1v"
dayzmake="$workspace/dayzmake-3.2.1/binary/dayzmake-v3.2.1-debian-trixie-x86_64/dayzmake"
public_key="$fixture/berlintilefixture.bikey"
private_key="$fixture/private/berlintilefixture.biprivatekey"

test -f "$cohort/execution.sha256"
sha256sum --strict --quiet --check "$cohort/execution.sha256"
sha256sum --strict --quiet --check "$build/inputs.sha256"
[[ -x $dayzmake && -x $verifier && -s $public_key && -s $private_key ]]
[[ -s $build/compat/pfx/system.reg && -d $build/output && -z $(ls -A -- "$build/output") ]]
[[ ! -e $result && ! -e $cohort/native-complete.json && ! -e $build/binarize-direct.exit ]]
if [[ ${1:-} == --check ]]; then
  printf '%s\n' 'Sealed 102-model native source cohort ready.'
  exit 0
fi
[[ $# == 0 ]]

exec 9>"$cohort/native-compile.lock"
flock -n 9 || exit 1
units=(riffy-havelchaussee-native-assets.service riffy-berlin-383-5824-native-compile.service)
direct='(binarize\.exe|DayZServer(_x64)?(\.exe)?|DayZ_x64\.exe|DayZ_BE\.exe)'
while true; do
  pending=0
  for unit in "${units[@]}"; do
    case $(systemctl --user show -p ActiveState --value "$unit") in
      inactive|failed) ;;
      *) pending=1 ;;
    esac
  done
  for runtime in dayz-lan.service riffy-berlin-survival.service; do
    if systemctl --user is-active --quiet "$runtime"; then pending=1; fi
  done
  if pgrep -u "$(id -u)" -ix "$direct" > /dev/null; then
    pending=1
  else
    status=$?
    (( status == 1 )) || exit "$status"
  fi
  if (( ! pending )); then break; fi
  sleep 10
done
printf '%s\n' 'Dependent compilers terminal. No active same-user Binarize or DayZ.'
sha256sum --strict --quiet --check "$cohort/execution.sha256"
RIFFY_PROTON_HOST=${RIFFY_PROTON_HOST:-1} bash "$tools/binarize-linux.sh" --city-batch "$build"
python3 -B "$tools/sign_staged_city_shards.py" "$build/batch.json" "$result" \
  --dayzmake "$dayzmake" --verifier "$verifier" --private-key "$private_key" --public-key "$public_key" --max-tiles 1
python3 -B - "$cohort" <<'PYTHON'
import json, sys
from hashlib import file_digest
from pathlib import Path
cohort = Path(sys.argv[1])
result = cohort / 'native-signed-shards'
proof = result / 'proof.json'
record = json.loads(proof.read_bytes())
archive = 'berlin_city_lod2_377_5811.pbo'
if (set(record['archivesSha256']) != {archive} or record['verifiedNativeModelCount'] != 102
        or record['exactPboMembersVerified'] != 103 or record['signatureVerifiedWithFixtureKey'] is not True):
    sys.exit('Verified native archive does not match the authorized Havelchaussee model set')

def sha(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()

pending = cohort / 'native-complete.json.pending'
with pending.open('x', encoding='utf-8') as stream:
    json.dump({'format': 'berlin-havelchaussee-377-5811-native-complete-1', 'signedShardProofSha256': sha(proof),
               'archivesSha256': record['archivesSha256'], 'compilerInputsSha256': sha(cohort / 'compile-input/inputs.sha256'),
               'sourceWrpPlanPreflightSha256': sha(cohort / 'havel-city-preflight.json'),
               'nativeModels': 102, 'packageMembers': 103}, stream, sort_keys=True, indent=2)
    stream.write('\n')
pending.rename(cohort / 'native-complete.json')
print('Physical native readback and signature passed for all 102 buildings.')
PYTHON
