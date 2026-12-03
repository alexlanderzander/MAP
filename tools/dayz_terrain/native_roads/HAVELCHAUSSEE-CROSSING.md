# AVUS und Eisenbahn am Kronprinzessinnenweg nahe Havelchaussee

Der Kronprinzessinnenweg führt auf dem Detailnetz-Abschnitt `49711` in Verkehrsebene −2 unter der AVUS und der parallelen Bahntrasse hindurch. Die Havelchaussee trifft diesen Weg rund 46 m nordwestlich der registrierten Bauwerksmitte. Der Berliner Bauwerksbestand führt die AVUS-Teilbauwerke unter `3545064 1` bis `3545064 5`. Die beiden ALKIS-Umrisse haben 227,90 m² und 184,39 m² Grundfläche. Die Luftaufnahme TrueDOP 2025 bestätigt die Lage der getrennten Trassen und der Wegmündungen. [Berliner Bauwerksbestand](https://pardok.parlament-berlin.de/starweb/adis/citat/VT/18/SchrAnfr/s18-16492.pdf#page=6) · [Detailnetz, ALKIS, Straßenbefahrung und Luftaufnahme](proofs/havelchaussee-sources/sources.json)

Das bisherige Geländeraster ragt bis zu 3,70 m in die untere Wegefläche. In der früheren AVUS-Geländeprobe erreichte die Längsneigung 18,40 %. Das amtliche 1-m-Oberflächenmodell setzt die AVUS an der Brücke auf etwa 46,3–46,6 m NHN. Die freien Messpunkte an den unteren Portalen liegen etwa auf 41,9–43,8 m NHN. Zwischen sichtbaren Portalpunkten verwendet das Modell stetige Höhenverläufe. Der A115- und der Bahnkörper folgen den ALKIS-Flächen und den amtlich erfassten Widerlagern. Der Grundriss des unteren Weges stammt aus der Straßenbefahrung. Die Prüfspuren gehen von der gemessenen Wegmitte aus. [Bisherige AVUS-Geländeprobe](proofs/berlin-avus-road-corridor.json) · [Messgrundlage und Quellengeometrie](proofs/berlin-avus-havelchaussee-crossing.json)

Die drei MLODs enthalten 1.604 Roadway-Dreiecke und 1.050 geschlossene Kollisionskörper. Der unabhängige Rücklesetest verifiziert 7.082 Punkte zwischen Roadway und dem vorgeschlagenen Terrain. Der kleinste Abstand beträgt 25,05 mm. Die Widerlager überdecken den unteren Weg in der Draufsicht mit 0 m². Die A115-Längsneigung ist in den sechs geprüften Spuren höchstens 4,09 %. Auf den drei Prüfspuren des unteren Weges sind es höchstens 13,56 %. [MLOD-Rücklesetest](proofs/berlin-avus-havelchaussee-mlod-readback.json) · [Messreihen](proofs/berlin-avus-havelchaussee-crossing.json)

Die modellierte lichte Höhe beträgt mindestens 2,68 m unter der AVUS und 3,27 m unter der Bahnbrücke. Die Plattendicken von 0,73 und 0,75 m sind Modellannahmen. Amtliche Messungen der tatsächlichen Unterkanten liegen in den genutzten Datensätzen nicht vor. Das Bahnmodell enthält den Brückenkörper mit Widerlagern. Die Gleise und die Eignung für einzelne Fahrzeugklassen in DayZ bleiben offen. [Höhenprofile und lichte Höhe](proofs/berlin-avus-havelchaussee-crossing.json)

## Gelände und Straßenanschlüsse

Der Patch senkt 28 Stützpunkte im Straßenblock `r0016-c0010` um bis zu 4,81 m. Er ist mit der Ausgangs-WRP gebunden. Die dort vorhandenen 73 Änderungen am Hüttenweg und Fischerhüttenweg bleiben bytegleich. In der geprüften Ausgangs-WRP braucht kein bestehender Objektanker mehr als 5 mm Höhenkorrektur im betroffenen Bereich. Spätere Weltstände müssen den lokalen Terrainbereich und ihre zusätzlichen Anker erneut prüfen. [Höhenpatch](proofs/berlin-avus-havelchaussee-height-patch.json) · [Rücklesetest](proofs/berlin-avus-havelchaussee-mlod-readback.json)

Ein Neuaufbau direkt auf dem abgesenkten Gelände würde am unteren westlichen Anschluss einen Absatz von 74,32 cm und an der südwestlichen A115-Zufahrt von 16,26 cm erzeugen. Das neue Anschlussmodell erhält die Höhen aus sieben geprüften Straßenmodellen der Fischerhüttenweg-Nachfolgekarte. 85 geschlossene Kollisionskörper reichen jeweils mindestens 79,95 mm in das korrigierte Gelände. Mit den für die WRP vorgesehenen Float32-Positionsankern beträgt der höchste Absatz an 18 inneren Prüfstellen 0,048 mm, am westlichen Kronprinzessinnenweg 0,011 mm und an der südwestlichen A115-Zufahrt 0,009 mm. [Rücklesetest der Anschlüsse](proofs/berlin-avus-havelchaussee-tie-readback.json)

Die Aussparungen sind als fünf neu exportierte Altstraßenmodelle mit exakt erhaltenen WRP-Ankern vorbereitet. Der bearbeitbare Kartenstand entfernt zwei vollständig abgedeckte alte Platzierungen anhand ihrer WRP-IDs `33849428` und `33849479`. Die verbleibenden 56 Straßenobjekte des Blocks behalten ihre bisherigen Modelldateien. Der kombinierte Quelltest prüft knapp 63 m gemeinsame Kante an 160 Stellen zwischen den geschlossenen Anschlüssen und den erhaltenen Straßen. [Straßenaussparung und kombinierte Modellprüfung](proofs/berlin-avus-havelchaussee-road-replacements.json)

## Quellenbau reproduzieren

`$SURVEY` ist `proofs/havelchaussee-sources/`. `DGM1` und `BDOM` sind die beiden im Quellenmanifest angegebenen Archive. `EDITABLE_WRP` bezeichnet den geprüften Fischerhüttenweg-Weltstand aus `berlin-avus-fischerhuettenweg-world.json`. `$OUT` ist ein neuer Ordner. Der letzte Schritt liest die tatsächlich exportierten MLOD-Roadway-Flächen und vergleicht sie mit der amtlichen Geometrie und den betroffenen Höhenzellen.

```bash
ROAD=tools/dayz_terrain/native_roads
BUILD=tools/dayz_terrain/native_build
python "$ROAD/prepare_havelchaussee_crossing.py" \
  --survey "$SURVEY" --terrain "$EDITABLE_WRP" \
  --dgm1 "$DGM1" --bdom "$BDOM" --out "$OUT"
for layer in highway lower railway; do
  export-bridge-mlod "$OUT/$layer-geometry.json" "$OUT/$layer-mlod"
done
PYTHONPATH="$ROAD" python "$BUILD/verify_havelchaussee_crossing.py" \
  --candidate "$OUT" --terrain "$EDITABLE_WRP" --structures "$SURVEY/bauwerkeflaechen.json" \
  --prior-patch "$ROAD/proofs/berlin-avus-huettenweg-height-patch.json" \
  --prior-patch "$ROAD/proofs/berlin-avus-fischerhuettenweg-height-patch.json" \
  --out "$OUT/independent-proof.json"
```

## Anschlüsse und Aussparungen reproduzieren

`$FISCHER_DESCENDANT` ist die bytegleich wiederholte Charlottenburg-WRP mit Fischerhüttenweg und Prüfsumme `9d5500f7870b33098672b4f72b30c53b6302a4d5bd5c4c308a586d4b6c482b70`. `$OLD_AVUS` bezeichnet den eingefrorenen AVUS-Straßenbau mit seinem MLOD-Satz. `$VERIFIED_AVUS` enthält dessen geprüfte ODOLs und den nativen Modellbeleg. `$OUT` enthält die drei Quellmodelle und den unabhängigen Rücklesetest aus dem vorherigen Abschnitt. `$TIES` und `$TRIMMED_ROADS` müssen neue Ziele sein.

```bash
BUILD=tools/dayz_terrain/native_build
survey_args=(--baseline "$FISCHER_DESCENDANT" --crossing "$OUT" --old-roads "$OLD_AVUS"
             --native-assets "$VERIFIED_AVUS" --structures "$SURVEY/bauwerkeflaechen.json")
python "$BUILD/prepare_havelchaussee_ties.py" "${survey_args[@]}" --out "$TIES"
export-bridge-mlod "$TIES/ties-geometry.json" "$TIES/mlod"
python "$BUILD/verify_havelchaussee_ties.py" "${survey_args[@]}" --survey "$SURVEY" \
  --ties "$TIES" --out "$TIES/independent-anchor-proof.json"
python "$BUILD/stage_havelchaussee_road_replacements.py" "${survey_args[@]}" --ties "$TIES" \
  --tie-readback "$TIES/independent-anchor-proof.json" --exporter "$EXPORT_ROAD_MLOD" --out "$TRIMMED_ROADS"
```

## Bearbeitbarer Kartenstand

Die geprüfte Kartenkopie übernimmt 28 Höhenänderungen im Block `r0016-c0010` und erhält die 73 Höhen am Hüttenweg und Fischerhüttenweg. Vier neue Modelle sind mit den IDs `33855545` bis `33855548` platziert. Zwei alte Straßenobjekte sind anhand ihrer exakten IDs und ursprünglichen Datensätze entfernt. Die übrigen 299.437 Objekt-Datensätze behalten ihre Bytes und Reihenfolge, darunter die fünf neu exportierten Altstraßenmodelle mit identischen Platzierungsankern. Der neue WRP enthält 299.441 Objekte. [Bearbeitbarer Weltbeleg](proofs/berlin-avus-havelchaussee-editable-world.json)

Die sieben signierten Indexgruppen mit 22 Kacheln und 9.221 Modellen bleiben gebunden. Der unabhängige Rücklesetest vergleicht die Geländefenster aller 22 Kacheln und 25 zuvor geprüfter Straßenbindungen bytegenau. 6.889 Werte im ursprünglichen Havelchaussee-Vermessungsfenster stimmen vor dem Patch mit dem Fischer-Nachfolger überein. Im geänderten Gelände lagen keine weiteren Nichtstraßen-Objektanker. Die Positionsangaben der vier neuen Modelle stimmen als Float32 exakt mit den im MLOD-Test verwendeten Koordinaten überein. [Physischer Quellabgleich](proofs/berlin-avus-havelchaussee-placed-readback.json)

`$FISCHER_DESCENDANT` ist der exakt verifizierte Fischer-Weltstand mit den vier korrigierten Fahrbahnmodellen. Seine WRP trägt weiterhin die Prüfsumme `9d5500f7870b33098672b4f72b30c53b6302a4d5bd5c4c308a586d4b6c482b70`. `$SURVEY_WRP` ist die unveränderte WRP aus dem ersten Havelchaussee-Vermessungslauf. Der Befehl erzeugt ausschließlich eine bearbeitbare Kopie. `$NEW_WORLD` muss ein neuer Zielordner sein.

```bash
python "$BUILD/compose_havelchaussee_corridor.py" \
  --baseline "$FISCHER_DESCENDANT" --survey-terrain "$SURVEY_WRP" \
  --crossing "$OUT" --ties "$TIES" --roads "$TRIMMED_ROADS" \
  --huettenweg-patch "$ROAD/proofs/berlin-avus-huettenweg-height-patch.json" \
  --fischer-patch "$ROAD/proofs/berlin-avus-fischerhuettenweg-height-patch.json" \
  --importer "$CITY_IMPORTER" --out "$NEW_WORLD"
```

## Native Modelle vorbereiten und übernehmen

Die Compiler-Eingaben enthalten genau die vier neu platzierten Bauwerke und fünf Straßenersetzungen. Der Prüfer bindet die Eingaben an den bearbeitbaren WRP, dessen unabhängigen Rücklesebeleg und den verifizierten nativen Fischer-Weltstand. Die Binarisierung der beiden Gruppen läuft nacheinander. Danach müssen die aus den ODOLs gelesenen Fahrflächen und Kollisionsschichten mit den geprüften MLODs übereinstimmen. [Eingabeprüfung](proofs/berlin-avus-havelchaussee-native-inputs.json)

Beide Modellgruppen wurden erfolgreich binarisiert. Die native Prüfung bestätigt 609 Roadway-Flächen der Straßenersetzungen und 1.689 der vier Bauwerke. Die neue Compilerbasis hat 3.515 Prüfsummeneinträge. Davon sind 3.506 aus der Fischer-Basis unverändert übernommen. Die gesonderte native Kompilierung der gesamten WRP und der Fahrtest stehen aus. [Prüfung der nativen Modellbasis](../native_build/proofs/berlin-avus-havelchaussee-native-asset-base.json)

Beim Einbau der nativen Modelle erhalten sowohl die Compilerbasis als auch der Paketquellbaum neun neue beziehungsweise ersetzte ODOLs. Beide vollständig überdeckten Modelle werden mitsamt ihren Prüfsummeneinträgen aus der neuen Kopie entfernt. Die bisherige Fischer-Basis sowie alle übrigen Prüfsummeneinträge bleiben erhalten. `$PYTHON` bezeichnet die Umgebung mit Shapely. Alle Ausgabepfade müssen frisch sein.

```bash
world_args=(--world "$NEW_WORLD" --previous-world "$FISCHER_DESCENDANT" --predecessor "$FISCHER_NATIVE_BASE")
"$PYTHON" "$BUILD/stage_havelchaussee_native.py" prepare "${world_args[@]}" \
  --crossing "$OUT" --tie "$TIES" --roads "$TRIMMED_ROADS" --output "$ASSET_COMPILER_INPUT"
bash "$BUILD/binarize-linux.sh" --street-group "$ASSET_COMPILER_INPUT/roads"
bash "$BUILD/binarize-linux.sh" --bridge-group "$ASSET_COMPILER_INPUT/bridges"
"$PYTHON" "$BUILD/stage_avus_native.py" verify --build "$ASSET_COMPILER_INPUT" \
  --road-verifier "$ROAD_ODOL_VERIFY" --bridge-verifier "$BRIDGE_ODOL_VERIFY" --output "$VERIFIED_ASSETS"
"$PYTHON" "$BUILD/stage_havelchaussee_native.py" bind "${world_args[@]}" \
  --compiler-input "$ASSET_COMPILER_INPUT" --native "$VERIFIED_ASSETS" --output "$NATIVE_BASE"
```
