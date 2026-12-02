# Berliner Wahrzeichen für DayZ

Der erweiterte Berlin-Pilot enthält sieben Standorte in Mitte mit amtlichen LoD2-Gebäuden. Die Auswahl steht mit CityGML-IDs und Quellkacheln in [catalog.json](catalog.json). Zur Auswahl gehören St. Marienkirche, Rotes Rathaus, Bode-Museum, Altes Museum, Neues Museum, James-Simon-Galerie und eine Straßenfront der Hackeschen Höfe. [Geoportal Berlin · LoD2](https://daten.berlin.de/datensaetze/3d-gebaudemodelle-im-level-of-detail-2-lod-2-3c7c49af)

Die Dachtexturen stammen aus den naturfarbigen amtlichen TrueDOP-Sommerluftbildern 2025 mit 20 cm Quellauflösung. Jede Dachprojektion verwendet die Lage des Modells in EPSG:25833. Steile Dachkanten und Wände verwenden erzeugte Oberflächen. Die Modelle dienen als feste Außenhüllen. [Geoportal Berlin · TrueDOP 2025](https://daten.berlin.de/datensaetze/digitale-farbige-trueorthophotos-sommer-2025-truedop20rgbi-687d0f2e)

Die sieben Standorte bestehen aus 26 aufeinander abgestimmten P3Ds. Der Export begrenzt die horizontale Ausdehnung pro Teil auf 68 m je Achse und prüft beim Zuschnitt den Erhalt der sichtbaren Flächen und der Grundflächen. Einzelne Gebäudeteile erhalten unterschiedliche Kollisionshöhen, damit ein Turm die Kollisionshöhe der niedrigeren Gebäudeflügel nur in seinem eigenen Grundriss beeinflusst. Das Originalpaket mit zwölf weiteren LoD2-Modellen ist in der gemeinsamen Importliste enthalten. [Bohemia · Modell-Detailstufen](https://community.bistudio.com/wiki/LOD)

## In Terrain Builder übernehmen

Verwende den aktualisierten Windows-Helfer mit `--pilot`. Der Ordner `Pilot` enthält beide vollständigen Ersatzlisten für Standardgebäude und Bäume. Ersetze die früheren Pilot- und Objektlisten in deinem neuen Projekt durch diese Fassung. Lege für alle 38 P3Ds die Templates aus `template-names.csv` an. Importiere die beiden Listen und zusätzlich `terrain-builder-pilot.txt` mit **Absolute** im Importdialog. [Windows-Build](../native_build/README.md)

Geometrie, drei Kollisions-LOD-Typen und Texturreferenzen wurden aus den P3Ds wieder eingelesen. Im Manifest stehen die Bauteile pro Wahrzeichen. `foundationReview` nennt die Differenz zwischen Unterkante und 12-m-Höhenraster. Die 29 Riffy-Positionen wurden gegen die neuen Kollisionsgrundflächen geprüft. Kontrolliere nach dem Export in Buldozer und DayZDiag besonders Fundamente, sichtbare Übergänge und die Umschaltung auf die Fernmodelle. [Riffy · Ingame-Prüfung](https://github.com/alexlanderzander/riffy/blob/berlin-dayz/outputs/berlin/README.md)

## Export reproduzieren

Benötigt werden Python mit Pillow, NumPy, Mapbox Earcut, GDAL/OGR für den Positionsabgleich, die vorhandenen CityGML-Kacheln und die exportierte Basisgeometrie des alten Piloten. Verwende Blender 4.3 mit dem bereits im Gebäudeworkflow referenzierten Arma 3 Object Builder und `dayzmake` zur PAA-Konvertierung. [Gebäude-Export](../dayz_assets/README.md)

```bash
python3 tools/dayz_terrain/native_landmarks/fetch_roofs.py \
  --out GeneratedBerlin/DayZ-Landmarks/RoofAtlases

python3 tools/dayz_terrain/native_landmarks/extract_landmarks.py \
  --base-geometry GeneratedBerlin/DayZ-Assets/geometry.json \
  --citygml-cache RawData/LoD2 \
  --terrain GeneratedBerlin/DayZ-PBF/manifest.json \
  --atlas-manifest GeneratedBerlin/DayZ-Landmarks/RoofAtlases/atlas_manifest.json \
  --out GeneratedBerlin/DayZ-Landmarks/geometry.json

blender --background --factory-startup --threads 2 --python-exit-code 1 \
  --python tools/dayz_terrain/dayz_assets/build_models.py -- \
  --geometry GeneratedBerlin/DayZ-Landmarks/geometry.json \
  --exporter /path/to/Arma3ObjectBuilder --dayzmake /path/to/dayzmake \
  --roof-atlases GeneratedBerlin/DayZ-Landmarks/RoofAtlases --far-lod \
  --out GeneratedBerlin/DayZ-Landmarks/buildings

python3 tools/dayz_terrain/native_pilot/assemble.py \
  --terrain GeneratedBerlin/DayZ-PBF --geometry GeneratedBerlin/DayZ-Landmarks/geometry.json \
  --models GeneratedBerlin/DayZ-Landmarks/buildings --out GeneratedBerlin/DayZ-Landmarks/Pilot

python3 tools/dayz_terrain/native_landmarks/check_positions.py \
  --terrain GeneratedBerlin/DayZ-PBF/manifest.json \
  --geometry GeneratedBerlin/DayZ-Landmarks/geometry.json \
  --placement-check GeneratedBerlin/DayZ-Assets/platzierungspruefung.json \
  --out GeneratedBerlin/DayZ-Landmarks/wahrzeichen-pruefung.json
```

Amtliche LoD2-Daten und TrueDOP © Geoportal Berlin, dl-de/zero-2-0, bearbeitet. Die Namensprüfung der Standorte nutzt OSM-Referenzen, © OpenStreetMap contributors, ODbL 1.0. [Datenlizenz Deutschland – Zero](https://www.govdata.de/dl-de/zero-2-0) · [OpenStreetMap](https://www.openstreetmap.org/copyright)
