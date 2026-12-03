# Einfache Stadtmodelle direkt als MLOD schreiben

Der Rust-Exporter nimmt die `geometry.json` einer Kachel. Er übernimmt die amtlichen Anker, die geplanten Öffnungen und die lokalen Flächen mit prozeduralen Farben. Er schreibt Geometry, View Geometry, Fire Geometry und bei begehbaren Modellen Roadway mit der vorhandenen Betontextur. Die Kollision besteht aus geschlossenen konvexen Körpern mit fortlaufenden Gruppennamen. `cfgVehicles-city.hpp` enthält die gleichen von `HouseNoDestruct` abgeleiteten Klassen wie der Blender-Export.

```bash
cargo run --manifest-path tools/dayz_terrain/dayz_assets/native_export/Cargo.toml \
  --release --locked -- export \
  GeneratedBerlin/PotsdamerPlatzGebaeude/LoD2_389_5818/geometry.json \
  GeneratedBerlin/PotsdamerPlatzMlod berlin_debe01yyk0002lsg
```

Zusätzliche Modellnamen begrenzen den Export auf die gewünschten Gebäude. Ohne Namen werden alle gelieferten Gebäude der Kachel verarbeitet. Der Export liest jede Datei wieder ein und prüft Flächen, Koordinaten, Normalen, Selektionen und Kollisionsmasse. Wo ausreichend koplanare, gleichfarbige Dreieckspaare je ein konvexes Viereck bilden, erzeugt er Resolution 3 mit weniger Flächen. Gebäudeöffnungen, Farben und die anderen LODs bleiben dabei erhalten. Das Manifest enthält die SHA-256-Prüfsumme der Kachel und jedes erzeugten Modells.

`berlin-city-mlod audit GEOMETRY_JSON [MODELLNAME...]` prüft die Geometrie aller ausgewählten Modelle, ohne P3Ds zu schreiben. Die JSON-Ausgabe enthält gültige Modelle als Anzahl und alle ungültigen Modelle mit CityGML-ID und Ursache unter `invalid`. Gibt es ungültige Modelle, endet der Befehl mit Status 1. Der Export veröffentlicht das Ausgabeverzeichnis erst nach erfolgreicher Rückleseprüfung aller Modelle.

Ein Dreieck im Kollisionsumriss mit einem exakt wiederholten Eckpunkt hat keine Fläche. Wenn ein geprüftes konvexes Nachbarprisma beide Endpunkte und die gesamte Höhe einschließt, erfasst `coveredDegenerateCollision` in Audit und Manifest die beiden nullbasierten Quellenindizes. Die betroffene Kollision ist vollständig durch das Nachbarprisma abgedeckt. Bei fehlender Abdeckung meldet der Export den betroffenen Quellindex und bricht ab. Ein Fern-Viereck, dessen Normalenprüfung an einer kurzen Kante scheitert, wird durch seine beiden ursprünglichen Dreiecke dargestellt.

Für den Vergleich der beiden Quellexporte nutze `berlin-city-mlod compare BLENDER_MLOD DIREKT_MLOD`. Die Prüfung vergleicht den Umlaufsinn und die Lage jeder Fläche, Materialpfade, markierte scharfe Kanten und die benannten Kollisionsgruppen. Blender bleibt der Weg für Sichtkontrolle und Modelle mit individuellen Texturen.

Beim Potsdamer Gebäude `DEBE01YYK0002LSg` stimmten alle fünf LODs mit dem Blender-Quellmodell überein. Das Modell hat 118 sichtbare Flächen, 25 Roadway-Flächen und 35 Kollisionsgruppen. Der zusätzliche Resolution-3-LOD verwendet 94 Flächen. Klassendefinition und Terrain-Builder-Template waren bytegleich. Das zweite Modell `DEBE01YYK0002L26` mit vorbereitetem Obergeschoss bestand die MLOD-Rückleseprüfung mit 54 Roadway-Flächen, 101 Kollisionsgruppen und 411 gegenüber 692 sichtbaren Flächen im gröberen LOD.

Die vollständige Kachel `LoD2_389_5818` mit Quellen-SHA-256 `3fc17b5c63adb99821698187d7c12699824f6c9caeb6a76c2d62450e1d07c96e` bestand mit 539 von 539 MLOD-Quellmodellen. Alle 539 Modellprüfsummen, 539 Klassendefinitionen, 539 Templates und 539 Positionen wurden unabhängig verifiziert. Die Modelle enthalten 315 Roadway-LODs und 339 Fern-LODs. Zwei Nullflächenprismen in `DEBE02YY40000Bme` waren vollständig abgedeckt (Quellindizes 28 durch 26 sowie 50 durch 11). Der Audit lief zwei Sekunden und der Export zehn Sekunden bei 50 Prozent eines CPU-Kerns und 159 MiB Spitzenbedarf des gesamten Jobs. Ein getrennter Negativtest bestätigte die gleichzeitige Meldung einer umgekehrten Roadway-Fläche und eines unbedeckten Nullflächenprismas.

Die Werkzeuge für Binarize und die Prüfung von Kollision, Begehbarkeit und Darstellung in DayZ laufen anschließend für die direkt geschriebenen Modelle. [Gebäudequellen und Blender-Export](../README.md)
