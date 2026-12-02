# Kartenbeschriftung für BerlinFull

Die native DayZ-2D-Karte zeigt die zwölf Bezirke an ihren bisherigen Positionen. Das optionale Paket ergänzt 22 Orientierungspunkte, darunter Brandenburger Tor, Zitadelle Spandau und Tempelhofer Feld. Das Paket verwendet die dokumentierten Typen `City` für die Bezirke, `Local` für Bauwerke und Plätze sowie `Marine` für Tegeler See und Großen Müggelsee. Die drei Riffy-Sektoren sind im Prüfmanifest mit Monbijoupark, Hackescher Markt und St. Marienkirche verknüpft. [Bohemia · Native Kartenbeschriftung](https://community.bistudio.com/wiki/DayZ:Configuring_2D_Map#Location_Labels) · [Bohemia · Konfigurationsbeispiel](https://github.com/BohemiaInteractive/DayZ-Samples/blob/da5e5437c9502620d9853fb6eed14701135ab2ea/Test_Terrain/world/cfgNames.hpp)

| Datei | Inhalt |
|---|---|
| `cfgNames.hpp` | Vollständiges Include für `CfgWorlds → berlinfull → Names` mit Bezirken und Orientierungspunkten. |
| `cfgNames.base.hpp` | Include nur mit den zwölf Bezirken. Bei einem vorhandenen Terrain-Quellpaket kann diese Datei als `cfgNames.hpp` verwendet werden. |
| `labels.json` | Positionen, OSM-IDs, Abstände und LoD2-Referenzen der zugeordneten Gebäudemodelle. |
| `Berlin-Kartenbeschriftung.png` | Kartendaten-Vorschau mit Bezirken und Orientierungspunkten im Berliner Stadtgebiet. |
| `Mitte-Kartenbeschriftung.png` | Detailansicht mit zehn Orientierungspunkten von der Siegessäule bis zum Alexanderplatz. |

Die Koordinaten stammen von Punkten innerhalb der tatsächlichen OSM-Flächen. Die Quellen verwenden EPSG:25833. In DayZ stehen die lokalen Ost- und Nordkoordinaten als `position[] = {easting − 368000, northing − 5796000}`. Die Vorschauen verwenden den gleichen Koordinatenrahmen. Am Riffy-Sektor Marienkirchhof bezeichnet die Karte die amtlich erfasste St. Marienkirche. [Berliner OSM-Extrakt](https://download.geofabrik.de/europe/germany/berlin.html) · [Berliner Wahrzeichenmodelle](../native_landmarks/README.md)

## In den nativen Build übernehmen

Ergänze beim Staging von NativeBuild `--labels .\Wayfinding`. Der Ordner enthält `cfgNames.hpp` und `labels.json`. NativeBuild prüft Kartenrahmen und Dateiprüfsumme und verwendet das Include im gestagten Addon. Im bestehenden Kartenprojekt kann das Include auch direkt unter `P:\riffy\berlinfull\cfgNames.hpp` übernommen werden. Anschließend das PBO neu packen und signieren. Die Kartenbeschriftung kann mit dem bisherigen WRP aktualisiert werden. [NativeBuild](../native_build/README.md) · [Bohemia · Native Kartenbeschriftung](https://community.bistudio.com/wiki/DayZ:Configuring_2D_Map#Location_Labels)

Die PNGs zeigen die geprüften Positionen als Vorschau. Die DayZ-Karte blendet nahe Beschriftungen je nach Zoom aus. Der Abgleich im Client erfolgt beim ersten Lauf auf dem nativen Terrain. Öffne das Kartenitem und prüfe die Bezirke in der Übersicht sowie die drei Riffy-Orte in der Detailansicht. [Bohemia · Native 2D-Karte](https://community.bistudio.com/wiki/DayZ:Configuring_2D_Map)

## Export reproduzieren

```bash
/usr/bin/python3 tools/dayz_terrain/native_labels/build_labels.py \
  --osm RawData/berlin-261201.gpkg \
  --terrain GeneratedBerlin/DayZ-PBF \
  --out GeneratedBerlin/NativeLabels
```

Die Quellen und die Vorschau basieren auf © OpenStreetMap contributors, ODbL 1.0. [OpenStreetMap-Lizenz](https://www.openstreetmap.org/copyright)
