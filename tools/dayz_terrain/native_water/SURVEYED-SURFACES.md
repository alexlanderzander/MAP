# Amtliche Ufer als native Wasserquellen

Der erste Ausschnitt liegt an der Spree bei Monbijou. Er verwendet die amtliche Wasserfläche `e_gew_gewaesser_fl.100` im Bereich DayZ X 23085–23360 / Z 24190–24400. Der örtlich geprüfte Pegel setzt die Fläche auf 30,791 m NHN. Die großräumigen Spree- und Landwehrkanal-Umrisse haben mehrere Pegelstände und benötigen jeweils eine räumliche Abgrenzung. [Pegelregister](../../../DataSources/berlin_water_reach_gauges.json)

Der Generator schneidet die amtliche Fläche am geprüften Ausschnitt aus. Er erhält getrennte Polygone und trockene Innenflächen. Die Koordinaten liegen auf einem binären Raster von 1/256 m, damit benachbarte Modelle im DayZ-Weltkoordinatensystem dieselben Randpunkte verwenden. Jede Kachel wird trianguliert und gegen den Uferverlauf geprüft. Ein zusätzlicher Vergleich kontrolliert Punktsätze an gemeinsamen Wasserkanten, Überlappungen und Flächenabweichungen. Der Bericht hält Überschneidungen mit amtlich vermessenen positiven Tiefenbändern und die unvermessene Restfläche getrennt fest.

## Monbijou-Ausschnitt erzeugen

Der Geometrieexport benötigt Python, Shapely ab 2.1, jq und das örtliche Geoportal-Quellpaket. Starte aus dem MAP-Repository.

```bash
water=tools/dayz_terrain/native_water
inputs=/pfad/zum/survival-input
python3 "$water/prepare_surface.py" \
  --source "$inputs/city-water-hydrology-with-gauges/berlin-official-hydrology-epsg25833.geojson" \
  --activation "$inputs/city-water-activation/water-activation-index.json" \
  --gauges DataSources/berlin_water_reach_gauges.json \
  --bathymetry "$inputs/berlin-bathymetry-epsg25833.gpkg" \
  --official-id e_gew_gewaesser_fl.100 --gauge-body 6306415 \
  --name spree_monbijou --bounds 23085 24190 23360 24400 --out /data/monbijou-water
```

`surface-manifest.json` enthält die Quellenprüfsummen, die Höhenbasis und die Metriken. `placements.tsv` liefert die zukünftigen absoluten Platzierungen für die WRP. Die Tests rekonstruieren die Dreiecke aus den lokalen Modelldaten, prüfen die Rundung auf DayZ-Genauigkeit und vergleichen die Fläche mit der ursprünglichen Geometrie.

Für den MLOD-Export verwende vorhandene Rust-Bibliotheken aus denselben Toolchain-Builds. `native_deps` enthält `dayzmake_core` 0.4.0. `utility_deps` enthält `anyhow`, `serde_json` und `sha2`, etwa aus dem Berlin-Import.

```bash
rustc --edition 2021 \
  -L dependency="$native_deps" -L dependency="$utility_deps" \
  --extern dayzmake_core="$dayzmake_core_rlib" --extern anyhow="$anyhow_rlib" \
  --extern serde_json="$serde_json_rlib" --extern sha2="$sha2_rlib" \
  "$water/export_surface_mlod.rs" -o /tmp/export_surface_mlod
/tmp/export_surface_mlod /data/monbijou-water /data/monbijou-mlod
```

Der Prüfbau enthält sechs Quellenmodelle mit 139 Dreiecken. Die amtliche Fläche misst 11.318,143 m² und enthält ein trockenes Loch. Die sechs gemeinsamen Wasserkanten stimmen punktgenau überein. Das native Raster verändert 0,449 m² innerhalb des 7,8125-mm-Prüfstreifens am Umriss. Der örtliche Tiefenband-Datensatz deckt diesen Ausschnitt zu 0 m² ab. Für den Gewässergrund wird an dieser Stelle eine eigene Datenprüfung benötigt. Der Export schreibt keine Geländehöhen.

Die separate Abfrage am Wannsee-Prüfpunkt findet das amtliche Tiefenband `morphologie_gewaesser_pol.40618` mit mindestens 6,5 m. Es deckt den unabhängigen Prüfbereich von 2 × 2 m vollständig ab.

