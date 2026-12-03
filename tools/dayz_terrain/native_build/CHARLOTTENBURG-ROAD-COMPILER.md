# Charlottenburger Straßen für den nativen Compiler

Die vorbereitete Gruppe enthält die 366 unveränderten MLODs der geprüften Straßenquelle. Die echten 960-m-Blöcke enthalten 24, 55, 86, 173, 10 und 18 Modelle. Der Compilerordner bindet 745 Dateien an ihre Prüfsummen. Dazu gehören die 366 MLODs im Compilerprojekt, ihre unabhängigen Kopien für den physischen Vergleich, die sechs Blockbelege und die Liste der offenen Platzierungen. Der isolierte Proton-Prefix hat eigene P- und Z-Laufwerke. Der Ausgabeordner ist leer. [Eingabeprüfung](proofs/berlin-charlottenburg-road-compiler-ready.json) · [Unabhängige MLOD-Rückleseprüfung](../native_roads/proofs/berlin-charlottenburg-editable-road-source.json)

Die Fahrbahnaussparungen am Bahnhof Charlottenburg und an der Sybelstraße bleiben im unveränderten Quellenstand erhalten. Sieben offene oder zurückgestellte Gehwegflächen schneiden sechs exportierte Gehwegmodelle. Die sechs Modellpfade sind von der automatischen Platzierung ausgeschlossen. Die beiden Bahnhofseinfahrten und ihre Stützwände brauchen tiefer liegende, absolute Vermessungshöhen. Die endgültige Weltplatzierung bleibt für die ganze Gruppe offen. [Platzierungssperren](proofs/berlin-charlottenburg-road-placement-holds.json)

## Vorbereiten und getrennt kompilieren

Die bestehende Eingabe liegt in `work/berlin-native/test-prep/berlin-charlottenburg-native-road-stage.bOBTMS/compile-input`. Eine Wiederholung nutzt einen neuen Ordner und den eingefrorenen Compiler-Seed.

```bash
p="$PWD/work/berlin-native"
work="$p/test-prep/berlin-charlottenburg-native-road-stage.bOBTMS"
code="$work/MAP/tools/dayz_terrain/native_build"
seed="$p/staging/berlin-avus-native-compiler.ijPQl2/combined-world-base-charlottenburg/compiler-seed"
editable="$p/test-prep/berlin-charlottenburg-editable-streets.mimrSh/editable"
verifier="$p/staging/potsdamer-street-odol-proof.tgu6iM/verify_road_odol"
build="$work/compile-input"

# Repeat only when a new stage is needed.
python "$code/stage_charlottenburg_road_compiler.py" "$seed" "$editable" "$verifier" "$work/compile-input-repeat"
sha256sum --strict --quiet --check "$build/inputs.sha256"

# Run in the reserved native compiler window.
RIFFY_PROTON_HOST=1 bash "$code/binarize-linux.sh" --street-group "$build"
"$verifier" "$build/src" "$build" > "$work/physical-road-readback.json"
```

Die unabhängige Prüfung verlangt je einen erfolgreichen Windows- und Proton-Status. Sie liest alle 366 ODOL-Modelle und vergleicht ihre Modellpfade, lokalen gerichteten Flächen, Roadway-Textur, Modellmittelpunkte und leeren Geometry-LODs mit den gebundenen MLODs. Die Summe der befahrbaren Dreiecke muss 107.749 bleiben. Ein abweichender nativer Status führt zu einer neuen getrennten Prüfung.

## Signierten Prüfcontainer vorbereiten

Der optionale Prüfcontainer nutzt `riffy/berlinfull/models/streets` als Paketpräfix und enthält genau die 366 verifizierten ODOL-Dateien. Der Packschritt prüft den nativen Bestand selbst erneut, erzeugt die Testsignatur, verifiziert sie und liest die Paketliste und die Prüfsumme jedes Mitglieds zurück. Die Gehwegsperren werden mit dem separaten Beleg ausgegeben und sind Voraussetzung für spätere Platzierungsarbeit. Die Eingabe ohne native Ergebnisse wurde vor Zugriff auf die Signaturschlüssel abgewiesen. Die native Kompilierung und das signierte Prüfpaket stehen aus.

```bash
python "$code/pack_charlottenburg_road_fixture.py" "$build" "$verifier" "$work/signed-road-fixture" \
  --dayzmake "$DAYZMAKE" --private-key "$FIXTURE_PRIVATE" --public-key "$FIXTURE_PUBLIC"
```
