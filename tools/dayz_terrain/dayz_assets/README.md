# Berliner Gebäude für DayZ

Das Pilotpaket enthält je vier amtliche LoD2-Gebäude um die Riffy-Sektoren Monbijoupark, Hackescher Markt und Marienkirchhof. Der Export übernimmt Wände und Dächer aus CityGML. Aus den Gebäudegrundflächen entstehen vereinfachte, geschlossene Prismen mit konvexen Kollisionskomponenten. Die Gebäudepiloten sind solide Außenhüllen. [Geoportal Berlin · LoD2](https://daten.berlin.de/datensaetze/3d-gebaudemodelle-im-level-of-detail-2-lod-2-3c7c49af)

| Datei | Inhalt |
|---|---|
| `Berlin-DayZ-Gebaeude.blend` | Georeferenzierte Gebäude sowie eine Sammlung der Kollisionsobjekte. Öffne im Outliner die Augen der Kollisionsobjekte, um sie sichtbar zu machen. |
| `models/*.p3d` | Editierbare MLOD-Quellmodelle mit einem visuellen LOD sowie Geometry, View Geometry und Fire Geometry. |
| `positionen.csv` | Quellhöhe und Modellursprung in DayZ-Spielkoordinaten und Terrain-Builder-Koordinaten. |
| `terrain-builder-pilot.txt` | Importliste. Lege in Terrain Builder für jedes Modell ein Template mit dem Namen der P3D-Datei ohne Endung an. |
| `platzierungspruefung.json` | Prüfergebnis für die 15 Spawn-Anker, 11 Deckungspositionen und drei Sektorzentren. |

Die Modelle verwenden lokale Meterkoordinaten. Blender zeigt X nach Osten, Y nach Norden und Z nach oben. Der DayZ-Achsenursprung liegt bei E 368 000 / N 5 796 000 im EPSG:25833-Rahmen. Die Platzierungshöhen stammen aus CityGML. Vor dem WRP-Export in Buldozer die Übergänge zum 12-m-Geländeraster und die vorhandenen Standardgebäude auf Überlagerungen prüfen. [Berliner Terrain-Workflow](../../../Documentation~/DAYZ_BERLIN.md)

Blender 4.3.2 hat die Kollisionskomponenten auf geschlossene Kanten und positive Volumina geprüft. Jeder P3D-Export ist wieder eingelesen und auf LODs, benannte Komponenten, Geometriemasse und unveränderte lokale Koordinaten geprüft. Die binarisierte WRP und PBO, ihre Signaturen und der Ingame-Test in DayZDiag folgen mit DayZ Tools. Für betretbare Innenräume, Türen und Gebäude-Loot werden eigene Innenflächen und getestete Speicherpunkte benötigt. [Bohemia · Validating Geometries](https://community.bistudio.com/wiki/Validating_Geometries) · [Bohemia · Gebäudetüren](https://community.bistudio.com/wiki/DayZ:Doors_on_buildings)

## Gebäudetexturen

Für Fassaden, Fenster, Ziegel und Dächer gibt es eine Variante mit eigenen prozeduralen Texturen. Die Gebäudeform und Lage stammen weiterhin aus dem amtlichen LoD2. Fassadenfarben, Öffnungen und Dachbedeckung sind gestalterische Annäherungen ohne Aufnahmen der jeweiligen Gebäude. Fenster sind Teil der Textur. Die Variante enthält renderfähige Materialien in Blender, acht bearbeitbare 512 × 512-PNGs und die kompilierten DXT1-PAA-Texturen mit Mipmaps für den nativen Addon-Build. [Bohemia · Texturkonventionen](https://community.bistudio.com/wiki/Arma%3A_Texture_Naming_Rules)

Ergänze beim Blender-Export `--dayzmake /path/to/dayzmake` und verwende einen neuen Ausgabeordner. Der Export prüft die UVs und Texturreferenzen aller P3Ds nach dem erneuten Einlesen. Gib den Ausgabeordner als `--models` an die Pilot-Aufbereitung weiter. Für manuelles Staging die PAA-Dateien neben die P3Ds in `P:\riffy\berlinfull\models\pilot` legen. [dayzmake 3.2.1](https://github.com/bzed/dayzmake/tree/v3.2.1#inspecting-models-and-checking-their-textures) · [Pilot-Aufbereitung](../native_pilot/README.md)

## Zweite sichtbare Detailstufe

Ergänze `--far-lod`, damit geeignete Modelle zusätzlich den Resolution LOD `3` erhalten. Der Export übernimmt ihn ab 128 Dreiecken, wenn er mindestens 20 Prozent und mindestens 24 Dreiecke einspart. Die Vereinfachung erhält die Außenmaße und prüft die Flächen jeder Materialgruppe in beiden Richtungen. Kanten und UV-Übergänge begrenzen die Vereinfachung. Im Manifest zeigt `lods["0:3"]` die Anzahl der Dreiecke und Eckpunkte der zweiten Detailstufe. [Bohemia · Resolution LOD](https://community.bistudio.com/wiki/LOD#Resolution)

Beim Test mit dem texturierten Zwölfer-Piloten erhielten drei Gebäude den zusätzlichen Resolution LOD. Ihre Dreieckszahlen sanken von 150 auf 116, von 152 auf 116 und von 302 auf 232. Die detaillierten Modelle und die drei Kollisions-LODs stimmten nach dem erneuten Einlesen mit einem Export ohne `--far-lod` überein. Die Auswahl der Detailstufe im Spiel ist Teil des DayZDiag-Tests.

## Export reproduzieren

Verwende die CityGML-ZIPs und das Manifest aus dem LoD2-Export. Für die Aufbereitung der Geometrie werden NumPy und Mapbox Earcut benötigt. Als Blender-Exporter wurde der Quellstand `9f2b8bc` von Arma 3 Object Builder verwendet. [LoD2-Workflow](../../../Documentation~/LOD2_BERLIN.md) · [Exporter](https://github.com/MrClock8163/Arma3ObjectBuilder/commit/9f2b8bc2320688a4c817be3650278c5f9122ce0d)

```bash
mkdir -p GeneratedBerlin/DayZ-Assets
python3 tools/dayz_terrain/dayz_assets/extract_models.py \
  --profile /path/to/riffy/outputs/CombatZoneBerlin.json \
  --lod2-manifest GeneratedBerlin/LoD2-Berlin/manifest.json \
  --citygml-cache RawData/LoD2 \
  --out GeneratedBerlin/DayZ-Assets/geometry.json

blender --background --factory-startup --threads 1 --python-exit-code 1 \
  --python tools/dayz_terrain/dayz_assets/build_models.py -- \
  --geometry GeneratedBerlin/DayZ-Assets/geometry.json \
  --exporter /path/to/Arma3ObjectBuilder \
  --out GeneratedBerlin/DayZ-Assets/pilot
```

Zur Standortprüfung wird zusätzlich GDAL mit Python-Bindings benötigt. `--osm` bezeichnet das aus dem Geofabrik-Extrakt gebildete GeoPackage mit der Polygon-Ebene `multipolygons`.

```bash
python3 tools/dayz_terrain/dayz_assets/check_placements.py \
  --profile /path/to/riffy/outputs/CombatZoneBerlin.json \
  --economy /path/to/riffy/outputs/berlin/economy.json \
  --lod2-manifest GeneratedBerlin/LoD2-Berlin/manifest.json \
  --citygml-cache RawData/LoD2 \
  --dem GeneratedBerlin/DayZ/berlin-height.tif \
  --osm RawData/berlin-261201.gpkg \
  --out GeneratedBerlin/DayZ-Assets/platzierungspruefung.json
```

Die Prüfung verwendet ganze 16 × 16 m große Spawn-Flächen und runde Platzierungsflächen von drei bis vier Metern für die Deckung. Sie prüft Mindestabstand zu Gebäudegrundflächen und kartiertem Wasser sowie das interpolierte Geländeraster. Ingame-Geometrie der Standardobjekte und das verarbeitete WRP sind Teil der späteren DayZDiag-Prüfung.

Gebäude aus Geoportal Berlin LoD2, bearbeitet, Datenlizenz Deutschland – Zero 2.0. Höhenraster © GeoBasis-DE/LGB, dl-de/by-2-0, und © Geoportal Berlin, dl-de/zero-2-0. Wasserflächen © OpenStreetMap contributors, ODbL 1.0. [Gebäudelizenzen](https://www.govdata.de/dl-de/zero-2-0) · [OpenStreetMap](https://www.openstreetmap.org/copyright)
