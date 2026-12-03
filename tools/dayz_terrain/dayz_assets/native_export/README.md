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

Ein streng konvexer Kollisionsring im Uhrzeigersinn wird nach Prüfung aller Ecken und Stützkanten umgedreht. Die erste Ecke bleibt der Anker für die Deckflächen. Audit und MLOD-Manifest halten unter `normalizedCollisionWinding` die nullbasierten Quellenindizes des Körpers und die neue Reihenfolge der Quellpunkte fest. Alle Punktkoordinaten, Höhen und Platzierungen stammen weiterhin aus derselben Geometriedatei. Konkave, sich kreuzende und numerisch mehrdeutige Ringe werden weiterhin abgelehnt.

Für den Vergleich der beiden Quellexporte nutze `berlin-city-mlod compare BLENDER_MLOD DIREKT_MLOD`. Die Prüfung vergleicht den Umlaufsinn und die Lage jeder Fläche, Materialpfade, markierte scharfe Kanten und die benannten Kollisionsgruppen. Blender bleibt der Weg für Sichtkontrolle und Modelle mit individuellen Texturen.

Beim Potsdamer Gebäude `DEBE01YYK0002LSg` stimmten alle fünf LODs mit dem Blender-Quellmodell überein. Das Modell hat 118 sichtbare Flächen, 25 Roadway-Flächen und 35 Kollisionsgruppen. Der zusätzliche Resolution-3-LOD verwendet 94 Flächen. Klassendefinition und Terrain-Builder-Template waren bytegleich. Das zweite Modell `DEBE01YYK0002L26` mit vorbereitetem Obergeschoss bestand die MLOD-Rückleseprüfung mit 54 Roadway-Flächen, 101 Kollisionsgruppen und 411 gegenüber 692 sichtbaren Flächen im gröberen LOD.

Die vollständige Kachel `LoD2_389_5818` mit Quellen-SHA-256 `3fc17b5c63adb99821698187d7c12699824f6c9caeb6a76c2d62450e1d07c96e` bestand mit 539 von 539 MLOD-Quellmodellen. Alle 539 Modellprüfsummen, 539 Klassendefinitionen, 539 Templates und 539 Positionen wurden unabhängig verifiziert. Die Modelle enthalten 315 Roadway-LODs und 339 Fern-LODs. Zwei Nullflächenprismen in `DEBE02YY40000Bme` waren vollständig abgedeckt (Quellindizes 28 durch 26 sowie 50 durch 11). Der Audit lief zwei Sekunden und der Export zehn Sekunden bei 50 Prozent eines CPU-Kerns und 159 MiB Spitzenbedarf des gesamten Jobs. Ein getrennter Negativtest bestätigte die gleichzeitige Meldung einer umgekehrten Roadway-Fläche und eines unbedeckten Nullflächenprismas.

Die Werkzeuge für Binarize und die Prüfung von Kollision, Begehbarkeit und Darstellung in DayZ laufen anschließend für die direkt geschriebenen Modelle. [Gebäudequellen und Blender-Export](../README.md)

## Fertige Geometriekacheln fortlaufend exportieren

```bash
tools=tools/dayz_terrain/dayz_assets/native_export
cargo build --manifest-path "$tools/Cargo.toml" --release --locked -j1 \
  --bin berlin-city-mlod --bin berlin-city-mlod-batch
bin="$tools/target/release"
"$bin/berlin-city-mlod-batch" PATH_ZUR_GEOMETRIE NEUES_AUSGABEVERZEICHNIS \
  "$bin/berlin-city-mlod" --max-tiles 8
```

Der Batch liest die Reihenfolge aus `batch-plan.json` und verarbeitet ausschließlich fertig geschriebene Kacheln mit `tile-state.json`. Er endet bei der ersten noch fehlenden Kachel. Der Geometrieexport kann parallel weitere Kacheln fertigstellen. Das Zielverzeichnis liegt außerhalb des Geometrieverzeichnisses. Dieselbe Befehlszeile setzt einen Lauf fort. `--max-tiles` begrenzt neue oder erneut versuchte Kacheln pro Aufruf. Bereits exportierte Kacheln werden bei der Fortsetzung vollständig nachgeprüft. Ein Dateilock erlaubt einen Schreiber pro Ausgabe.

