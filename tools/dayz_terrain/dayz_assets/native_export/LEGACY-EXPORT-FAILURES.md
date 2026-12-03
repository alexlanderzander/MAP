# Fünf historische Berliner Kachelexporte

Die fünf Fehlerbelege der ersten Exportreihe lassen sich den exakten eingefrorenen Quellen und ihren reparierten Modellen zuordnen. In LoD2_380_5819 wurden zwei außergewöhnlich große Gebäude am selben Anker in insgesamt fünf physische Teile unterteilt. Ihr vermessenes Kollisionsvolumen bleibt erhalten. Bei LoD2_383_5824 wurden gleich hohe konvexe Kollisionskörper mit identischer Vereinigung zusammengelegt. Die beiden Kacheln LoD2_384_5810 und LoD2_384_5818 benötigten je eine Korrektur an einer exakt flächenlosen sichtbaren Fläche. Für diese vier Kacheln liegen bereits signierte Testpakete mit physischer Rückleseprüfung vor. [Abgleich aller fünf Fehlerbelege](proofs/berlin-five-visual-corner-failure-dispositions.json)

## LoD2_387_5819

Der ältere Exporter mit SHA-Präfix `de0bfae6` wies das Gebäude `DEBE01YYK0002KkI` zurück. Der bereits geprüfte Exporter mit SHA-Präfix `69b544d3` verarbeitet dieselbe Quelldatei und überspringt zwei Dreiecke, deren Fläche in den amtlichen Koordinaten und in den konvertierten nativen Float32-Koordinaten exakt null ist. Der Löschpfad hat keine übrigen Flächen oder Punkte verschoben. Die unabhängige Rückleseprüfung verglich die 218 verbleibenden sichtbaren Flächen mit ihrer Reihenfolge innerhalb der Flächen, alle 13 Roadway-Flächen und die 54 konvexen Kollisionskörper in jedem der drei Kollisions-LODs. Die übrigen Modell-IDs, Modellpfade und Platzierungen sind Teil desselben abgeschlossenen 343-Modell-Exports. Das native Paket und der Spieltest für diese Kachel stehen aus. [Physischer Rücklesebeleg](proofs/berlin-387-5819-exact-visual-readback.json)

```bash
p="$PWD/work/berlin-native"
work="$p/test-prep/berlin-replay-five-city-export.q2QcH4"
source="$p/staging/whole-city-geometry-alkis-v2/LoD2_387_5819"
failures="$p/staging/whole-city-mlod-alkis-v2-visual-corner/failures"
fixed="$p/test-prep/berlin-zero-visual-faces.mO7axZ/cargo-target/release/berlin-city-mlod"
python "$work/MAP/tools/dayz_terrain/dayz_assets/native_export/verify_exact_visual_omission.py" \
  "$source" "$failures/LoD2_387_5819.json" "$work/387-full-audit.json" \
  "$work/LoD2_387_5819" "$fixed" "$work/387-readback-replayed.json"
```

## Exportserie mit dem reparierten Writer fortsetzen

Der bestehende Lauf ab LoD2_390_5808 speichert den SHA-256 des älteren Writers im Batchplan. Nach Ende dieses Laufs den Wert `nextTile` aus dessen `mlod-source-report.json` übernehmen und damit einen neuen Exportordner starten. Die alten Ergebnisse und etwaigen Fehlerbelege bleiben unter ihrer ursprünglichen Prüfsumme erhalten. Frühere Fehler können anhand ihrer ursprünglichen Checkpoints separat bearbeitet werden.

```bash
p="$PWD/work/berlin-native"
old="$p/staging/whole-city-mlod-alkis-v2-visual-corner-from-390-5808"
batch="$p/staging/native-mlod-follow-target/release/berlin-city-mlod-batch"
fixed="$p/test-prep/berlin-zero-visual-faces.mO7axZ/cargo-target/release/berlin-city-mlod"
next=$(jq -er '.nextTile' "$old/mlod-source-report.json")
output="$p/staging/whole-city-mlod-exact-zero-area-from-$next"
systemd-run --user --wait --pipe --unit=riffy-berlin-exact-zero-area-follow \
  -p CPUQuota=40% -p MemoryHigh=410M -p MemoryMax=600M -p Nice=15 -p IOWeight=12 \
  /usr/bin/ionice -c3 "$batch" "$p/staging/whole-city-geometry-alkis-v2" "$output" "$fixed" \
  --from-tile "$next" --max-tiles 16 --follow-seconds 3600
```
