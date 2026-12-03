# BerlinFull · Bezirke, Ortsteile und native Wege

Die Quellen decken **12 Bezirke und 97 Ortsteile** im Kartenrahmen von BerlinFull ab. Die amtlichen Polygongrenzen bleiben bei der Umwandlung erhalten. Die Bezirke erhalten stabile IDs von `01` bis `12`. Die Ortsteile behalten die vollständigen amtlichen ALKIS-Schlüssel, darunter **Wannsee** mit `110000060607` im Bezirk Steglitz-Zehlendorf. [Geoportal Berlin · Bezirke](https://daten.berlin.de/datensaetze/alkis-berlin-bezirke-wfs-ced31d7d) · [Geoportal Berlin · Ortsteile](https://gdi.berlin.de/geonetwork/srv/api/records/a9a5c3b1-6a6b-31f4-98b0-93f9149f889d)

| Ausgabe | Stand |
|---|---|
| `berlin-districts-epsg25833.geojson` und `berlin-neighborhoods-epsg25833.geojson` | Vollständige amtliche Grenzen für Missions- und GIS-Werkzeuge. |
| `Wayfinding/cfgNames.hpp` und `labels.json` | Vorhandene 34 Ortsmarken plus 97 Ortsteilnamen. Kann mit dem vorhandenen NativeBuild-Argument `--labels` übernommen werden. |
| `coverage.json` sowie komprimierte Linien- und Walddateien | Messbare Straßen-, Pfad-, Wasser- und Waldabdeckung pro Ortsteil. Für jeden Ortsteil ist ein Weg aus dem OSM-Liniennetz innerhalb der amtlichen Grenze enthalten. Die ausgewählten Wege haben an den kartierten Wasserflächen keine Durchquerung. |
| `native-connection-candidates.json` | Getrennt erfasste Brücken, Tunnel, Furten und andere Ebenen, die zwei bodennahe OSM-Komponenten verbinden. |
| `WannseeProbePlan.json` und `BerlinWannseeProbe.c` | Zehn Trockengebiets-, Ufer- und Wasserpunkte an Großem und Kleinem Wannsee für die native Prüfung. |
| `native-environment` | Ein opt-in Platzierungsdatensatz mit einem originalen DayZ-Seemodell und 16 vermessungsbasierten Höhenänderungen im Großen Wannsee. |
| `native-environment-wannsee` | Vermessener Gewässergrund, native Wasserflächen und Uferprüfungen für den Großen und Kleinen Wannsee. |
| `city-water-inventory.json` | Gewässerinventar nach Vermessungsabdeckung, Bezirk und belegtem Wasserspiegel. |
| `native-road-pilot` | Drei originale Asphaltteile auf einem geraden 36-m-Abschnitt in Mitte. |

Der geprüfte OSM-Stand vom 1. Dezember 2026 enthält **257.463 Wege** der erfassten Fußwegklassen und **3.141 Waldflächen**, die den Kartenrahmen schneiden. Eine fehlerhafte Quellfläche wird gezählt und ausgelassen. Innerhalb der amtlichen Ortsteilgrenzen ergeben sich rund **12.106 km** ebenerdige Straßenreferenzen und **185,89 km²** Wald. In Wannsee sind **12,44 km²** Waldfläche und **8.218** vorhandene Baumplatzierungen erfasst. Der 500-m-Prüfweg auf OSM-Weg `26837824` verläuft rund 492 m im Wald. Weitere Waldgebiete sind für Grunewald, Müggelheim, Frohnau, Buch und Hakenfelde einzeln ausgewiesen. [OpenStreetMap · Daten und Lizenz](https://www.openstreetmap.org/copyright)

Die Netzstatistik verwendet gemeinsame OSM-Knoten und berücksichtigt Fußgängerzugang und Straßenklassen. Brücken, Tunnel und andere Ebenen laufen zunächst getrennt, damit ein Schnittpunkt in der Kartenansicht keine Spielverbindung vortäuscht. Die größte bodennahe OSM-Komponente enthält 44 der 97 ausgewählten örtlichen Prüfwege. Straßen und Wald im brandenburgischen Teil des quadratischen Terrainrahmens sind mit dem verwendeten Berliner OSM-Auszug nur soweit abgedeckt, wie dessen Daten reichen. Native Wegfindung, Querungen und Kollisionen werden im Spiel geprüft.

## Gebäudedaten pro Bezirk

`audit_district_building_coverage.py` prüft die amtlichen Bezirksgrenzen gegen den Terrainrahmen und verschneidet sie mit den bearbeiteten LoD2-Kachelgrenzen. Der Bericht hält die ALKIS-Grundrisszählung, die räumliche Reichweite der LoD2-Quellprüfung und die des Geometrieexports fest. Eine Fläche außerhalb der Kachelgrenzen belegt keine fehlenden Gebäude. Kompilierte P3Ds, unabhängig geprüfte begehbare Gebäude und Spieltests werden durch separate Prüfnachweise belegt.

```bash
python3 tools/dayz_terrain/native_coverage/audit_district_building_coverage.py \
  --districts RawData/alkis-bezirke-epsg25833.geojson \
  --district-source-coverage district-coverage-rebased.json \
  --lod2-audit whole-city-footprint-audit/manifest.json \
  --lod2-geometry central-city-geometry/manifest.json \
  --out district-building-source-extent.json
```

Das ergänzende `audit_district_footprint_gaps.py` fragt den geprüften ALKIS-Index innerhalb der Lücken zwischen Bezirksgrenze und LoD2-Kachelgrenzen ab. Der Bericht weist die amtlichen Grundriss-IDs je Bezirk und Kachel aus. Er prüft identische IDs in den direkt benachbarten LoD2-Kacheln und führt DGM1- und bDOM-Archive für die anschließende Höhenprüfung auf.

```bash
python3 tools/dayz_terrain/native_coverage/audit_district_footprint_gaps.py \
  --districts RawData/alkis-bezirke-epsg25833.geojson \
  --lod2-audit whole-city-footprint-audit/manifest.json \
  --lod2-feed RawData/LoD2/source.atom \
  --alkis-index whole-city-alkis-index \
  --raster-source RawData/sources-dgm1-bdom.json \
  --out district-footprint-gaps.json
```

## Vermessener Wannsee-Pilot

Die Wasserfläche verwendet das vorhandene DayZ-Modell `dz\water\ponds\lake_50x50.p3d`. Das geprüfte ODOL hat die Klasse `pond`, eine horizontale Roadway-Fläche und eine sichtbare Ausdehnung von 52 m. Der Mittelpunkt liegt bei DayZ **X 7776 / Z 14196**. Die Ebene liegt bei **29,41 m NHN**, dem Mittelwasser 2011–2020 am Pfaueninsel-Pegel. Der Modellumriss liegt vollständig in der OSM-Wasserfläche und im amtlichen Tiefenband `morphologie_gewaesser_pol.40618`. Dessen untere Tiefe von 6,5 m ergibt dort eine Geländeoberfläche von **22,91 m NHN**. [Geoportal Berlin · Gewässertiefen](https://daten.berlin.de/datensaetze/morphologie-berliner-gewasser-tiefenlinienkarte-gesamtbestand-wfs-c5807b0c) · [Berlin · Wasserstände](https://www.berlin.de/sen/uvk/_assets/umwelt/wasser-und-geologie/oberflaechengewaesser/berlin_hauptwerte_wasserstaende.pdf)

Der Pilot hält die zusammengehörigen Platzierungs- und Grunddaten für einen Vergleich an einem einzelnen Punkt im offenen Wasser bereit. Nutze das Modell aus der eigenen DayZ-Installation auf dem Projektlaufwerk. Das Manifest enthält die SHA-256-Prüfsummen des Modells und der ursprünglichen ASC. `height-patches.csv` enthält nullbasierte, von Norden gezählte ASC-Zeilen und -Spalten mit alter und neuer Höhe. `objects-water.txt` ist eine Terrain-Builder-Objektliste mit absoluter Höhe. Bei Abweichungen des Grundrasters wird der vorbereitete Höhenpatch verworfen. Der native Wassercheck erwartet am Modellmittelpunkt Binnenwasser mit positiver Tiefe.

## Beide Wannsee-Ufer und stadtweites Gewässerinventar

`build_watershed.py` schneidet die amtlichen Tiefenbänder gegen die OSM-Seegrenzen und prüft den vollständigen 52-m-Umriss jeder Wasserfläche. `DataSources/berlin_water_stages.json` verbindet jedes bearbeitete Gewässer mit einem belegten Niveau. Für beide Wannsee-Seen dient das mittlere Unterhavel-Niveau von **29,41 m NHN** als repräsentativer Stand. `tiefe` ist die untere Grenze eines vermessenen Tiefenbands. Für die Höhenkorrektur wird nur dort Terrain abgesenkt, wo eine kartierte Wassertiefe den Eingriff begründet. [Geoportal Berlin · Gewässertiefen](https://daten.berlin.de/datensaetze/morphologie-berliner-gewasser-tiefenlinienkarte-gesamtbestand-wfs-c5807b0c) · [Berlin · Wasserstände 2011–2020](https://www.berlin.de/sen/uvk/_assets/umwelt/wasser-und-geologie/oberflaechengewaesser/berlin_hauptwerte_wasserstaende.pdf)

| Gewässer | Modellflächen | Abdeckung der OSM-Fläche | Ungedeckte Fläche | Ufer mehr als 12 m von einer Modellfläche entfernt |
|---|---:|---:|---:|---:|
| Großer Wannsee | 613 | 95,20 % | 68.270 m² | 2.035 m |
| Kleiner Wannsee | 79 | 70,63 % | 56.249 m² | 1.802 m |

Geometrisch liegen alle 692 Modellflächen in den kartierten und vermessenen Seen. Die 10.613 Absenkungen werden in den WRP-Terrainstand übernommen. `water-runtime-overlays.json` enthält die passenden nativen Modellpositionen für den Kartenloader. Der dafür verwendete JSON-Aufbau entspricht `ObjectSpawnerJson`. Der allgemeine DayZ-Objektspawner beschränkt direkte P3D-Pfade auf `dz/plants` und `dz/rocks`. Bei der Integration lädt der Kartenloader die zugelassene Wasserreferenz `dz\water\ponds\lake_50x50.p3d` über die Engine. Lade dieselben Wasserflächen nur einmal und verwende die zum Manifest passende WRP. [Bohemia · Object Spawner](https://community.bistudio.com/wiki/DayZ:Object_Spawner)

`WaterWalkAndSwimPlan.json` enthält Trockenstellen, erwartete tiefe Punkte und Kachelstöße. `WaterTileBoundaries.json` ergänzt Mittelpunkte und vier Randpunkte aller Flächen mit Tiefe aus Vermessung und interpoliertem Höhenraster. Die verbleibenden Ufer- und Kanallücken stehen in `water-geometry-epsg25833.geojson`. `SwimAccessCandidates.json` ordnet 29 passende Quellprofile im Großen und neun im Kleinen Wannsee nach Uferlücke und Steigung. Für einen Spieltest eignen sich der Pfad `807875923` im Großen Wannsee ab **X 7736,54 / Z 13452,35** und der Pfad `909020987` im Kleinen Wannsee ab **X 6704,71 / Z 12907,29**. Prüfe an beiden Seen zu Fuß den Übergang von trockenem Ufer zu Waten und Schwimmen sowie den Rückweg. Prüfe zusätzlich Kachelstöße und benachbarte trockene Uferflächen. Die Quellprofile sind berechnete Testpunkte.

Das stadtweite Inventar umfasst 1.774 OSM-Gewässer mit Mitgliedschaften in allen zwölf Bezirken. Die amtliche GeoPackage-Datei enthält 4.583 Tiefenflächen im Kartenrahmen. Für 125 weitere Gewässer mit positiver vermessener Tiefe wird ein eigenes belegtes Niveau benötigt. Für die übrigen 1.647 wurden in der gelieferten Vermessung keine positiven Tiefenbänder gefunden. Nur die beiden Wannsee-Seen haben bereits einen Niveaueintrag. Brandenburger Flächen am Kartenrand unterliegen weiterhin den Grenzen des Berliner OSM- und Vermessungsauszugs. [Berlin · Wasserportal](https://www.berlin.de/sen/uvk/umwelt/wasser-und-geologie/oberflaechengewaesser/wasserportal/)

## Stadtweite Ufer, Schleusen und Pegel

`plan_dem_water.py` prüft alle 1.774 OSM-Wasserflächen auf ein aus dem ursprünglichen Höhenraster ableitbares Niveau. Die Auswertung ergab 185 ausreichend ebene Flächen, 63 mit zu großer Streuung oder zu einseitiger Probenlage und 1.526 mit zu wenigen Messpunkten im Inneren. Große Flächen ab 150.000 m² werden alle 48 m mit 36 m Abstand zum Ufer geprüft. Kleinere Flächen verwenden das 12-m-Raster und 18 m Abstand. Bei tragfähigem Ergebnis sind die 10- bis 90-Prozent-Spannweite und die Unterschiede der räumlichen Teilgebiete jeweils höchstens 25 cm. Die Ausgabe behält vorhandene Pegel getrennt von geschätzten Höhen.

`build_hydrology_reaches.py` vergleicht die OSM-Flächen mit 7.801 amtlichen Geometrien in allen zwölf Bezirken und gibt die Abweichungen für jedes amtliche Polygon aus. Dazu gehören die ALKIS-Flächen für fließende und stehende Gewässer, Hafenbecken und untergeordnete Gewässer sowie die benannten Gewässer, offenen Mittellinien und Verrohrungen aus der Gewässerkarte. Zwölf amtliche Schleusen mit 12 m Sicherheitsabstand begrenzen die Verknüpfung. Bei den aktuell geprüften Quelldaten sind 57 der 293 geometrischen Kontakte erst nach einer Trennung am Bauwerk auswertbar. Die neun vereinbaren Abschnitte halten höchstens 10 cm Unterschied im vorgeschlagenen Niveau ein. Die 24 historischen WSV-Pegel werden mit Datum, Bezugshöhe, Lage und Zuordnungsstatus aufgeführt. Eine Pegelkoordinate am Ufer oder an einer Schleuse braucht für die Zuordnung eine Prüfung. [Geoportal Berlin · Gewässerkarte](https://gdi.berlin.de/services/wfs/gewaesserkarte) · [Geoportal Berlin · ALKIS](https://gdi.berlin.de/services/wfs/alkis) · [WSV · Pegelonline](https://pegelonline.wsv.de/webservice/dokuRestapi)

Für ein ausgewähltes Testgewässer erzeugt `plan_dem_water.py` auf Wunsch ein jeweils separates Paket mit einer konstanten Gewässerhöhe. Innerhalb Berlins verwendet die amtliche Maskierungsoption die Überlappung von ALKIS- und OSM-Wasserflächen. Außerhalb der amtlichen Stadtgrenze bleibt die OSM-Grenze im gleichen Projektrahmen gültig. Mehrere gewählte Gewässer mit gemeinsamen Grundflächen werden zur Trennung abgewiesen. Das Manifest kennzeichnet die Herkunft der Wasserhöhe. `bed-provenance.csv` benennt für jede Absenkung eine vermessene Tiefe oder das im Spiel geradlinig angelegte Uferprofil. Bei fehlender Vermessung beginnt dieses Profil 12 m vom Ufer und wächst mit einer Neigung von 7 Prozent bis 3 m Tiefe. Nullwerte einer Vermessung bleiben erhalten. Die Konfiguration `berlin_water_reach_gauges.json` enthält zusätzlich die geprüfte Tegelort-Referenz und den begrenzten Spree-Abschnitt im Unterwasser von Mühlendamm. Sie wird ausdrücklich ausgewählt.

Native Tests des Stock-Seemodells haben die Wassererkennung bei 52, 26, 13 und 6,5 m Modellbreite gezeigt. Das Werkzeug bevorzugt die größeren Flächen und ergänzt kleinere Geometrie in übrigen Ufer- und Randbereichen. Je Grundpunkt bleiben alle angrenzenden 12-m-Zellen vollständig in der Wasserfläche. Fahrzeuge, Uferbauwerke und trockenes Terrain bleiben an den Geländepunkten außerhalb dieser Maske unangetastet. Für enge Abschnitte können kleinere Oberflächen ein vermessenes oder eigens modelliertes Gewässerbett benötigen. Ein unpassendes Raster oder eine zu hohe Uferkante führt zu dokumentierten Lücken. Das Stücklimit verhindert ein ungewollt großes Einzelpaket. Native Laufzeitlast und Durchgängigkeit sind für jeden geplanten Abschnitt im Spiel zu prüfen.

Die Uferplanung prüft bis zu 2.048 Rasterpunkte pro Stapel. Ein feiner Rasterpunkt wird vor der Geometrieprüfung ausgelassen, wenn eine größere Fläche alle seine Modellpositionen einschließlich der zulässigen Versätze abdeckt. Für verbleibende Punkte werden Ufergrenze, Bodenhöhe und Überdeckung exakt geprüft. `exposedFootprintsWithoutSafeBedEdits` zählt die dabei noch betrachteten Flächen ohne sichere Absenkung. In zwei synthetischen Testgewässern mit Inseln, vermessenen Tiefen und erhöhtem Gelände sank die reine Paketerzeugung von 3,04 auf 0,37 Sekunden und von 30,84 auf 3,68 Sekunden. Die erzeugten Höhen-, Herkunfts-, Modell- und Geometriedateien waren in beiden Läufen bytegleich. Die kleine Vergleichsprüfung lässt sich mit `python3 tools/dayz_terrain/native_coverage/test_water_planning.py` wiederholen.

`build_water_activation_index.py` zählt in jeder amtlichen offenen Fläche und in jeder amtlich maskierten OSM-Fläche exakt die Rasterpunkte, deren angrenzende Zellen vollständig im Wasser liegen. Die Liste `firstBatchBodyIds` enthält Flächen mit einer möglichen Höhe und sicherer geometrischer Unterlage. Sie bleibt eine Eingabe für den Tiefen- und Modelleignungstest. Die übrigen Einträge benennen die fehlende 12-m-Unterlage, eine noch fehlende Wasserhöhe, einen Schleusenabschnitt oder gemeinsam genutzten Grund. Für amtlich erfasste, aber in OSM ohne passende Fläche vorliegende Gewässer benennt das Inventar den ursprünglichen ALKIS-Umriss und seinen Bezirk für die weitere Zuordnung.

Der stadtweite Index hält 171 vorbereitbare OSM-Gewässer mit Anwesenheit in allen zwölf Bezirken fest. Bei 225 weiteren Flächen ist das Raster geometrisch geeignet und eine lokale Höhe fehlt. Die Prüfung meldet 13 Fälle für eine Schleusentrennung, fünf mit gemeinsamem Gewässergrund und 1.360 mit zu geringer Rasterunterstützung. Die 6.575 amtlichen offenen Umrisse werden separat gezählt. Dabei haben 297 mindestens einen sicheren Rasterpunkt und ein eindeutiges mögliches Niveau auf mindestens 95 Prozent des Umrisses. Diese Mengen beschreiben Quelldaten, die in überlappenden amtlichen Ebenen vorkommen können.

Die Quelle allein kann bei schmalen Flächen keine durchgehende Schwimmtiefe erweisen. Die Engine hat bei `river_24_24.p3d` und `stream_14_24.p3d` native Süßwasseroberflächen und einen kurzen überlappenden Stoß bestätigt. Ein späterer Einbau dieser Modelle erfordert die genaue Ausrichtung und die modellspezifische Höhenkorrektur, einen belegten Gewässergrund und einen trockenen Randtest. Diese Modelle stehen in der Stock-Installation zur Verfügung.

In der kombinierten Dedicated-Server-Probe hat DayZ alle 4.308 vorgesehenen Oberflächen geladen. 4.290 Mittelpunkte waren nass, 3.316 erreichten die Schwimmtiefe. Der gemessene Prüfpunkt lag im Krossinsee bei 2,83 m, im Neuen See bei 1,42 m, in der Spree bei 1,70 m und im Tegeler See bei 15,40 m Wassertiefe. Die angepassten Abschnitte enden an den im GIS dokumentierten Grenzen. Die nassen Mittelpunkte ersetzen eine abschnittsweise Prüfung der Uferwege, der Kachelstöße und der Durchgängigkeit für Spieler.

## Nativer Straßen-Pilot

Der Straßenexport passt drei originale `asf3_12.p3d`-Segmente mit Roadway-LOD an einen geraden OSM-Asphaltabschnitt an. Der Verlauf wird gegen die Quelllinie und die Höhe gegen das unveränderte Berlin-Raster geprüft. Die Bohemia-Werkzeuge unterstützen das Platzieren solcher Straßenteile als reguläre WRP-Objekte. Im fertigen Build müssen Richtung, Stöße, Geländeauflage, Kollisionsoberfläche und die Anschlüsse geprüft werden. Der Straßennetzexport enthält bereits getrennte Referenzen für unterschiedliche Ebenen und Wasserquerungen. [Bohemia · DayZ Road Tool](https://community.bistudio.com/wiki/DayZ:Using_Road_Tool_in_Terrain_Builder)

## Erneut bauen

Benötigt werden Python 3, Shapely 2.1 oder neuer, NumPy, PyShp 3, PyProj und PyOsmium. Die WFS-Dateien für die beiden ALKIS-Grenzebenen werden mit dem Ausgabeformat `application/json` und `srsName=urn:ogc:def:crs:EPSG::25833` abgerufen. Die Terrain-Builder- und NativeNetwork-Quelldateien stammen aus dem Berlin-Komplettpaket. Der OSM-Snapshot ist im Terrain-Manifest mit Prüfsumme gespeichert. [Geofabrik · Berliner Snapshot](https://download.geofabrik.de/europe/germany/berlin/berlin-261201.osm.pbf)

```bash
tool=tools/dayz_terrain/native_coverage
package=/pfad/zum/entpackten/Berlin-DayZ-Komplettpaket
out=GeneratedBerlin/NativeCoverage

python3 "$tool/build_boundaries.py" \
  --districts RawData/alkis-bezirke-epsg25833.geojson \
  --neighborhoods RawData/alkis-ortsteile-epsg25833.geojson \
  --base-labels "$package/Wayfinding" --out "$out/boundaries"

python3 "$tool/build_coverage.py" \
  --districts "$out/boundaries/berlin-districts-epsg25833.geojson" \
  --neighborhoods "$out/boundaries/berlin-neighborhoods-epsg25833.geojson" \
  --network "$package/NativeNetwork" --pilot "$package/Pilot" \
  --osm RawData/berlin-261201.osm.pbf --out "$out/coverage"

python3 "$tool/build_connections.py" \
  --coverage "$out/coverage/coverage.json" --osm RawData/berlin-261201.osm.pbf \
  --out "$out/coverage/native-connection-candidates.json"

python3 "$tool/build_wannsee_probes.py" \
  --neighborhoods "$out/boundaries/berlin-neighborhoods-epsg25833.geojson" \
  --network "$package/NativeNetwork" --out "$out/wannsee-probe"

python3 "$tool/build_wannsee_water.py" \
  --network "$package/NativeNetwork" --heightmap "$package/TerrainBuilder/heightmap.asc" \
  --depth RawData/wannsee-bathymetry-pol-epsg25833.geojson \
  --stock-model /pfad/zum/localen/P/DZ/water/ponds/lake_50x50.p3d \
  --out "$out/native-environment"

python3 "$tool/build_road_pilot.py" \
  --network "$package/NativeNetwork" --heightmap "$package/TerrainBuilder/heightmap.asc" \
  --stock-model /pfad/zum/localen/P/DZ/structures/roads/parts/asf3_12.p3d \
  --out "$out/native-road-pilot"
```

Für eine wiederholbare Übernahme weiterer Gewässer exportiere die gesamte Tiefenebene als projiziertes GeoPackage. Prüfe die Zeilenzahl gegen die separate WFS-Abfrage mit `resultType=hits`. Ein vollständiges lokales GeoPackage kann direkt an `build_watershed.py` übergeben werden. Für den geprüften Wannsee-Build diente der kleinere räumlich zugeschnittene GeoJSON-Abruf als Quelle. `heightmap` zeigt in allen Schritten auf die unveränderte ASC.

```bash
curl --fail --get 'https://gdi.berlin.de/services/wfs/morphologie_gewaesser' \
  --data-urlencode 'service=WFS' --data-urlencode 'version=2.0.0' \
  --data-urlencode 'request=GetFeature' \
  --data-urlencode 'typeNames=morphologie_gewaesser:morphologie_gewaesser_pol' \
  --data-urlencode 'srsName=urn:ogc:def:crs:EPSG::25833' \
  --data-urlencode 'outputFormat=geopackage' \
  --data-urlencode 'bbox=368000,5796000,417152,5845152,urn:ogc:def:crs:EPSG::25833' \
  --output RawData/berlin-bathymetry-epsg25833.gpkg

heightmap="$package/TerrainBuilder/heightmap.asc"
depth=RawData/wannsee-bathymetry-pol-epsg25833.geojson
waters="$out/native-environment-wannsee"
python3 "$tool/build_watershed.py" --basin wannsee \
  --network "$package/NativeNetwork" --heightmap "$heightmap" --depth "$depth" \
  --stock-model /pfad/zum/lokalen/P/DZ/water/ponds/lake_50x50.p3d \
  --shore-probes "$out/wannsee-probe/WannseeProbePlan.json" --out "$waters"
python3 "$tool/check_water_boundaries.py" --package "$waters" \
  --heightmap "$heightmap" --depth "$depth" --out "$waters/WaterTileBoundaries.json"
python3 "$tool/find_shore_entries.py" --package "$waters" \
  --heightmap "$heightmap" --depth "$depth" --footpaths "$out/coverage/footpaths-epsg25833.geojsonl.gz" \
  --out "$waters/SwimAccessCandidates.json"
python3 "$tool/build_water_inventory.py" --network "$package/NativeNetwork" \
  --depth RawData/berlin-bathymetry-epsg25833.gpkg \
  --districts "$out/boundaries/berlin-districts-epsg25833.geojson" --out "$out/city-water-inventory.json"
```

Mit dem amtlichen Tiefeninventar und den projizierten Einzelexporten der Berliner Gewässerkarte stehen zwei getrennte Schritte für die Detailplanung bereit. `hydrology` zeigt auf das Verzeichnis mit den amtlichen Dateien, die `build_hydrology_reaches.py` unter `LAYERS` aufzählt. Durch ein eigenes Ausgabeverzeichnis pro Aufruf bleiben die geprüften Pakete reproduzierbar.

```bash
hydrology=RawData/official-hydrology
districts="$out/boundaries/berlin-districts-epsg25833.geojson"
depth=RawData/berlin-bathymetry-epsg25833.gpkg
python3 "$tool/plan_dem_water.py" --network "$package/NativeNetwork" \
  --heightmap "$heightmap" --inventory "$out/city-water-inventory.json" --out "$out/stages"
python3 "$tool/build_hydrology_reaches.py" --network "$package/NativeNetwork" \
  --dem "$out/stages/dem-water-candidates.json" --districts "$districts" --official "$hydrology" \
  --gauges "$hydrology/wsv-historic-mean-stage.json" --out "$out/hydrology"
python3 "$tool/build_water_activation_index.py" --network "$package/NativeNetwork" \
  --dem "$out/stages/dem-water-candidates.json" --districts "$districts" --official "$hydrology" \
  --reach-report "$out/hydrology/berlin-water-reaches.json" \
  --normalized-hydrology "$out/hydrology/berlin-official-hydrology-epsg25833.geojson" --out "$out/activation"
python3 "$tool/plan_dem_water.py" --network "$package/NativeNetwork" \
  --heightmap "$heightmap" --inventory "$out/city-water-inventory.json" --depth "$depth" \
  --districts "$districts" --official "$hydrology" \
  --stock-model /pfad/zum/lokalen/P/DZ/water/ponds/lake_50x50.p3d \
  --fixed-stages DataSources/berlin_water_reach_gauges.json \
  --water-id 6306415 --water-id 451908 --out "$out/gauge-pilots"
```

Zu jedem Terrainstand gehören zum gleichen WRP passende Roadway-, Wasser-, Loot- und KI-Prüfungen. Nach Änderungen an Straßen, Gewässerboden, Brücken, Wäldern oder Gebäuden werden der Central-Economy-Export und das Navmesh für den aktualisierten Terrain-Build neu erzeugt. [Bohemia · Navmesh](https://community.bistudio.com/wiki/DayZ:Generating_navigation_mesh) · [Bohemia · Central Economy](https://community.bistudio.com/wiki/DayZ:Central_Economy_setup_for_custom_terrains)

Die OSM-Ableitungen tragen die ODbL 1.0. Öffentliche Builds bieten die jeweils verwendeten Ableitungen oder ihre maschinenlesbare Herstellung sowie sichtbare Quellenangaben an. Amtliche ALKIS- und Tiefendaten stammen vom Geoportal Berlin unter dl-de/zero-2-0. Die Standardmodelle werden im Terrain nur referenziert. [OSM und Lizenz](https://www.openstreetmap.org/copyright) · [Datenlizenz Deutschland – Zero](https://www.govdata.de/dl-de/zero-2-0)
