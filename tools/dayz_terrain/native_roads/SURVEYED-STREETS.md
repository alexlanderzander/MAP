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
