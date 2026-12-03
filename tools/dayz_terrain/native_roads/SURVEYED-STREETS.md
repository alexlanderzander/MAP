# Vermessene Berliner Straßenflächen

Die Straßenbefahrung 2014/2015 liefert amtlich erfasste Umrisse von Fahrbahnen, Radwegen und Gehwegen. Diese Polygone ergänzen die Achsen aus dem Detailnetz. Das historische Aufnahmedatum bleibt bei der Auswertung sichtbar. Spätere Änderungen müssen mit der aktuellen Achse und neueren Luftbildern abgeglichen werden. [Geoportal Berlin · Straßenbefahrung](https://daten.berlin.de/datensaetze/strassenbefahrung-2014-wfs-a6b235f6)

Der Rust-Import lädt die drei Ebenen als `road_carriageways`, `road_cycleways` und `road_sidewalks` mit EPSG:25833, Quellen-URL, Lizenz und Prüfsumme jeder Seite. Die geprüften Daten über den gesamten Kartenrahmen enthalten 63.175 Fahrbahn-, 27.433 Radweg- und 713.598 Gehwegobjekte aus 270 WFS-Seiten. Die erste modellierte Fläche deckt einen zusammenhängenden Ausschnitt um die Potsdamer Brücke ab. [Prüfsummen der stadtweiten Quelldaten](proofs/berlin-street-source-seal.json)

```bash
riffy-berlin-city fetch /data/streets --only road_carriageways --only road_cycleways --only road_sidewalks --bounds 388850 5818350 389550 5818800
riffy-berlin-city verify "$SURVEY_MANIFEST"
python tools/dayz_terrain/native_roads/prepare_street_surfaces.py --survey "$SURVEY_MANIFEST" --water "$OFFICIAL_WATER_GEOJSON" --bridge "$BRIDGE_GEOMETRY" --terrain-wrp "$EDITABLE_WRP" --out "$STREET_MESHES"
export_road_mlod "$STREET_MESHES" /data/potsdamer-meshes
```

Wasserflächen und die separat vermessene Brücke bleiben aus der Geländeauflage ausgespart. Wo sich die Flächenklassen überschneiden, bekommt die Fahrbahn Vorrang vor Radweg und Gehweg. Jede Fläche wird an den exakten DayZ-Geländedreiecken geschnitten und liegt 4,5 cm über ihnen. Dieser Abstand hält die sichtbaren Flächen vom Terrain getrennt. Das Manifest enthält Mess- und Restflächen getrennt. Der Rust-Exporter schreibt sichtbare Oberflächen und eine Roadway-Ebene nach dem Muster von DayZs `asf3_6.p3d`. [Rust-Export und Platzierungen](README.md)

Die Potsdamer Probe erzeugte 92 Modelle mit 10.345 Dreiecken auf rund 54.695 m² trockener Fläche. Unter 0,001 m² wurden als zu kleine Dreiecksfragmente erfasst. Der Export las alle P3Ds zurück. Durch die Weltkoordinaten-Rundung verschob sich keine einzelne Achse um mehr als 0,98 mm.

## Stadtweite Verarbeitung

`street_index.py` prüft die drei vollständigen Straßenbefahrungs-Manifeste und liest die WFS-Seiten einzeln. Jedes Polygon bleibt unter seiner amtlichen ID und mit seinen zweidimensionalen UTM-Koordinaten gespeichert. Doppelte IDs innerhalb einer Ebene beenden den Import. Der räumliche Index liefert Kandidaten für das gewählte Fenster. Eine zweite Prüfung mit den ursprünglichen Koordinaten entfernt Treffer, die nur durch die Rundung des Indexes entstanden sind. Die Wasser- und Brückenmasken werden bei der Flächenberechnung weiterhin aus den angegebenen Quellen geladen. [SQLite zum räumlichen Index](https://sqlite.org/rtree.html#roundoff_error)

```bash
python tools/dayz_terrain/native_roads/street_index.py build \
  --survey "$CARRIAGEWAY_RECEIPT" --survey "$CYCLEWAY_RECEIPT" \
  --survey "$SIDEWALK_RECEIPT" "$STREET_INDEX" > "$STREET_INDEX_RECEIPT"
python tools/dayz_terrain/native_roads/street_index.py plan "$STREET_INDEX" > "$BLOCK_PLAN"
python tools/dayz_terrain/native_roads/prepare_street_surfaces.py \
  --index "$STREET_INDEX" --native-block "$ROW" "$COLUMN" \
  --water "$OFFICIAL_WATER_GEOJSON" --bridge "$BRIDGE_GEOMETRY" \
  --terrain-wrp "$EDITABLE_WRP" --out "$STREET_MESHES"
```

Die Eingabemanifeste müssen denselben Kartenrahmen abdecken. Der Bauplan gruppiert die 96-m-DayZ-Kacheln in 960-m-Blöcke. Randblöcke sind entsprechend kürzer. Jeder Modellname gehört genau einem Block. Ein Polygon kann mehrere Blöcke schneiden. Jeder Block übernimmt dabei seine eigene Fläche und verwendet dieselbe Geländehöhe an der gemeinsamen Kante. Blöcke, deren Quellen vollständig unter einer Maske liegen, erzeugen einen Beleg mit `no_dry_surveyed_surface`. Für lokale Vorschauen bleibt `--bounds` verfügbar. Für einen zusammenhängenden Mehrblock-Export liefert `--native-block` die eindeutige Aufteilung.

Der vollständige Index enthält 804.206 Geometrien und belegt rund 476 MiB. Der Bauplan enthält 1.044 mögliche Blöcke. In vier Prüffenstern am Wannsee stimmten die IDs und Geometriekoordinaten exakt mit einem separaten Durchlauf über die amtlichen WFS-Dateien überein. Das Prüfen und Lesen aller WFS-Seiten für diesen Vergleich dauerte rund 115 Sekunden. Die vier Indexabfragen dauerten zusammen 22 Millisekunden. Der Prüflauf mit vollständiger SQLite-Integritätsprüfung erreichte rund 236 MiB Arbeitsspeicher und dauerte unter gleichzeitiger Last rund 15½ Minuten. Die gezielte Prüfung des räumlichen Baums und der Datensatzzahlen dauerte am fertigen Index 47 Sekunden. [Index- und Quellbeleg](proofs/berlin-street-index-readback.json)

Am Wannsee verläuft die geprüfte amtliche Kilometergrenze bei E 375.000 und die DayZ-Blockgrenze bei E 375.680. An beiden Grenzen ergab die getrennte Verarbeitung dieselbe Straßenfläche wie das gemeinsame Fenster, bis auf Rechenrundung. Die vollständigen Blöcke `13 7` und `13 8` ergaben 194 vom Rust-Exporter zurückgelesene MLODs mit 28.178 Dreiecken. Fahrbahn, Radweg und Gehweg schließen über rund 51 m bündig aneinander. Der größte Fehler beim Schreiben der Weltkoordinaten lag bei 0,49 mm. Ein weiterer Vergleich an der Potsdamer Brücke bestätigte exakt dieselben trockenen Flächen und dieselben Wasser- und Brückenaussparungen wie der lokale Import. [Nahtmessungen und MLOD-Belege](proofs/berlin-street-index-readback.json)

### Fortsetzbarer Blockbau

```bash
python tools/dayz_terrain/native_roads/prepare_street_batch.py \
  --index "$STREET_INDEX" --plan "$BLOCK_PLAN" \
  --water "$OFFICIAL_WATER_GEOJSON" --bridge "$BRIDGE_GEOMETRY" \
  --terrain-wrp "$EDITABLE_WRP" --window 13 7 14 9 --limit 2 --out "$ROAD_BATCH"
```

`--window` wählt den Bereich einschließlich seiner Ränder. `--limit` begrenzt die Anzahl neuer Blöcke pro Aufruf. Derselbe Befehl setzt einen Bestand fort. Jeder fertige Block enthält `mesh.json` und `checkpoint.json`. Vor der Wiederverwendung werden die Prüfsummen von Index, Plan, WRP, Masken, Baucode und Mesh geprüft. Pro Aufruf bleiben ein Index und ein Geländeabbild geöffnet. Die Geometrie liegt jeweils für einen Block im Arbeitsspeicher. Schreibvorgänge in dasselbe Ausgabeverzeichnis laufen nacheinander unter einer Sperre.

Die Nahtbelege unter `seams/` messen die gemeinsame Breite jeder Straßenklasse und den Höhenunterschied der beiden Meshes. Flächen, die laut Vermessung an der Naht enden, werden separat erfasst. Die Belege führen auch die Kanten der beim Meshbau zu kleinen Dreiecke mit. Bis zu 1 mm einer gemeinsamen Kante darf fehlen, wenn ein solches Dreieck den Abschnitt lückenlos erklärt. Sonstige Lücken, zusätzliche oder doppelte Kanten und Höhensprünge erzeugen einen Fehler mit Beleg. Für die fertigen Blöcke übernimmt `export_road_mlod` jeweils deren `mesh.json`.

Der Wannsee-Lauf erzeugte zuerst zwei Blöcke, übernahm diese beim nächsten Aufruf unverändert und ergänzte vier weitere. Beim dritten Aufruf wurden alle sechs Blöcke und sieben Nahtbelege wiederverwendet. Der Rust-Exporter las 640 eindeutige MLODs mit 119.829 Dreiecken zurück. Die sieben Grenzen teilen insgesamt rund 565,86 m Straßen-, Rad- und Gehwegkanten ohne messbaren Höhenversatz. Bei einer Gehwegkante am Nordrand von Block `13 7` erklären die protokollierten kleinen Dreiecke die einzige Abweichung von 0,117 mm. Die ursprünglichen Meshes der Blöcke `13 7` und `13 8` sind bytegleich erhalten. [Wiederaufnahme und Nahtbelege](proofs/berlin-wannsee-street-batch.json)

Eine zusammenhängende amtliche Fahrbahnfläche reicht über fünf der sechs Blöcke. Der Abgleich mit den Detailnetz-Achsen erfasst dort unter anderem Bismarckstraße, Kronprinzessinnenweg und Teile der A115. In der Stichprobe überschneiden 824,85 m² der vermessenen Straßenflächen die amtliche Gewässermaske. Die unabhängige Prüfung der fertigen Mesh-Dreiecke im Kachelkoordinatensystem ergab unter 0,000001 m² Überdeckung. Die Wasser- und Brückenquellen behalten ihre bisherigen Prüfsummen. [Fahrbahnverbindungen und Gewässerprüfung](proofs/berlin-wannsee-street-batch.json)

Zwei Kacheln zeigten Fehlmeldungen der Flächenprüfung bei großen absoluten UTM-Koordinaten. Die Prüfung kontrolliert jetzt ausgelassene Fläche durch Flächenbilanz und prüft überstehende Dreiecke in kachellokalen Koordinaten. Die ausgegebenen Positionen, Geländehöhen und Mindestdreiecksfläche bleiben gleich. Die MLODs dieses Laufs sind für die separate native Kompilierung vorbereitet. [Geometrieprüfungen](proofs/berlin-wannsee-street-batch.json)

### Erweiterung Richtung Zehlendorf

Die Blöcke `14 10` bis `14 13` verlängern den Ausschnitt bis E 381.440 und ergänzen 707 geprüfte MLODs. Die vier Übergänge ab dem bestehenden Block `14 9` teilen rund 79,25 m, 52,74 m, 112,00 m und 40,47 m Fahrbahnkante. An allen Übergängen beträgt der gemessene Höhenversatz 0 m. Die unabhängige Gewässerprüfung fand in den vier neuen Blöcken 0 m² Überdeckung. [Blockgrenzen und MLOD-Belege](proofs/berlin-zehlendorf-east-road.json)

Innerhalb von Block `14 11` bleiben der westliche und östliche Teil der vermessenen Fahrbahn geometrisch getrennt. Ihre engste Annäherung nahe der Potsdamer Chaussee liegt bei 0,071 mm. Über einen zusammenhängenden Abschnitt von 5,70 m liegen die gegenüberliegenden Kanten höchstens 0,10 mm auseinander. Die exakten Quellpolygone bleiben erhalten. Die Durchfahrt wird in DayZ geprüft. [Vermessene Verbindung](proofs/berlin-zehlendorf-east-road.json)

### A115 durch den Grunewald bis hinter den Hüttenweg

Die acht Blöcke `15 9`, `16 9`, `16 10`, `17 10`, `17 11`, `18 11`, `18 12` und `19 12` folgen den beiden amtlichen A115-Fahrbahnachsen. Sie schließen am Nordrand des bereits geprüften Blocks `14 9` an und verlängern die Fahrbahn in Richtung Charlottenburg um rund 5,8 km je Fahrtrichtung. Der Rust-Exporter hat 368 MLODs mit 51.047 Dreiecken zurückgelesen. Die Blöcke teilen 360,54 m Fahrbahnkanten mit 0 m gemessenem Höhenversatz. Die unabhängige Prüfung der fertigen Dreiecke ergab 0 m² Überdeckung mit der amtlichen Gewässerfläche. Der Wannseebrücken-Umriss liegt außerhalb dieser acht Blöcke. Der Lauf behielt die ursprünglichen Prüfsummen für Index, Gelände und Masken. [Block-, Naht- und Wasserbelege](proofs/berlin-avus-road-corridor.json) · [Detailnetz Berlin](https://daten.berlin.de/datensaetze/detailnetz-berlin-wfs-4f2045ef)

Beide amtlichen Achsen verlaufen im Grundriss über die erzeugten Fahrbahnflächen. Das vorhandene Gelände weist an fünf amtlich registrierten Überführungen noch Gefällespitzen auf. Stichproben auf den Fahrbahnachsen ergaben bis zu 19,9 % an der Spanischen Allee, 18,4 % an der Havelchaussee, 35,4 % am Fischerhüttenweg, 25,8 % am Forstübergang Jagen 65/66–41/42 und 45,1 % am Hüttenweg. Die fünf Stellen brauchen jeweils eine Prüfung von Brückendeck, Unterführung und Zufahrten im Höhenprofil. Der Prüfbeleg enthält passende ALKIS-Umrisse für alle fünf Bauwerke. Die native Kompilierung und der Fahrtest in DayZ stehen für diese Erweiterung aus. [Koordinaten, Bauwerksnummern und Höhenproben](proofs/berlin-avus-road-corridor.json)

Für den Hüttenweg liegen inzwischen geprüfte Quellmodelle beider Höhenebenen und ein örtlicher Höhenpatch vor. Die neue A115-Fahrbahn erreicht dort auf den geprüften Spuren höchstens 7,23 % Längsgefälle. [Modell und Einbauschritte](HUETTENWEG-CROSSING.md)

Am Fischerhüttenweg liegen geprüfte Quellmodelle für die AVUS, die Bahnbrücke und den gemeinsamen unteren Waldweg vor. Die neuen Autobahnspuren erreichen dort höchstens 3,25 % Längsgefälle. [Modelle und Messprotokoll](FISCHERHUETTENWEG-CROSSING.md)

Für die Wiederholung sind im Prüfbeleg die beiden Achslisten, der Abruf der Geoportal-Daten, die acht Blocknummern und die MLOD-Prüfsummen festgehalten. Verwende den fortsetzbaren Blockbau mit fünf Zeilenfenstern (`15 9 15 9`, `16 9 16 10`, `17 10 17 11`, `18 11 18 12`, `19 12 19 12`) und den geprüften Block `r0014-c0009` als Anschluss. Prüfe anschließend die neuen Dateien mit `audit_street_corridor.py` und übergib den Anschluss als `--connection 14 9`. `--axis` erwartet einen Namen je Fahrtrichtung und die zugehörigen vollständigen Detailnetz-IDs. `--original-bridge` bezeichnet die beim Blockbau verwendete Potsdamer Brücke, `--additional-bridge` für diesen Lauf die Wannseebrücke. Der Lauf prüft, dass die zweite Maske keinen neuen Block schneidet.

## Anschlüsse der Potsdamer Brücke

```bash
python tools/dayz_terrain/native_roads/measure_street_bridge.py "$STREET_MESHES" "$BRIDGE_GEOMETRY" DataSources/potsdamer-bridge-survey.json "$OUTPUT_JSON" --terrain "$EDITABLE_WRP" --dgm "$DGM1_388_5818" --bdom "$BDOM_388_5818"
```

Alle vier Enden der beiden amtlichen Fahrbahnachsen erreichen in der Projektion dieselbe Brückenkante wie das native Modell. An drei Stellen liegt die Brücke 4,0 bis 5,3 cm höher als die Geländeauflage. Am Ende von `3446063A2` liegt die ursprüngliche Geländeauflage 1,589 m tiefer. Das 1-m-Oberflächenmodell erfasst rund 37,11 m NHN am Brückenrand, gegenüber rund 35,52 m auf dem interpolierten DayZ-Gelände. [Vier Anschlüsse und 28 unabhängige Rasterproben](proofs/potsdamer-bridge-controls.json)

```bash
python tools/dayz_terrain/native_roads/prepare_bridge_landing.py "$STREET_MESHES" "$BRIDGE_GEOMETRY" DataSources/potsdamer-bridge-survey.json "$BDOM_388_5818" "$EDITABLE_WRP" "$CORRECTED_STREET_MESHES"
export_road_mlod "$CORRECTED_STREET_MESHES" /data/potsdamer-corrected-meshes
python tools/dayz_terrain/native_roads/measure_street_bridge.py "$CORRECTED_STREET_MESHES" "$BRIDGE_GEOMETRY" DataSources/potsdamer-bridge-survey.json "$CORRECTED_SEAMS"
```

Die Landung übernimmt an der Kante die jeweilige Höhe des Brückendecks. Das anschließende Profil stützt sich auf 205 trockene Fahrbahnpixel des amtlichen Oberflächenmodells. Die angepassten Straßenflächen laufen innerhalb von 16 m in die durch das unveränderte WRP vorgegebene Straßenhöhe aus. Auf jeder durchgehenden trockenen Spur setzt die Anhebung vor höherem Gelände ein. So lässt sich dessen Anstieg über eine längere Strecke verteilen. Sechs Straßenmodelle enthalten die Anpassung. Ihre Flächenumrisse bleiben bis auf Rundung beim Dreiecksschnitt erhalten. Die übrigen 86 MLODs sind bytegleich mit dem ursprünglichen Export. Das Exportmanifest hält den Höhenbezug der sechs Modelle und die Prüfsummen der Quellen fest.

Die Brücke und die Fahrbahn schließen über 10,25 m bündig aneinander an. Über je einen Meter liegen die größten Steigungen in beiden Radspuren bei 7,66 und 7,53 Prozent. Bis Meter 12 weichen die Radspuren und die Mitte höchstens 4,2 cm von der vermessenen Oberfläche ab. Am Übergang zurück zum WRP liegt die Auflage rund 10 cm über dem Messwert. Die angehobene Fläche überschneidet keine amtlich kartierte Wasserfläche. DayZ Tools kompilierte die sechs geänderten Modelle und der Rücklesetest bestätigte alle 4.632 sichtbaren und zugehörigen Roadway-Dreiecke. [Mess- und Compilerbeleg](proofs/potsdamer-a2-corrected.json) · [Höhenprofil](proofs/potsdamer-a2-fahrprofil.png)

Die native Binarisierung der Straßen erfolgt im isolierten Projekt über `binarize-linux.sh --street-group BUILD`. Die Variante enthält im Ordner `project/riffy/berlinfull/models/streets` ausschließlich die in `inputs.sha256` geprüften P3D-Modelle. Die Fahrprüfung erfolgt im Spiel.

## Offene Durchfahrten Am Karlsbad

Die im Detailnetz gelieferte private Straßenachse `c_strassenabschnitte.70347` schneidet in der Draufsicht zwei im TrueDOP 2025 sichtbare Gebäudeflügel. Im kompilierten DayZ-Modell von `DEBE01YYK0002ThR` versperren Kollisionen den gesamten rund 12,5 m langen Abschnitt. Bei `DEBE01YYK0003Rvu` endet der Durchgang an einem rund 24 cm dicken Kollisionsabschnitt. Die auf die Fahrbahn ragende Fläche von `DEBE00YY1xB000AH` schneidet die amtliche Achse nicht. CityGML und das Luftbild reichen für den Nachweis der realen Durchfahrtshöhen und Portale nicht aus. Bis zur Prüfung mit Quellen auf Straßenhöhe bleiben diese Durchfahrten offen in der Prüfliste. [Achse, native Kollisionen und Quellprüfsummen](proofs/potsdamer-am-karlsbad-clearance.json)
