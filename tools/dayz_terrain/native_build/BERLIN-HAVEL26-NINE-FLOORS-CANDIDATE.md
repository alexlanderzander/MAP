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
