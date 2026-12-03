# Spree-Pilot am Monbijoupark

Der Pilot deckt 292,43 m der Spree in Berlin-Mitte ab. Die OSM-Wasserfläche ist an den zwölf Stationen quer zur Achse 36,76–41,56 m breit. Die Uferreferenz, Pegelhöhe und Prüfkoordinaten sind für die Platzierung in Terrain Builder vorbereitet. [OpenStreetMap · Spree-Achse](https://www.openstreetmap.org/way/159534658) · [OSM-Datenlizenz](https://www.openstreetmap.org/copyright)

| Datei | Verwendung |
|---|---|
| `terrain_builder/spree_axis.shp` | Verlauf der Spree in lokalen Terrain-Builder-Koordinaten. |
| `terrain_builder/spree_area.shp` | OSM-Wasserfläche am ausgewählten Abschnitt. |
| `terrain_builder/spree_sections.shp` | Drei Querprofile mit den Ufer- und Trockenpunkten. |
| `terrain_builder/spree_checkpoints.shp` | 21 Prüfpositionen für Wasser, Übergang und Umland. |
| `stations.csv` | Achspunkte, Lauflänge, Richtung im Uhrzeigersinn ab Norden, OSM-Breite und abgetastete DGM-Höhen. Die Richtung beschreibt die Achse, der Modell-Yaw hängt von der jeweiligen P3D-Ausrichtung ab. |
| `checkpoints.csv` | Prüfpositionen in EPSG:25833, Terrain Builder und DayZ sowie DGM-Abtastung. |
| `BerlinWaterProbe.c` | Optionale DayZDiag-Abfrage für eine separate Kopie der Mission. |
| `spree-manifest.json` | Datenquellen, Bezugssysteme und Stand der nativen Prüfung. |

## Wasserstand und Flussbett

Als feste Entwurfsreferenz dient der Mittelwasserstand am Unterpegel **Berlin-Mühlendamm UP 582730** für den angegebenen Zeitraum 2010–2020. Der dort gelistete Pegelnullpunkt von 28,001 m NHN plus 279 cm Mittelwasser ergibt rund **30,79 m NHN**. Der Pegel liegt in derselben Stauhaltung wie der Pilot. Der Wert dient als Ausgangshöhe für die Modellierung und ist keine Messung im Pilotabschnitt. Der Oberpegel liegt auf der anderen Seite der Schleuse. [WSV · Unterpegel Mühlendamm](https://www.pegelonline.wsv.de/webservices/rest-api/v2/stations/09e15cf6-f155-4b76-b92f-6c260839121c.json?includeTimeseries=true&includeCharacteristicValues=true) · [WSV · Datennutzung](https://pegelonline.wsv.de/webservice/ueberblick)

Das 1-m-DGM im Höhenbezug DHHN2016 liefert an allen zwölf Punkten entlang der Achse 30,75 m NHN. Diese Rasterwerte liefern keine Sohlhöhe. Das Berliner WFS für Gewässertiefen hat im 2-km-Pilotausschnitt keine erfassten Tiefenlinien oder -flächen. Die WSV-Schifffahrtskarte führt für den Spreeabschnitt eine Tiefenklasse bis 2 m mit dem Merkmal „maintained depth“. Daraus lässt sich keine lokale Sohle ableiten. Für das Spiel muss die Sohle separat modelliert und die resultierende Tiefe in DayZDiag am fertigen Terrain gemessen werden. [LGB · Geländemodell](https://geobasis-bb.de/lgb/de/geodaten/3d-produkte/gelaendemodell/) · [Berlin · Gewässertiefen](https://daten.berlin.de/datensaetze/morphologie-berliner-gewasser-tiefenlinienkarte-gesamtbestand-wfs-c5807b0c) · [WSV · Inland-ENC Spree-Oder-Wasserstraße](https://www.elwis.de/DE/Service/Inland-ENC-der-WSV/Spree-Oder-Wasserstrasse.pdf?__blob=publicationFile&v=10)

In der WSV-Karte liegt der OSM-Achspunkt MB06 auf einem Pfeiler der Eisenbahnbrücke Museumsinsel. Die Achse bleibt als OSM-Referenz erhalten. Der Wasserprüfpunkt `MB06_center` liegt 5 m weiter östlich im kartierten Wasser, bei Terrain Builder E 223241,130 / N 24293,819. [WSV · Kartenzelle 1W7SO010.000](https://www.elwis.de/DE/dynamisch/IENC/Download?file=WW96_2025-09-01_1_129)

## Terrain Builder

1. Importiere die Shape-Ebenen mit ihren Begleitdateien über **File → Import → Shapes**. Sie sind bereits im Kartenrahmen von `berlinfull`. Für den Abgleich gelten `E_TB = E_UTM33 − 168000`, `N_TB = N_UTM33 − 5796000` und `x_DayZ = E_TB − 200000`, `z_DayZ = N_TB`. [Straßen- und Gewässerimport](../native_roads/README.md)
2. Prüfe auf dem DayZ-Workdrive native Binnenwassermodelle mit Buldozer. Bohemias Beispieldatei `water.tml` führt Flussteile wie `dz\water\streams\river_24_24.p3d` und `river_24_24_l10.p3d` sowie Teich- und Seeflächen unter `dz\water\ponds`. Die offizielle Beispielwelt Utes referenziert `dz\water\ponds\moss\pond_50x50_moss.p3d` direkt im WRP. Kontrolliere bei den Modellen den Versatz zwischen Ursprung und Wasserfläche, die nutzbare Breite und den Übergang zwischen benachbarten Flächen. Verwende Maße aus der Vorschau. Wenn einzelne Flussteile den 37–42 m breiten Querschnitt nicht abdecken, prüfe passende breitere Wasserflächen oder einen eigenen Wasserbaustein. [Bohemia · Wasser-Template-Bibliothek](https://github.com/BohemiaInteractive/DayZ-Samples/blob/da5e5437c9502620d9853fb6eed14701135ab2ea/Test_Terrain/source/TemplateLibs/water.tml) · [Bohemia · Utes-WRP](https://github.com/BohemiaInteractive/DayZ-Samples/blob/da5e5437c9502620d9853fb6eed14701135ab2ea/Test_Terrain/world/utes.wrp) · [Reclaimer · Binnengewässer](https://reclaimertools.com/guide/#7-5-streams-and-rivers)
3. Lege die Sohle im Bereich des Gewässerpolygons unter die Sollhöhe und kontrolliere das Ufer im 12-m-Raster. Berücksichtige vorhandene Kaimauern und Querungen. Richte das Wasser horizontal in der gewählten Referenzhöhe aus. Ermittle die Objektposition aus dieser Höhe abzüglich des im Modell gemessenen vertikalen Offsets der Wasserfläche. Prüfe Stoßkanten, Wasserbereiche bis zum Ufer, trockene Wege und mindestens einen erreichbaren Ein- und Ausstieg. Exportiere danach das WRP und baue das Addon mit DayZ Tools. [Bohemia · Buldozer](https://community.bistudio.com/wiki/DayZ:Buldozer_for_Terrain_Builder) · [Nativer Berlin-Build](../native_build/README.md)

## DayZDiag-Probe

Kopiere den Inhalt von `BerlinWaterProbe.c` einmalig oberhalb von `void main()` in die `init.c` einer separaten BerlinFull-Testmission. Rufe am Ende des vorhandenen `main()` die Funktion `BerlinWaterProbe_Run();` auf. Die Abfrage macht keine Änderungen an der Welt. Suche im Script-Log nach `[BerlinWater]`. In den neun Wasserpunkten erwartet der Test Binnenwasser, an den sechs Trockenpunkten keine Wassermarkierung. Die sechs Uferpunkte dienen zur manuellen Kontrolle. Gehe die drei Querprofile im Spiel ab und prüfe Gehen, Schwimmen, Rückkehr ans Ufer und Durchschwimmen der Modellstöße. Die geloggte Tiefe 5 cm über dem Gelände ist ein Motorwert für diese Prüfung. Für diese Geodaten liegen noch keine DayZDiag-Messwerte vor. [Bohemia · DayZDiag](https://community.bistudio.com/wiki/DayZ:Diag_Menu) · [Bohemia · Terrain-API](https://github.com/BohemiaInteractive/DayZ-Script-Diff/blob/main/scripts/3_game/global/game.c)

## Erneut exportieren

```bash
/usr/bin/python3 tools/dayz_terrain/native_water/build_pilot.py \
  --network GeneratedBerlin/NativeNetwork \
  --dgm GeneratedBerlin/DayZ-Photoreal/pilot-dgm.tif \
  --out GeneratedBerlin/NativeWater/Spree-Monbijou
```

Wasserfläche und Achse © OpenStreetMap contributors, ODbL 1.0. Höhendaten © GeoBasis-DE/LGB, dl-de/by-2-0, und © Geoportal Berlin, dl-de/zero-2-0. Kartenabgleich auf Grundlage von WSV/ELWIS. Die Prüfpositionen sind für DayZ abgeleitet. [Geofabrik · Berliner Extrakt](https://download.geofabrik.de/europe/germany/berlin.html) · [Höhenquellen für Berlin](../../../Documentation~/DAYZ_BERLIN.md) · [GeoNutzV](https://www.gesetze-im-internet.de/geonutzv/__3.html)

## Quellen für die Wannsee-Erweiterung

`stage_wannsee_surfaces.rs` übernimmt die geprüften Quellen aus `plan_wannsee_static_extension.py` für die editierbare Havel-26-Welt. Der Helfer bindet das Ergebnis an die Prüfsumme der Ziel-WRP und an die Übereinstimmung von Gelände und Materialien mit dem bisherigen Havel-25-Wassertest. Er schreibt `candidate-placements.tsv` und `surface-manifest.json` in einen neuen Ordner. Der Exporter `export_surface_mlod.rs` liest denselben Ordner für die Uferflächen und prüft die editierbaren P3D-Dateien beim Rücklesen.

```bash
stage_wannsee_surfaces "$VERIFIED_PREVIEW" "$HAVEL26_WRP" \
  "$SIGNED_PILOT_AUDIT" "$SURFACE_SOURCE"
export_surface_mlod "$SURFACE_SOURCE" "$EDITABLE_MODELS"
```

Der Havel-26-Quelltest ergab 24 Platzierungen für DayZ-Wasserobjekte und 13 editierbare Ufermodelle mit 147 Dreiecken. Die zusätzlich abgedeckten 42.331 m² liegen innerhalb der amtlichen Wasserflächen und der Tiefenklassen mit positiver Untergrenze. Der geprüfte Pilot blieb ohne Flächenüberlappung erhalten.

`audit_wannsee_candidate.py` vergleicht dieselbe Erweiterung mit den exakten 12-m-Geländedreiecken der gepinnten Havel-26-WRP. Geprüft werden beide Modellgruppen und jede einzelne Platzierung. Im Havel-26-Beleg haben von 42.331 m² geplanter Fläche rund 42.152 m² eine positive Wassersäule. Rund 38.606 m² erreichen mindestens 1,50 m Abstand zum Terrain. Diese Höhenprüfung liefert die Grundlage für die anschließenden Schwimm- und Ufertests in DayZ.

```bash
python3 tools/dayz_terrain/native_water/audit_wannsee_candidate.py \
  "$HAVEL26_WRP" "$SURFACE_SOURCE/surface-manifest.json" "$NEW_DEPTH_PROOF"
```

## Native Wannsee-Kartenkopie vorbereiten

Der Modell-Stager kopiert die drei im MLOD genannten Originalressourcen aus der lokalen DayZ-Arbeitskopie. Dazu gehören die Normalmap aus `dz.pbo`, die Roadway-Textur aus `surfaces.pbo` und das Material aus `water.pbo`. Die Ressourcen werden als Compiler-Eingaben gehasht. Die kompilierten Wassermodelle referenzieren weiterhin die Originalpfade.

```bash
native=tools/dayz_terrain/native_build
water=tools/dayz_terrain/native_water
python3 "$native/stage_water_group.py" "$SURFACE_SOURCE/surface-manifest.json" \
  "$EDITABLE_MODELS" "$STOCK_WORKDRIVE" "$COMPILER_SEED" "$WATER_BUILD" --reflink
bash "$native/binarize-linux.sh" --water-group "$WATER_BUILD" wannsee_adjacent
verify_water_odol "$WATER_BUILD" > "$NATIVE_WATER_PROOF"
python3 "$water/compose_wannsee_candidate.py" "$HAVEL26_WRP" \
  "$SURFACE_SOURCE/surface-manifest.json" "$NEW_DEPTH_PROOF" "$NATIVE_WATER_PROOF" \
  "$WATER_BUILD/output" "$STOCK_POND" "$CITY_IMPORTER" "$NEW_WORLD"
```

Der native Prüflauf bestätigte alle 13 Ufermodelle mit zusammen 147 gerichteten Roadway-Dreiecken sowie die Klasse `pond`, vier Memory-Punkte pro Modell und die Originalmaterialien. Die neue editierbare WRP enthält 37 zusätzliche Wasserobjekte. Terrain, Materialien und alle 300.829 vorhandenen Objekte der Ausgangs-WRP sind bytegleich erhalten. Die Binarisierung der neuen Welt und der Spieltest prüfen anschließend Wasserwirkung, Schwimmen und Uferübergänge.