`mlod-batch-plan.json` bindet Geometrieplan, WRP und Rust-Exporter an die Ausgabe. `LoD2_xxx_yyyy/mlod-tile-state.json` enthält die SHA-256-Werte des Quellarchivs, des Quellcheckpoints, aller vier Geometriedateien und sämtlicher exportierter Dateien. Modellnamen, Positionen, Klassen, Pfade und Innenraumdaten müssen im Rust-Manifest exakt mit der Eingabe übereinstimmen. Ein gültiger leerer Geometrieexport erhält einen explizit leeren Kachelnachweis.

Mit einem aktuellen Bericht von `riffy-berlin-city style-buildings` exportiert der Batch die darin aufgeführten Kacheln. Gib als erste Eingabe weiterhin den Originalordner mit `batch-plan.json` und `tile-state.json` an. Erzeuge den Stilbericht mit absoluten Pfaden oder verwende für beide Aufrufe dasselbe Arbeitsverzeichnis. Jede Kachel bindet die originale und die eingefärbte Geometrie per SHA-256. Der Export prüft, dass sich nur die generischen Außenwandfarben und deren Stilkennzeichnung ändern. Für einen älteren Stilcache mit anderem Schlüssel erzeuge einen neuen Bericht.

```bash
"$bin/berlin-city-mlod-batch" "$GEOMETRY" "$STYLED_MLOD_OUTPUT" "$bin/berlin-city-mlod" \
  --facade-style-report "$FACADE_REPORT" --max-tiles 8
```

`selectedRangeComplete` meldet, ob alle ausgewählten Kacheln geprüft und exportiert wurden. Der Batchplan protokolliert die SHA-256 des Stilberichts und seiner Datenquellen. Die Kachelbelege protokollieren zusätzlich die SHA-256 der eingefärbten Geometrie und ihrer Cache-Quittung. Die Farben sind aus Quartiersdaten rekonstruiert.

Für die unabhängige Rückleseprüfung gib bei `native_build/verify_city_mlod_source_readback.py` zusätzlich `--styled-geometry` mit dem Dateipfad `geometry` aus dem Stilbericht an. Der Prüfer bindet die P3D-Dateien an den ursprünglichen Kachelcheckpoint und an die separat gehashte Fassadengeometrie. Der Potsdamer Test mit `LoD2_389_5818` exportierte 540 Modelle und bestätigte sie im Warmstart erneut. Klassen, Templates und Platzierungen blieben bytegleich zum Kontrolllauf mit den ursprünglichen Fassaden.

Bei einem Fehler bleibt die Kachel ohne neues MLOD-Ergebnis. `failures/` enthält die Ursache und bei einem Exportfehler den vollständigen Modell-Audit des Rust-Exporters. Der Rückgabewert meldet fehlgeschlagene Kacheln auch dann, wenn andere Kacheln erfolgreich waren. Ein neuer Geometrieplan oder geänderter Exporter braucht eine neue Ausgabe. `mlod-source-report.json` zählt die verifizierten Modelle und Kacheln und nennt die erste noch ausstehende Kachel. Eine gesperrte oder geänderte Ausgabe darf nicht für die Paketierung verwendet werden.

Auf dem 8-GB-Host läuft ein Batch mit einem Exporter-Prozess nacheinander. Ein systemd-Limit von 45 Prozent eines CPU-Kerns und 600 MiB RAM begrenzt den zusätzlichen Bedarf, solange der Geometrieexport parallel läuft. Dieses Verfahren erzeugt editierbare P3D-Quellen. ODOL-Kompilierung, WRP-Platzierung und Spielprüfung bleiben nachgelagerte Schritte.

Im ersten Ausschnitt der Geometrie mit amtlichem ALKIS-Index lieferten sieben von acht Kacheln 726 MLODs. Davon haben 401 einen Roadway-LOD und 317 einen vereinfachten Fern-LOD. Eine unabhängige Prüfung verglich alle Modell- und Dateiprüfsummen, Klassen, Templates und Positionen mit den Eingaben. Ein weiterer Lauf prüfte und übernahm die vorhandenen Ergebnisse. Bei einer Testkopie wurden paralleles Schreiben und eine veränderte P3D-Datei erkannt. Der höchste gemessene Speicherbedarf des Exportlaufs lag bei 61 MiB.

`LoD2_372_5805` blieb vollständig offen. Der Audit bestätigte 127 gültige Modelle und meldete im Gebäude `DEBE06YYD00000ye` einen im Uhrzeigersinn angelegten Kollisionskörper. Die fehlgeschlagene Kachel hat einen eigenen Fehlernachweis und wurde bei der Zählung der 726 MLODs ausgeschlossen.

