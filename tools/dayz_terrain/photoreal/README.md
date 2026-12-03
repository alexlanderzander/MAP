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

## Amtliche TrueDOP-Ausschnitte prüfen

`truedop_tiles.py` liest die Inventur des Rust-Imports für Sommer 2025 (`TrueDOP`) oder 2026 (`TrueDOP2026`) und ergänzt die Prüfsummen der fertig geladenen regionalen ZIP-Archive. Für jedes gelistete JP2 prüft es die Blattschnittkoordinaten, die 20-cm-Pixel und EPSG:25833 getrennt anhand des eingebetteten GMLJP2 und GeoJP2. Fehlende oder für den Prüflauf ausgelassene Archive stehen im Index. Der Anbieter gibt für die Luftbilder eine Lagegenauigkeit von ±0,4 m an. [Geoportal Berlin · TrueDOP20RGBI 2026](https://gdi.berlin.de/data/truedop_2026/atom/0.atom)

```bash
python3 tools/dayz_terrain/photoreal/truedop_tiles.py index \
  --source "$TRUE_DOP_INVENTORY" --archive Nordwest.zip \
  --out GeneratedBerlin/TrueDOP-Nordwest.json

python3 tools/dayz_terrain/photoreal/truedop_tiles.py crop \
  --source "$TRUE_DOP_INVENTORY" --index GeneratedBerlin/TrueDOP-Nordwest.json \
  --districts GeneratedBerlin/NativeCoverage/boundaries/berlin-districts-epsg25833.geojson \
  --bounds 379904 5828016 380096 5828208 \
  --out GeneratedBerlin/Reinickendorf-TrueDOP
```

Der Ausschnittbefehl verwendet OpenJPEG (`opj_decompress`), NumPy und Shapely. Er liest selektiv nur die sich überschneidenden Archivmitglieder und dekodiert daraus die angeforderten Pixel. Die zwei eingebetteten Georeferenzen müssen übereinstimmen. Das Rechteck muss in den amtlichen Berliner Grenzen und lückenlos auf den indizierten Blättern liegen. Bei unvollständigen oder auffällig leeren Bildpixeln bricht der Export ab.

`orthophoto-rgb.png` behält die originale Auflösung und kann mit `preview.py --ortho ... --bounds 379904 5828016 380096 5828208` als georeferenzierte Textur verwendet werden. `satellite-patch-3m.png` mittelt jeweils 15 × 15 Originalpixel für den 16K-Rasterstand. Beide Bilder erhalten ein Worldfile. `truedop-crop.json` nennt die originalen ZIP- und JP2-Prüfsummen, beide Pixelrahmen, die Prüfsumme der Bezirksgrenzen und den exakten Pixelversatz im 16K-Satellitenbild. Der Ausschnitt kann beim nächsten Kartenbau an dieser Stelle übernommen werden. Flächen jenseits der Berliner Luftbildabdeckung brauchen die bestehende Grundtextur.

Die Probe in Reinickendorf prüfte die Metadaten von 19 Nordwest-Blättern. Der 192 × 192 m große Ausschnitt umfasste 921.600 Originalpixel aus zwei benachbarten Blättern. Der Export verifizierte durchgehende Belegung an ihrer gemeinsamen Grenze und erzeugte 64 × 64 Satellitenpixel mit Versatz 3968 Pixel nach Osten und 5648 Pixel nach Süden. Eine zweite Decodierung bestätigte die Originalpixellage direkt östlich der Blattgrenze.

### Prüfung fortsetzen und Vorschau erstellen

Ohne `--archive` prüft der Index alle fertig vorliegenden ZIPs aus dem amtlichen Katalog. `--receipts` speichert pro fertig geprüftem Archiv eine atomare Quittung mit SHA-256 und Blattdaten. Ein weiterer Lauf übernimmt die Quittung bei unverändertem Datei- und Prüfstand. Unfertige Downloads erscheinen als fehlende Archive. Nach weiteren Downloads schreibe einen neuen Index aus demselben Quittungsordner.

```bash
python3 tools/dayz_terrain/photoreal/truedop_tiles.py index \
  --source "$TRUE_DOP_INVENTORY" \
  --receipts GeneratedBerlin/TrueDOP-receipts \
  --out GeneratedBerlin/TrueDOP-verfuegbar.json

python3 tools/dayz_terrain/photoreal/truedop_atlas.py \
  --base "$TERRAIN_WORKDRIVE/satellite_lco.png" \
  --manifest "$TERRAIN_WORKDRIVE/manifest.json" \
  --index GeneratedBerlin/TrueDOP-verfuegbar.json \
  --districts GeneratedBerlin/NativeCoverage/boundaries/berlin-districts-epsg25833.geojson \
  --patch GeneratedBerlin/Reinickendorf-TrueDOP \
  --out GeneratedBerlin/TrueDOP-Reinickendorf-Vorschau
```

Die Vorschau benötigt Pillow, NumPy und Shapely. Sie prüft Basiskarte, Ausschnitt und Herkunft anhand ihrer Prüfsummen und übernimmt für das 8192²-Raster jeweils den Mittelwert von 30 × 30 Originalpixeln. Bis zu 16 getrennte Ausschnitte können als zusätzliche `--patch`-Argumente übergeben werden. Die Ausgabe landet vollständig in einem neuen Verzeichnis. Nur geprüfte Ausschnitte ersetzen Pixel der Grundtextur. Die Vorschau enthält ihre eigene Georeferenz und eine Messung des RGB-Übergangs an jedem Rand. Der Bericht weist für jeden Bezirk die Fläche innerhalb indizierter Blätter, die tatsächlich übernommene Luftbildfläche und die verbleibende Grundtextur aus. Der Blattschnitt belegt dabei die Georeferenz der Quelle. Die Pixelprüfung erfolgt beim Erzeugen der einzelnen Ausschnitte.

Für einen reinen Bezirksbericht rufe `truedop_atlas.py` nur mit `--index`, `--districts` und einer neuen JSON-Datei unter `--out` auf. Die erste Stichprobe mit Mitte und Nordwest enthält 59 geprüfte Blätter. Ihre Umrisse decken 206,04 km² oder 23,13 Prozent der amtlichen Berliner Bezirksfläche ab. Der wiederholte Indexlauf verwendete beide Quittungen und brauchte rund 4 Sekunden.

Die Messung der vier lokal vollständigen Archive Mitte, Nordwest, Ost und Südost erfasste anschließend 132 geprüfte Blätter und 417,62 km² Bezirksfläche (46,89 Prozent). 473,04 km² lagen außerhalb dieser Blattumrisse. Nord, Nordost, Süd, Südwest und West befanden sich noch im Download. Die erste Prüfung der rund 9,35 GB dauerte in der begrenzten Ausführung auf der Festplatte 10:31 min bei 180 MiB Spitzenbedarf des Jobs.

Der Reinickendorf-Ausschnitt wurde auf der Vorschau bei Spalte 1984 und Zeile 2824 eingesetzt. Die unabhängige Rückleseprüfung bestätigte 1.024 exakt gemittelte Bildpixel und 67.107.840 unveränderte Pixel außerhalb des Ausschnitts. Der Farbwechsel an den Rändern zur WMS-Grundtextur ist im direkten Vergleich sichtbar. Die mittlere absolute RGB-Abweichung an den vier Kanten liegt zwischen 23,70 und 38,41 von 255 Stufen. Die Prüfung in DayZ und ein durchgängiger Farbübergang stehen aus.

### Geprüften Ausschnitt für Terrain Builder übernehmen

`merge_truedop_atlas.py` erzeugt aus einem vorhandenen 8K- oder 16K-Texturpaket und einem geprüften TrueDOP-Ausschnitt ein neues Importpaket. Verwende als `--base` den Ordner mit `satellite_lco.png` und `mask_lca.png` und als `--profile` das zugehörige `photoreal.json` oder das `manifest.json` eines vorbereiteten Terrain-Builder-Projekts. `--ortho` erwartet den Ausgabeordner von `truedop_tiles.py crop`. Der geprüfte Potsdamer Einzelblatt-Ausschnitt mit `proof.json` ist ebenfalls verwendbar. `--bounds` prüft auf Wunsch die vier exakten Koordinaten in EPSG:25833.

```bash
VIPS_CONCURRENCY=1 python3 tools/dayz_terrain/photoreal/merge_truedop_atlas.py \
  --base "$TERRAIN_WORKDRIVE" --profile "$TERRAIN_WORKDRIVE/manifest.json" \
  --ortho GeneratedBerlin/Potsdamer-TrueDOP \
  --bounds 389432 5818422 389792 5818854 \
  --out GeneratedBerlin/Textures-Potsdamer
```

Der Helfer benötigt libvips mit dem Programm `vips`, NumPy und pyproj. Er prüft Kartenrahmen, Raster, Worldfiles und Prüfsummen. Das 8K-Raster benötigt eine Ausrichtung an ganzen 6-m-Pixeln und mittelt jeweils 30 × 30 Originalpixel. Das 16K-Raster nutzt den geprüften 3-m-Ausschnitt direkt. Bis zu 24 m Überblendung liegen innerhalb des Ausschnitts. Die äußerste Pixelreihe an jeder Seite übernimmt die ursprünglichen Farbwerte. libvips liest und schreibt das große PNG fortlaufend. Die Materialmaske wird bytegenau kopiert.

Gib den erzeugten Ordner an `build_berlin.py stage --textures <Ordner>` weiter. Die Prüfsummen und Bildköpfe werden vom vorhandenen Staging-Helfer übernommen und geprüft. `photoreal.json` enthält die Herkunft, den Pixelversatz und eine Messung des RGB-Übergangs. Das kleine Vergleichsbild zeigt Grundtextur, harten Austausch und Überblendung. [Import und Layer-Generierung](../native_build/README.md#terrain-builder-import)

Für mehrere Gebiete wiederhole `--ortho` im selben Aufruf. Jeder Ordner liefert sein eigenes geprüftes Rechteck. Die Rechtecke müssen disjunkt sein. `--bounds` ist die Koordinatenprüfung für einen einzelnen Ausschnitt. Bei einem Stapel prüft der Helfer die Koordinaten aus jedem Quellbeleg und erzeugt eine nummerierte Vergleichsdatei je Ausschnitt. Das Grundbild wird zeilenweise in einem Durchlauf dekodiert und als neues PNG geschrieben. Der Bildspeicher für Quellfarben und Prüfvergleiche wächst mit den ausgewählten Ausschnitten.

```bash
VIPS_CONCURRENCY=1 python3 tools/dayz_terrain/photoreal/merge_truedop_atlas.py \
  --base "$TERRAIN_WORKDRIVE" --profile "$TERRAIN_WORKDRIVE/manifest.json" \
  --ortho GeneratedBerlin/Potsdamer-TrueDOP \
  --ortho GeneratedBerlin/Wannsee-TrueDOP \
  --ortho GeneratedBerlin/Rixdorf-TrueDOP \
  --out GeneratedBerlin/Textures-TrueDOP-Batch
```

Die neun vorliegenden 2026-Archive enthalten 283 Blätter mit übereinstimmenden GeoJP2- und GMLJP2-Koordinaten. Der Blattschnitt umfasst laut ALKIS-Bezirksgrenzen alle 890,67 km² Berliner Bezirksfläche. Kein Blatt deklariert einen NoData-Wert. Die tatsächliche RGBI-Belegung wird erst beim Extrahieren eines jeweiligen Ausschnitts geprüft. Die 52 Blätter in `Südost.zip` liegen unter dem gleichnamigen ZIP-Ordner.

Im 8K-Importtest wurden der Potsdamer Bereich, Strandbad Wannsee und Neukölln-Rixdorf in einem Durchlauf übernommen. Die Rückleseprüfung bestätigte 67.102.496 bytegleiche Pixel außerhalb der drei Ausschnitte und 6.368 erneut berechnete Pixel darin. Das native Staging akzeptierte Textur, Maske und Manifest. Für die 16K-Probe wird das entsprechende originale Textur- und Maskenpaar benötigt. Die Prüfung in Terrain Builder und DayZ steht aus.

### Native Satellitenkacheln für ein bestehendes WRP vorbereiten

`prepare_native_satellite_layers.py` übernimmt einen geprüften Atlas-Stapel in eine isolierte Überlagerung vorhandener 1024²-Terrain-Builder-Kacheln. Gib den ursprünglichen Atlas mit Materialmaske und Manifest, den daraus erzeugten neuen Atlas, den Layer-Ordner mit den ursprünglichen `S_…_lco.png`, `S_…_lco.paa`, Masken und RVMATs sowie die dazugehörige WRP an. Unter Linux werden NumPy, `vips`, `liblzo2` und `dayzmake` mit `img2paa` und `paa2img` benötigt.

```bash
VIPS_CONCURRENCY=1 RAYON_NUM_THREADS=1 \
  python3 tools/dayz_terrain/photoreal/prepare_native_satellite_layers.py \
  --base "$TERRAIN_WORKDRIVE" --manifest "$TERRAIN_WORKDRIVE/manifest.json" \
  --atlas GeneratedBerlin/Textures-TrueDOP-Batch \
  --layers "$ADDON_LAYER_DIR" --wrp "$WORLD_WRP" \
  --dayzmake "$DAYZMAKE" --out GeneratedBerlin/NativeSatelliteOverlay
```

Die Kachelpositionen stammen aus den `worldPos`-Transformationen der RVMAT-Dateien. Der Helfer gleicht die Original-PNGs zeilenweise mit dem Atlas ab und prüft die Materialpfade der WRP. Die geänderten Pixel werden bis zu den betroffenen BC1-Blöcken jeder Auflösungsstufe verfolgt. Beim Rücklesen müssen die übrigen Blöcke bytegleich sein. `native-overlay-proof.json` enthält die ursprünglichen und neuen PAA-Prüfsummen, die verwendeten Materialpfade, die Maskenprüfsummen und die Prüfwerte je Auflösungsstufe.

Der Ordner `native-overlay/riffy/berlinfull/data/layers` enthält die neuen Stage0-PAA-Dateien für einen getrennten Kartenbuild. Eindeutige RVMAT- und Maskenpfade sowie der bestehende Kartenrahmen sind Teil des Belegs. Der Linux-Test deckt die 8K-Ausgabe mit Potsdamer Bereich, Wannsee und Rixdorf ab. Weitere geprüfte Ausschnitte können derselben Pipeline folgen. Für 16K werden passende 1024²-Originalkacheln samt Projektdaten benötigt.

## Datenquellen

- Luftbild für die Gesamtkarte über den LGB-WMS, © GeoBasis-DE/LGB, dl-de/by-2-0 und © Geoportal Berlin, dl-de/by-2-0 (Daten geändert). [LGB-Dienst](https://geobroker.geobasis-bb.de/gbss.php?MODE=GetProductPreview&PRODUCTID=7a503f0f-db46-4772-80e3-b27733fd7acd) · [Datenlizenz Deutschland – Namensnennung](https://www.govdata.de/dl-de/by-2-0)
- Materialmaske aus OpenStreetMap, © OpenStreetMap contributors, ODbL 1.0, bearbeitet. [OpenStreetMap](https://www.openstreetmap.org/copyright)
- Luftbild für die 3D-Vorschau, © Geoportal Berlin, DOP20RGB Frühjahr 2025, dl-de/zero-2-0. Berlin LoD2 und Geländedaten gemäß [Berlin-Quellen](../../../Documentation~/DAYZ_BERLIN.md#datenlizenzen). [DOP 2025](https://gdi.berlin.de/geonetwork/geonetwork/api/records/73a3de47-ab2a-4be2-ae5d-8d6f8fe5cc1c)
