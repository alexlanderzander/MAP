# BerlinFull unter Windows bauen

Der Helfer bereitet den Terrain-Builder-Import vor und erstellt nach dem WRP-Export mit den offiziellen DayZ Tools den signierten Mod `@BerlinFull`. Er benötigt Python 3.8 oder neuer. Für den WRP-Export und die Binarisierung brauchst du DayZ und DayZ Tools in Steam auf Windows. Richte im DayZ Tools Launcher das Arbeitslaufwerk `P:` ein und extrahiere die Spieldaten darauf. [DayZ Terrain Sample](https://community.bistudio.com/wiki/DayZ:Terrain_sample) · [DayZ Modding Basics](https://community.bistudio.com/wiki/DayZ:Modding_Basics)

## Compiler-Ausgabe unter Proton

`binarize-linux.sh` schreibt auch die Diagnosen aus dem eigenen Binarize-Fenster in `binarize-direct.log`. `binarize-world-class-errors.txt` fasst fehlende Gebäudeklassen und unbekannte Simulationstypen mit Anzahl je Meldung zusammen. Ein Weltlauf mit diesen Meldungen behält die WRP zur Diagnose und erstellt keine Prüfliste zur Paketierung. Der Rückgabewert von Proton und der Windows-Rückgabewert stehen getrennt im vollständigen Log.

`prepare_stock_world_classes.py` liest die im WRP verwendeten Stock-Gebäude, holt ihre exakten Klassen aus den installierten DayZ-PBOs und ergänzt die zugehörigen Basisklassen. Der Heerstraßen-Stager legt diese Konfiguration und die Originalmaterialien für Durchschlag im lokalen, versiegelten Compilerprojekt ab. Der Launcher lädt `project/riffy-world-classes/config.cpp` anhand der Prüfsummenliste. Die Stock-Dateien verbleiben im lokalen Compilerprojekt. [DayZ-Gebäudeklassen](https://community.bohemia.net/wiki/DayZ:Doors_on_buildings)

Für die älteren Berliner Prototypen erzeugt `build_reviewed_road_cut.py` aus den genau verwendeten Modellpfaden zusätzlich eigene `CfgVehicles`-Einträge. Dieselben Klassennamen stehen im Compilerprojekt und im binären Config-Teil des späteren Spielfeldpakets. Der Stager liest den neuen binären Config-Teil zurück und vergleicht den geerbten Rest mit dem Original. Die Klassen verwenden die vorhandenen Modelle und deren vorhandene Kollision.

## Compiler-Eingaben nach dem Modellexport vorbereiten

Der Stager liest den vollständigen Geometrieplan und den dazugehörigen MLOD-Bericht. Er prüft für jede Kachel die Modellzahl, Dateiformate und Prüfsummen. Eine fehlende oder fehlerhafte Kachel hält die Vorbereitung an. Bei einer vollständig exportierten Stadtfläche schreibt er standardmäßig Gruppen von bis zu acht Kacheln für den vorhandenen Compiler- und Signierablauf. `--reflink` nutzt Copy-on-Write auf demselben Dateisystem.

```bash
python3 tools/dayz_terrain/native_build/stage_city_plan.py \
  "$GEOMETRY/batch-plan.json" "$MLOD_ROOT" "$COMPILER_SEED" "$COMPILER_INPUT" --reflink
```

`compiler-batches.json` ist der Fertigbeleg für die Eingaben. Jede Gruppe mit Modellen enthält eine eigene `batch.json` und eine `inputs.sha256` mit den Pfaden der bereitgestellten Dateien. Die Vorbereitung läuft ohne Proton. Die Kompilierung einer vorbereiteten Gruppe erfolgt anschließend über `binarize-linux.sh --city-batch "$COMPILER_INPUT/batch-01"`. Für eine Nutzung im Spiel folgen ODOL-Prüfung, Weltintegration und Signierung.

Wenn Proton bei einer gemeinsam kompilierten Gebäudegruppe Status 247 meldet, prüfe das Windows-Ergebnis im Protokoll und die Datei `binarize-native.*`. Wenn Binarize darin den Abschluss mit 0 bestätigt und `output.sha256` vollständig vorliegt, kann `sign_staged_city_shards.py --recover-proton-exit` den vorhandenen Lauf weiterverarbeiten. Der Signierer prüft für jedes ODOL seine Prüfsumme, die native Physik gegen das Quellmodell und den Inhalt des gepackten PBO. Der Prüfbericht enthält den Unterschied zwischen Proton- und Windows-Status. Bei fehlendem Abschlussbeleg, abweichenden Modellen oder fehlerhafter Physik scheitert die Signierung.

Für eine animierte Gebäudetür übernimmt `stage_city_door.py` das geprüfte MLOD und die beiden Konfigurationen aus dem Tür-Quellbeleg. Mit `--baseline` verwendet der Stager das im Quellbeleg festgeschriebene ursprüngliche Modell ohne Animation. Beide Projekte erhalten jeweils einen eigenen Compiler-Präfix und einen Beleg für ihre Eingabedateien.

```bash
native=tools/dayz_terrain/native_build
python3 "$native/stage_city_door.py" "$DOOR_SOURCE" "$COMPILER_SEED" "$DOOR_BUILD" --reflink
python3 "$native/stage_city_door.py" "$DOOR_SOURCE" "$COMPILER_SEED" "$BASE_BUILD" \
  --reflink --baseline "$BASE_MLOD_MANIFEST"
bash "$native/binarize-linux.sh" --city-model "$BASE_BUILD" lod2_389_5818 berlin_debe01yyk0002lw7.p3d
bash "$native/binarize-linux.sh" --city-model "$DOOR_BUILD" lod2_389_5818 berlin_debe01yyk0002lw7.p3d
```

## Signierte Gebäudekacheln gemeinsam prüfen und übernehmen

`screen_city_building_cohort.py` verarbeitet den nativen Bericht je Kachel und liest sämtliche vorhandenen WRP-Objekte in einem Durchgang. Es prüft die geplanten Grundrisse und Türwege gegen konservative dreidimensionale Modellgrenzen und die amtlich erfasste Fahrbahn. Kacheln mit einem vorhandenen PBO werden als Paket-Zusammenführung ausgewiesen. `--water-manifest` ergänzt die amtliche Gewässerkontur. Der Bericht hält jeden Prüffall bis zur späteren Übernahme fest.

`append_screened_city_cohort.py` prüft für die freien Kandidaten den Wasserüberlapp und die Geländehöhen vom Türanschlag bis 1,9 m vor der Tür. Es übernimmt die bestehenden ODOL-Modelle an den amtlichen Positionen. Die unabhängige Rückleseprüfung vergleicht alle unveränderten WRP-Bytes und die neuen Float32-Transformationen. `sign_bulk_city_subset.py` bündelt genau diese Modelle in ihren Kacheln und prüft Signaturen, Mitglieder und die ursprünglichen nativen Physikbelege.

Mit `--review-pair-overlaps` prüft der Standortfilter überlappende Kandidaten anhand der rückgelesenen nativen Kollisionsflächen. Der Filter wählt eine Gruppe konfliktfreier Gebäude für denselben Kartenstand aus und dokumentiert zurückgestellte Nachbarn. Mit `--tile` lässt sich ein Teilgebiet erneut prüfen. `sign_bulk_city_subset.py --parent-stage` erlaubt anschließend die Zusammenführung mit einer bestehenden Kachel. Dabei prüft der Signierer die bisherige Archivsignatur und erhält jedes vorhandene Modell bytegenau.

Der erste vollständige Lauf prüfte 25.089 native Quellen, 6.608 Gebäude aus bisher freien Kacheln und 300.997 vorhandene Weltobjekte. Nach den Wasser- und Eingangsprüfungen liegen **673 zusätzliche Gebäude** in der editierbaren WRP und in **22 signierten Modell-PBOs** vor. Der kombinierte Kartenbuild, die tatsächlichen Tür- und Lootprüfungen sowie die Ortstests folgen auf demselben Kandidaten. [Prüfbeleg](fixtures/berlin-bulk-native-checkpoint.json)

## Überwachsene Fassaden und Straßenränder

`prepare_huth_facade_ivy.py` setzt zwei Efeuformen aus dem DayZ-Grundspiel als Einstieg für den Fassadentest am Haus Huth. `plan_huth_ivy_clusters.py` ergänzt zwölf Efeuflächen um dieselben beiden Wachstumskerne. Die 14 in der WRP platzierten Flächen folgen der vermessenen Fassade und halten 35 cm Abstand zu fotografisch belegten Türen und Fenstern. Die Modelle referenzieren `DZ_Plants_Bliss` und besitzen leere Kollisionsgeometrie.

`extend_huth_ivy.py` ergänzt neun Wandranken aus sechs Formen und bindet sie an die vorhandenen beiden Wachstumskerne. Ein separater, vermessener Wandabschnitt im Osten erhält sechs weitere Ranken. Der signierte private Kartenstand mit 306.097 Objekten übernimmt damit 23 Ranken am Haus Huth und sechs an der Ostfassade. Die Rücklesung aus der zugehörigen editierbaren WRP prüft Modellpfade, Orientierungen und Koordinaten. Dachformen brauchen eine vermessene Dachkante. Die visuelle Spielprüfung steht aus. [Prüfbeleg](proofs/berlin-306097-overgrowth-placement-inventory.json)

Am Bremer Weg umfasst die Erweiterung 192 Platzierungen in sieben Formen. 11 Bäume stehen an amtlich erfassten Standorten, 181 Sträucher bilden stellenweise dichte Gruppen. Der geprüfte Wegkorridor bleibt frei. Weitere 15 Sträucher stehen an zwei Tiergartenrändern. Die Bestandsprüfung zählt die gezielten Ergänzungen an diesen Standorten.

Die Dichte richtet sich nach dem Ort. An Gebäuden konzentriert sich der Bewuchs auf Fassadenpartien und Gebäudeecken. In Höfen und an Parkrändern können Sträucher und Jungbäume dichter zusammenwachsen. An Hauptstraßen begrenzen die amtlich erfassten Fahrbahnen, Radwege und Fußwege die Platzierung. Bestehende Berliner Gebäude, Bäume und Verkehrsflächen liefern dafür die Ausgangsgeometrie.

Für einen zusammenhängenden Hof an der Richardstraße sind an den signierten Gebäuden sieben Gruppen mit 22 Ranken entworfen. Die Hüllen liegen auf den modellierten Wandflächen und halten mindestens 42 cm Abstand zum abgetasteten Gelände unter der Pflanze. Vor dem Import folgen die Prüfung gegen vorhandene Objekte und die Absicherung der echten Fensterpositionen. [Entwurf und Positionen](proofs/berlin-306097-richardstrasse-ivy-design.json)

Hashima dient als gestalterische Referenz für verwilderte Gebäude und Wege. Der Workshop-Eintrag nennt für die eigenen umtexturierten Assets ein Weiterpackverbot. [Hashima Islands Assets](https://steamcommunity.com/sharedfiles/filedetails/?id=3001202420)

## Wannsee-Wassermodelle in eine Testwelt übernehmen

Der Wannsee-Stager übernimmt die geprüfte editierbare WRP, 13 native Wassermodelle und die bisherigen Prüfsummen in ein separates Compiler-Projekt. Der Launcher prüft die vollständige Eingabeliste vor der Kompilierung. Fehlende Standardmaterialien werden im lokalen Arbeitslaufwerk ergänzt. `GEO_PYTHON` verweist auf die Python-Umgebung mit Shapely.

```bash
native=tools/dayz_terrain/native_build
water=tools/dayz_terrain/native_water
python3 "$native/stage_wannsee_water_world.py" "$BASE_WORLD_COMPILER" "$WATER_CANDIDATE" \
  "$WATER_MODEL_AUDIT" "$STOCK_WORKDRIVE_DZ" "$CITY_IMPORTER" "$WATER_WORLD_COMPILER"
bash "$native/binarize-linux.sh" "$WATER_WORLD_COMPILER"
"$GEO_PYTHON" "$water/audit_wannsee_native_world.py" \
  --base "$BASE_WORLD_COMPILER/project/riffy/berlinfull/berlinfull.wrp" \
  --candidate "$WATER_CANDIDATE" --native "$WATER_WORLD_COMPILER/output/berlinfull.wrp" \
  --surface-manifest "$WATER_SURFACES" --terrain-proof "$WATER_DEPTH_AUDIT" \
  --native-audit "$WATER_MODEL_AUDIT" --signed-water "$SIGNED_WATER_TILE" \
  --importer "$CITY_IMPORTER" --out "$NATIVE_WATER_WORLD_AUDIT"
python3 "$native/package_wannsee_water_world.py" "$WATER_WORLD_COMPILER" "$BASE_PACKAGE" \
  "$NATIVE_WATER_WORLD_AUDIT" "$SIGNED_WATER_TILE" "$LOCAL_TEST_PACKAGE" \
  --dayzmake "$DAYZMAKE" --public-key "$PUBLIC_KEY" --private-key "$PRIVATE_KEY"
```

`pack_wannsee_water_fixture.py` erstellt die separate Wasserkachel mit demselben lokalen Testschlüssel. Die Paketprüfung kontrolliert die neue Welt, ihre Abhängigkeit von der Wasserkachel und die wiederverwendeten signierten Gebäude-PBOs. Schwimmen und Ausstieg am Ufer sind Teil der anschließenden Spielabnahme.

Bei Proton-Status 247 dokumentiert das Compiler-Protokoll getrennt den Windows-Status. Für das lokale Testpaket lässt sich durch einen zweiten unabhängigen Build mit denselben versiegelten Eingaben bestätigen, dass beide Windows-Läufe erfolgreich abgeschlossen wurden und denselben Gelände- und Objektvergleich bestehen. Übergib dazu `--confirm-native-finish "$SECOND_BUILD" --importer "$CITY_IMPORTER"`. Der Paketbeleg enthält dann die Prüfsummen beider Ausgaben.

Mit `--signed-haus-huth "$SIGNED_HAUS_HUTH"` erhält dasselbe Testpaket auch die animierte Tür von Haus Huth. Der Paketbau prüft die ursprüngliche Modell-Zuordnung und Signatur für die exakt betroffene Kachel. So können Schwimmen und Türfunktion auf derselben Karte geprüft werden.

Für die geprüfte Innenstadt-Ergänzung enthält `PLACEMENT_REVIEW` den Platzierungsbeleg, die editierbare WRP und die dazu signierte Teilkachel. Der Stager verbindet diese Gruppe mit dem getesteten Wannsee-Arbeitslaufwerk und den exakten Haus-Huth-Modellen. Der Paketbau übernimmt die geprüften Archive und die Terrain-Konfiguration des vorherigen Testpakets.

```bash
python3 "$native/stage_reviewed_city_world.py" "$WATER_WORLD_COMPILER" "$LOCAL_TEST_PACKAGE" \
  "$PLACEMENT_REVIEW" "$SIGNED_HAUS_HUTH" "$CITY_IMPORTER" "$DAYZMAKE" "$REVIEWED_COMPILER"
bash "$native/binarize-linux.sh" "$REVIEWED_COMPILER"
python3 "$native/package_reviewed_city_world.py" "$REVIEWED_COMPILER" "$LOCAL_TEST_PACKAGE" \
  "$PLACEMENT_REVIEW/native-signed-29" "$REVIEWED_PACKAGE" --importer "$CITY_IMPORTER" \
  --dayzmake "$DAYZMAKE" --public-key "$PUBLIC_KEY" --private-key "$PRIVATE_KEY"
```

Auch hier akzeptiert der Paketbau einen zweiten unabhängigen Compiler-Stand mit `--confirm-native-finish "$SECOND_BUILD"`, wenn beide Windows-Läufe erfolgreich waren und Proton jeweils den Status 247 meldet.

Für die Prüfung benachbarter Platzierungen erfasst `verify_world_model_extents.py` die lokalen ODOL-Modellgrenzen aller in der editierbaren WRP verwendeten Modelle. Der Beleg bindet jede Grenze an die Prüfsumme des Compiler-Eingabemodells und zählt die Instanzen je Modellpfad. Fehlt für ein Modell ein geprüfter Eintrag, bleibt `globalModelBoundsComplete` falsch. Kollision und Begehbarkeit werden im Spiel geprüft.

```bash
python3 "$native/verify_world_model_extents.py" "$REVIEWED_COMPILER" "$MODEL_EXTENTS"
```

Für die Nachbarkachel `LoD2_388_5818` bindet der nächste Schritt die amtlichen Platzierungen an die geprüfte Kollision, den Türanlauf und die native Modellgröße. Er fügt nur Modelle mit ausgearbeitetem Innenraum und geprüftem Zugang ein. Doppelte Klassen bleiben offen. Bestehende Objekte und die Gelände- und Materialdaten werden bytegenau erhalten.

```bash
python3 "$native/compose_screened_city_entrances.py" --base "$REVIEWED_COMPILER" \
  --signed "$SIGNED_SOURCE_BATCH" --placements "$SURVEY_PLACEMENTS" --site "$SITE_PROOF" \
  --bounds "$LOCAL_BOUNDS_PROOF" --clearance "$GLOBAL_BOUNDS_PROOF" \
  --model-extents "$MODEL_EXTENTS/proof.json" --importer "$CITY_IMPORTER" --output "$ENTRANCE_REVIEW"
python3 "$native/sign_reviewed_city_subset.py" "$SIGNED_SOURCE_BATCH" "$ENTRANCE_REVIEW" "$SIGNED_ENTRANCES" \
  --dayzmake "$DAYZMAKE" --public-key "$PUBLIC_KEY" --private-key "$PRIVATE_KEY"
python3 "$native/stage_city_entrance_successor.py" "$REVIEWED_COMPILER" "$ENTRANCE_REVIEW" \
  "$SIGNED_ENTRANCES" "$DAYZMAKE" "$ENTRANCE_COMPILER"
bash "$native/binarize-linux.sh" "$ENTRANCE_COMPILER"
python3 "$native/package_reviewed_city_world.py" "$ENTRANCE_COMPILER" "$REVIEWED_PACKAGE" \
  "$SIGNED_ENTRANCES" "$ENTRANCE_PACKAGE" --importer "$CITY_IMPORTER" \
  --dayzmake "$DAYZMAKE" --public-key "$PUBLIC_KEY" --private-key "$PRIVATE_KEY"
```

Mit `loot-source-batches` erzeugt der Importer aus `official-selected-placements.json` die Prüfpunkte für den späteren nativen Loot-Test. Die Punkte werden erst nach diesem Test als neue Central-Economy-Gruppen übernommen.

Für den Kartenstand mit 305.337 Objekten prüft `prepare_two_district_loot.py` die amtlich abgeleiteten Bodenpunkte in Reinickendorf und Lichtenberg. Es gleicht die Gebäude mit den signierten PBO-Inventaren ab, liest die Objektpositionen aus der WRP und vergleicht jeden Punkt mit dem unabhängigen TSV der Bauprüfung. Bei abweichenden Welt-, Modell- oder Quelldaten bricht es vor dem Export ab.

```bash
"$GEO_PYTHON" "$native/prepare_two_district_loot.py" \
  --stage "$DISTRICT_PREPARATION" --compiler "$DISTRICT_COMPILER" \
  --geometry "$OFFICIAL_CITY_GEOMETRY" --importer "$CITY_IMPORTER" --output "$DISTRICT_LOOT_SOURCE"
```

Der Ausgabeordner enthält die Bindungen für 6.210 vorbereitete Bodenpunkte in 1.184 Gebäuden und zwei native Prüflisten. `prepare-loot-survey-set.py` im Riffy-Repository verknüpft die Prüflisten anschließend mit der vollständig signierten Karte. Den Eintrag in die Central Economy entscheidet die DayZ-Bodenprüfung.

Mit `screen_district_source_sites.py` lassen sich geprüfte Gebäudemodelle schon vor der Binarisierung auf Konflikte mit amtlichen Straßen- und Wasserflächen, benachbarten Grundrissen und vorhandenen DayZ-Objekten prüfen. Der Bericht hält die Kontaktpartner je Gebäude und Eingang fest. Die vorhandenen Objekte werden gegen einen Höhen- und Modellindex für genau die signierte Elternkarte geprüft. `verify_world_model_extents.py --package … --reuse-atlas …` übernimmt die Grenzen bytegleicher Modelle und liest neue oder geänderte Modelle erneut ein. Die Vorauswahl ersetzt die spätere Prüfung der nativen Kollisionen und Zugänge nicht.

`carry_verified_city_ce.py` übernimmt die bereits von DayZ geladenen Lootgruppen in eine neue signierte Kartenrevision. Der Import prüft den bisherigen nativen Start und die initiale Gegenstandsverteilung. Für jede Gruppe müssen Gelände, Objektkennung, Modell und Transformation übereinstimmen. Änderungen an Modellarchiven erfordern zusätzlich einen Vergleich der betroffenen kompilierten Klassen. Mit `--new-floor-run` übernimmt das Skript auch neue Gruppen, sobald alle Rohmessungen zur signierten Zielkarte nachgewiesen sind. `--append-measured-floor CE_EXPORT SURVEY_INPUT EVIDENCE_DIRECTORY` übernimmt einen separat gemessenen Export auf derselben signierten Karte. Exakte CityGML-IDs bleiben erhalten, und neue Klassen dürfen sich auch ohne Groß- und Kleinschreibung mit keiner vorhandenen Klasse überschneiden. Der erweiterte Stand erhält einen DayZ-Starttest.

Für die vermessene Ostzufahrt der Heerstraße kann `stage_measured_road_append.py` die beiden Platzierungen in einer isolierten editierbaren WRP vorbereiten. Der Lauf prüft die Roadway-Fläche gegen die Ausdehnungen aller vorhandenen Modelle im referenzierten Weltstand. Die Binarisierung muss für beide Modelle den Mittelpunkt `[0, 0, 0]` und die zuvor geprüften Roadway-Flächen bestätigen.

```bash
"$GEO_PYTHON" "$native/stage_measured_road_append.py" --base "$ENTRANCE_COMPILER" \
  --surveyed "$REVIEWED_COMPILER" --extents "$MODEL_EXTENTS/proof.json" \
  --review "$HEERSTRASSE_SURVEY" --importer "$CITY_IMPORTER" --output "$ROAD_EDITABLE_WORLD"
```

Wenn `verify_road_odol` den Compilerlauf vollständig geprüft hat, vergleicht `verify_measured_road_append.py` die editierbare WRP mit einer zweiten Platzierung anhand der nativen ODOL-Dateien. Der Nachweis erfordert bytegleiche WRP-Ausgaben.

```bash
python3 "$native/verify_measured_road_append.py" --base "$ENTRANCE_COMPILER" \
  --draft "$ROAD_EDITABLE_WORLD" --authored "$HEERSTRASSE_SURVEY" --build "$ROAD_BUILD" \
  --native-proof "$ROAD_PROOF" --importer "$CITY_IMPORTER" --output "$ROAD_REPLAY_PROOF"
```

`stage_measured_road_successor.py` übernimmt danach genau die verifizierten Straßen-ODOLs in ein privates Weltprojekt. `package_measured_road_successor.py` prüft die gebackene WRP und ergänzt die Straßen im Terrain-PBO des gewählten Vorgängerpakets. So bleiben dessen TrueDOP-Kacheln und die übrigen signierten Archive erhalten.

```bash
python3 "$native/stage_measured_road_successor.py" "$ENTRANCE_COMPILER" "$ENTRANCE_SATELLITE_PACKAGE" \
  "$ROAD_EDITABLE_WORLD" "$ROAD_REPLAY_PROOF" "$ROAD_BUILD" "$ROAD_PROOF" "$ROAD_WORLD_COMPILER"
bash "$native/binarize-linux.sh" "$ROAD_WORLD_COMPILER"
python3 "$native/package_measured_road_successor.py" "$ROAD_WORLD_COMPILER" "$ENTRANCE_SATELLITE_PACKAGE" \
  "$ROAD_TEST_PACKAGE" --importer "$CITY_IMPORTER" --dayzmake "$DAYZMAKE" \
  --private-key "$PRIVATE_KEY" --public-key "$PUBLIC_KEY"
```

Die Missionsvorbereitung prüft die Lootgruppen gegen beide editierbaren WRP-Dateien. Sie entfernt genau die Gruppen bestätigter ersetzter Standardobjekte. Mit `--retain-object` geprüfte Türen oder Fahrzeugunterlagen behalten ihre exakten Weltobjekt-Datensätze. Die Startdatei erhält die Prüfsumme des neuen Terrain-PBOs, sobald dessen nativer Build und Signierung abgeschlossen sind.

```bash
python3 "$native/reconcile_reviewed_city_mission.py" \
  "$WATER_WORLD_COMPILER/project/riffy/berlinfull/berlinfull.wrp" "$REVIEWED_COMPILER" \
  "$SIGNED_PARENT_MISSION" "$REVIEWED_MISSION" --retain-object 33843159 --retain-object 33843493
```

Für die signierte Satellitenvariante bindet `bind_reviewed_city_mission.py` das geprüfte Missions-Overlay an die aktuelle Terrain-PBO-Prüfsumme. Es prüft die Paketsignatur und übernimmt die bereinigten Lootgruppen, die Fahrzeugposition und den Navigations-Prüfplan. Der Terrain-Bezeichner in `init.c` dient der Zuordnung im Spielprotokoll.

```bash
python3 "$native/bind_reviewed_city_mission.py" --original-package "$REVIEWED_PACKAGE" \
  --satellite-package "$SATELLITE_TEST_PACKAGE" --baseline-mission "$SIGNED_PARENT_MISSION" \
  --reconciled-mission "$REVIEWED_MISSION" --dayzmake "$DAYZMAKE" --output "$SATELLITE_TEST_MISSION"
```

Für eine reine Gebäudeergänzung kann `carry_append_only_mission.py` dasselbe Overlay auf den Nachfolger übertragen. Es prüft die ursprüngliche WRP und den WRP-Nachfolger bytegenau über alle übernommenen Objekte, bindet das Overlay an das neue signierte Terrain-PBO und erhält Lootgruppen, Fahrzeugereignisse und Navigations-Prüfplan. Loot in den hinzugekommenen Häusern folgt nach der nativen Bodenmessung.

```bash
python3 "$native/carry_append_only_mission.py" --prior-world "$REVIEWED_COMPILER" \
  --world "$ENTRANCE_COMPILER" --prior-package "$REVIEWED_PACKAGE" --package "$ENTRANCE_PACKAGE" \
  --prior-satellite-package "$SATELLITE_TEST_PACKAGE" --satellite-package "$ENTRANCE_SATELLITE_PACKAGE" \
  --mission "$SATELLITE_TEST_MISSION" --dayzmake "$DAYZMAKE" --output "$ENTRANCE_TEST_MISSION"
```

Für die signierte Straßenergänzung prüft `bind_road_successor_mission.py` dieselbe Erhaltung der vorhandenen Objektbytes und bindet das Missions-Overlay an die neue Terrain-Prüfsumme. Wurde beim Packen der Reserve-Compilerstand ausgewählt, verwende diesen für `--world`.

```bash
python3 "$native/bind_road_successor_mission.py" --prior-world "$ENTRANCE_COMPILER" \
  --world "$ROAD_WORLD_COMPILER" --prior-package "$ENTRANCE_SATELLITE_PACKAGE" --package "$ROAD_TEST_PACKAGE" \
  --mission "$ENTRANCE_TEST_MISSION" --dayzmake "$DAYZMAKE" --output "$ROAD_TEST_MISSION"
```

## Terrain-Builder-Import

Entpacke das Quellpaket und führe den ersten Befehl aus PowerShell im entpackten Ordner aus. Lasse `--pilot .\Pilot` weg, wenn du die Standard-Gebäude der Grundkarte verwenden willst.

```powershell
py -3 .\NativeBuild\build_berlin.py stage --terrain .\TerrainBuilder --work-drive P:\ --pilot .\Pilot
```

Für einen Repository-Checkout ist `tools\dayz_terrain\native_build\build_berlin.py` der Skriptpfad. `--terrain` verweist auf den Ordner mit `manifest.json`, `heightmap.asc` und dem Unterordner `addon\berlinfull`.

### Optionales Luftbild

Ergänze `--textures <Ordner>` um das Luftbildpaket zu verwenden. Der Ordner enthält `satellite_lco.png`, `mask_lca.png` und `photoreal.json`. Der Helfer prüft die Deckung mit dem Berlin-Kartenrahmen, die RGB8-PNG-Köpfe und die mitgelieferten Prüfsummen. Die Quellenangaben des Luftbilds stehen anschließend im `manifest.json` des Importordners. Das Höhenraster und die Objektkoordinaten der Grundkarte gelten auch für diese Variante.

```powershell
py -3 .\NativeBuild\build_berlin.py stage --terrain .\TerrainBuilder --work-drive P:\ --pilot .\Pilot --textures .\Textures\16K
```

Ergänze `--labels .\Wayfinding` für die optionalen Kartennamen. Der Ordner enthält `cfgNames.hpp` und `labels.json` mit Positions- und Quellenangaben. Der Helfer setzt die geprüfte Beschriftung in die Addon-Quellen für die native DayZ-2D-Karte ein. [Kartenbeschriftung](../native_labels/README.md)

Ergänze `--bridge .\Bridge` für ein einzelnes Brückenpaket. Für mehrere Brücken kannst du den Parameter wiederholen.

```powershell
py -3 .\NativeBuild\build_berlin.py stage --terrain .\TerrainBuilder --work-drive P:\ `
  --bridge .\BridgeSouth --bridge .\BridgeNorth
```

Der Helfer prüft P3D, Texturen, Kartenrahmen, absolute Position und Template-Zuordnung für jedes Paket. Die Modelle landen gemeinsam in `P:\riffy\berlinfull\models\bridge`. Gleichnamige Texturen werden einmal übernommen, wenn ihre Prüfsummen übereinstimmen. Jedes Brückenmodell benötigt einen eigenen Dateinamen. Beim Packen prüft der Helfer die Modelle und Texturen aller Brücken im PBO. [Monbijoubrücke und Prüfung](../native_bridge/README.md)

Wähle die beiden Bilder aus derselben Variante. Das Luftbildpaket mit 16.384 × 16.384 Pixeln entspricht 3 m/Pixel. Das Paket mit 8192 × 8192 Pixeln entspricht 6 m/Pixel und eignet sich als Ausweichoption, wenn Terrain Builder beim größeren Paar an die Speichergrenze kommt. Prüfe mit der aktuellen DayZ-Tools-Version die Randkacheln, Übergänge und generierten Layer. [DayZ-Patchnotes zu Terrain Builder](https://dayz.com/article/game-update/dayz-badlands-out-now/dayz-steam-patch-notes)

Für ein bereits natives lokales Testpaket kann `package_terrain_satellite_overlay.py` verifizierte DXT1-Stage0-Texturen übernehmen. Der Helfer verlangt die ursprünglichen PAA-Prüfsummen und die zugehörigen Masken und Materialien im kompilierten Weltstand. Er packt nur das Terrain-PBO neu. Die native WRP und die übrigen signierten Archive bleiben bytegleich. Die Ansicht in DayZ bleibt Teil der Spielabnahme.

```bash
python3 "$native/package_terrain_satellite_overlay.py" --parent "$LOCAL_TEST_PACKAGE" \
  --overlay "$VERIFIED_NATIVE_LAYER_OVERLAY" --dayzmake "$DAYZMAKE" \
  --private-key "$PRIVATE_KEY" --public-key "$PUBLIC_KEY" --output "$SATELLITE_TEST_PACKAGE"
```

### Mapframe und WRP

1. Speichere das Terrain-Builder-Projekt in `P:\riffy\berlinfull_import`. Importiere dort Höhenraster, Satellitenbild und Maske mit dem Mapframe bei Ost 200.000 m und Nord 0 m. Das Gelände misst 49.152 × 49.152 m bei 4096 × 4096 Höhenzellen à 12 m. Stelle die Bildgröße und Auflösung nach `textureGrid` im Importmanifest ein. Verwende zunächst Texturlayer von 48 m, Satellitenkacheln von 1024 px und einen gewünschten Overlap von 16 px. Kontrolliere den von Terrain Builder berechneten tatsächlichen Overlap.
2. Generiere die Layer aus `P:\riffy\berlinfull\source\layers.cfg` in `P:\riffy\berlinfull\data\layers`. Öffne Buldozer, kontrolliere die Geländeauflage und prüfe, ob im Ausgabeordner `.paa` und `.rvmat` vorliegen.
3. Importiere `BerlinFull.tml` aus `P:\riffy\berlinfull_import`. Für die Grundkarte liegen dort die beiden `objects-*.txt`. Beim Pilotbau verwende für beide Objektlisten den Unterordner `pilot`. Lege anhand von `template-names.csv` die zusätzlichen Terrain-Builder-Templates an. Die Modelle dafür liegen in `P:\riffy\berlinfull\models\pilot`. Importiere jede Objektliste über **File → Import → Objects** auf eine eigene Ebene und wähle unter **Advanced** die Option **Absolute**. Ziehe die Dateien nicht in die Ansicht, da Terrain Builder dann die absolute Höhe nochmals zur Geländehöhe addiert. Das gilt auch für `pilot\terrain-builder-pilot.txt`. [Terrain Builder · Objektimport](https://community.bistudio.com/wiki/Arma_3%3A_Common_Terrain_Creation_Problems#Import_objects_from_Eden_to_Terrain_Builder)
4. Lege je Brücke das Template aus `template-names.csv` an und importiere die zugehörige `terrain-builder-bridge.txt` mit **Absolute**. Bei einem Brückenpaket liegen beide Dateien direkt in `P:\riffy\berlinfull_import\bridge`. Bei mehreren Paketen hat jedes Modell dort seinen eigenen Unterordner. Überprüfe die Rampenübergänge und exportiere das WRP nach `P:\riffy\berlinfull\berlinfull.wrp`.

Das Staging erwartet neue Zielordner. Bereits vorhandene Terrain-Builder-Projekte können direkt ab dem WRP-Export weiterverwendet werden. [Terrain Builder und Buldozer](https://community.bistudio.com/wiki/DayZ:Buldozer_for_Terrain_Builder)

Prüfe vor der Binarisierung in Buldozer Gebäude unmittelbar von der Straßenseite. Beim Haus am Potsdamer Platz bei DayZ X 21.673,810 / Z 22.986,048 liegt der Geländeanker bei rund 35 m. Die WRP-Objektmatrix enthält zusätzlich den Modellmittelpunkt von 2,73 m. Ein Wert um 72,65 m zeigt eine doppelt angewendete Geländehöhe. Prüfe mindestens je ein Standardhaus, ein Pilotgebäude und einen Brückenanschluss im exportierten Stand. Exportiere danach die Loot-Positionen und generiere die Navigation mit derselben Geländeversion.

`--pilot` unterstützt das ursprüngliche Paket mit zwölf Modellen und erweiterte Pakete mit Wahrzeichen. Das Feld `pilotModels` in `Pilot\manifest.json` nennt für ein erweitertes Paket die vollständige Liste der Modellnamen, jeweils im Format `berlin_*.p3d`. Der Helfer gleicht die Dateien in `Pilot\models` und jede Modellzuordnung in `template-names.csv` mit der Liste ab. `pilotTextures` nennt die mitgelieferten Gebäudetexturen.

## Mod packen und signieren

Passe den Steam-Pfad an deine Installation an. Verwende ein vorhandenes Schlüsselpaar oder führe `keygen` einmalig mit einem neuen lokalen Verzeichnis aus. Verwahre die Datei `.biprivatekey` im lokalen Schlüsselverzeichnis.

```powershell
$tools = 'C:\Program Files (x86)\Steam\steamapps\common\DayZ Tools'
$keys = Join-Path $env:LOCALAPPDATA 'Riffy\BerlinKeys'
py -3 .\NativeBuild\build_berlin.py keygen --tools $tools --out $keys
```

Das Ausgabeverzeichnis in diesem Beispiel wird beim erfolgreichen Build angelegt. Verwende für einen weiteren Build einen neuen übergeordneten Ordner.

```powershell
py -3 .\NativeBuild\build_berlin.py build --work-drive P:\ --tools $tools `
  --private-key (Join-Path $keys 'riffy_berlin.biprivatekey') `
  --public-key (Join-Path $keys 'riffy_berlin.bikey') `
  --out .\Release\@BerlinFull
```

Der Helfer setzt den Prefix `riffy\berlinfull`. Er verlangt im PBO eine binäre Konfiguration, das WRP und generierte Terrain-Layer. Bei einem Pilotbau prüft er außerdem die P3D-Modelle und die im Pilotmanifest aufgeführten Gebäudetexturen. Anschließend signiert `DSSignFile` das Archiv. `DSCheckSignatures` prüft es mit dem öffentlichen Schlüssel. `@BerlinFull` enthält danach `addons\berlinfull.pbo`, die passende `.bisign`, `keys\*.bikey` und `mod.cpp`. [Addon Builder](https://community.bistudio.com/wiki/Addon_Builder) · [DSCreateKey](https://community.bistudio.com/wiki/DSCreateKey) · [DSSignFile](https://community.bistudio.com/wiki/DSSignFile) · [DSCheckSignatures](https://community.bistudio.com/wiki/DSCheckSignatures)

Wenn die installierte Addon-Builder-Version ihre Texturoptionen über die Oberfläche benötigt, packe `P:\riffy\berlinfull` dort in einen leeren Ausgabeordner. Verwende den gleichen Prefix und aktiviere **Binarize** sowie **Binarize all textures**. Übergib dann die erstellte `berlinfull.pbo` mit `--existing-pbo <Pfad>` zusätzlich zum obigen `build`-Aufruf. Die Archiv- und Signaturprüfung läuft auch in diesem Ablauf. [DayZ Terrain Sample](https://community.bistudio.com/wiki/DayZ:Terrain_sample)

Die Paketprüfung läuft vor dem Riffy-Start. Zur Spielprüfung gehören anschließend der DayZ-Start mit dem Terrain-Mod, der Central-Economy-Export in DayZDiag und ein Client-Beitritt mit demselben signierten Mod.

## Linux-Prüfbuild

`binarize-linux.sh` verwendet eine separate Proton-Umgebung mit einem eigenen `P:` und einem unveränderten SHA-256-Eingabemanifest. Der Aufruf ohne Modus kompiliert die editierbare Berlin-WRP. Die Modi `--bridge` und `--city-model` kompilieren ein einzelnes Modell. Für `--city-model` folgt auf das Build-Verzeichnis die Kachel, zum Beispiel `lod2_389_5818`, und dann der P3D-Dateiname. Bei einem blockierenden Steam-Linux-Runtime-Start kann der isolierte Präfix mit `RIFFY_PROTON_HOST=1` direkt über Proton laufen.

Mit `--city-group BUILD lod2_389_5818` kompiliert ein Aufruf alle P3D-Modelle der Kachel aus demselben isolierten Projekt. Lege für die Gruppe nur die vorgesehenen Modelldateien in den Kachelordner und führe jede Datei in `inputs.sha256` auf. Die Prüfung erwartet für jedes Modell eine neue ODOL-Datei. Der Gruppenversuch mit zwei Rust-Modellen, darunter das Gebäude mit Obergeschoss, bestand in 65 Sekunden bei 712 MiB maximalem Gruppenverbrauch. [Binarize-Aufruf und Dateimaske](https://community.bistudio.com/wiki/Binarize)

Der gestartete Windows-Batch protokolliert den Rückgabewert des Compilers zusätzlich zum Rückgabewert von Proton. Ein vollständiger Potsdamer Kachelversuch schrieb alle 539 Ausgabedateien, endete aber über Proton mit Status 247. Zwei separat kompilierte Modelle aus derselben Kachel lieferten anschließend beide Rückgabewerte als 0 und waren bytegleich mit den entsprechenden Ausgaben des ersten Versuchs. Die Statusprüfung und die unabhängige Prüfung der vollständigen Geometrie bleiben für den Paketbau erforderlich.

Für eine native Berlin-WRP vergleicht `riffy-berlin-city check-bake QUELLE.wrp NATIV.wrp --physical` die Binarize-Ausgabe mit der editierbaren Quelle. Geprüft werden das Kartenraster, sämtliche 16.777.216 Höhenwerte, die Materialpalette, alle 1.048.576 Materialzellen sowie sämtliche Objekt-IDs, Transformationen und indizierten Modellpfade. Die Höhenwerte werden aus dem vollständigen LZO-Datenblock gelesen. Die beiden Werte jedes Materialblatts gelten für zwei benachbarte X-Zellen.

Laufen zwei unabhängige Durchläufe mit exakt gleichen Eingaben im Windows-Compiler erfolgreich bis zum Ende und beendet Proton beide mit Status 247, kann `assemble_staged_city_world.py --confirm-native-finish ZWEITER_BUILD` ein signiertes Offline-Diagnosepaket erzeugen. Das setzt den gespeicherten Windows-Exitmarker 0 und eine vollständige Geometrieprüfung für beide Ausgaben voraus. `diagnostic-compiler-recovery.json` hält beide Ausgabedatei-Prüfsummen und den Proton-Status fest. Zur Freigabe gehört die Abnahme des vollständigen Kartenstands in DayZ.

Für den geprüften Potsdamer Stand behielt der Importer alle umliegenden Rasterwerte, ersetzte einen überlappenden Platzhalter und setzte das amtliche Hausmodell und den vermessenen Brückenkörper nativ in die Welt. Die kompilierte WRP bewahrte alle 288.498 Objekt-IDs und Positionen. Der [Paketkatalog](PACKAGE-CATALOG.md) bestätigte 42 eigene Modellpfade in zwei signierten PBOs. Der Server prüft die tatsächliche Gebäudeklasse und die Auflageflächen separat.
### Geprüfte Stadtplatzierungen in die WRP übernehmen

Erzeuge mit `riffy-berlin-city model-plan` aus den amtlichen `placements.json`, der exakten 1WZD-Quellkarte und den verfügbaren Standard-ODOLs einen Plan. Der Plan enthält die SHA-256 der Quell-WRP. `compose` schreibt daraus eine neue 1WZD-Datei. Der unabhängige Prüflauf liest beide Dateien, prüft die Bytes der erhaltenen Objekte und des Gelände- und Materialbereichs und berechnet die Anker aus den kompilierten ODOL-Mittelpunkten zurück. Er prüft die alten Standardmodell-Umrisse gegen die amtlichen Grundrisse mit Shapely. Weitere erhaltene Modelle werden anhand ihres Ortsankers erfasst.

```bash
python3 tools/dayz_terrain/native_build/verify_city_wrp.py \
  --source "$SOURCE_WRP" --world "$WORLD/berlinfull.wrp" \
  --plan "$WORLD/plan/import-plan.json" --placements "$PLACEMENTS" \
  --model-index "$TILE/shard/city-model-index.json" \
  --models "$WORLD/model-root" --stock "$STOCK_MODELS" \
  --out "$WORLD/verified-world.json"

bash tools/dayz_terrain/native_build/stage_city_world.sh \
  "$PREVIOUS_WORLD_BUILD" "$WORLD" "$TILE" "$CITY_IMPORTER" "$NEW_BUILD"
```

Der zweite Befehl erzeugt einen separaten Build-Ordner mit den bisherigen Welt- und Materialquellen, einer Kopie des vorbereiteten Proton-Profils und den geprüften signierten Gebäudepaketen. Jeder Stadtmodellpfad in der WRP muss durch einen der übergebenen Indizes belegt sein. Der Befehl prüft die Archivprüfsummen, PBO-Namensräume, Modellpfade und die Prüfsummen aller kompilierten Modelle und Konfigurationen. Alle Pakete verwenden denselben öffentlichen Signaturschlüssel. Gemeinsame Gelände-Texturen und Standardmodelle bleiben als verifizierte Quellen verlinkt. `inputs.sha256` und `status.txt` belegen die fertige Vorbereitung für die separate Binarize-Ausführung.

Ein Paketordner kann einen gemeinsamen `shard/city-model-index.json` für mehrere Kacheln enthalten. Seine `proof.json` enthält `cityModelIndexSha256`, `signatureVerifiedWithFixtureKey: true` und in `archivesSha256` die exakten PBO-Dateinamen mit ihren Prüfsummen. Der bisherige Beleg mit `archiveSha256` gilt für einen Index mit einer Kachel. Bei mehreren Paketordnern folgen die weiteren Ordner nach `NEW_BUILD`. In diesem Fall listet `modelIndexSha256s` im Weltbeleg die Prüfsummen aller übergebenen Indizes auf. Die Artefakte jedes Indizes liegen dann in einem eigenen Ordner unter `dependency-artifacts/by-index`.

Für `LoD2_389_5818` bestätigte der Prüflauf 539 neue amtliche Platzierungen, 225 geografisch überlappende Standardmodelle und einen ersetzten früheren Stadtmodell-Eintrag. 288.272 übrige Objekte und die 69.252.618 Bytes der Gelände- und Materialdaten stimmen mit der Quellkarte überein. Die größte Abweichung durch 32-Bit-Rundung betrug 0,969 mm horizontal und 0,0019 mm vertikal. Die geprüften Standardmodell-Umrisse ergeben keine weitere Überlappung. Innerhalb der neuen Grundrisse liegt auch kein Anker eines erhaltenen weiteren Objekts. Der folgende native Build und die Spielprüfung sind gesonderte Schritte.

Eine geprüfte Gebäudegruppe aus mehreren Kacheln lässt sich mit `build_screened_city_successor.py` auf einen signierten Straßen-, Wasser- oder Gebäudestand übernehmen. Der Helfer verlangt die geprüfte WRP-Ergänzung und genau die zugehörigen signierten Archive. Bestehende Standorte und Modellarchive bleiben erhalten. Vor dem Packen vergleicht der native WRP-Rückleser das Raster, die Materialien und alle Objekttransformationen mit der editierbaren Karte.

```bash
python3 "$native/build_screened_city_successor.py" stage "$BASE_COMPILER" "$PARENT_PACKAGE" \
  "$SCREENED_WORLD" "$SIGNED_SHARDS" "$NEW_COMPILER" --dayzmake "$DAYZMAKE" --public-key "$PUBLIC_KEY"
bash "$native/binarize-linux.sh" "$NEW_COMPILER"
python3 "$native/build_screened_city_successor.py" sign "$NEW_COMPILER" "$PARENT_PACKAGE" \
  "$SIGNED_SHARDS" "$SUCCESSOR_PACKAGE" --importer "$CITY_IMPORTER" --dayzmake "$DAYZMAKE" \
  --public-key "$PUBLIC_KEY" --private-key "$PRIVATE_KEY"
```

`prepare_screened_city_loot.py` bindet die vorgeschlagenen Bodenpunkte an dieselben Gebäude-IDs, Modellpfade und WRP-Anker. Die erzeugten kleinen Prüfsätze gehen über `prepare-loot-survey-set.py` und `loot-probe-plan` in die native Bodenprüfung. Die Signierung und die Quellpunkte allein bestätigen die Platzierung von Loot im Spiel noch nicht.

### Straßen, Reviere und Navigation gemeinsam prüfen

`prepare_reviewed_encounter_sites.py` braucht die editierbare WRP, ihren signierten Nachfolger und die dazugehörige Loot- und Fahrzeugmission. Der Helfer prüft Infiziertenzonen an amtlichen Straßenachsen nahe platzierter Loot-Gruppen. Die nächstgelegene amtliche Bebauung bestimmt den passenden Stock-Eventtyp. Reh- und Wildschweinreviere verwenden getrennte Ruhe- und Futterzonen innerhalb kartierter Waldflächen. Alle Zonen müssen vollständig im jeweiligen Bezirk liegen, Abstand zur amtlichen Gewässerfläche halten und den Gefällecheck im nativen 12-m-Raster bestehen.

```bash
python3 "$native/prepare_reviewed_encounter_sites.py" --riffy "$RIFFY" --vanilla "$STOCK_MISSION" \
  --package "$SIGNED_WORLD" --stage "$EDITABLE_WORLD" --mission "$VERIFIED_MISSION" \
  --districts "$DISTRICTS" --localities "$LOCALITIES" --water "$WATER_POLYGONS" \
  --woodland "$WOODLAND_GEOJSONL_GZ" --roads "$OFFICIAL_ROAD_PAGES" \
  --urban-structure "$OFFICIAL_URBAN_STRUCTURE_PAGES" --output "$ENCOUNTER_REVIEW"

python3 "$native/combine_reviewed_navigation_tiles.py" \
  --encounters "$ENCOUNTER_REVIEW/proof.json" --routes "$DOOR_ROUTES/route-plan.json" \
  --output "$COMBINED_NAV_PLAN"
```

`ce-preview` enthält die zusätzlichen Territorien und die vorgeschlagenen aktiven Ereignisse. Die vorhandenen Loot-Dateien und der feste Fahrzeugspawn sind im Beleg verankert. Die TSV-Datei führt die benötigten 50-m-Kacheln im Format des Riffy-Batchwerkzeugs auf. Für eine aktive Mission brauchen die Zonen eine Aufnahme auf diesem signierten Weltstand, nichtleere Navmesh-Kacheln an den vorgesehenen Positionen und einen Spieltest der KI und der Central Economy.
