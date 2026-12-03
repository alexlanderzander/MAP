# Vermessene Berliner Straßenflächen

Die Straßenbefahrung 2014/2015 liefert amtlich erfasste Umrisse von Fahrbahnen, Radwegen und Gehwegen. Diese Polygone ergänzen die Achsen aus dem Detailnetz. Das historische Aufnahmedatum bleibt bei der Auswertung sichtbar. Spätere Änderungen müssen mit der aktuellen Achse und neueren Luftbildern abgeglichen werden. [Geoportal Berlin · Straßenbefahrung](https://daten.berlin.de/datensaetze/strassenbefahrung-2014-wfs-a6b235f6)

Der Rust-Import lädt die drei Ebenen als `road_carriageways`, `road_cycleways` und `road_sidewalks` mit EPSG:25833, Quellen-URL, Lizenz und Prüfsumme jeder Seite. Die stadtweite WFS-Zählung meldete 63.175 Fahrbahnen, 27.433 Radwege und 713.598 Gehwege. Die erste modellierte Fläche deckt einen zusammenhängenden Ausschnitt um die Potsdamer Brücke ab.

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

Alle vier Enden der beiden amtlichen Fahrbahnachsen erreichen in der Projektion dieselbe Brückenkante wie das native Modell. An drei Stellen liegt die Brücke 4,0 bis 5,3 cm höher als die Geländeauflage. Am Ende von `3446063A2` liegt die Geländeauflage 1,589 m tiefer. Dort registriert das 1-m-Oberflächenmodell rund 37,11 m NHN am Brückenrand, gegenüber rund 35,52 m auf dem bisherigen interpolierten DayZ-Gelände. Das Messprodukt gibt einen eigenen Höhenbezug für die Landung. Der Straßenexport verwendet bis zur Korrektur das vorhandene Gelände. [Vier Anschlüsse und 28 unabhängige Rasterproben](proofs/potsdamer-bridge-controls.json)

Die native Binarisierung der Straßen erfolgt im isolierten Projekt über `binarize-linux.sh --street-group BUILD`. Die Variante enthält im Ordner `project/riffy/berlinfull/models/streets` ausschließlich die in `inputs.sha256` geprüften P3D-Modelle. Die Fahrprüfung erfolgt im Spiel.