Der erneute Lauf mit der korrigierten Eckreihenfolge lieferte 854 MLODs aus allen acht Kacheln. Die 726 zuvor exportierten P3D-Dateien blieben bytegleich. Bei `DEBE06YYD00000ye` betraf die Korrektur nur die Reihenfolge `0, 2, 1` des Quellrings 72. Die P3D-Datei stimmte bytegenau mit dem alten Exporter überein, dem dieselben Punkte in dieser Reihenfolge übergeben wurden. Ein konkaver Testrand an derselben Stelle blieb ungültig. Der ursprüngliche Fehlernachweis blieb für den Vergleich erhalten.

Die Fortsetzung desselben Geometrieplans prüfte die acht vorhandenen Kacheln erneut und erzeugte weitere 7.804 MLODs. Der Stand über 20 Kacheln umfasst 8.658 verifizierte MLODs ohne fehlgeschlagene Kachel. Als nächste Kachel ist `LoD2_373_5806` vermerkt. Die SHA-256 des Ergebnisberichts lautet `475c578ae4736ec771f39d170ab2caebb1ba6b44e8268b74a904788f70b47d20`. Die Modelle stehen für die native Binarisierung bereit.

Der nächste Lauf bestätigte die bestehenden Ergebnisse und exportierte weitere 25.188 editierbare Modelle. Der Zwischenstand umfasst 73 der 925 Quellkacheln und 33.846 geprüfte MLODs. Alle 73 Kacheln haben einen gültigen Exportnachweis. [Ergebnisbericht des 73-Kachel-Laufs](proofs/berlin-mlod-first-73.json)

Nach der Fortsetzung über 22 weitere Kacheln liegen 49.291 geprüfte MLODs aus 95 Kacheln vor. Die nächste Kachel ist `LoD2_376_5820`. [Ergebnisbericht des 95-Kachel-Laufs](proofs/berlin-mlod-first-95.json)

Der Export lässt ein Sichtdreieck mit drei gültigen, getrennten Indizes aus, wenn seine drei P3D-Koordinaten exakt keine Fläche aufspannen. Das gilt auch für drei unterschiedliche Punkte auf einer Geraden. Das Manifest protokolliert die nullbasierten Quellindizes. Dünne Dreiecke mit einer Fläche sowie begehbare Flächen und Kollisionsformen unterliegen weiterhin ihrer jeweiligen Geometrieprüfung.

```bash
"$bin/berlin-city-mlod-batch" "$GEOMETRY" "$NEW_SUFFIX" "$bin/berlin-city-mlod" \
  --from-tile LoD2_377_5819 --follow-seconds 600
```

`--follow-seconds` wartet einmal pro ausstehender Kachel auf den geschriebenen `tile-state.json` und protokolliert den Fortschritt im laufenden Prozess. Nach Ablauf der Wartezeit schreibt der Export die noch offene Kachel in den Bericht. Ein späterer Start prüft erneut alle bereits abgeschlossenen Dateien in diesem Ausgabeordner. `--from-tile` beginnt einen separaten Bereich desselben Quellenplans. Der Bereichsnachweis zählt seine Kacheln getrennt vom zuvor verifizierten Anfang.

Die zuvor zurückgestellte Kachel `LoD2_377_5819` liefert jetzt alle 1.103 MLODs. Im Modell `DEBE05YYR0000CPp` wurde genau das Sichtdreieck mit wiederholtem Eckpunkt erfasst. Der alte Exportnachweis für die ersten 113 Kacheln blieb erhalten. Acht bereits mit beiden Exporterversionen geschriebene Kacheln enthalten exakt dieselben Dateien. Ein Lauf mit echten Kacheldaten bestätigte das Warten auf neue Daten, den geordneten Leerlaufabbruch und das Fortsetzen. [Prüfbericht der wiederhergestellten Kachel](proofs/berlin-mlod-visual-corner-recovery.json)

Mit der erweiterten Prüfung wurden `LoD2_384_5810` und `LoD2_384_5818` mit insgesamt 1.820 Gebäuden vollständig als MLOD exportiert. Je ein Sichtdreieck ist sowohl in den Dezimalkoordinaten der Quelle als auch im P3D-Format exakt flächenlos. Der unabhängige Rücklesetest verifiziert alle übrigen sichtbaren Dreiecke sowie die 10 bzw. 12 Roadway-Flächen der beiden korrigierten Modelle. Die amtlichen IDs, Modellreferenzen und Platzierungen stammen aus den unveränderten Quellkacheln. [Nachweis für beide Exporte](proofs/berlin-collinear-visual-source-recovery.json)
