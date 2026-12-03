# Straßen und Gewässer für Berlin in DayZ

Der Export legt die realen Berliner Straßenmittelachsen und Gewässer in den Koordinatenrahmen von `berlinfull`. Die Dateien sind Planungs- und Importquellen für Terrain Builder. Beim Anlegen der Straßen anhand dieser Achsen verbindet das native DayZ Road Tool P3D-Straßenteile im Terrain-Projekt. Deren Anschlussstellen, Kurven und Kreuzungen stammen aus den jeweiligen P3D-Modellen. [Bohemia Interactive · DayZ Road Tool](https://community.bistudio.com/wiki/DayZ:Using_Road_Tool_in_Terrain_Builder)

## Vermessene Straßenflächen als DayZ-Modelle

`prepare_street_surfaces.py` schneidet Fahrbahnen, Radwege und Gehwege aus den amtlichen Flächen der Berliner Straßenbefahrung aus. Es zieht Wasser- und Brückenflächen ab und folgt den Dreiecken der vorbereiteten WRP. Die Oberfläche liegt 4,5 cm über diesem Terrain. Die exportierten Flächen bestehen aus 96-m-Kacheln mit absoluten Positionen. `export_road_mlod.rs` liest diese Kacheln und erstellt pro Straßenart und Kachel ein eigenes MLOD.

Die Vorlage ist das lokale DayZ-Straßenstück `asf3_6.p3d`. Es speichert `class=road` und `map=road` in Bild- und Geometry-LOD. Der Export übernimmt das leere Geometry-LOD und verwendet die DayZ-Textur `concrete_ext.paa` im Roadway-LOD. Fahrbahn, Radweg und Gehweg sind im Bild-LOD durch eigene prozedurale Farben erkennbar. Die zugeschnittenen Straßenkacheln erhalten absolute WRP-Positionen.

Baue den Exporter mit der vorhandenen Rust-Toolchain und den Projektbibliotheken. `native_deps` ist das Dependency-Verzeichnis desselben Toolchain-Builds. Die Variablen mit Suffix `_rlib` zeigen auf die zugehörigen Bibliotheksdateien.

```bash
rustc --edition 2021 -C opt-level=1 -L dependency="$native_deps" \
  --extern dayzmake_core="$dayzmake_core_rlib" --extern anyhow="$anyhow_rlib" \
  --extern serde="$serde_rlib" --extern serde_json="$serde_json_rlib" --extern sha2="$sha2_rlib" \
  tools/dayz_terrain/native_roads/export_road_mlod.rs -o /tmp/export_road_mlod
/tmp/export_road_mlod /data/Berlin/street-surface-meshes.json /data/Berlin/street-mlod
```

`models/` enthält die neu geschriebenen und erneut gelesenen Modelle. `placements.tsv` liefert die absoluten Positionen unter `riffy/berlinfull/models/streets/`. Das Manifest bindet die Quell-WRP und die Meshdatei per SHA-256 und dokumentiert Fläche, Koordinatenrundung und Modell-Hash pro Kachel. Fehler bei Position, Flächenmessung, Dreieckswindung oder der Wiederleseprüfung verhindern das Anlegen des Zielordners.

Im Potsdamer Prüfgebiet wurden 92 Modelle mit 10.345 Dreiecken geschrieben und vollständig erneut gelesen. Davon sind 37 für Fahrbahnen, 17 für Radwege und 38 für Gehwege. Die größte Abweichung durch die Umwandlung in native Weltkoordinaten beträgt 0,98 mm pro Achse. Die maximale Flächendifferenz einer Kachel nach der Rundung beträgt 0,000089 m². Die SHA-256 des Modellmanifests lautet `c82a7811f8bd904a8c4a60382dd6912906fe7cf31a6d4738beaa835fb21664df`.

### Kompilierte Straßenmodelle kontrollieren

`verify_road_odol.rs` liest den erfolgreichen Windows- und Proton-Status und gleicht die Modelle erneut mit den SHA-256-Listen aus dem Compilerverzeichnis ab. Es prüft die Klasse `road`, den unveränderten Modellmittelpunkt, leeres Geometry und den Betonbelag im Roadway. Die sichtbaren Flächen und das Roadway stimmen einschließlich der gerichteten Eckreihenfolge und des Texturpfads mit dem MLOD überein. Verglichen werden die exakten lokalen Koordinaten. Unterschiedliche Vertex-Indizes, zyklische Eckreihenfolgen und die bekannte Umkehr der Eckreihenfolge durch Binarize werden berücksichtigt.

Der Prüfer benötigt zusätzlich zu den Toolchain-Abhängigkeiten des Exporters `forest_core` und `dz_core` aus dem nativen Berliner Modell- und WRP-Toolchain-Build. `forest_deps` ist dessen Dependency-Verzeichnis.

```bash
rustc --edition 2021 -C opt-level=1 -L dependency="$native_deps" -L dependency="$forest_deps" \
  --extern dayzmake_core="$dayzmake_core_rlib" --extern anyhow="$anyhow_rlib" \
  --extern forest_core="$forest_core_rlib" --extern dz_core="$dz_core_rlib" \
  --extern serde_json="$serde_json_rlib" --extern sha2="$sha2_rlib" \
  tools/dayz_terrain/native_roads/verify_road_odol.rs -o /tmp/verify_road_odol
/tmp/verify_road_odol /data/Berlin/street-mlod /data/Berlin/street-binarize > /data/Berlin/street-proof.json
```

Im Potsdamer Prüfgebiet meldeten der Windows-Compiler und Proton jeweils Status 0. Die 92 nativen Modelle haben alle einen festen Modellmittelpunkt und ein leeres Geometry-LOD. Insgesamt stimmen 10.345 sichtbare und 10.345 begehbare Flächen exakt mit den MLODs überein. Der Prüfbericht hat die SHA-256 `114e35855a8d8938bea466f5629258cdeb7199fa32405cabb64e181d2df54106`.

Für einen abgeschlossenen Straßen-Compilerlauf mit Proton-Status `247` verwende ausdrücklich `verify_road_odol --recover-proton-exit "$BUILD/src" "$BUILD"`. Der Prüfer verlangt den bestätigten Windows-Status 0, genau eine separate `binarize-native.*`-Statusdatei mit Windows-Exitcode 0 und das im Compiler-Eingangsledger verankerte Quellmanifest. Er prüft sämtliche Ausgabedateien, Prüfsummen und Modellflächen wie im normalen Lauf. Der resultierende Nachweis enthält den tatsächlichen Proton-Status und die Prüfsummen der Statusdateien. Ohne das Flag bleiben beide Statuscodes 0 erforderlich.

Zum Spieltest gehören die Einordnung der Straßenmodelle in den zur WRP passenden Paketkatalog und der Abgleich der befahrbaren Flächen im Spiel. Prüfe dabei die Kachelstöße, den Übergang auf die Potsdamer Brücke und Straßen am Wasser.

## Klassische Straßenachsen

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

## Zusammenhängende Strecken vorbereiten

`build_connected_route.py` liest die für die Bezirksabdeckung verwendete OSM-Datei. Der Graph verbindet Straßen über gemeinsame Original-Knoten, berücksichtigt Straßenklassen, Basiszugang und Einbahnrichtungen und erfasst Brücken, Tunnel, Furten und abweichende Ebenen. Die Wege vom Großen Wannsee bis zum Hackeschen Markt werden getrennt für Fuß und Fahrzeug berechnet. Die Ausgabe hält die Abstände der ersten und letzten Straßennetzpunkte zu den angeforderten Startpunkten fest. Verkehrsrelationen wie individuelle Abbiegeverbote werden dabei nicht ausgewertet.

```bash
python3 tools/dayz_terrain/native_roads/build_connected_route.py \
  --mode drive --coverage /path/to/coverage.json --shore /path/to/WannseeProbePlan.json \
  --osm /path/to/berlin.osm.pbf --out /path/to/wannsee-mitte-drive.json

python3 tools/dayz_terrain/native_roads/build_connected_route.py \
  --mode walk --coverage /path/to/coverage.json --shore /path/to/WannseeProbePlan.json \
  --osm /path/to/berlin.osm.pbf --out /path/to/wannsee-mitte-walk.json
```

`build_routes.py` schreibt daraus ein Manifest für Lauf- und Fahrtests. Es enthält die geprüfte Eingabedatei-Prüfsumme, die 97 Ortsteil-Routen, die beiden Wannsee-Uferzugänge, die neun Stationen der Monbijou-Runde und das native Straßenpilotstück. `dayzPoints` sind geordnete Weltkoordinaten X/Z in Metern. `criticalCrossings` verweist auf die Start- und Endindizes der Bauwerke in derselben Route. Die OSM-Fernstrecken tragen `source_only`. Ihre Topologie ist als Eingabe für den Bau verwendbar. Die native Kollision entlang dieser Strecken muss getestet werden.

```bash
python3 tools/dayz_terrain/native_roads/build_routes.py \
  --coverage /path/to/coverage.json --shore /path/to/WannseeProbePlan.json \
  --bridge /path/to/WalkPlan.json --pilot /path/to/road-pilot/manifest.json \
  --terrain /path/to/@BerlinFull/addons/berlinfull.pbo \
  --connections /path/to/native-connection-candidates.json \
  --connected /path/to/wannsee-mitte-drive.json /path/to/wannsee-mitte-walk.json \
  --road-poses /path/to/road-pilot/objects-road.txt --road-templates /path/to/road-pilot/template-names.csv \
  --object-spawner-out /path/to/berlin_road_pilot.json --out /path/to/routes.json
```

Der ObjectSpawner-Export überträgt die drei gemessenen `asf3_12`-Straßenteile. Der Raumprüfer vergleicht jeden Mittelpunkt, Winkel und die absolute Höhe mit dem 36-m-Abschnitt. Die Modellreferenz verweist auf die installierten DayZ-Assets. Der Layer enthält keine Bohemia-P3D-Dateien.

## Fahrbahn und Gewässer an Übergängen prüfen

`build_road_calibration.py` erzeugt unabhängige ObjectSpawner- und Messpläne. Die Prüfhöhe liegt 0,20 m über dem ersten Pilotstück. Jeder Plan misst mittig, in beiden Radspuren und außerhalb beider Fahrbahnränder. Je Testlauf gehört nur ein Layer in die Mission. Das installierte P3D hat eine sichtbare Breite von 7 m, eine Roadway-Fläche von 5,85 × 12,5 m auf lokaler Höhe 0 und die Längsachse +Z. Das Geometry-LOD enthält keine festen Kollisionskörper.

Der native Matrix-Test dieses P3D hat gezeigt, dass `CreateStaticObjectUsingP3D` den Drehwinkel in Radiant liest und den Modellursprung um 6,25 m entlang der Welt-Z-Achse verschiebt. Der ObjectSpawner-Export korrigiert beides für genau das gemessene Modell und den Maßstab 1. Für Terrain Builder gelten weiter die ursprünglichen Winkel in Grad und die vermessenen Koordinaten.

`build_crossing_profiles.py` verbindet die markierten OSM-Bauwerke mit dem Höhenraster, bewahrt die Richtungswechsel der Original-Knoten und erfasst je Bauwerk bis zu 25 m Zufahrt pro Seite. Mit `--probe-out` entsteht zusätzlich ein DayZ-Messplan für Bauwerk und Zufahrten. Die 3,65 m der Französischen Straße sind in OSM als Gebäudedurchfahrt erfasst. Bei den Wasserquerungen braucht das spätere Modell getrennte Roadway- und Geometry-Flächen für das Deck sowie native Messungen auf den Zufahrten.

`build_road_water_inventory.py` erfasst geometrische Überschneidungen des Straßenexports mit Gewässerflächen und kreuzende Gewässerachsen, einschließlich der markierten Straßenobjekte in allen zwölf Bezirken. `--official-water` prüft die kritischen Abschnitte zusätzlich gegen Berliner Gewässerflächen, Schleusen und verrohrte Achsen. Die Angaben eignen sich zur Auswahl der nächsten Fahrtests. Die Wassertiefe und Deckauflage werden in DayZ gemessen.

Für die trockenen Zufahrten lässt sich das Rust-Modul `road-core::grading` aus dem eingesetzten Terrain-Tool wiederverwenden. `design_profile` berechnet die Längshöhen anhand von Steigungs-, Einschnitt- und Aufschüttungsgrenzen. `apply_earthwork` passt das Quellraster anhand der gemessenen Modellumrisse an. Begrenze diesen Schritt auf die jeweiligen Zufahrten, damit die Deckhöhe über Gewässern und die Gewässersohle getrennt bleiben.

## Zusammenhängende Straßenstücke aus Originalmodellen erzeugen

DayZ verwendet Straßenstücke als einzelne World-Objekte. Eine Polylinien-Datei ist eine Grundlage für das Ausrichten dieser Objekte. `newRoadsShape` und `RoadsLib.cfg` sind von Bohemia für Arma 3 dokumentiert. [DayZ Road Tool](https://community.bistudio.com/wiki/DayZ:Using_Road_Tool_in_Terrain_Builder) · [Arma 3 CfgWorlds](https://community.bistudio.com/wiki/CfgWorlds_Config_Reference#newRoadsShape)

`fit_stock_corridor.rs` liest den OSM-Fahrweg, das Berlin-Höhenraster, beide Gewässer-Layer und die bereits installierten `asf3`-Straßenteile. Der Rust-Straßeneditor passt ihre gemessenen Memory-Anschlüsse in drei Dimensionen zusammen. Der Export enthält absolute Terrain-Builder-Koordinaten, die Profile der verbauten Roadway-Flächen und ein ObjectSpawner-JSON für isolierte Tests. Die Laufzeitdatei verwendet Radiant und die pro P3D gemessene BoundingCenter-Korrektur. Innen- und Außenspuren prüfen die Platzierung in DayZ.

`--expand` schreibt versuchsweise platzierbare Abschnitte und eine Übersicht für die ganze OSM-Fahrstrecke. Der Stand vom 1. Dezember 2026 ergab 64 Abschnitte mit 904 Modellen auf 17,293 von 21,706 km. Die verbleibenden Abschnitte stehen mit ihrer Ursache und den exakten Endpunkten in `route-coverage.json`. Hierzu gehören Brücken, eine Gebäudedurchfahrt, Gelände über 10 Prozent Steigung und Abschnitte, die sich mit dem gelesenen Stock-Katalog nicht innerhalb von 3 m anpassen ließen. Die Übergänge zwischen unabhängig gefitteten Abschnitten brauchen eigene Prüfungen und gegebenenfalls Kreuzungsmodelle.

Der native 350-m-Versuch auf der Hauptstraße platzierte 17 Stock-Modelle. Nach dem Anheben um 0,25 m erkannte DayZ 438 von 444 beabsichtigten Auflageproben und keine der 40 seitlichen Kontrollproben als Straße. Alle vier Testräder erkannten die Roadway-Oberfläche. Ein tatsächlich fahrender Client und befahrbare Übergänge zum Gelände gehören zur nächsten Abnahme.

## Potsdamer Brücke über den Landwehrkanal

`measure_stock_bridge.rs` vermisst die physische Geometry und getrennte Roadway eines installierten 25-m-Steinbrückenmodells. `prepare_potsdamer_channel.py` prüft darunter einen lokalen Kanalausschnitt in der realen 12-m-Karte. Beim ersten Bettentwurf lagen die trockenen Landungen des Stock-Decks bis zu 2,00 m unter der Fahrbahn. Das 40-m-Originaldeck und der tiefere lokale Schnitt hielten in beiden geprüften Gittertriangulationen alle 41 Achspunkte mindestens 0,9 m unter dem Wasserspiegel. Bei den sechs Landungsprofilen blieben die höchste Steigung bei 10,7 Prozent und der maximale Höhenversatz bei 0,103 m. Die Kontrollpunkte im Wassermodell blieben innerhalb der amtlichen Fläche.

`../native_bridge/export_bridge_mlod.rs` schreibt aus dem Originalentwurf eine editierbare P3D-Datei ohne Blender. Der Export prüft fünf geschlossene konvexe Kollisionskörper, die getrennte Roadway, View Geometry, Fire Geometry und die absolute Placement-Datei. Er schreibt die Roadway-Flächen im gleichen Umlaufsinn wie das Monbijou-Quellmodell, dessen Flächen nach Binarize nach oben zeigen. Die erzeugten Deck- und Tiefenproben gehören in denselben isolierten Test. Unter der Brücke liefern Tiefenmessungen den Wasserstand auch dann, wenn der obere Oberflächentest zuerst das Deck trifft. Der Pilot verwendet den historischen Landwehrkanal-Mittelwert 32,03 m NHN am Pegel Zoo. [Wasserstände Land Berlin 2011–2020](https://www.berlin.de/sen/uvk/_assets/umwelt/wasser-und-geologie/oberflaechengewaesser/berlin_hauptwerte_wasserstaende.pdf#page=1)

## Nativ abnehmen

1. Das 36-m-Pilotstück in einem isolierten DayZ-Lauf mit dem Objekt-Layer prüfen. Auflage und Material an beiden Fugen und unter beiden Radspuren messen. Danach zu Fuß und mit einem DayZ-Fahrzeug hin- und zurückfahren.
2. Gerade, Kurve und Kreuzung mit eigenen Roadway-Prüfpunkten verbinden. Das installierte `structures_roads.pbo` enthält unter anderem `asf3_6.p3d`, `asf3_12.p3d`, `asf3_25.p3d`, `asf3_10 25.p3d` und `kr_t_asf1_asf3.p3d`. Für eine T-Kreuzung gehören alle drei Arme und ihre Anschlüsse zum Test.
3. Die kritischen Wegeabschnitte zuerst prüfen. Brücken benötigen eigene Deck- und Rampenpunkte oberhalb des Untergrundes. Tunnel, Furten und getrennte Ebenen brauchen eigene Streckenführung und dürfen bei der Prüfung nicht als durchgehende Fahrbahn gezählt werden, solange ihre native Geometrie fehlt.
4. Die vollständige Route abschnittsweise als WRP-Objekte in Terrain Builder übernehmen und die verbauten Anschlüsse erfassen. Nach dem Export die geänderte Paket-Prüfsumme, durchgehende Fahr- und Fußtests, sichere Querungen und neue CE- und Navmesh-Nachweise gemeinsam ablegen. [Bohemia Interactive · natives Road Tool](https://community.bistudio.com/wiki/DayZ:Using_Road_Tool_in_Terrain_Builder)

Die Offline-Fixtures in `test_routes.py` prüfen Topologie, Zugang, Sperren, genaue Platzierung, Höheninterpolation und Gewässerquerungen. Die Werkzeuge verwenden PyOsmium, PyProj, PyShp und Shapely wie die Werkzeuge unter `native_coverage`.

## Amtliche Detailnetz-Achsen vorbereiten

`prepare_detailnetz.py` liest aus dem City-Import die geprüften WFS-Seiten für `roads`, `structures`, `bridge_areas` und `water`. Es beantwortet für jede amtliche Achse, welche Abschnitte im Kartenrahmen liegen und welche für den vorhandenen DayZ-Straßenfitter infrage kommen. Die Originalstützpunkte werden nach EPSG:25833 → DayZ X/Z übertragen. Die Verbindungen behalten ihre amtlichen Verbindungspunkt-IDs und Verkehrsebenen. Identische Achsen auf derselben Ebene erhalten geometrisch nur einen Straßenkandidaten. [Geoportal Berlin · Detailnetz-Datenformat](https://gdi.berlin.de/data/detailnetz/docs/Datenformatbeschreibung_Detailnetz.pdf)

Das Werkzeug nimmt Abschnitte auf mehreren Ebenen, Brückendecks und Wasserüberschneidungen aus der ebenerdigen Platzierung heraus. Eine ebenerdige Achse oberhalb eines kartierten Tunnels bleibt auf ihrer eigenen Ebene und erhält die dokumentierte Überlagerung. Mehrdeutige Bereiche an registrierten Bauwerken werden zur Prüfung ausgewiesen. Die vorläufige Arbeitsbreite von 8 m dient der Kontrolle am Gewässer. Für die endgültige Breite und den Querschnitt werden passende Vermessungsdaten oder Straßenflächen benötigt.

```bash
python3 tools/dayz_terrain/native_roads/prepare_detailnetz.py \
  --source RawData/sources-<strassendaten>.json \
  --dgm RawData/sources-<dgm1>.json \
  --terrain-wrp GeneratedBerlin/berlinfull-source.wrp \
  --districts GeneratedBerlin/NativeCoverage/boundaries/berlin-districts-epsg25833.geojson \
  --fit-id c_strassenabschnitte.62860-1 \
  --out GeneratedBerlin/Detailnetz
```

`corridors.jsonl` enthält die unveränderten Achsen, Abschnittsgrenzen und die für Profil und Steigung ausgewerteten Punkte an den exakten 12-m-Terraindreiecken. Die nächstgelegenen 1-m-DGM1-Zellhöhen stehen daneben. `connections.jsonl` weist die Abweichung der gemeldeten Endpunkte vom zuerst erfassten Punkt derselben ID und Verkehrsebene aus. Der Lauf hält pro Seite nur den aktuellen Datensatz im Speicher und legt das stadtweite Zwischeninventar diskbasiert ab.

Der Potsdamer Ausschnitt enthält 128 geprüfte amtliche Achsen. Von 127 im Prüfgebiet liegenden Achsen ergaben sich **10,32 km trockene Fitterkandidaten**. Für 4.585 von 4.585 abgefragten 1-m-Zellen lagen Höhenwerte vor. Ein gleichstufiger Verbindungspunkt weist 0,161 m Abstand zwischen seinen Quellendpunkten auf. Der größte gemessene Versatz der transformierten Profilpunkte von der amtlichen Achse lag unter 0,000001 m.

Übergebe `fit-route.json` dem vorhandenen `fit_stock_corridor --expand` mit einem passenden ASC-Raster und den lokalen DayZ-Straßenmodellen. Die Messpunkte des Höhenprofils bleiben separat und erzwingen beim Fitting keine zusätzlichen Kurven. Die Fitterausgabe enthält globale P3D-Positionen für Terrain Builder. Prüfe für jeden tatsächlich gefitteten Abschnitt die Abweichung und die dreidimensionale Fuge.

```bash
python3 tools/dayz_terrain/native_roads/verify_detailnetz_fit.py \
  --route GeneratedBerlin/Detailnetz/fit-route.json \
  --fit GeneratedBerlin/RoadFit/nodes_0000_0002/fit.json \
  --out GeneratedBerlin/RoadFit/detailnetz-axis-evidence.json
```

Die Achsmessung verwendet beide Richtungen zwischen amtlicher und modellierter Linie und gibt eine durch die Abtastweite begrenzte Obergrenze an. Ungelöste Kreuzungen, zu enge Kurven, Decks und die native Begeh- oder Befahrprüfung bleiben im jeweiligen Abschnitt offen.

Mit installierten Straßenstücken ergab der Offline-Fit 16 native Modelle für 288,086 m der Köthener Straße und acht für 162,877 m der Bernburger Straße. Der Abstand an den modellinternen 3D-Fugen war kleiner als 0,001 mm. An den Streckenenden blieben 1,728 m beziehungsweise 0,378 m offen. Die bidirektionale Abschätzung der maximalen Achsabweichung liegt bei 1,81 m beziehungsweise 0,43 m. Diese beiden Abschnitte brauchen angepasste Übergänge und erneut vermessene native Roadway-Punkte.

Die Rust-Option `road-plan FIT.json STOCK_MODEL_ROOT NEW_ROAD_PLACEMENTS.tsv` prüft die in der Passprobe verwendeten installierten P3D-Dateien gegen ihre Prüfsummen. Die Tabelle kann unter `placements` im WRP-Plan eingetragen werden. Die Neigung und Querneigung bleiben mit dem Modellmittelpunkt in der WRP-Transformation erhalten. Der Modellwurzelordner muss die klein geschriebenen virtuellen Pfade aus der Passprobe auflösen.

Der Einbau der 24 Teile in einer separaten WRP-Quelle erhielt alle 288.498 vorherigen Platzierungen und das Terrain bytegenau. Zehn Platzierungen benutzen stock P3D-Dateinamen mit Leerzeichen. Der anschließende Rücklesetest lag an den Fahrbahnanschlüssen maximal 0,001103 m neben den berechneten Modellpositionen. Die oben angegebenen Abweichungen zur amtlichen Straßenachse und die offenen Streckenenden bleiben bei dieser Messung bestehen.

## Vermessene Straßenreferenzen für Hauseingänge

`export_detailnetz_entrances.py` prüft die Quell-Prüfsumme, Anzahl und Projektion aller Detailnetz-Seiten. Für einen Gebäudebatch übernimmt es zusammenhängende amtliche Linien der Normalebene im Kachelbereich und dessen Randzone. Die Koordinaten bleiben in der Originalgenauigkeit. Das exportierte GeoJSON hält die Quell-Prüfsummen und Gründe für die Auswahl fest. Die Achsen helfen bei der Wahl einer günstigen Fassade. Ob man den Eingang im Spiel erreicht, wird am fertigen Modell und Gelände geprüft.

```bash
python3 tools/dayz_terrain/native_roads/export_detailnetz_entrances.py \
  --source "$STRASSENQUELLEN" \
  --tile LoD2_388_5819 --tile LoD2_389_5818 --tile LoD2_389_5819 \
  --margin-m 100 --out GeneratedBerlin/DetailnetzPotsdamerPlatzEingaenge.geojson

python3 tools/dayz_terrain/dayz_assets/extract_city.py \
  --cache RawData/LoD2 \
  --tile LoD2_388_5819 --tile LoD2_389_5818 --tile LoD2_389_5819 \
  --roads GeneratedBerlin/DetailnetzPotsdamerPlatzEingaenge.geojson \
  --terrain-wrp "$BERLIN_QUELL_WRP" --out GeneratedBerlin/PotsdamerPlatzGebaeude
```

Ein gemeinsamer Batch prüft Gebäude-IDs und Modellnamen über die Kachelgrenzen hinweg. Der Straßenexport schreibt jeweils eine WFS-Seite in sein lokales Zwischeninventar und ist für einen kleineren Kachelausschnitt wiederholbar. Seine Kartenprojektion ist EPSG:25833.

Der Lauf für die drei vollständigen Kacheln prüfte alle 43.508 amtlichen Straßenobjekte und übernahm 302 unveränderte Achsen. Aus 2.643 CityGML-Quellobjekten entstanden 2.615 Geometrie- und Platzierungskandidaten. Davon erhielten 422 der 509 nach den geometrischen Ausschlüssen verbliebenen Gebäude einen Innenraumvorschlag mit insgesamt 6.114 möglichen Lootpunkten. In Mitte sind 334 von 419 geeigneten Kandidaten und in Friedrichshain-Kreuzberg 88 von 90 erfasst. Der Batchstand meldet 28 offene Quellfälle. Die Eignung im Spiel bleibt bis zur nativen Prüfung offen.

### Vermessene Bordsteinlinien und Tramflächen

Der Zusatzindex verarbeitet die amtlichen Layer `road_curbs` (`bd_bordstein`) und `road_tram_tracks` (`bz_gleiskoerper_strab`). Der Straßenexport verwendet weiterhin seine bisherige Eingabe. Die Bordsteinlinie erhält einen 12 cm breiten Darstellungsstreifen. Die Tramfläche übernimmt den vermessenen Gleiskörperumriss. Der Abstand von 7,5 cm über dem Gelände dient der Darstellung oberhalb der vorhandenen Straßenflächen.

```bash
python3 tools/dayz_terrain/native_roads/street_index.py build --details-only \
  --survey /data/Berlin/street-detail-source-receipt.json \
  /data/Berlin/street-details.sqlite
python3 tools/dayz_terrain/native_roads/prepare_street_details.py \
  --index /data/Berlin/street-details.sqlite \
  --water /data/Berlin/water.geojson \
  --terrain-wrp /data/Berlin/berlinfull.wrp \
  --bounds 392559 5820939 392671 5821051 \
  --out /data/Berlin/street-detail-meshes.json
/tmp/export_road_mlod /data/Berlin/street-detail-meshes.json /data/Berlin/street-detail-mlod
```

Der Zusatzindex braucht einen 6-cm-Saum um frei gewählte Ausschnitte. Für den Gesamtindex können zusammenhängende Ausschnitte mit `--native-block ROW COLUMN` am bestehenden 96-m-Modellraster ausgerichtet werden. Füge bei Brücken die geprüften Brückenquellen mit `--bridge` hinzu. Wasserflächen und die angegebenen Brückendecks werden aus dem Mesh ausgeschnitten.

Das eigene Manifest `berlin-street-detail-native-mlod-1` führt die Modelle unter `riffy/berlinfull/models/street_details/`. Die Prüfung verlangt genau die sichtbare Auflösung und eine leere Geometry-LOD zur Fixierung des Modellursprungs. Fahrbahnen, Radwege und Gehwege liefern weiterhin ihre eigenen Roadway-Modelle. Die native Paketierung und der Spieltest der Straßenverzierungen stehen aus.

Im oben gezeigten 112 × 112 m großen Ausschnitt schneiden 46 vermessene Bordsteinlinien und vier Gleiskörperflächen das Fenster. Auf der Havel-26-Quell-WRP entstanden sechs editierbare Modelle mit 2.006 Dreiecken. Der größte Höhenfehler gegenüber dem festgelegten Geländeabstand lag unter 0,001 mm. Beim unabhängigen Vergleich blieben die 92 bisherigen Modelle am Potsdamer Platz einschließlich Platzierungen und Manifest bytegleich.