Die lokale DayZ-Datei `dz\water\ponds\lake_50x50.p3d` hat die vier nativen LODs Resolution, Geometry, Memory und Roadway. Geometry ist ohne Kollisionsflächen und trägt die Klasse `pond`. Roadway verwendet `water_ext.paa`. Die Ansicht referenziert die DayZ-Normalmap und `water_lake.rvmat`. Die erzeugten MLOD-Dateien übernehmen dieses Muster und werden nach dem Schreiben erneut eingelesen. Die Native-LOD-Prüfung nach der späteren Binarisierung muss zeigen, welche Wasserbereiche die Engine tatsächlich anhand ihrer Flächen erkennt.

Die erste Windows-Abnahme bleibt der separate fest eingebaute Stock-Teich. Danach kann ein eigener Prüfbuild die neuen Quellen binarisieren und die sichtbare Oberfläche, das Schwimmen, das trockene Loch innerhalb des Modellrechtecks und beide Seiten der Kachelfugen messen. [Wannsee-Prüfbau](STATIC-POND.md)

## Landwehrkanal an der Potsdamer Brücke

Für den Abschnitt an der Potsdamer Brücke liegt der Modellwasserspiegel auf **32,03 m NHN**. Das Land Berlin gibt für den Pegel Zoo (5866301, Kanalkilometer 1,90) dieses Mittelwasser für den Zeitraum vom 1. November 2010 bis zum 31. Oktober 2020 an. In derselben Stauhaltung liegen das Oberwasser der Unterschleuse (OP, 586620) und das Unterwasser der Oberschleuse (UP, 586610). Die gespeicherten WSV-Kennwerte dieser beiden Pegel ergeben durch Addition von Mittelwasser und Pegelnullpunkt 32,018 m beziehungsweise 32,031 m NHN. Auf den Außenseiten der Schleusen ergeben sich dagegen 30,738 m und 32,331 m NHN. Diese Pegel begrenzen die Übertragung des Zoo-Mittelwerts auf die Stauhaltung. [Berliner Mittelwasserwerte](https://wasserportal.berlin.de/download/Berlin_Hauptwerte_Wasserstaende.pdf#page=1) · [Unterschleuse OP](https://pegelonline.wsv.de/gast/stammdaten?pegelnr=586620) · [Oberschleuse UP](https://pegelonline.wsv.de/gast/stammdaten?pegelnr=586610) · [Schleusenregister](https://www.elwis.de/DE/dynamisch/Schleuseninformationen/anzeigen?schleusenid=267%2C268)

Der eigene Prüfbereich umfasst DayZ X 21110–21420 / Z 22510–22660. Der Schnitt mit dem amtlichen Umriss `e_gew_gewaesser_fl.140` beträgt 7.136,565 m² und umfasst 882,848 m² des vermessenen Brückengrundrisses. Der lokale OSM-Kanalabschnitt 16093960 überschneidet 6.902,195 m² der amtlichen Fläche und dient zur Zuordnung der Stauhaltung. Die Ufer im Prüfmodell folgen vollständig der amtlichen Kontur. Die nächstgelegene Fläche aus dem Berliner Schleusenlayer liegt rund zwei Kilometer vom Fenster entfernt. [Berliner Gewässerverzeichnis](https://daten.berlin.de/datensaetze/gewasserverzeichnis-wfs-353f1716) · [Quellplan und Prüfsummen](../../../DataSources/potsdamer-landwehrkanal-fixture.json)

```bash
water=tools/dayz_terrain/native_water
inputs=/pfad/zum/survival-input
python3 "$water/prepare_surface.py" \
  --source "$inputs/city-water-hydrology-with-gauges/berlin-official-hydrology-epsg25833.geojson" \
  --activation "$inputs/city-water-activation/water-activation-index.json" \
  --reviewed-fixture DataSources/potsdamer-landwehrkanal-fixture.json \
  --bathymetry "$inputs/berlin-bathymetry-epsg25833.gpkg" \
  --official-id e_gew_gewaesser_fl.140 --name landwehr_potsdamer \
  --bounds 21110 22510 21420 22660 --out /data/potsdamer-water
```

Der Geometrieexport erstellt sieben MLOD-Quellmodelle mit 105 Dreiecken. Sieben gemeinsame Wasserkanten stimmen punktgenau überein. Das native Raster verändert 0,620 m² innerhalb des 7,8125-mm-Prüfstreifens am Ufer. Im vorhandenen Berliner Tiefenband-Datensatz beträgt die gemessene Deckung im Ausschnitt 0 m². Der Prüfstand enthält die Oberfläche mit ihrem Mittelwasser und belässt den vorhandenen Gewässergrund.

Der Quellplan gilt ausschließlich für diesen Bereich. Der stadtweite Index führt den gesamten Landwehrkanal weiterhin als Gewässer mit mehreren Pegelständen. Die vorbereitete Wasserfläche wird erst nach der Windows-Abnahme des Wannsee-Teichs in einen eigenen DayZ-Prüfbau übernommen.

## Bodenabgleich mit Havel-25

Der Offline-Abgleich rekonstruiert alle 244 Oberflächendreiecke aus den 13
geprüften Mesh-Dateien. Er schneidet die Wasserflächen entlang der tatsächlichen
12-m-Geländedreiecke des Havel-25-WRP. Das Ergebnis enthält die Flächen je
Wasserkachel und berücksichtigt das trockene Loch der Spree-Geometrie. Maßgeblich
sind die Oberflächenhöhen, die die späteren Platzierungen als Float32 speichern.

| Ausgewählter Ausschnitt | Wasserfläche der Quelle | Gelände auf oder über Sollspiegel | Potenziell mindestens 1,50 m Wassertiefe |
|---|---:|---:|---:|
| Spree am Monbijoupark | 11.318,19 m² | 4.930,80 m² | 0,00 m² |
| Landwehrkanal an der Potsdamer Brücke | 7.136,72 m² | 6.096,39 m² | 745,83 m² |

Beide Ausschnitte enthalten im vorhandenen amtlichen Datensatz 0 m²
vermessene Tiefenbänder. Für spätere Wasserplatzierungen muss das Flussbett
separat belegt oder als modelliertes Bett gekennzeichnet und geprüft werden.
Der Abgleich misst das unveränderte Havel-25-Terrain. Der separate
Wannsee-Test auf Windows bleibt erforderlich. [Prüfbeleg mit
Quellprüfsummen](../native_build/proofs/berlin-havel25-river-terrain-coverage.json)

## Mehrere vermessene Gewässerflächen für eine gemeinsame Karte

Der Köpenicker Quellstand verbindet die amtlichen Uferflächen von Dahme, Spree und Müggelspree. `compose_surveyed_water_batch.py prepare` verknüpft die geprüfte Geländevariante mit den Compiler-Gruppen des vorhandenen Wasser-Stagers. Die originalen WRP-Bytes werden mit der Sohlenkorrektur verglichen. Jede Abweichung muss einem freigegebenen Float32-Höhenwert entsprechen. Der Helfer erfasst die ursprünglichen Objektdatensätze und prüft, dass alle vorgesehenen Wassermodelle in den Compiler-Gruppen vorliegen.

```bash
water=tools/dayz_terrain/native_water
python3 "$water/compose_surveyed_water_batch.py" prepare \
  --compiler-base "$HEERSTRASSE_COMPILER_INPUT" \
  --bed "$BED_VARIANT" --edits "$SURVEYED_EDIT_TSV" \
  --group "$DAHME_GROUP" --group "$SPREE_GROUP" --group "$MUEGGELSPREE_GROUP" \
  --out "$WATER_HANDOFF"
```

Die MLOD-Quellen enthalten `class=pond` und `autocenter=0`. Der WRP-Importer addiert den tatsächlich im nativen ODOL gespeicherten Modellmittelpunkt zur Platzierungskoordinate. Deshalb müssen nach dem späteren Gruppenbau die nativen ODOL-Belege die Nullzentren, unveränderte gerichtete Dreiecke und die identischen DayZ-Ressourcen bestätigen. Verwende dafür `verify_water_odol` je Gruppe. Die Eingaben von `prepare` können vor dem Gruppenbau verifiziert werden.

```bash
python3 "$water/compose_surveyed_water_batch.py" compose \
  --handoff "$WATER_HANDOFF" --importer "$CITY_IMPORTER" \
  --native-proof "$DAHME_ODOL_PROOF" --native-proof "$SPREE_ODOL_PROOF" \
  --native-proof "$MUEGGELSPREE_ODOL_PROOF" --out "$NEW_EDITABLE_WORLD"
```

Der zweite Schritt übernimmt alle bestätigten Wasserobjekte in eine neue editierbare WRP. Er prüft Gelände, Materialien und jedes ursprüngliche Objekt bytegenau. Der Ausgabeordner enthält die verwendeten nativen Wasserdateien, Platzierungstabelle, WRP und Objektliste für den anschließenden isolierten Welt-Build. Der reine Quellenbeleg ist der Zwischenstand, während die nativen Modelle fehlen.

Die Weltkompilierung verwendet den vollständigen signierten Vorgänger mit Straßen, Gebäuden, Satelliten-Layern und seinen vorhandenen Stock-Abhängigkeiten. Die neuen Gewässermodelle werden im Terrainarchiv ergänzt. Der Paketbau vergleicht das gebackene Gelände einschließlich seiner Höhen, Materialien und aller Objekttransformationen mit der neuen editierbaren WRP. Die übrigen signierten Archive müssen mit dem Ausgangsstand übereinstimmen.

~~~bash
build=tools/dayz_terrain/native_build
python3 "$build/build_surveyed_water_successor.py" stage \
  "$BASE_WATERLESS_COMPILER_INPUT" "$BASE_SIGNED_PACKAGE" \
  "$NEW_EDITABLE_WORLD" "$WATER_HANDOFF/surveyed-water-handoff.json" "$WORLD_COMPILER_INPUT"
bash "$build/binarize-linux.sh" "$WORLD_COMPILER_INPUT"
python3 "$build/build_surveyed_water_successor.py" sign \
  "$WORLD_COMPILER_INPUT" "$BASE_SIGNED_PACKAGE" "$WATER_SIGNED_PACKAGE" \
  --importer "$CITY_IMPORTER" --dayzmake "$DAYZMAKE" \
  --private-key "$LOCAL_SIGNING_KEY" --public-key "$LOCAL_PUBLIC_KEY"
~~~

Der Missionsabgleich prüft die vorhandenen Loot- und Fahrzeugpositionen gegen die nativen Wasserflächen und die betroffenen Terrainzellen. Der signierten Folgemission werden die geprüften Loot- und Fahrzeugdateien unverändert übernommen. Die Navigationsaufnahme gehört zur neuen signierten Welt.

~~~bash
python3 "$build/bind_surveyed_water_mission.py" audit \
  --handoff "$WATER_HANDOFF/surveyed-water-handoff.json" --bed-proof "$BED_PROOF" --edits "$SURVEYED_EDIT_TSV" \
  --surface "$DAHME_SURFACE" --surface "$SPREE_SURFACE" --surface "$MUEGGELSPREE_SURFACE" \
  --mission "$BASE_MISSION" --output "$MISSION_AUDIT"
python3 "$build/bind_surveyed_water_mission.py" bind \
  --audit "$MISSION_AUDIT" --world "$WORLD_COMPILER_INPUT" \
  --original "$BASE_SIGNED_PACKAGE" --successor "$WATER_SIGNED_PACKAGE" --mission "$BASE_MISSION" \
  --dayzmake "$DAYZMAKE" --output "$WATER_MISSION"
~~~

Für den isolierten Schwimmtest sucht der Wasserplaner einen trockenen Einstieg, einen flachen Abschnitt zum Waten und mindestens sechs aufeinanderfolgende Messpunkte in tiefem Wasser. Die Linie wird in 1-m-Schritten auf dem editierbaren Geländedreieck geprüft. Der Prüfmission-Stager bindet diese Ziele an die physisch geprüfte, signierte Welt und übernimmt Riffys vorhandenen Schwimmprüfer. Hindernisse, der tatsächliche DayZ-Schwimmzustand und der Rückweg ans Ufer werden im Spiel geprüft.

~~~bash
python3 "$water/plan_surveyed_water_swim.py" --world "$NEW_EDITABLE_WORLD/berlinfull.wrp" \
  --world-proof "$NEW_EDITABLE_WORLD/surveyed-water-world-proof.json" \
  --handoff "$WATER_HANDOFF/surveyed-water-handoff.json" \
  --surface "$DAHME_SURFACE" --surface "$SPREE_SURFACE" --surface "$MUEGGELSPREE_SURFACE" --output "$SWIM_PLAN"
python3 "$build/stage_surveyed_water_swim_probe.py" --package "$WATER_SIGNED_PACKAGE" \
  --world-proof "$NEW_EDITABLE_WORLD/surveyed-water-world-proof.json" --plan "$SWIM_PLAN" \
  --probe "$RIFFY/outputs/berlin/native_deploy/BerlinSwimProbe.c" --dayzmake "$DAYZMAKE" \
  --output "$ISOLATED_MISSIONS/compoundSwim.berlinfull"
~~~

## Zwölf Modelle am Ostufer des Großen Wannsees

Der Helfer für das Ostufer prüft die tatsächlichen IDs und Float32-Transformationen der bisherigen 38 Wannsee-Objekte in der editierbaren Vorgänger-WRP. Die signierte Wasserdatei, die amtliche Gewässerkontur und der örtliche Höhenrasterabgleich müssen übereinstimmen. `prepare` versiegelt den Anschluss und die zwölf Compiler-Quellen für denjenigen Weltbau, dessen Stage-Beleg exakt zur signierten Vorgängerkarte passt.

~~~bash
water=tools/dayz_terrain/native_water
build=tools/dayz_terrain/native_build
"$GEO_PYTHON" "$water/compose_wannsee_east_world.py" prepare \
  --stage "$SIGNED_PREDECESSOR_STAGE" --package "$SIGNED_PREDECESSOR_PACKAGE" \
  --prior-wannsee "$ORIGINAL_WANNSEE_RECEIPTS" \
  --pilot-proof "$build/proofs/berlin-havel25-wannsee-static-water-deployment.json" \
  --source "$EAST_SHORE_SOURCE" --route-proof "$EAST_SHORE_ROUTE_REBIND" \
  --official "$OFFICIAL_OPEN_WATER_WFS_PAGE" --group "$EAST_SHORE_COMPILER_INPUT" \
  --output "$EAST_WANNSEE_HANDOFF"

"$GEO_PYTHON" "$water/compose_wannsee_east_world.py" compose \
  --handoff "$EAST_WANNSEE_HANDOFF" --native-proof "$EAST_SHORE_VERIFIED_ODOL" \
  --importer "$CITY_IMPORTER" --output "$EAST_WANNSEE_EDITABLE_WORLD"
~~~

`compose` übernimmt die zwölf Modelle erst nach vollständiger nativer ODOL-Rückleseprüfung. Es erstellt eine neue editierbare WRP und vergleicht alle geerbten Bytes gegen den Vorgänger. Eine weitere Prüfung liest die 50 jetzt vorhandenen Wannsee-Objekte sowie die neue tiefe Verbindung aus der fertigen WRP. Die Ergebnisse stehen in `wannsee-east-world-readback.json`. `wannsee-east-swim-plan.json` bindet den einzelnen Uferweg an genau diesen Kartenstand. Nach Weltkompilierung und Signatur übernimmt der bestehende Missions-Stager den Plan für `wannseeEastSwim.berlinfull`.


Alle sieben Höhenkorrekturen des früher modellierten Brücken-Prüfbetts
sind in Havel-25 bereits vorhanden. Setzt man im Abgleich nur diese sieben
Stützpunkte probeweise auf die dokumentierten, millimetergenau gerundeten
Ausgangshöhen zurück, bleibt im gesamten Landwehrkanal-Ausschnitt kein
positiver Wasserkörper übrig. Die örtlich vorhandene Tiefe stammt also vom
modellierten Prüfstück. [Abgleich der sieben
Stützpunkte](../native_build/proofs/berlin-havel25-landwehr-authored-bed-readback.json)

```bash
python3 tools/dayz_terrain/native_water/audit_reach_terrain.py \
  --terrain "$havel25_editable_wrp" \
  --terrain-sha256 c8dea2478ca75cafb5ee09fb973069dc294b816cc5f0c968cb2f15118130e86b \
  --manifest "$spree_source/surface-manifest.json" \
  --manifest "$landwehr_source/surface-manifest.json" \
  --out "$new_report"
```
