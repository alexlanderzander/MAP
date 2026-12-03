# AVUS und Eisenbahn am Fischerhüttenweg

Der Fischerhüttenweg führt durch zwei getrennte Unterführungen. Die Berliner Forsten bestätigen den Verlauf zu Fuß unter der AVUS und den Bahngleisen. Der Berliner Bauwerksbestand führt die fünf A115-Teilbauwerke unter `3545065 1` bis `3545065 5`. Die amtlichen ALKIS-Brückenumrisse `DEBE06YYA00037H2` und `DEBE06YYA00037F9` haben 322,48 m² beziehungsweise 225,90 m² Grundfläche. Das TrueDOP 2025 zeigt die getrennten Trassen und die sichtbaren Wegmündungen. [Berliner Forsten](https://www.berlin.de/forsten/walderlebnis/ausflugstipps/suedwesten/kiesgrube-dahlemer-feld-und-die-duene-882718.php) · [Senatsliste der Teilbauwerke](https://pardok.parlament-berlin.de/starweb/adis/citat/VT/19/SchrAnfr/S19-23394.pdf#page=3) · [Vermessung und Bildausschnitt](proofs/berlin-avus-fischerhuettenweg-crossing.json)

Das Modell verwendet die vermessenen Fahrbahnflächen der A115 und die Straßen- und Gehwegflächen des Fischerhüttenwegs. Die obere Autobahnfläche und die getrennte Bahnbrücke folgen dem amtlichen 1-m-Oberflächenmodell. Für den tieferen Waldweg werden nur freie Straßenflächen an den jeweiligen Mündungen zur Höhenbestimmung verwendet. Zwischen den gemessenen Stellen verläuft ein stetiges Profil, da das Raster unter den Brücken auch interpolierte Werte des umliegenden Geländes enthält. Die 3D-Modelle halten die amtlich erfassten Widerlagerpositionen ein. [Quellen, Messpunkte und gespeicherte Anker](proofs/berlin-avus-fischerhuettenweg-crossing.json)

## Prüfergebnisse

Im Ausgangsgelände wurden an der A115 Steigungen bis 35,38 % gemessen. Auf den sechs geprüften Spuren des Quellmodells sind es höchstens 3,25 %. Die drei Spuren des unteren Waldwegs erreichen höchstens 7,92 %. Die modellierte lichte Höhe beträgt mindestens 4,18 m unter der A115 und 4,34 m unter der Bahnbrücke. Plattendicke und Widerlagertiefe sind angenähert. Für die tatsächlichen Unterkanten der beiden Bauwerke liegen keine Aufmaße vor. Das Bahnmodell enthält den Brückenkörper mit Widerlagern. Die Gleise selbst sind noch nicht modelliert. [Messwerte und Modellprüfung](proofs/berlin-avus-fischerhuettenweg-crossing.json)

Der Höhenpatch umfasst 36 Geländepunkte in Block `r0017-c0011`. Sein Ausgangs-WRP enthält bereits den Hüttenweg. Die 37 dort geänderten Punkte bleiben erhalten. Die neuen Modelle treffen an den geprüften Enden die Höhen der vorhandenen Straßenmodelle. Bei einer automatischen Neuerzeugung direkt auf dem geänderten Gelände können am westlichen Waldwegende bis zu 37 cm Höhenunterschied entstehen. Der Anschluss an dieser Stelle muss beim Einbau die nachgewiesene bestehende Straßenhöhe aufnehmen. Bei dem vorhandenen Kiefernmodell mit WRP-ID `33739551` senkt sich das Gelände um rund 39 cm. Für dieselbe Bodenverankerung muss seine Höhe entsprechend mitgeführt werden. [Höhenpatch](proofs/berlin-avus-fischerhuettenweg-height-patch.json) · [Unabhängige Geometrieprüfung](proofs/berlin-avus-fischerhuettenweg-crossing.json)

## Quellenbau

Der Prüfbeleg enthält die benötigten WFS-Merkmale und SHA-256-Prüfsummen der vollständigen Antworten. `$SURVEY_DIR` enthält Straßenflächen, Gehwege und Widerlagerlinien. `$DETAILNETZ` enthält die A115- und Waldwegachsen. `$STRUCTURES` enthält beide ALKIS-Brückenflächen. Verwende das im Prüfbeleg gebundene bearbeitbare Hüttenweg-WRP und die beiden amtlichen Höhenarchive. Der Ausgabepfad muss neu sein.

```bash
python tools/dayz_terrain/native_roads/prepare_fischerhuettenweg_crossing.py \
  --survey "$SURVEY_DIR" --detailnetz "$DETAILNETZ" --structures "$STRUCTURES" \
  --terrain "$INTEGRATED_HUETTENWEG_WRP" --dgm1 "$DGM1_378_5812" --bdom "$BDOM_378_5812" \
  --out "$FISCHER_CANDIDATE_DIR"
for layer in highway lower railway; do
  export-bridge-mlod "$FISCHER_CANDIDATE_DIR/$layer-geometry.json" "$FISCHER_CANDIDATE_DIR/$layer-mlod"
done
```

Der Rust-Exporter hat alle drei unbinarisierten Modelle zurückgelesen. Die folgende Weltkopie verwendet genau diese Modelle.

## Bearbeitbare AVUS-Kopie

Die getrennte AVUS-Karte übernimmt die 36 Höhenänderungen am Fischerhüttenweg auf der geprüften Hüttenweg-Welt. Die dort bereits eingebauten 37 Höhenwerte bleiben exakt erhalten. Die drei neuen Kreuzungsmodelle und ein viertes Modell mit kurzen Anschlussstücken sind in der Kopie platziert. Das vierte Modell erhält das Niveau der vorhandenen Fahrbahn an der A115-Südzufahrt sowie an beiden Waldwegenden. Seine geschlossenen Kollisionskörper reichen bis in den Boden. Die Anschlussflächen stammen aus dem zuvor vermessenen Straßenbestand. [Einbau- und Modellbeleg](../native_build/proofs/berlin-avus-fischerhuettenweg-world.json)

Sieben gewöhnliche Straßenmodelle wurden in `r0017-c0011` mit den nötigen Aussparungen neu erzeugt und verwenden ihre vorhandenen WRP-Positionen. Die Nachbarkanten schließen ohne gemessenen Höhenversatz an. Bei WRP-ID `33739551` wurde ausschließlich die Höhe der Kiefer an den abgesenkten Boden angepasst. Die übrigen 294.480 vorhandenen Objektplatzierungen blieben bytegleich. [Einbau- und Modellbeleg](../native_build/proofs/berlin-avus-fischerhuettenweg-world.json)

Die Prüfung der tatsächlich gespeicherten WRP-Positionen und der MLOD-Kollisionsflächen bestätigt die lichte Höhe von 4,18 m unter der A115 und 4,34 m unter der Bahnbrücke. An 30 geprüften Punkten der Straßenanschlüsse beträgt der größte Höhenunterschied 2,01 cm. Am westlichen Waldwegende sind es höchstens 0,31 mm. Am südlichen Anschluss der A115 in Richtung Nordosten bleibt ein kurzer Abschnitt steil. Dort liegen die Spitzen bei 15,31 % im Ausgangsgelände und bei 15,62 % im eingebauten Anschluss. Der Fahrtest in DayZ und das Gleismodell stehen aus. [Einbau- und Modellbeleg](../native_build/proofs/berlin-avus-fischerhuettenweg-world.json)

### Einbau reproduzieren

`$HUETTENWEG_WORLD` bezeichnet den geprüften Ordner mit der bearbeitbaren AVUS-Welt. `$FISCHER_SOURCE` enthält die drei Quellmodelle aus dem vorherigen Abschnitt. `$FISCHER_SURVEY` ist der örtliche WFS-Datensatz und `$AVUS` der bereits geprüfte Acht-Block-Bau. Die Befehle erzeugen eine neue Welt und legen die zusätzlichen und ersetzten Quellmodelle unter `source-models/` ab.

```bash
ROAD=tools/dayz_terrain/native_roads
BUILD=tools/dayz_terrain/native_build
PATCH="$ROAD/proofs/berlin-avus-fischerhuettenweg-height-patch.json"
SOURCE_PROOF="$ROAD/proofs/berlin-avus-fischerhuettenweg-crossing.json"

python "$BUILD/compose_huettenweg_corridor.py" stage-ground \
  --base "$HUETTENWEG_WORLD" --reference "$HUETTENWEG_WORLD/berlinfull.wrp" \
  --terrain-patch "$PATCH" --output "$PATCHED_GROUND"

python "$BUILD/prepare_fischerhuettenweg_ties.py" \
  --base "$HUETTENWEG_WORLD/berlinfull.wrp" --patched-ground "$PATCHED_GROUND" \
  --bridge-source "$FISCHER_SOURCE" --crossing-proof "$SOURCE_PROOF" --avus "$AVUS" --out "$TIES_SOURCE"
export-bridge-mlod "$TIES_SOURCE/ties-geometry.json" "$TIES_MLOD"

python "$ROAD/prepare_street_batch.py" \
  --index "$STREET_INDEX" --plan "$BLOCK_PLAN" --water "$OFFICIAL_WATER_GEOJSON" \
  --bridge "$POTSDAMER_BRIDGE_GEOMETRY" --bridge "$FISCHER_SOURCE/highway-geometry.json" \
  --bridge "$FISCHER_SOURCE/lower-geometry.json" --bridge "$FISCHER_SOURCE/railway-geometry.json" \
  --bridge "$TIES_SOURCE/ties-geometry.json" --terrain-wrp "$PATCHED_GROUND" \
  --window 17 11 17 11 --out "$REMESHED"

python "$BUILD/compose_fischerhuettenweg_corridor.py" \
  --base "$HUETTENWEG_WORLD" --survey-terrain "$RASTER_REFERENCE" --patched-ground "$PATCHED_GROUND" \
  --terrain-patch "$PATCH" --huettenweg-patch "$ROAD/proofs/berlin-avus-huettenweg-height-patch.json" \
  --bridge-source "$FISCHER_SOURCE" --crossing-proof "$SOURCE_PROOF" \
  --tie-source "$TIES_SOURCE" --tie-mlod "$TIES_MLOD" --avus "$AVUS" --remeshed "$REMESHED" \
  --road-exporter "$EXPORT_ROAD_MLOD" --output "$FISCHER_WORLD"

python "$BUILD/verify_fischerhuettenweg_world.py" \
  --world "$FISCHER_WORLD" --base "$HUETTENWEG_WORLD" --avus "$AVUS" \
  --survey "$FISCHER_SURVEY" --out "$FISCHER_WORLD_READBACK"
```

## Compiler-Eingaben und Charlottenburg

`stage_fischerhuettenweg_native.py` erstellt zwei getrennte Projekte für vier Brücken- und Anschlussmodelle sowie sieben ersetzte Straßenmodelle. Es prüft die MLOD-Dateien gegen die ursprünglichen Exportbelege und die vorhandenen Straßenanker gegen das vorherige Hüttenweg-WRP. Die Ausgabeverzeichnisse sind bis zur Binarisierung leer. Die anschließende Routine `stage_avus_native.py verify` liest die Geometrie, Roadway-LOD und Modellverankerung aus den entstandenen ODOL-Dateien. Ihr Ergebnis ist ein eigener Overlay-Beleg für die elf Modelle.

`carry_fischerhuettenweg.py` übernimmt die elf Quellen und 36 Höhenänderungen in eine neue Kopie der geprüften Charlottenburg-Welt. Die dort vorhandenen vier Objekt-IDs aus der älteren Fischerhüttenweg-Kopie sind bereits durch Gebäude belegt. Die vier neuen Modelle erhalten deshalb die freien IDs `33855541` bis `33855544`. Die sieben signierten Stadtgruppen, 21 ersetzten Gehwege und vier bereits geprüften Fahrbahnmodelle bleiben mit den vorhandenen Prüfsummen und Ankern gebunden. Der neue Geländebeleg prüft die jeweils betroffenen lokalen Ausschnitte gegen die richtigen Quellwelten. [Compiler-Eingaben und Charlottenburg-Prüfbeleg](../native_build/proofs/berlin-fischerhuettenweg-charlottenburg-carry.json)

Die zusammengeführte Kopie enthält 299.439 Objektplatzierungen. 299.434 vorhandene Datensätze bleiben bytegleich. Bei der Kiefer `33739551` ändert sich ausschließlich die Höhe. Die gesamte 36-Punkte-Korrektur ist übernommen und alle 37 Hüttenweg-Werte bleiben erhalten. Der getrennte Weltbau und ein DayZ-Spieltest stehen aus.

`$CHARLOTTENBURG` bezeichnet den geprüften Weltordner mit 299.435 Einträgen. Der aus dieser Welt vorbereitete Compiler-Seed enthält die nachgewiesenen nativen Straßenmodelle. `$FISCHER_WORLD` ist die oben gebaute AVUS-Kopie.

```bash
python "$BUILD/stage_fischerhuettenweg_native.py" \
  --world "$FISCHER_WORLD" --previous-world "$HUETTENWEG_WORLD" \
  --crossing-sources "$FISCHER_SOURCE" --tie-mlod "$TIES_MLOD" \
  --seed "$CHARLOTTENBURG_SEED" --output "$FISCHER_COMPILER_INPUTS"

python "$BUILD/compose_huettenweg_corridor.py" stage-ground \
  --base "$CHARLOTTENBURG" --reference "$HUETTENWEG_WORLD/berlinfull.wrp" \
  --terrain-patch "$PATCH" --output "$CHARLOTTENBURG_PATCHED_GROUND"

python "$BUILD/carry_fischerhuettenweg.py" \
  --descendant "$CHARLOTTENBURG" --source "$FISCHER_WORLD" \
  --huettenweg-reference "$HUETTENWEG_WORLD/berlinfull.wrp" \
  --patched-ground "$CHARLOTTENBURG_PATCHED_GROUND" --terrain-patch "$PATCH" \
  --huettenweg-patch "$ROAD/proofs/berlin-avus-huettenweg-height-patch.json" \
  --crossing-proof "$SOURCE_PROOF" --seed "$CHARLOTTENBURG_SEED" \
  --seed-proof "$CHARLOTTENBURG_SEED_PROOF" --output "$CHARLOTTENBURG_FISCHER_WORLD"

python "$BUILD/verify_fischerhuettenweg_world.py" \
  --world "$CHARLOTTENBURG_FISCHER_WORLD" --base "$HUETTENWEG_WORLD" --avus "$AVUS" \
  --survey "$FISCHER_SURVEY" --out "$CHARLOTTENBURG_FISCHER_READBACK"
```

### Übernahme der nativen Modelle

Die Fischerhüttenweg-Kopie wurde mit der aktualisierten Charlottenburg-Compilerbasis wiederholt. Beide WRP-Dateien und die lokalen Geländebelege sind jeweils bytegleich. Die vier Zehlendorfer Fahrbahnmodelle verwenden in der neueren Basis die korrigierten ODOL-Prüfsummen. Ihre WRP-Datensätze und die Prüfsummen aller 21 korrigierten Gehwege bleiben erhalten. Die unabhängige Rückleseprüfung der 30 Anschlüsse liefert dieselben Messwerte. [Quellen- und Compilerbasisbeleg](../native_build/proofs/berlin-fischerhuettenweg-charlottenburg-with-carriageways.json)

`$FISCHER_WORLD_WITH_CARRIAGEWAYS` zeigt auf diese Weltkopie mit `placed-readback.json`. `$PREDECESSOR_WITH_CARRIAGEWAYS` zeigt auf den oben geprüften Charlottenburg-Compilerbasisordner mit den vier verbesserten Zehlendorfer Fahrbahnkanten. Der erste Befehl erzeugt den bindenden Quellbeleg vor der Binarisierung. `$NATIVE_FISCHER_ASSETS` enthält anschließend die durch `stage_avus_native.py verify` nachgewiesenen ODOLs. Der zweite Befehl erstellt eine neue Compilerbasis mit vier zusätzlichen Modellen und sieben ersetzten Straßenmodellen. Die bisherigen Nativeingaben bleiben erhalten.

```bash
python "$BUILD/stage_fischerhuettenweg_world_base.py" prepare \
  --world "$FISCHER_WORLD_WITH_CARRIAGEWAYS" --predecessor "$PREDECESSOR_WITH_CARRIAGEWAYS" \
  --compiler-input "$FISCHER_COMPILER_INPUTS" --output "$WORLD_SOURCE_PROOF"

python "$BUILD/stage_fischerhuettenweg_world_base.py" bind \
  --world "$FISCHER_WORLD_WITH_CARRIAGEWAYS" --predecessor "$PREDECESSOR_WITH_CARRIAGEWAYS" \
  --compiler-input "$FISCHER_COMPILER_INPUTS" --source-proof "$WORLD_SOURCE_PROOF" \
  --native "$NATIVE_FISCHER_ASSETS" --output "$FISCHER_NATIVE_WORLD_BASE"
```

Beide Modellgruppen wurden erfolgreich binarisiert. Die ODOL-Rückleseprüfung erfasst 2.536 Roadway-Dreiecke und 8.235 Geometry-Dreiecke in den vier neuen Modellen. In den sieben ersetzten Straßenmodellen sind es 406 Roadway-Dreiecke. Die neue Compilerbasis enthält 3.513 geprüfte Dateipfade. Sie übernimmt 3.502 Prüfsummen aus der vorherigen Basis, ersetzt sieben und fügt vier hinzu. Die Compiler- und Terrain-Dateien enthalten dieselben elf ODOL-Ausgaben und erhalten die 25 bereits korrigierten Zehlendorfer Modelle. [Nativer Modell- und Compilerbasisbeleg](../native_build/proofs/berlin-fischerhuettenweg-native-world-base.json)

### Eingaben für den nativen Weltbau

Für den isolierten Weltbau übernimmt `stage_city_world.sh` diese Compilerbasis, das geprüfte WRP und die sieben bestehenden signierten Modellgruppen. Das neue Projekt enthält 12.283 Eingabedateien und dieselben 22 signierten Stadtkacheln wie der frühere Charlottenburg-Weltbau. Gegenüber dessen eingefrorenen Eingaben ändern sich nur die vier neuen Modellpfade, die elf korrigierten Straßen-ODOLs und die drei Dateien für WRP, Modellliste und Weltbeleg. [Prüfbeleg der Weltbau-Eingaben](../native_build/proofs/berlin-fischerhuettenweg-whole-world-compiler-ready.json)

`$FIRST_SIGNED_GROUP` und das Bash-Array `REMAINING_SIGNED_GROUPS` verweisen auf die sieben signierten Gruppen aus `verified-world.json`. `$CITY_IMPORTER` ist der geprüfte Rust-Weltleser mit Unterstützung für `check-bake --physical`. Nach der Vorbereitung benötigt der native Weltbau einen freien Compiler und einen eigenen Proton-Prefix aus dem neuen Projekt.

```bash
bash "$BUILD/stage_city_world.sh" "$FISCHER_NATIVE_WORLD_BASE/compiler-seed" \
  "$FISCHER_WORLD_WITH_CARRIAGEWAYS" "$FIRST_SIGNED_GROUP" "$CITY_IMPORTER" \
  "$FISCHER_WHOLE_STAGE" "${REMAINING_SIGNED_GROUPS[@]}"

RIFFY_PROTON_HOST=1 bash "$BUILD/binarize-linux.sh" "$FISCHER_WHOLE_STAGE"
"$CITY_IMPORTER" check-bake "$FISCHER_WHOLE_STAGE/project/riffy/berlinfull/berlinfull.wrp" \
  "$FISCHER_WHOLE_STAGE/output/berlinfull.wrp" --physical
```

Auf dem LAN-Rechner führt `run_fischer_whole_world_native.sh` den einzelnen Compilerlauf und den physischen Rücklesetest in derselben Unit aus. Rufe das Skript über seinen Dateipfad auf und übergib Projekt, fertigen Eingabebeleg, Rust-Weltleser und einen neuen Logpfad als vier Argumente. Bei Windows-Status 0 und Proton-Status 247 dokumentiert das Skript die physische Prüfung. Für die spätere Paketprüfung benötigt dieser Status eine getrennte native Bestätigung. [Ablauf für einen getrennten Bestätigungslauf](../native_build/AVUS-COMPILER-RECOVERY.md)

Der erste Weltbau erzeugte eine 108.540.522 Byte große OPRW-Datei. Der unabhängige Rücklesetest bestätigt die Gleichheit aller 16.777.216 Höhenwerte, 1.048.576 Materialzellen, 731 geordneten Geländematerialien, 299.439 Objekttransformationen und 11.083 Modellindexpfade. Windows meldete 0 und Proton 247. Der Bestätigungslauf, Paketbau und Spieltest stehen aus. [Prüfbeleg des ersten Weltbaus](../native_build/proofs/berlin-fischerhuettenweg-native-world-first-readback.json)
