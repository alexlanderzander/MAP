# AVUS-Brücke am Hüttenweg

Die A115 führt auf zwei 2012 erneuerten Teilbauwerken über den Hüttenweg. Das Detailnetz führt sie als `10115_1` Richtung Zehlendorf und `10115_2` Richtung Charlottenburg. Der ALKIS-Umriss `DEBE06YYA00037JM` mit 530,85 m² und die Widerlagerlinien verorten das Bauwerk im Block `r0019-c0012`. Die örtliche Fahrbahn, der Gehweg und der Radweg folgen den jeweiligen Umrissen der Berliner Straßenbefahrung. [Detailnetz Berlin](https://daten.berlin.de/datensaetze/detailnetz-berlin-wfs-4f2045ef) · [Senatsliste der Teilbauwerke](https://pardok.parlament-berlin.de/starweb/adis/citat/VT/19/SchrAnfr/S19-23394.pdf#page=3)

Das Berliner Meter-Oberflächenmodell setzt die erhöhten Fahrbahnen auf etwa 57,9–58,1 m NHN. Das Meter-Geländemodell erfasst die tiefer liegende Straße bei etwa 52,2–52,4 m NHN. Im bisherigen 12-m-DayZ-Geländeraster sinken die Autobahnspuren in die Unterführung ab. Die tiefere Straße verschwindet stellenweise im Gelände. Der Kandidat enthält ein Modell mit den beiden Autobahnfahrbahnen und den vermessenen Widerlagern sowie ein eigenes Modell für die Straße, den Gehweg und den Radweg unter der Brücke. [Messwerte und Quellen](proofs/berlin-avus-huettenweg-crossing.json)

Die Modellprüfung misst mindestens 4,52 m freien Raum zwischen unterer Straße und modellierter Brückenunterseite. Die Dicke der Platte von 0,85 m und die Tiefe der Widerlager sind Modellannahmen. Die geprüften Vermessungsquellen enthalten keine Bauzeichnung mit der tatsächlichen Unterkante. Die erzeugten Geometrien und die gemessene Ebenentrennung sind im Prüfbeleg getrennt dokumentiert. [Messwerte und Quellen](proofs/berlin-avus-huettenweg-crossing.json)

## Anschlüsse und Höhenänderungen

Die drei Prüfspuren je Fahrtrichtung und auf dem Hüttenweg schließen an die Höhe der vorhandenen Straßenmodelle an. In den korrigierten Abschnitten werden maximal 7,23 % Längsgefälle gemessen. Der Kandidat enthält 37 gezielte Änderungen an Geländestützpunkten. Ihre alten Höhen und Bytepositionen sind an das bearbeitbare Ausgangs-WRP gebunden. Der Höhenpatch ist im Kandidaten abgelegt und im bestehenden WRP noch nicht eingetragen. [Höhenpatch](proofs/berlin-avus-huettenweg-height-patch.json)

Beim Einbau müssen obere und untere Fahrbahn gemeinsam mit dem Höhenpatch übernommen werden. Beide Modelle liegen unter `riffy/berlinfull/models/bridge/` und haben eigene vertikale Anker. Der Rust-Exporter hat beide unbinarisierten Modelle zurückgelesen. [Prüfsummen und Anker](proofs/berlin-avus-huettenweg-crossing.json)

## Bearbeitbare Berlin-Welt mit AVUS

Eine separate bearbeitbare Karte übernimmt alle 294.111 vorhandenen Objektplatzierungen bytegleich. Sie ergänzt 368 AVUS-Straßenmodelle und die beiden Modelle am Hüttenweg. Das Ausgangs-WRP für den Höhenpatch und die wiederhergestellte Berlin-Karte hatten vor dem Einbau identische Gelände- und Materialdaten. Der Einbau änderte exakt die 37 freigegebenen Höhenwerte. [Welt- und Einbauprotokoll](../native_build/proofs/berlin-avus-huettenweg-world.json)

In Block `r0019-c0012` wurden neun gewöhnliche Straßenmodelle neu aufgebaut. Bei acht Modellen waren die Flächen für die beiden Kreuzungsebenen auszusparen. Ein zusätzlicher Gehweg folgte der geänderten Geländeform. Die Übergänge der neun Prüfspuren zu den tatsächlich eingebauten Quellmodellen haben an 18 Endpunkten höchstens 2,98 cm Höhenunterschied. Die Nachbarkante zu `r0018-c0012` schließt über 33,30 m Fahrbahn ohne messbaren Höhenversatz an. Die Straßenflächen überschneiden weder die neue Kreuzung noch amtlich erfasstes Wasser. [Unabhängige Prüfung der eingebauten Modelle](../native_build/proofs/berlin-avus-huettenweg-world.json)

Die vier Anschlussrampen am Hüttenweg folgen weiterhin dem Gelände. Auf den geprüften Rampenachsen wurden Spitzen zwischen 19,4 % und 29,8 % gemessen. Entlang der AVUS stehen vier weitere höhengetrennte Kreuzungen aus. Für Spanische Allee, Havelchaussee, Fischerhüttenweg und den Jagen-Übergang liegen amtliche Umrisse und Höhenstichproben vor. Dort fehlen die getrennten Fahrbahnebenen und die Korrektur der Geländeanschlüsse. Die neue Welt ist ein bearbeitbarer Kandidat mit MLOD-Quellmodellen. Binarisierung, Signatur und der Fahrtest in DayZ stehen aus. [Rampen und verbleibende Übergänge](../native_build/proofs/berlin-avus-huettenweg-world.json)

### Bearbeitbare Welt reproduzieren

`$RECOVERED_WORLD` bezeichnet den Ordner mit dem bisherigen `berlinfull.wrp` und seinem Prüfbeleg. `$RASTER_REFERENCE` ist das bearbeitbare WRP, aus dem die Höhenproben des Brückenmodells stammen. `$BRIDGE_MODELS` enthält die beiden zurückgelesenen MLODs und ihre Geometrie-JSONs. `$AVUS` enthält den vorherigen Acht-Block-Bau. Erzeuge die Höhenkopie und baue die Straßenmodelle für genau einen Block neu. Füge sie anschließend mit dem übrigen Straßenbestand zur Welt zusammen.

```bash
ROAD=tools/dayz_terrain/native_roads
BUILD=tools/dayz_terrain/native_build
PATCH="$ROAD/proofs/berlin-avus-huettenweg-height-patch.json"

python "$BUILD/compose_huettenweg_corridor.py" stage-ground \
  --base "$RECOVERED_WORLD" --reference "$RASTER_REFERENCE" \
  --terrain-patch "$PATCH" --output "$PATCHED_GROUND"

python "$ROAD/prepare_street_batch.py" \
  --index "$STREET_INDEX" --plan "$BLOCK_PLAN" --water "$OFFICIAL_WATER_GEOJSON" \
  --bridge "$POTSDAMER_BRIDGE_GEOMETRY" --bridge "$BRIDGE_MODELS/upper-bridge-geometry.json" \
  --bridge "$BRIDGE_MODELS/lower-underpass-geometry.json" --terrain-wrp "$PATCHED_GROUND" \
  --window 19 12 19 12 --out "$REMESHED"

python "$BUILD/compose_huettenweg_corridor.py" compose \
  --base "$RECOVERED_WORLD" --reference "$RASTER_REFERENCE" --patched-ground "$PATCHED_GROUND" \
  --terrain-patch "$PATCH" --bridge-source "$BRIDGE_MODELS" \
  --bridge-proof "$ROAD/proofs/berlin-avus-huettenweg-crossing.json" \
  --avus "$AVUS" --avus-proof "$ROAD/proofs/berlin-avus-road-corridor.json" \
  --remeshed "$REMESHED" --road-exporter "$EXPORT_ROAD_MLOD" --output "$EDITABLE_CANDIDATE"

python "$BUILD/verify_huettenweg_junction.py" \
  --world "$EDITABLE_CANDIDATE" --base "$RECOVERED_WORLD/berlinfull.wrp" --avus "$AVUS" \
  --bridge-source "$BRIDGE_MODELS" --water "$OFFICIAL_WATER_GEOJSON" --out "$JUNCTION_READBACK"
```

Der Ordner `source-models` enthält die hinzugekommenen Modelle am jeweiligen virtuellen DayZ-Pfad. Für die spätere Binarisierung benötigt die Kopie zusätzlich die Modellpakete der bisherigen Berlin-Karte. Der Weltbeleg enthält die Prüfsummen aller neu platzierten MLODs und ihre in das WRP geschriebenen Koordinaten.

### Native Modelle prüfen

Der Compiler erhält acht geprüfte Straßenblöcke mit den Korrekturen am Hüttenweg und eine getrennte Gruppe mit Brücke und Unterführung. Der Quellabgleich prüft jede Datei und ihren Positionsanker gegen `verified-world.json`. Die zwei Compilerläufe prüfen anschließend die befahrbaren Flächen und die Kollisionskörper. Der Ausgabeordner enthält die geprüften ODOL-Modelle an den virtuellen Pfaden der Karte.

```bash
python "$BUILD/stage_avus_native.py" prepare \
  --world "$EDITABLE_CANDIDATE" --avus "$AVUS" \
  --avus-proof "$ROAD/proofs/berlin-avus-road-corridor.json" \
  --bridges "$BRIDGE_MODELS" --seed "$COMPILER_SEED" --output "$ASSET_BUILD"
bash "$BUILD/binarize-linux.sh" --street-group "$ASSET_BUILD/roads"
bash "$BUILD/binarize-linux.sh" --bridge-group "$ASSET_BUILD/bridges"
python "$BUILD/stage_avus_native.py" verify --build "$ASSET_BUILD" \
  --road-verifier "$VERIFY_ROAD_ODOL" --bridge-verifier "$VERIFY_CITY_ODOL" \
  --output "$VERIFIED_ASSET_OVERLAY"
```

Für eine anschließende Kartenfassung mit weiteren Gebäuden prüft `stage_avus_world_base.py` die unveränderten Gelände-, Material- und AVUS-Objektdaten. Verwende dieselbe Python-Umgebung mit Shapely wie für die WRP-Quellprüfung. Verifizierte ODOL-Dateien werden sowohl in die Compilerbasis als auch in die Terrain-Quelldateien für den Paketbau übernommen. Die so erzeugte Basis geht anschließend zusammen mit den signierten Gebäudepaketen an `stage_city_world.sh`.

```bash
python "$BUILD/stage_avus_world_base.py" --avus "$EDITABLE_CANDIDATE" \
  --candidate "$COMBINED_WORLD/berlinfull.wrp" --native "$VERIFIED_ASSET_OVERLAY" \
  --compiler "$PREVIOUS_COMPILER_BASE" --terrain "$PREVIOUS_TERRAIN_ASSETS" \
  --output "$COMBINED_BASE"
```

Für die geprüften Wannsee-Gehwege ergänze `--sidewalk "$SIDEWALK_BUILD"` und `--sidewalk-world "$SIDEWALK_EDITABLE_WRP"`. Der Helfer übernimmt die 21 nativen Gehwege nur bei unveränderten Platzierungen und Geländedaten, passend zum Prüfbeleg der Binarisierung. Auch spätere Kartenfassungen mit zusätzlichen Gebäuden können dieselben Modelle verwenden, wenn diese Prüfung besteht.

## Reproduktion

Der Prüfbeleg enthält die benötigten WFS-Merkmale und SHA-256-Prüfsummen der vollständigen Antworten. `$SURVEY_DIR` enthält die örtlichen Straßen-, Gehweg-, Radweg- und Widerlagermerkmale. `$DETAILNETZ` enthält die beiden A115-Achsen und die drei Teile der Hüttenweg-Achse. `$STRUCTURES` enthält die ALKIS-Brückenfläche. Für dieselben Ergebnisse verwende die Gelände- und Rasterdateien aus dem Beleg. Die Erzeugung schreibt ihre Dateien in ein neues Verzeichnis.

```bash
python tools/dayz_terrain/native_roads/prepare_huettenweg_crossing.py \
  --survey "$SURVEY_DIR" --detailnetz "$DETAILNETZ" --structures "$STRUCTURES" \
  --terrain "$EDITABLE_WRP" --dgm1 "$DGM1_380_5814" --bdom "$BDOM_380_5814" \
  --out "$CANDIDATE_DIR"
export-bridge-mlod "$CANDIDATE_DIR/upper-bridge-geometry.json" "$CANDIDATE_DIR/upper-mlod"
export-bridge-mlod "$CANDIDATE_DIR/lower-underpass-geometry.json" "$CANDIDATE_DIR/lower-mlod"
```
