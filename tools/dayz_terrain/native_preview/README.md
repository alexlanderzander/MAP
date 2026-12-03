# Kartenansicht am Potsdamer Platz

Die Blender-Szene lädt amtliche CityGML-Gebäudeformen in ihrem Berliner Koordinatensystem, das exakte triangulierte 12-m-Höhenraster der editierbaren WRP und das native Vermessungsmodell der Potsdamer Brücke. Gebäudefarben sind prozedural. Die Straßenbreiten sind für die Ansicht aus den amtlichen Achsen abgeleitet. Die blaue Fläche markiert den amtlichen Umriss des Landwehrkanals auf dem Terrain. Wasseroberfläche, Vegetation und Fahrverhalten werden in DayZ separat geprüft.

- [Ansicht des Viertels](../../../Documentation~/Previews/Potsdamer-Viertel.webp)
- [Detail der Potsdamer Brücke](../../../Documentation~/Previews/Potsdamer-Bruecke.webp)
- [Blender-Szene mit beiden Kameras](../../../Documentation~/Previews/Potsdamer-Kartenstand.blend)
- [Berlin-Gelände und Datengrundlage](../../../Documentation~/DAYZ_BERLIN.md)
- [Amtliche Quellen und native Prüfung der Brücke](../native_roads/POTSDAMER-SURVEY.md)

Der Stand vom 3. Dezember 2026 verwendet 321 Gebäudegeometrien aus dem mittleren Berlin-Ausschnitt. Auf drei vollständigen Quellkacheln bestehen 427 Vorschläge für Innenräume. Die erweiterte Fassadensuche fand fünf zusätzliche Zugänge. Alle 422 zuvor akzeptierten Modellinformationen wurden unverändert reproduziert. Das konkrete Prüfpaket lud eine Potsdamer Brücke und ein Gebäude im dedizierten Server. Der Engine-Test bestätigte alle 16 Brückenauflagen und 17 Innenbodenpunkte.

## Rendern

`GEOMETRY_ROOT` enthält die Kachel-Unterordner des Gebäudeexports. `BRIDGE_GEOMETRY` verweist auf die `bridge-geometry.json` des Vermessungsmodells. `ROADS` enthält die Detailnetz-Achsen und `WATER` die amtlichen Berliner Gewässerumrisse. Beide GeoJSON-Dateien verwenden EPSG:25833.

```bash
python tools/dayz_terrain/native_preview/prepare_potsdamer.py \
  --geometry "$GEOMETRY_ROOT" --bridge "$BRIDGE_GEOMETRY" --wrp "$SOURCE_WRP" \
  --roads "$ROADS" --water "$WATER" --output "$PREVIEW_INPUT"

blender --background --factory-startup --threads 3 --python-exit-code 1 \
  --python tools/dayz_terrain/native_preview/render_potsdamer.py -- \
  --input "$PREVIEW_INPUT" --output "$PREVIEW_DIR" --samples 3
```

Der Renderer speichert die Szene mit beiden Kameras und zwei PNGs. Optional wählt `--view bridge` oder `--view district` nur eines der Bilder. Die Gebäudedreiecke verwenden die Indizes des Modell-Exports. Gelände und Kartenmarkierungen verwenden dieselben Dreiecke wie die WRP. Die Szene ist eine Vorschau für die Sichtkontrolle. [Datenlizenz Deutschland – Zero 2.0](https://www.govdata.de/dl-de/zero-2-0)

Mit `--street-mesh "$CORRECTED_STREET_MESHES"` lädt die Vorschau die Fahrbahnen, Radwege und Gehwege aus dem nativen Straßenexport. Diese Option übernimmt auch das korrigierte Höhenprofil am südlichen Brückenanschluss. Die Quelldateien für Gelände, Brücke und Wasser müssen mit den im Export erfassten SHA-256-Werten übereinstimmen. Blender speichert die Prüfsumme des Straßenexports in der Szene. Außerhalb der Straßenvermessung endet die dargestellte Straßenauflage an der Ausschnittgrenze. [Vermessung und Höhenkorrektur](../native_roads/SURVEYED-STREETS.md)

Die Brückenansicht verwendet 92 vermessene Straßenmodelle. Die Blender-Szene enthält die 321 Gebäude der signierten Potsdamer Kachel, die im gewählten Kartenausschnitt liegen. Mit `--city-model-index "$CITY_MODEL_INDEX"` prüft der Import jede `geometry.json` gegen die Prüfsummen im nativen Paketindex. Die Prüfsummen der passenden Geometriedateien bleiben in der Szene gespeichert. Ein Test mit der früheren Geometrieprobe mit 37 Gebäuden wurde abgewiesen. Die blaue Fläche markiert den Verlauf des Kanals auf dem Geländeraster. [Brückenansicht](../../../Documentation~/Previews/Potsdamer-Vermessene-Strassen.webp) · [Blender-Szene](../../../Documentation~/Previews/Potsdamer-Vermessene-Strassen.blend)

`--view karlsbad` setzt die Kamera auf Straßenhöhe entlang der amtlichen Achse Am Karlsbad. In der aktualisierten Blender-Szene sind beide zentralen Durchfahrten der signierten Potsdamer Kachel zu sehen. Für den Abgleich im Spiel sind der Blickpunkt im Südwesten und der Blick entlang der Straße reproduzierbar. [Durchfahrtsvorschau](../../../Documentation~/Previews/Am-Karlsbad-Durchfahrt.webp) · [Messdaten der Durchfahrten](../native_roads/AM-KARLSBAD-PASSAGES.md)
