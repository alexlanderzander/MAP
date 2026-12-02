# Straßen und Gewässer für Berlin in DayZ

Der Export legt die realen Berliner Straßenmittelachsen und Gewässer in den Koordinatenrahmen von `berlinfull`. Die Dateien sind Planungs- und Importquellen für Terrain Builder. Beim Anlegen der Straßen anhand dieser Achsen verbindet das native DayZ Road Tool P3D-Straßenteile im Terrain-Projekt. Deren Anschlussstellen, Kurven und Kreuzungen stammen aus den jeweiligen P3D-Modellen. [Bohemia Interactive · DayZ Road Tool](https://community.bistudio.com/wiki/DayZ:Using_Road_Tool_in_Terrain_Builder)

| Datei | Verwendung |
|---|---|
| `roads_surface.shp` | Auf dem Gelände verlaufende Straßenachsen im 49,152-km-Rahmen. |
| `roads_mitte.shp` | Ausschnitt von `roads_surface` für den 1-km-Test rund um Hackescher Markt. |
| `roads_review.shp` | Brücken, Tunnel, überdeckte Abschnitte, Furten, andere Ebenen und Wasserquerungen zur Prüfung. |
| `water_areas.shp` | Umrisse von Wasserflächen für die spätere Platzierung nativer Wassermodelle. |
| `water_lines.shp` | Achsen von Flüssen, Bächen, Kanälen und Gräben mit Bezug zum Höhenraster. |
| `network-manifest.json` | Datenquelle, Projektion, Versatz, Zählwerte und offene Modellschritte. |

`SURFACE` trägt den OSM-Oberflächenwert, soweit vorhanden. `WIDTH_M` enthält die eingetragene Breite oder einen abgeleiteten Richtwert. `WIDTH_SRC` kennzeichnet OSM-Breite, OSM-Fahrspuren oder eine Schätzung nach Straßenklasse. `ID` und `ORDER` sind die lokale Klassengruppe und Rangfolge für die Bearbeitung. `DTM_MIN`, `DTM_MAX`, `GRADE_PCT` und `DTM_IN` beziehen sich auf das exportierte Geländeraster mit 12 m Auflösung. Die maximalen Steigungen dienen als Prüfhinweise. Die Höhe von Brückendecks, Tunnelsohlen und Wasseroberflächen erfordert für die Modellplatzierung eine eigene Festlegung oder Messung.

## In Terrain Builder verwenden

1. Öffne das Terrain-Projekt von `berlinfull` mit dem Mapframe bei E 200 000, N 0. Das Shape-Paket fällt bereits in diesen lokalen Rahmen. Für die geografische Zuordnung gilt `E_TB = E_UTM33 − 168000` und `N_TB = N_UTM33 − 5796000`.
2. Halte `.shp`, `.shx`, `.dbf` und `.cpg` je Ebene zusammen. Importiere zunächst `roads_mitte.shp` als Shape-Ebene über **File → Import → Shapes** und behalte die vorhandenen Koordinaten bei. Die importierten Shapes verwenden die lokalen Terrain-Builder-Koordinaten. Das Manifest enthält für GIS die Rücktransformation nach EPSG:25833.
3. Bereite die P3D-Straßenteile unter `DZ\structures\roads\parts` auf dem lokalen DayZ-Workdrive gemäß der offiziellen Anleitung vor. Lege die benötigten Straßentypen und Kreuzungen im DayZ Road Tool fest und verwende die Linien als Vorlage. In dicht bebauten Straßenkreuzungen lassen sich Teile auch einzeln platzieren. Prüfe Bodenauflage und Anschlüsse in Buldozer. Verwende für die weitere Bearbeitung im gesamten Kartenrahmen `roads_surface.shp`, das den Testausschnitt bereits enthält. [DayZ Road Tool](https://community.bistudio.com/wiki/DayZ:Using_Road_Tool_in_Terrain_Builder) · [Terrain-Sample](https://github.com/BohemiaInteractive/DayZ-Samples/tree/master/Test_Terrain)
4. Nutze `roads_review` und die Gewässer-Ebenen, um Brücken, Tunnel und Gewässer abschnittsweise zu setzen. Die Shape-Ebenen bleiben Referenzen für die Lage. Für die fertige Welt muss Terrain Builder das P3D-Straßennetz, native Wassermodelle und die WRP ausgeben. [DayZ Terrain Builder und Buldozer](https://community.bistudio.com/wiki/DayZ:Buldozer_for_Terrain_Builder)

## Export reproduzieren

```bash
/usr/bin/python3 tools/dayz_terrain/native_roads/build_network.py \
  --osm RawData/berlin-261201.gpkg \
  --dtm GeneratedBerlin/DayZ-PBF/berlin-height.tif \
  --out GeneratedBerlin/NativeNetwork
```

Python benötigt GDAL/OGR mit GEOS, NumPy und Pillow. Als `--osm` funktioniert ein EPSG:25833-GeoPackage aus dem Gelände-Export oder das Berliner OSM-Extrakt als PBF. Mit OGR lassen sich Geometrie, Koordinatenrahmen und Attribute kontrollieren. Die Vorschau im DayZ Terrain Builder und der WRP-Export sind die anschließenden Prüfungen der nativen Werkzeuge.

Straßen und Gewässer stammen aus OpenStreetMap unter der ODbL 1.0. Die Geländeprüfung greift auf das bereits erzeugte Berliner Höhenraster zurück. [Berliner OSM-Extrakt](https://download.geofabrik.de/europe/germany/berlin.html) · [OpenStreetMap-Attribution](https://www.openstreetmap.org/copyright) · [Höhenquellen für Berlin](../../../Documentation~/DAYZ_BERLIN.md)
