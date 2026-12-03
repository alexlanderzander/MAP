#!/usr/bin/env bash
# Run one sealed native world build and read its actual geography back.
set -euo pipefail

if [[ $# != 4 ]]; then
    printf 'Usage: %s STAGE READY_PROOF CITY_IMPORTER RUN_LOG\n' "$0" >&2
    exit 2
fi

stage=$(realpath -- "$1")
proof=$(realpath -- "$2")
importer=$(realpath -- "$3")
log=$(realpath -m -- "$4")
native=$(dirname -- "$(realpath -- "$0")")
[[ ! -e "$log" ]]
exec > "$log" 2>&1

expected=$(jq -er --arg stage "$stage" '
    select(.nativeCompilerRun == false)
    | if (.format == "berlin-fischerhuettenweg-whole-world-compiler-ready-1"
          or .format == "berlin-havel-24-signed-city-whole-world-compiler-ready-1") and .emptyOutputVerified then
        .compilerInputsSha256
      elif .format == "berlin-havel-additive-signed-city-whole-world-compiler-ready-1"
           and .emptyOutputVerified and .stageDirectory == $stage
           and .authenticatedPreviousReadyProofSha256 and .authenticatedPreviousPackage.packageProofSha256
           and .authenticatedPreviousInputsSha256 == .previousCompilerInputsSha256
           and (.expectedAddedTileModelCounts | length) > 0 then
        .compilerInputsSha256
      elif .format == "berlin-reflink-native-recovery-input-1" and .freshOutputDirectoryEmpty
           and .sourceWholeWorldReadyReceiptSha256 then
        .recoveryInputsSha256
      else empty end
' "$proof")
read -r observed _ < <(sha256sum -- "$stage/inputs.sha256")
[[ "$observed" == "$expected" && -z $(ls -A -- "$stage/output") && ! -e "$stage/binarize-direct.log" ]]
usage=$("$importer" 2>&1 || true)
if ! rg -q 'check-bake .*--physical' <<< "$usage"; then
    printf 'The supplied world reader must support check-bake --physical.\n' >&2
    exit 2
fi
for service in dayz-lan.service riffy-berlin-survival.service; do
    if systemctl --user is-active --quiet "$service"; then
        printf 'The world compiler needs the host while %s is inactive.\n' "$service" >&2
        exit 1
    fi
done
direct='(binarize\.exe|DayZServer(_x64)?(\.exe)?|DayZ_x64\.exe|DayZ_BE\.exe)'
if pgrep -u "$(id -u)" -ix "$direct" >/dev/null; then
    printf 'A same-user Binarize or DayZ process is already running.\n' >&2
    exit 1
else
    status=$?
    (( status == 1 )) || exit "$status"
fi

status=0
RIFFY_PROTON_HOST=1 bash "$native/binarize-linux.sh" "$stage" || status=$?
printf '\nBinarize wrapper exit: %s\n' "$status"
case "$status" in
    0|247) ;;
    *) exit "$status" ;;
esac
rg -Fxq 'Windows compiler exit: 0' "$stage/binarize-direct.log"
"$importer" check-bake "$stage/project/riffy/berlinfull/berlinfull.wrp" "$stage/output/berlinfull.wrp" --physical
if [[ "$status" == 247 ]]; then
    printf 'Physical readback passed. Independent native confirmation remains required for package verification.\n'
fi
