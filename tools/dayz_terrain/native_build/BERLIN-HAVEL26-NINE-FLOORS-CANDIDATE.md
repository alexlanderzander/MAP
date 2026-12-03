# Charlottenburg und neun Havel-Erdgeschosse im gemeinsamen Kartenstand

Die geprüfte editierbare WRP verbindet 26 signierte Gebäudekacheln mit insgesamt 11.147 Stadtmodellen. Die 713 neuen Modelle in `LoD2_384_5818` ersetzen 252 exakt identifizierte Standardobjekte. Der Rücklesetest vergleicht alle übrigen 300.116 Datensätze mit Havel-25 und prüft das identische Gelände und Materialraster mit 101 bereits belegten Höhenkorrekturen. Die neun neuen Erdgeschosse in `LoD2_384_5810` stehen an ihren unveränderten WRP-Ankern. Die Prüfung liest die Modellzentren und Hüllenmaße erneut direkt aus beiden signierten PBOs. 24 bestehende Kacheln behalten ihre bisherigen Paketprüfsummen. [Zusammenführungsbeleg](proofs/berlin-havel26-nine-floors-combined-candidate.json)

Die editierbare Arbeitskopie enthält 300.829 Weltobjekte. Sie führt die acht vorhandenen Charlottenburger Beutebatches als geprüfte Quellen weiter. Die Daten enthalten 6.808 Gebäude und 76.317 Bodenpunkte. Der zusammengeführte Laufzeitkatalog und die Navigation müssen gegen die fertige Gelände- und Gebäudefassung geprüft werden. Der Straßenstand bleibt mit 366 geprüften Quellmodellen, sieben Gehwegfällen und den noch fehlenden Infrastrukturmodellen als eigener Prüfstand erhalten. Die Arbeitskopie ist für Offline-Prüfungen gekennzeichnet. Die Signierung und Abnahme der Gesamtwelt folgen nach dem Einbau der noch offenen Geometrie.

## Offline nachvollziehen

```bash
p="$PWD/work/berlin-native"
code="$p/MAP/tools/dayz_terrain/native_build"
work="$p/test-prep/berlin-384-two-city-preflight.mF3xtN"
rehearsal="$work/5818-havel25-placement-rehearsal.5sXTKo"
out="$p/test-prep/berlin-havel26-floor-merge-replay"
nice -n 16 ionice -c3 "$p/survival-input/.geo-venv/bin/python" -B "$code/seal_havel26_nine_floor_candidate.py" \
  --world "$work/havel-25-editable-world" \
  --asset-base "$p/staging/berlin-havelchaussee-native.GqbLZ9/world-base" \
  --rehearsal "$rehearsal/rehearsal" \
  --north "$work/5818-delta-native-signed-shard" \
  --floor-run "$p/test-prep/berlin-havel25-floor-native.UBqxUJ/5810-ready" \
  --previous-package "$p/staging/berlin-havel-25-offline-acceptance.7CxhS3/accepted/package" \
  --street-proof "$code/proofs/berlin-5818-combined-street-source-proof.json" \
  --street-surfaces "$work/5818-combined-street-source.oMzX9a/street-surfaces.json" \
  --loot "$rehearsal/rehearsal-loot-source" \
  --dayzmake "$p/dayzmake-3.2.1/binary/dayzmake-v3.2.1-debian-trixie-x86_64/dayzmake" \
  --output "$out"
```

## Isolierte Compiler-Eingabe prüfen

