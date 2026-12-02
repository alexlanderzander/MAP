# Berlin für DayZ

Der native Terrain-Quellstand `berlinfull` deckt die Berliner Stadtgrenze mit allen zwölf Bezirken ab. `MAP` exportiert das Gelände. Der Branch `berlin-dayz` in `riffy` enthält die DayZ-Mission und die drei Capture-Sektoren in Mitte. [Riffy](https://github.com/alexlanderzander/riffy/tree/berlin-dayz)

| Einstellung | Wert |
|---|---|
| Kartenrahmen | 49 152 × 49 152 m im Maßstab 1:1 |
| Projektion und Südwestecke | ETRS89 / UTM 33N (EPSG:25833), E 368 000 / N 5 796 000 |
| Spielkoordinaten | X = E − 368 000, Z = N − 5 796 000, Y = Höhe in Metern |
| Terrain Builder | E = 200 000 + X, N = Z |
| Höhenraster | 4096 × 4096, 12 m pro Zelle |
| Textur und Oberflächenmaske | 8192 × 8192, 6 m pro Pixel, Norden oben |
| Blender | X nach Osten, Y nach Norden, Z nach oben, mit lokalem Szenenursprung |

Der Prototyp verwendet amtliche Geländehöhen, OSM-Flächen und aus Gebäudegrundrissen ausgewählte DayZ-Standardmodelle. Straßen und Gewässer sind in den Oberflächenbildern sichtbar. Native Straßen, Brücken, Wasserflächen mit Schwimmphysik, Berliner Wahrzeichen als eigene Modelle und das Navmesh für KI benötigen einen weiteren Terrain-Builder-Durchgang. Die .blend-Datei zeigt Gelände und einfache Gebäudevolumen zum Prüfen der Lage und dient als editierbare Vorschau.

Für den Aufbau von eigenen Gebäudemodellen gibt es georeferenzierte Blender- und glTF-Exporte aus Berlins amtlichen CityGML-Daten. [Berlin LoD2](LOD2_BERLIN.md)

Zwölf Pilotgebäude rund um die Riffy-Sektoren stehen als Blender- und editierbare P3D-Quellen mit konvexen Kollisionskomponenten bereit. [Gebäudemodelle und Platzierungsprüfung](../tools/dayz_terrain/dayz_assets/README.md)

Die optionale Pilotvariante filtert voraussichtlich überlappende Standardobjekte und liefert die vollständigen alternativen Importlisten. Straßenachsen und Gewässer sind außerdem als Shape-Quellen im Terrain-Builder-Koordinatenrahmen verfügbar. [Pilotgebäude einbauen](../tools/dayz_terrain/native_pilot/README.md) · [Straßen- und Gewässerquellen](../tools/dayz_terrain/native_roads/README.md)

Ein optionaler Import ergänzt amtliche Luftbilder für den gesamten Kartenrahmen mit bis zu 16 384 × 16 384 Pixeln. Dazu gibt es eine neue OSM-Materialmaske und detailliertere Oberflächen für die zwölf LoD2-Pilotgebäude. [Fotoreal-Quellen für DayZ Tools](../tools/dayz_terrain/photoreal/README.md)

Die erweiterte Pilotvariante ergänzt sieben Standorte in Mitte mit georeferenzierten LoD2-Modellen und Dachtexturen aus amtlichen Sommerluftbildern. Für den Bereich am Monbijoupark gibt es einen getrennten Spree-Piloten mit Querprofilen und DayZDiag-Prüfpunkten. [Wahrzeichen-Pilot](../tools/dayz_terrain/native_landmarks/README.md) · [Spree-Pilot](../tools/dayz_terrain/native_water/README.md)

Beide Teile der Monbijoubrücke stehen als editierbare P3Ds mit Roadway-Flächen und georeferenzierten Anschlüssen bereit. Ein DayZDiag-Testplan erfasst die Überquerung zu Fuß vom Ufer über die Museumsinsel bis zum Monbijoupark und zurück. Ein optionales natives Kartenpaket ergänzt 22 Orientierungspunkte zu den zwölf Bezirksnamen. [Monbijoubrücke](../tools/dayz_terrain/native_bridge/README.md) · [Überquerung prüfen](../tools/dayz_terrain/native_bridge/walk_route.md) · [Kartenbeschriftung](../tools/dayz_terrain/native_labels/README.md)

## Quelldaten und Export

Benötigt werden Python 3.11+, GDAL mit Python-Bindings und dem OSM-Treiber, NumPy, Pillow und die Schrift DejaVu Sans. Der GLB-Export und die Blender-Datei verwenden Blender 4.3.2.

1. Lade das [Berliner OSM-Extrakt von Geofabrik](https://download.geofabrik.de/europe/germany/berlin.html) als PBF herunter. Der geprüfte Export verwendet `berlin-261201.osm.pbf`.
2. Lade die vier Höhenkacheln über den WCS der LGB. Die Abfragen verwenden das DGM1 im gesamten Kartenrahmen im 12-m-Raster. [WCS-Metadaten](https://geoportal.brandenburg.de/detailansichtdienst/render?url=https%3A%2F%2Fgeoportal.brandenburg.de%2Fgs-json%2Fxml%3Ffileid%3D7cbcb2a6-bd70-45cb-b34b-6d225f93e012)
3. Checke die [offiziellen DayZ Samples](https://github.com/BohemiaInteractive/DayZ-Samples) für die Vanilla-Objektvorlagen aus.

```bash
mkdir -p RawData
for col in 0 1; do
  for row in 0 1; do
    west=$((368000 + col * 24576))
    south=$((5796000 + row * 24576))
    raster="RawData/dgm-berlin-$col-$row.tif"
    curl -fsSG --retry 2 --max-time 300 https://isk.geobasis-bb.de/ows/dgm_wcs \
      --data SERVICE=WCS --data VERSION=2.0.1 --data REQUEST=GetCoverage \
      --data COVERAGEID=bb_dgm --data-urlencode FORMAT=image/tiff \
      --data-urlencode "SUBSET=x($west,$((west + 24576)))" \
      --data-urlencode "SUBSET=y($south,$((south + 24576)))" \
      --data-urlencode 'SCALESIZE=x(2048),y(2048)' -o "$raster.part" &&
      mv -- "$raster.part" "$raster" || exit 1
  done
done

python3 tools/dayz_terrain/build.py \
  --osm RawData/berlin-261201.osm.pbf \
  --osm-url https://download.geofabrik.de/europe/germany/berlin/berlin-261201.osm.pbf \
  --dem RawData/dgm-berlin-*.tif \
  --samples /path/to/DayZ-Samples \
  --out GeneratedBerlin/DayZ

blender --background --python-exit-code 1 \
  --python tools/dayz_terrain/blender_scene.py -- \
  --terrain GeneratedBerlin/DayZ \
  --blend GeneratedBerlin/DayZ/Berlin.blend \
  --glb GeneratedBerlin/DayZ/HackescherMarkt.glb
```

`manifest.json` enthält Rahmen, Quellen, Prüfsummen, Höhenspanne und Objektzahlen. `berlin-overview.png` zeigt die Stadtgrenze im Terrain. Das optionale `HackescherMarkt.glb` verwendet dieselbe Quadratfläche wie [die Unity-Validierungsfläche](HACKESCHER_MARKT.md).

## WRP und lokalen Mod bauen

Das Windows-Buildskript legt die fertig erzeugten Importquellen auf dem Projektlaufwerk ab und verpackt und signiert nach dem Export die WRP aus Terrain Builder. [Buildskript und Befehle](../tools/dayz_terrain/native_build/README.md)

1. Öffne [DayZ Tools](https://store.steampowered.com/app/830640/DayZ_Tools/) auf Windows, richte das Projektlaufwerk `P:` ein und extrahiere die Spieldaten über DayZ Tools.
2. Kopiere `GeneratedBerlin/DayZ/addon/berlinfull` nach `P:\riffy\berlinfull`. Lege das Terrain-Builder-Projekt im Unterordner `source` an. Importiere `heightmap.asc` und setze den Mapframe auf E 200 000 / N 0. Verwende die Rasterwerte aus der Tabelle. Für die Textur-Layer kannst du mit 48 m und 1024 px großen Satellitenkacheln beginnen. Prüfe die Abdeckung und Übergänge in Buldozer.
3. Importiere `satellite_lco.png` und `mask_lca.png` mit identischer Position und Ausdehnung und generiere die Material-Layer nach `data/layers` mit `source/layers.cfg`. Prüfe, dass die generierten Materialpfade mit `riffy\berlinfull` anfangen.
4. Importiere `BerlinFull.tml` und die zwei `objects-*.txt`-Listen über **File → Import → Objects** mit **Absolute** als Höhe. Die letzte Spalte enthält die am Höhenraster interpolierte absolute Höhe. Prüfe in Buldozer Geländeauflage, Drehung und Gebäudeeingänge, besonders im Spielbereich zwischen Monbijoupark und Marienkirchhof. Verwende Terrain Builder zum Nachjustieren der Gebäude auf dem Boden.
5. Exportiere `P:\riffy\berlinfull\berlinfull.wrp` und packe den Ordner mit Addon Builder mit Binarisierung und Prefix `riffy\berlinfull`. Der Mod-Ordner auf Server und Clients heißt `@BerlinFull`. Er enthält `addons/berlinfull.pbo`, die passende `.bisign`, `keys/<Schlüssel>.bikey` und optional `mod.cpp` am Mod-Wurzelpfad. Halte den privaten Signaturschlüssel lokal.
6. Starte die [Riffy-Exportmission](https://github.com/alexlanderzander/riffy/blob/berlin-dayz/outputs/berlin/README.md) mit DayZDiag und übernimm deren `mapgrouppos.xml` in die eigentliche Servermission. Die Engine liefert so die tatsächlichen Positionen und Höhen der Loot-Proxys aus dem WRP.

[Terrain Sample](https://community.bistudio.com/wiki/DayZ:Terrain_sample) · [Terrain Builder und Buldozer](https://community.bistudio.com/wiki/DayZ:Buldozer_for_Terrain_Builder) · [Binarisierung und Signaturen](https://community.bistudio.com/wiki/DayZ:Modding_Basics)

## Datenlizenzen

- Höhenlage (verarbeitet), © GeoBasis-DE/LGB, Datenlizenz Deutschland – Namensnennung 2.0, sowie © Geoportal Berlin, Datenlizenz Deutschland – Zero 2.0. [LGB](https://geobasis-bb.de/lgb/de/geodaten/3d-produkte/gelaendemodell/) · [Berlin](https://gdi.berlin.de/data/dgm1/atom/0.atom)
- Stadtgrenze, Straßen, Gebäude und Flächen, © OpenStreetMap contributors, ODbL 1.0. Bei einer Weitergabe die Attribution und die Bedingungen für abgeleitete Datenbanken berücksichtigen. [OSM](https://www.openstreetmap.org/copyright)
- Die Template-Bibliothek enthält Einträge aus DayZ Samples, © Bohemia Interactive a.s., ADPL-SA. Die referenzierten P3D-Modelle stammen aus der lokalen DayZ-Installation. [DayZ Samples](https://github.com/BohemiaInteractive/DayZ-Samples)
