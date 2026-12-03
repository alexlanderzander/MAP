# Wannsee und Survival-Diagnose auf dem signierten Havel-26-Stand

Im signierten Havel-26-Paket wurde die einzelne statische Wasserfläche am Wannsee erneut geprüft. Die Terrain-PBO enthält die geprüfte native WRP mit 300.829 Objekten und verlangt `DZ_Water`. Das Stock-Modell hat dieselbe Platzierungs-ID `33842928`, Position und Matrix wie im früheren Wannsee-Prüfstand. Die Modellfläche misst 2.704 m². An 25 unveränderten Höhenpunkten beträgt der geplante Abstand vom Boden zum Wasserspiegel 6,5 m. Die Sichtbarkeit im Spiel, der Wassereintritt und das Schwimmen bleiben Teil der Windows-Abnahme. [Nativer Wasserbeleg](proofs/berlin-havel26-wannsee-static-water-audit.json)

Die getrennte Survival-Diagnose bindet einen fokussierten Datensatz an dieselbe native WRP und alle 26 signierten Gebäudepakete. Der Rust-Planer bindet 181 echte Gebäudeanker und alle 5.432 Bodenpunkte an die installierten Modelle. Darin enthalten sind 172 Charlottenburger Gebäude mit 4.057 Punkten und neun erweiterte Havel-Erdgeschosse mit 1.375 Punkten. Die vorherigen acht Prüfgruppen bleiben als eigener Quellstand erhalten. Die Testmission übernimmt keine Wasser- oder Objektüberlagerungen und enthält keinen gestarteten Spielstand. Die Signaturen und der vollständige lokale Datei-Hashsatz wurden geprüft. [Quellenbeleg](proofs/berlin-havel26-offline-survival-source.json) · [Prüfung der isolierten Testmission](proofs/berlin-havel26-offline-runtime.json)

## Offline wiederholen

```bash
p="$PWD/work/berlin-native"
c="$p/MAP/tools/dayz_terrain/native_build"
water="$p/MAP/tools/dayz_terrain/native_water"
work="$p/test-prep/berlin-havel26-nine-floors-combined.eamwtV"
run="$p/test-prep/berlin-havel26-offline-runtime-replay"
mkdir -- "$run"
package="$work/diagnostic-output/package"
release="$package/release/@BerlinFull"
reference="$p/staging/berlin-havel-25-offline-acceptance.7CxhS3/inputs.json"
reader=$(jq -er .importer "$reference")
deploy=$(jq -er .riffyDeploy "$reference")
template=$(jq -er .runtimeTemplate "$reference")
stock=$(jq -er .stockMission "$reference")
dayzmake="$p/dayzmake-3.2.1/binary/dayzmake-v3.2.1-debian-trixie-x86_64/dayzmake"
geo="$p/survival-input/.geo-venv/bin/python"
keys=("$release"/keys/*.bikey)
[[ ${#keys[@]} -eq 1 ]]
key=${keys[0]}
stem=${key##*/}
terrain="$release/addons/berlinfull.pbo"
rehearsal="$p/test-prep/berlin-384-two-city-preflight.mF3xtN/5818-havel25-placement-rehearsal.5sXTKo"
floors="$p/test-prep/berlin-havel25-floor-native.UBqxUJ/5810-ready/floor-native-ready.json"
mlods="$p/test-prep/berlin-classified-entry-room-sweep.7yRZlT/full-171-tile-editable-mlods/LoD2_384_5810/manifest.json"

nice -n 19 ionice -c3 "$geo" -B "$water/audit_water_deployment.py" \
  --archive "$terrain" --signature "$terrain.${stem%.bikey}.bisign" --key "$key" \
  --dayzmake "$dayzmake" --importer "$reader" --source "$work/combined-world/berlinfull.wrp" \
  --native "$package/compiled/terrain/berlinfull.wrp" \
  --stock-model "$p/survival-input/stock-measurements/lake_50x50.p3d" \
  --bathymetry "$p/survival-input/wannsee-bathymetry-pol-epsg25833.geojson" \
  --expect one-stock-pilot --out "$run/water.json"

nice -n 19 ionice -c3 "$geo" -B "$c/prepare_havel26_offline_survival_batch.py" \
  --world "$work/combined-world" --release "$work/diagnostic-output" --stage "$work/compile-input" \
  --rehearsal-loot "$rehearsal/rehearsal-loot-source" --floor-ready "$floors" \
  --floor-mlod-manifest "$mlods" --output "$run/focused-source"
nice -n 19 ionice -c3 python3 -B "$deploy/prepare-loot-survey-set.py" \
  --world "$work/combined-world" --package "$package" \
  --indexes "$work/compile-input/dependency-artifacts/by-index" --placements "$run/focused-source" \
  --stock-mission "$stock" --output "$run/loot-diagnostics"
nice -n 19 ionice -c3 "$reader" loot-probe-plan "$run/loot-diagnostics/input.json" "$run/loot-diagnostics/plans"
plan="$run/loot-diagnostics/plans/placements-0001.json"
runtime="$run/offline-runtime"
nice -n 19 ionice -c3 bash "$deploy/stage-survey-structures.sh" \
  "$template" "$release" "$template/@riffysurvivors" "$runtime" "$dayzmake" "$reader" --batch "$plan"
(cd "$runtime" && nice -n 19 ionice -c3 sha256sum --strict --quiet --check signed-content.sha256)
nice -n 19 ionice -c3 "$geo" -B "$c/verify_havel26_offline_survival_runtime.py" \
  --world "$work/combined-world" --release "$work/diagnostic-output" --stage "$work/compile-input" \
  --focused-source "$run/focused-source" --plan "$plan" --runtime "$runtime" --water-audit "$run/water.json" \
  --previous-water-proof "$c/proofs/berlin-havel25-wannsee-static-water-deployment.json" \
  --out "$run/havel26-offline-runtime-proof.json"
```