Die Compiler-Vorbereitung übernimmt die saubere Proton-Vorlage der Havel-Welt, die unverknüpfte Arbeitskopie der editierbaren WRP und genau die 11 signierten Indexgruppen. Der zusätzliche Prüflauf vergleicht alle Pins mit der angenommenen Havel-25-Eingabe. Er erlaubt den Charlottenburger Zuwachs, die neun belegten Havel-ODOL-Änderungen und die zugehörigen Eingabe- und Abhängigkeitsbelege. Der Hash des Terrain- und Materialpräfixes sowie die Inventare der nativen Kollisions-LODs bleiben nachvollziehbar. Der Hash der kompilierten WRP entsteht beim nativen Lauf. Der Rücklesetest vergleicht danach Gelände, Materialzellen und Objekttransformationen mit der editierbaren Quelle. [Beleg der isolierten Compiler-Eingabe](proofs/berlin-havel26-nine-floor-native-stage.json)

```bash
seed="$p/staging/berlin-havelchaussee-native.GqbLZ9/world-base/compiler-seed"
importer="$p/test-prep/berlin-ce-multi-build.GVI9bF/release-cache/release/riffy-berlin-city"
stage="$out-compile-input"
parent="$p/test-prep/berlin-havel-25-ready.BrKvXm"
accepted="$p/staging/berlin-havel-25-offline-acceptance.7CxhS3/accepted"
mapfile -t roots < <(jq -r '.signedTileIndexes[].index.path | sub("/shard/city-model-index.json$";"")' "$out/verified-world.json")
nice -n 19 ionice -c3 bash "$code/stage_city_world.sh" "$seed" "$out" "${roots[0]}" "$importer" "$stage" "${roots[@]:1}"
nice -n 19 ionice -c3 "$p/survival-input/.geo-venv/bin/python" -B "$code/verify_havel26_nine_floor_stage.py" \
  --previous "$parent/compile-input" --previous-ready "$parent/whole-world-ready.json" \
  --previous-package-acceptance "$accepted/package-acceptance-proof.json" \
  --source "$out" --stage "$stage" --output "$out-compiler-stage-diagnostic-receipt.json"
```

## Signiertes Diagnosepaket nach dem nativen Rücklesetest

Die Paketvorprüfung vergleicht die bereitgestellten 26 Stadt-PBOs mit Havel-25 und den beiden geprüften Änderungen. Nach erfolgreicher nativer Kompilierung prüft das Skript die vollständige Rücklesezeile für 300.829 Objekte und 13.011 Modellpfade erneut. Es übernimmt die Stadt-PBOs bytegleich, signiert den neuen Terrain-PBO lokal und prüft das vollständige Diagnosepaket mit 27 Signaturen und 13.004 eigenen Modellen. Der Beleg kennzeichnet die ausstehende Kartenabnahme. Die Paketprüfung startet weder einen Compiler noch das Spiel.

```bash
p="$PWD/work/berlin-native"
code="$p/MAP/tools/dayz_terrain/native_build"
work="$p/test-prep/berlin-havel26-nine-floors-combined.eamwtV"
base="$p/staging/berlin-havel-25-offline-acceptance.7CxhS3/accepted/package"
args=(
  --stage "$work/compile-input" --ready "$work/compiler-stage-diagnostic-receipt.json"
  --combined "$work/combined-world/combined-candidate-proof.json" --base "$base"
  --terrain "$p/staging/berlin-havelchaussee-native.GqbLZ9/world-base/terrain-assets"
  --importer "$p/test-prep/berlin-ce-multi-build.GVI9bF/release-cache/release/riffy-berlin-city"
  --dayzmake "$p/dayzmake-3.2.1/binary/dayzmake-v3.2.1-debian-trixie-x86_64/dayzmake"
  --private-key "$BERLIN_SIGNING_PRIVATE_KEY" --public-key "$BERLIN_SIGNING_PUBLIC_KEY"
  --mod "$base/release/@BerlinFull/mod.cpp" --output "$work/diagnostic-output"
)
geo="$p/survival-input/.geo-venv/bin/python"
nice -n 19 ionice -c3 "$geo" -B "$code/package_havel26_nine_floor_diagnostic.py" --preflight "${args[@]}"
# Nach dem erfolgreichen nativen Rücklesetest.
nice -n 16 ionice -c3 "$geo" -B "$code/package_havel26_nine_floor_diagnostic.py" "${args[@]}" \
  --native-readback-log "$work/native-bake.log"
```

