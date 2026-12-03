# Amtliche Referenz für das Jagdschloss Grunewald

Das Hauptgebäude ist im Berliner LoD2 als `DEBE06YYA00008Hb` erfasst. Der ungefähre Standort 13,2614° Ost / 52,4673° Nord liegt bei E 381895,609 m / N 5814435,895 m innerhalb dieses Gebäudegrundrisses. Der nächste andere Grundriss liegt 20,579 m vom Standortpunkt entfernt. Die sieben LoD2-Gebäudeteile entsprechen in der Draufsicht dem Haupttrakt mit seitlichen Bauten und niedrigerem Vorbau. Der Denkmaleintrag erfasst die gesamte Anlage am Hüttenweg 100. [Landesdenkmalamt Berlin, 09075448](https://denkmaldatenbank.berlin.de/daobj.php?obj_dok_nr=09075448)

[`reference.json`](reference.json) enthält unveränderte Koordinaten von 7 Boden-, 55 Wand- und 15 Dachpolygonen einschließlich der amtlichen Polygon-IDs. Die horizontale Referenz ist EPSG:25833, die Höhen sind in m NHN im DHHN2016. Der Geländeausschnitt ist ein separates DGM1-Raster mit 76 × 51 originalen Rasterwerten, 1 m Rasterweite und Höhen von 32,01 bis 37,76 m NHN. Die Werte laufen innerhalb einer Zeile von West nach Ost und von Zeile zu Zeile nach Norden. Der erste Zellmittelpunkt liegt bei E 381868,5 m / N 5814417,5 m. Die JSON-Datei dokumentiert ZIP-Prüfsumme, Archivmitglied, Herkunft und Lizenz beider amtlicher Quellen. [LoD2](https://gdi.berlin.de/data/a_lod2/atom/0.atom) · [DGM1](https://gdi.berlin.de/data/dgm1/atom/0.atom)

[`control-candidates.csv`](control-candidates.csv) enthält sieben Modellpunkte mit potenziell wiedererkennbaren Dachmerkmalen. Hauptfirstenden R01 und R02 liegen im amtlichen Modell 17,865 m auseinander. R04 am niedrigeren Dach und R05 am westlichen Nebendach ergänzen Höhe und Breite. R03, R06 und R07 sind als mögliche Prüfpunkte nach der Ausrichtung zurückgelegt. Bild- und COLMAP-Zuordnungen werden erst gesetzt, wenn dieselbe Ecke im Material eindeutig erkennbar ist. LoD2 vereinfacht Dach- und Fassadendetails. Das DGM1 liefert Geländehöhen für eine getrennte Kontrolle im Hofbereich.

Für den Kartenrahmen von BerlinFull entsprechen E 368000 m / N 5796000 m der südwestlichen Ecke. Der Höhenwert bleibt in m NHN.

## Reproduzieren

Der Befehl benötigt Python, pyproj und Shapely sowie die verifizierten LoD2- und DGM1-Inventare der lokalen Rust-Downloads.

```bash
python3 tools/dayz_terrain/photoreal/build_grunewald_controls.py \
  --lod2-manifest "$LOD2_SOURCE_MANIFEST" \
  --dgm1-manifest "$DGM1_SOURCE_MANIFEST" \
  --out /path/to/new/JagdschlossReference
```
