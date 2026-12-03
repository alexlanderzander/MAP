# Charlottenburger Straßenmodelle für das geprüfte Fenster 384_5818

Die geprüfte 1.250 × 1.250 m große Quelle wurde mit dem bestehenden Rust-Exporter als vollständiger editierbarer Satz ausgegeben. Die Rückleseprüfung erfasst 176 Fahrbahn-, 4 Radweg- und 186 Gehwegmodelle. Alle 107.749 Dreiecke wurden in Render und Roadway mit derselben Reihenfolge der Eckpunkte gelesen. Alle 366 Platzierungen sind im nativen Float32-Format exakt. Die größte Abweichung eines in das Weltkoordinatensystem verschobenen Punktes beträgt 0,978 mm. Acht lokale Koordinaten liegen beim Wechsel von Float64 zu Float32 auf einer Rundungsgrenze. Ihre jeweils benachbarten darstellbaren Werte weichen um höchstens 0,954 µm voneinander ab. Der Export enthält die an die vermessenen Höhen gebundenen Roadway-Flächen und die vorgesehenen leeren Geometry-LODs. [Rücklese- und Quellenbeleg](proofs/berlin-charlottenburg-editable-road-source.json)

Sechs exportierte Gehwegmodelle überschneiden sich mit den sieben zurückgestellten Quellflächen. Der Beleg nennt die betroffenen Modellnamen und die Überdeckungsflächen. Zwei Flächen benötigen einen vermessenen Gehweganschluss (`cl_gehweg.144889`, `cl_gehweg.605252`). Vier bleiben wegen offener Höhen- oder Bauwerksfragen zurückgestellt (`cl_gehweg.148462`, `cl_gehweg.178992`, `cl_gehweg.256555`, `cl_gehweg.547170`). Der doppelte Gehweg `cl_gehweg.607573` bleibt bis zum gemeinsamen Einbau mit seinem Ersatzboden zurückgestellt. Der vollständige editierbare Satz bewahrt diesen Nachweis für die spätere Platzierungsprüfung.

Die unteren Fahrbahnen `cm_fahrbahn.17137` und `cm_fahrbahn.19933` am Bahnhof Charlottenburg bleiben ausgespart. Für den Bereich unter `b_bauwerke.18505` fehlen absolute Fahrbahnhöhen. Die Anschlussprüfung umfasst auch die beiden offenen Stützwände `DEBEATKB100008S5` und `DEBEATKB100008SM`. Die Sybelstraße-Maske für `cm_fahrbahn.7639` bleibt erhalten. In Welt-Float32 liegen bei der Bahnhofsaussparung 0,02434 m² und bei der Sybelstraße 0,00280 m² Überdeckung im Randbereich. Innerhalb der um 2 mm nach innen versetzten Grenzen beträgt die Überdeckung in beiden Fällen 0 m². Native Kompilierung, Karteneinbau und Spieltest stehen aus. [Vermessung der Unterführung](../native_build/proofs/berlin-5818-charlottenburg-havel25-underpass-hold.json) · [Kombinierter Quellenstand](../native_build/proofs/berlin-5818-combined-street-source-proof.json)

## Reproduktion

```bash
p="$PWD/work/berlin-native"
work="$p/test-prep/berlin-charlottenburg-editable-streets.mimrSh"
source="$p/test-prep/berlin-384-two-city-preflight.mF3xtN/5818-combined-street-source.oMzX9a"
code="$work/MAP/tools/dayz_terrain/native_roads"
writer="$p/staging/potsdamer-street-mlod.zNLDJc/export_road_mlod"
nice -n 15 ionice -c3 "$writer" "$source/street-surfaces.json" "$work/editable-repeat"
PYTHONPATH="$code/../dayz_assets/native_export" PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 \
  nice -n 16 ionice -c3 "$p/survival-input/.geo-venv/bin/python" "$code/verify_charlottenburg_street_export.py" \
  "$source/street-surfaces.json" "$source/unified-sidewalks/proof.json" \
  "$p/staging/berlin-street-index.wE1ihc/streets.sqlite" "$writer" "$work/editable-repeat" "$work/readback-repeat.json"
```
