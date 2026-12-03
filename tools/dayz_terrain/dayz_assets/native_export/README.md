# Einfache Stadtmodelle direkt als MLOD schreiben

Der Rust-Exporter nimmt die `geometry.json` einer Kachel. Er übernimmt die amtlichen Anker, die geplanten Öffnungen und die lokalen Flächen mit prozeduralen Farben. Er schreibt Geometry, View Geometry, Fire Geometry und bei begehbaren Modellen Roadway mit der vorhandenen Betontextur. Die Kollision besteht aus geschlossenen konvexen Körpern mit fortlaufenden Gruppennamen. `cfgVehicles-city.hpp` enthält die gleichen von `HouseNoDestruct` abgeleiteten Klassen wie der Blender-Export.

```bash
cargo run --manifest-path tools/dayz_terrain/dayz_assets/native_export/Cargo.toml \
  --release --locked -- export \
  GeneratedBerlin/PotsdamerPlatzGebaeude/LoD2_389_5818/geometry.json \
  GeneratedBerlin/PotsdamerPlatzMlod berlin_debe01yyk0002lsg
```

Zusätzliche Modellnamen begrenzen den Export auf die gewünschten Gebäude. Ohne Namen werden alle gelieferten Gebäude der Kachel verarbeitet. Der Export liest jede Datei wieder ein und prüft Flächen, Koordinaten, Normalen, Selektionen und Kollisionsmasse. Wo ausreichend koplanare, gleichfarbige Dreieckspaare je ein konvexes Viereck bilden, erzeugt er Resolution 3 mit weniger Flächen. Gebäudeöffnungen, Farben und die anderen LODs bleiben dabei erhalten. Das Manifest enthält die SHA-256-Prüfsumme der Kachel und jedes erzeugten Modells.

Für den Vergleich der beiden Quellexporte nutze `berlin-city-mlod compare BLENDER_MLOD DIREKT_MLOD`. Die Prüfung vergleicht den Umlaufsinn und die Lage jeder Fläche, Materialpfade, markierte scharfe Kanten und die benannten Kollisionsgruppen. Blender bleibt der Weg für Sichtkontrolle und Modelle mit individuellen Texturen.

Beim Potsdamer Gebäude `DEBE01YYK0002LSg` stimmten alle fünf LODs mit dem Blender-Quellmodell überein. Das Modell hat 118 sichtbare Flächen, 25 Roadway-Flächen und 35 Kollisionsgruppen. Der zusätzliche Resolution-3-LOD verwendet 94 Flächen. Klassendefinition und Terrain-Builder-Template waren bytegleich. Das zweite Modell `DEBE01YYK0002L26` mit vorbereitetem Obergeschoss bestand die MLOD-Rückleseprüfung mit 54 Roadway-Flächen, 101 Kollisionsgruppen und 411 gegenüber 692 sichtbaren Flächen im gröberen LOD.

Die Werkzeuge für Binarize und die Prüfung von Kollision, Begehbarkeit und Darstellung in DayZ laufen anschließend für die direkt geschriebenen Modelle. [Gebäudequellen und Blender-Export](../README.md)
