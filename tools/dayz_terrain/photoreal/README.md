# Amtliche Luftbilder für Berlin in DayZ

Die Farbtextur für `berlinfull` verwendet flächendeckende Luftbilder von Berlin und Brandenburg. Der ganze Kartenrahmen von 49 152 × 49 152 m erhält dieselbe Auflösung. `16K` enthält 16 384 × 16 384 Pixel bei 3 m pro Pixel. `8K` enthält 8192 × 8192 Pixel bei 6 m pro Pixel. Der Mittelpunkt, die Höhenbasis mit 4096 Zellen à 12 m und alle Spielkoordinaten bleiben in beiden Varianten gleich. [GeoBroker · DOP20](https://geobroker.geobasis-bb.de/gbss.php?MODE=GetProductPreview&PRODUCTID=7a503f0f-db46-4772-80e3-b27733fd7acd)

Die Materialmaske wird aus den Berliner OSM-Daten neu gerastert. Sie berücksichtigt begrünte Flächen in Wohngebieten und die Breiten ebenerdiger Straßen. Die vier exakten RGB-Farben referenzieren das vorhandene Grünland-, Wald-, Beton- und Kiesmaterial aus `layers.cfg`. Die Luftbilder liefern Oberflächenfarbe. Die Materialien steuern die Details am Boden. Brücken, Tunnel, native Straßenteile und begehbare oder schwimmbare Gewässer werden separat im Gelände gebaut. [Straßen- und Gewässerquellen](../native_roads/README.md) · [DayZ-Oberflächen](https://community.bistudio.com/wiki/DayZ:Surfaces)

## In DayZ Tools importieren

1. Öffne das ursprüngliche Berlin-Quellpaket und die neue Texturvariante. Für die Option `--textures` wird der aktuelle Build-Helfer benötigt. Siehe die Befehle im [Windows-Build](../native_build/README.md).
2. Importiere Satellitenbild und Maske mit dem Mapframe bei E 200 000 / N 0. Bei `16K` beträgt die Auflösung in Terrain Builder 3 m pro Pixel, bei `8K` 6 m pro Pixel. Verwende als Ausgangspunkt 48 m Textur-Layer, 1024 px große Satellitenkacheln und 16 px gewünschte Überlappung. Die tatsächliche Überlappung und Abdeckung kontrollierst du im lokalen Terrain Builder. [DayZ Terrain Sample](https://community.bistudio.com/wiki/DayZ:Terrain_sample)
3. Generiere die Layer neu. Öffne Buldozer an Kartenkanten, Straßen, Parks und am Spreeufer. Verifiziere in DayZDiag aus Bodenhöhe und aus der Luft, dass alle Layer sichtbar sind. Teste zunächst mit dem gleichen Riffy-Profil, demselben Kartenmaß und frischen Loot-Proxys aus dem gebauten WRP. [Riffy · Testablauf](https://github.com/alexlanderzander/riffy/blob/berlin-dayz/outputs/berlin/README.md)

Die optionale Gebäudevariante umfasst dieselben zwölf amtlichen LoD2-Modelle mit neuem UV-Mapping und erzeugten Oberflächendetails für Fassaden und Dächer. Die Texturen bilden Materialtypen ab. Für echte Berliner Fassadenmotive benötigt das Projekt separate, passende Bildquellen. [P3D-Gebäudeworkflow](../dayz_assets/README.md)

Die Blender-Ansichten verwenden ein eigenes amtliches Frühjahrsluftbild für Mitte bei 40 cm pro Pixel, Höhendaten bei 1 m und LoD2-Geometrie. Sie zeigen den georeferenzierten Detailstand außerhalb der Spielengine. [Berlin · DOP 2025](https://gdi.berlin.de/geonetwork/geonetwork/api/records/73a3de47-ab2a-4be2-ae5d-8d6f8fe5cc1c)

## Export reproduzieren

Für den Download werden Python 3.11+ und Pillow benötigt. Für die Texturen brauchst du zusätzlich GDAL und OGR mit GEOS, NumPy sowie den verarbeiteten OSM- und Straßenexport. Die eingelesenen Quellkacheln und beide Terrain-Profile erhalten ihre SHA-256-Prüfsummen.

```bash
/usr/bin/python3 tools/dayz_terrain/photoreal/fetch_aerial.py \
  --cache GeneratedBerlin/DayZ-Photoreal/cache

/usr/bin/python3 tools/dayz_terrain/photoreal/build_textures.py \
  --tiles GeneratedBerlin/DayZ-Photoreal/cache/16384-4096 \
  --osm RawData/berlin-261201.gpkg \
  --roads GeneratedBerlin/NativeNetwork/roads_surface.shp \
  --out GeneratedBerlin/DayZ-Photoreal/Textures --fallback
```

Wird nur die kleinere Textur benötigt, verwende bei beiden Aufrufen `--grid 8192` und das Cache-Verzeichnis `8192-4096`. Der WMS ist ein laufender Dienst. `photoreal.json` dokumentiert die konkret verwendeten Abrufe.

Die Blender-Vorschau lässt sich mit GDAL und einem exportierten [LoD2-Szenenausschnitt](../../../Documentation~/LOD2_BERLIN.md) erzeugen. Das Skript ergänzt die offiziellen LoD2-Kacheln im 2 × 2 km großen Luftbildrahmen.

```bash
blender --background --python-exit-code 1 \
  --python tools/dayz_terrain/photoreal/preview.py -- \
  --scene /path/to/HackescherMarkt-LoD2.blend \
  --ortho GeneratedBerlin/DayZ-Photoreal/pilot-ortho.tif \
  --dgm GeneratedBerlin/DayZ-Photoreal/pilot-dgm.tif \
  --lod2-manifest GeneratedBerlin/LoD2-Berlin/manifest.json \
  --out GeneratedBerlin/DayZ-Photoreal/Preview --save-scene
```

## Datenquellen

- Luftbild für die Gesamtkarte über den LGB-WMS, © GeoBasis-DE/LGB, dl-de/by-2-0 und © Geoportal Berlin, dl-de/by-2-0 (Daten geändert). [LGB-Dienst](https://geobroker.geobasis-bb.de/gbss.php?MODE=GetProductPreview&PRODUCTID=7a503f0f-db46-4772-80e3-b27733fd7acd) · [Datenlizenz Deutschland – Namensnennung](https://www.govdata.de/dl-de/by-2-0)
- Materialmaske aus OpenStreetMap, © OpenStreetMap contributors, ODbL 1.0, bearbeitet. [OpenStreetMap](https://www.openstreetmap.org/copyright)
- Luftbild für die 3D-Vorschau, © Geoportal Berlin, DOP20RGB Frühjahr 2025, dl-de/zero-2-0. Berlin LoD2 und Geländedaten gemäß [Berlin-Quellen](../../../Documentation~/DAYZ_BERLIN.md#datenlizenzen). [DOP 2025](https://gdi.berlin.de/geonetwork/geonetwork/api/records/73a3de47-ab2a-4be2-ae5d-8d6f8fe5cc1c)