Das lokale Diagnosepaket liegt unter `diagnostic-output/package/release/@BerlinFull`. Der zugehörige Beleg liegt unter `diagnostic-output/offline-diagnostic-package-proof.json`.

Beide getrennten Durchläufe haben den Windows-Exitmarker 0 und Proton-Status 247 aufgezeichnet. Ihre unterschiedlichen WRP-Dateien liefern dieselben 16.777.216 Höhenwerte, 1.048.576 Materialzellen, 731 geordneten Geländematerialien, 300.829 Platzierungen und 13.011 Modellpfade wie die editierbare Eingabe. Die Paketstufe hat 27 Archive mit ihren Signaturen verifiziert und 13.004 eigene Modelle im Paket abgeglichen. Der Straßen- und Infrastruktureinbau, der native Spieltest und die Freigabe stehen aus. [Paketbeleg](proofs/berlin-havel26-nine-floor-signed-diagnostic-package.json) · [Archivprüfsummen](proofs/berlin-havel26-nine-floor-signed-diagnostic-catalog.json)

## Unabhängige Reserve nach Proton-Status 247

Für die Reserve bleiben der primäre Ausgabeordner und seine Belege erhalten. Der andere Durchlauf bekommt dieselben verifizierten Eingaben in separaten Dateien und den sauberen Proton-Prefix aus dem ursprünglichen Seed. Der Prüfer liest alle 14.235 Hashes erneut und bestätigt exakt dieselbe normalisierte Eingabeliste. Die signierten Kacheln und das Terrain bleiben über ihre Prüfbelege gebunden. Die Vorbereitung führt keinen Compiler aus. [Prüfbeleg der unabhängigen Reserve](proofs/berlin-havel26-nine-floor-recovery-input.json)

```bash
seed="$p/staging/berlin-havelchaussee-native.GqbLZ9/world-base/compiler-seed"
trial="$work/independent-native-reserve"
source="$work/compile-input"
mkdir -m 700 -- "$trial"
mkdir -m 700 -- "$trial/clone-pending" "$trial/clone-pending/output"
nice -n 19 ionice -c3 cp -a --reflink=always -- \
  "$source/project" "$source/dependency-artifacts" "$source/Binarize" \
  "$source/world-models.txt" "$seed/compat" "$trial/clone-pending/"
ln -sfn -- "$trial/compile-input/Binarize" "$trial/clone-pending/project/binarize"
ln -sfn -- "$trial/compile-input/project" "$trial/clone-pending/compat/pfx/dosdevices/p:"
ln -sfn -- "$trial/compile-input" "$trial/clone-pending/compat/pfx/dosdevices/z:"
nice -n 19 ionice -c3 "$geo" -B "$code/verify_world_recovery_input.py" "$source" "$seed" "$trial" \
  --stage-proof "$work/compiler-stage-diagnostic-receipt.json"
```

Für ein Diagnosepaket nach dem Status 247 sind zwei getrennte native Ergebnisse und ihre vollständigen Rücklesetests erforderlich. Liefert auch die Reserve Status 247 mit Windows-Exitmarker 0, vergleicht der bestehende Paketprüfer beide Ausgaben physisch. Endet die Reserve mit Proton-Status 0, nutzt das Diagnosepaket ihre unabhängig geprüfte WRP. Ein einzelnes 247-Ergebnis bleibt gesperrt.

```bash
nice -n 16 ionice -c3 "$geo" -B "$code/package_havel26_nine_floor_diagnostic.py" "${args[@]}" \
  --native-readback-log "$work/native-247-physical-readback.txt" \
  --reserve "$trial/compile-input" --reserve-ready "$trial/recovery-ready-proof.json" \
  --reserve-native-readback-log "$trial/native-reserve.log"
```
