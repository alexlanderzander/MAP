# Monbijoubrücke für DayZ

Der Blender-Export erzeugt neben der `.blend` ein editierbares MLOD-Quellmodell, eine absolute Terrain-Builder-Platzierung und ein Manifest. Das Modell hat Resolution, Roadway, Geometry, View Geometry und Fire Geometry. Weise beim Import den Modellnamen ohne `.p3d` als Terrain-Builder-Template zu und importiere die Platzierung mit **Absolute** als Höhe. [Bohemia · LODs](https://community.bistudio.com/wiki/LOD) · [DayZ · Kartenobjekte](https://community.bistudio.com/wiki/DayZ:Configuring_2D_Map)

Die Südbrücke ist ein historischer Steinbogen mit 18 m Nennlänge und 14 m Breite. Ihre OSM-Gehachse einschließlich Landungen misst 24,57 m. Die Nordbrücke ist eine stählerne Hohlkastenbrücke von 2006 mit 41,5 m Nennlänge und 14,52 m Breite. Die nördliche Gehachse misst 40,05 m. Die Modelle folgen den Höhen aus zwei amtlichen 1-m-Oberflächenmodellen. Die Unterseiten, Balustraden und Materialien sind stilisiert. [Amtliche Brückenliste](https://www.berlin.de/sen/uvk/_assets/verkehr/infrastruktur/brueckenbau/masterplan-bruecken-berlin/mpb_anhang_1_brueckenliste_bestand.pdf) · [OSM · Südbrücke](https://www.openstreetmap.org/way/23852038) · [OSM · Nordbrücke](https://www.openstreetmap.org/way/23852032)

Die modellierten Rampen sind an das 12-m-Terrain angepasst. Auf der Museumsinsel verbindet ein 6,63 m langer trockener Bodenabschnitt die beiden Rampen. Der zusammenhängende Weg ist für den Spieltest durch neun Kontrollpunkte markiert. [OSM-Gehachse Museumsinsel](https://www.openstreetmap.org/way/23852035) · [Test beider Überquerungen](walk_route.md)

Verwende beim Windows-Import `--bridge .\BridgeSouth --bridge .\BridgeNorth`. Die P3D- und PAA-Dateien landen gemeinsam unter `P:\riffy\berlinfull\models\bridge`. Die Unterordner von `berlinfull_import\bridge` enthalten je `template-names.csv` und `terrain-builder-bridge.txt` für die exakte Zuordnung und Platzierung. Die optionale DayZDiag-Messung fragt das unter den Füßen erkannte Roadway-Modell ab. [Nativer Build](../native_build/README.md) · [Messung einzelner Brückenpunkte](probe.md)

## Quelldaten und Export

Der Geometrieexport `design_bridge.py` verwendet den mitgelieferten georeferenzierten Brückenbericht. Er enthält die zwei geprüften Oberflächenprofile aus bDOM1 Sommer 2025 und dem laserbasierten DOM1 2021. Für die Anschlussrampen benötigt der Export das ursprüngliche `berlin-height.tif` und für die optionale Wasserprobe den `spree-manifest.json` aus dem Spree-Piloten.

```bash
/usr/bin/python3 tools/dayz_terrain/native_bridge/design_bridge.py \
  --survey /path/to/monbijou-bridge-evidence.json \
  --terrain GeneratedBerlin/DayZ-PBF/berlin-height.tif \
  --water GeneratedBerlin/NativeWater/Spree-Monbijou/spree-manifest.json \
  --span south --out GeneratedBerlin/DayZ-Bridge/design-south
```

Verwende für die Nordbrücke `--span north --out GeneratedBerlin/DayZ-Bridge/design-north`. Die nördliche Deckhöhe verwendet zusätzlich Messungen zwei Meter neben der Achse, um Störpunkte aus beiden Oberflächenmodellen abzufangen. Der Positionsabgleich prüft die getrennten Roadway-Flächen und den Kontrollpunkt dazwischen.

`name` ist der kleingeschriebene Modellname `berlin_*`. `originUtm` enthält Ost, Nord und die absolute Höhe des Modellursprungs in Metern. `visual`, `roadway` und jeder Eintrag in `colliders` enthalten `vertices` mit lokalen Meterkoordinaten in der Reihenfolge Ost, Nord, oben und `faces` mit nullbasierten, gegen den Uhrzeigersinn geordneten Dreiecks- oder Vierecksindizes. `visual.material` enthält pro Fläche einen im Exporter definierten Materialnamen wie `stone`, `granite` oder `sett`.

Die Roadway-Normalen zeigen nach oben. Jede Kollisionskomponente ist ein geschlossenes konvexes Volumen mit nach außen zeigenden Normalen. Halte die Roadway-Fläche oberhalb der Deckkollision und innerhalb der Geländer. Jede Roadway-Fläche referenziert die DayZ-Oberfläche `dz\surfaces\data\roadway\concrete_ext.paa`. [Bohemia · Roadway und Geometry](https://community.bistudio.com/wiki/LOD#Roadway) · [DayZ · Surfaces](https://community.bistudio.com/wiki/DayZ:Surfaces)

```bash
blender --background --factory-startup --threads 1 --python-exit-code 1 \
  --python tools/dayz_terrain/native_bridge/build_p3d.py -- \
  --geometry /path/to/bridge.json \
  --exporter /path/to/Arma3ObjectBuilder \
  --out /path/to/new/Bridge
```

Mit `--dayzmake /path/to/dayzmake` erzeugt der Export eigene prozedurale Stein-, Asphaltgrit- und Metall-Texturen als PNG und DXT1-PAA. Er packt die PNGs in die Blender-Datei und weist den sichtbaren Flächen metrische UVs zu. Für DayZ gehören die erzeugten PAAs mit dem P3D in `P:\riffy\berlinfull\models\bridge`. Der Export ohne diese Option verwendet prozedurale Vollfarben im P3D. [Arma 3 Object Builder](https://github.com/MrClock8163/Arma3ObjectBuilder/commit/9f2b8bc2320688a4c817be3650278c5f9122ce0d) · [dayzmake](https://github.com/bzed/dayzmake/tree/v3.2.1)

Der Export liest das MLOD wieder ein und prüft LODs, Achsen, Koordinaten, Flächenorientierung, Kollisionsgruppen und die Texturreferenzen. Plane den anschließenden Buldozer- und DayZDiag-Test mit den Rampenübergängen, Geländerkollisionen und Fußschritten auf dem Brückendeck ein. [DayZ · Buldozer](https://community.bistudio.com/wiki/DayZ:Buldozer_for_Terrain_Builder) · [DayZ · Diag-Menü](https://community.bistudio.com/wiki/DayZ:Diag_Menu)

## Fahrbahnmessung der George-C.-Marshall-Brücke

`verify_marshall_pavement.py` rekonstruiert die gemessene Fahrbahnreferenz für den ALKIS-Umriss `DEBE01YYK0002KjJ`, die Straßenachse `299250` und `cm_fahrbahn.53560`. Das Skript benötigt NumPy und Shapely 2. Die drei benötigten Dateien liegen im lokalen Verzeichnis `central-marshall-bridge-source` des Berliner 2026-Teststands. Der Dateihash jeder Eingabe ist im Skript hinterlegt. Der Geodatensatz bestätigt ETRS89/UTM 33N und Höhen nach DHHN2016. [Berliner Laserscandaten](https://daten.berlin.de/datensaetze/airborne-laserscanning-als-primare-3d-laserscan-daten-f4a8997d)

```bash
python3 tools/dayz_terrain/native_bridge/verify_marshall_pavement.py \
  --points /path/to/central-marshall-bridge-source/als-verification/point-subset.npz \
  --geometry /path/to/central-marshall-bridge-source/verification-kit/bridge-horizontal-candidate.geojson \
  --metadata /path/to/central-marshall-bridge-source/als-verification/las-archive-feed-metadata.xml \
  --out /path/to/new/Marshall-Pavement
```

Eine Messzelle von 0,75&nbsp;m wird nur verwendet, wenn die Medianhöhen von mindestens zwei Befliegungsstreifen innerhalb von 10&nbsp;cm übereinstimmen. Die Prüfung hält für jede Fahrbahnseite abwechselnd ganze Ein-Meter-Stationen zurück und vergleicht deren Messwerte mit dem berechneten Profil. Sie misst damit die Profilgüte an wiederholt beobachteten Punkten. Die Ausgaben enthalten die Messzellen, die Prüfwerte beider Fahrbahnseiten und ein nach oben offenes Diagnosemodell der gemessenen Oberfläche. Für eine DayZ-Überquerung fehlen die vollständigen Geländeanschlüsse und die geschlossene Kollisionsgeometrie.

`compare_als_pavement.py` vergleicht die Boden- und Oberflächenhöhen aus `riffy-berlin-city als-member` mit bDOM, DGM1 und der gefitteten Fahrbahn an denselben Ein-Meter-Zellzentren. Die tabulatorgetrennte Kontrolltabelle enthält `east`, `north`, `bdom`, `dgm1` und `fitted`. Der Bericht nennt die tatsächlich belegten Zellen und die Höhenabweichungen je Laserscan-Band. Für die Kollisionsprüfung bleibt eine räumlich zugeordnete Messung der Tragwerksunterkante erforderlich.

```bash
python3 tools/dayz_terrain/native_bridge/compare_als_pavement.py \
  "$ALS_TILE_RASTER" "$PAVEMENT_CONTROLS" "$PAVEMENT_ALS_COMPARISON"
```

Für die Stößenseebrücke deckt die amtliche ALS-Kachel `3dm_33_378_5819_1_be.las` alle 1.325 Fahrbahnkontrollen ab. Die daraus ermittelte obere Oberfläche liegt bei 1.189 Kontrollen höchstens 20 cm vom bDOM entfernt. Auf der Ostzufahrt liegen die beiden klassifizierten Bodenzellen bei 50,36 bzw. 50,38 m NHN. Das DGM1 zeigt dort jeweils 50,40 m NHN. Die obere ALS-Oberfläche besteht in dieser Kachel ausschließlich aus Rückläufen der Vegetationsklasse 5. [Abgleich der Fahrbahn](fixtures/stoessenseebruecke/als-pavement-comparison.json) · [Höhenkontrollen der Ostzufahrt](fixtures/stoessenseebruecke/east-approach-controls.json)

## Die beiden Herkulesbrücken zuordnen

`verify_herkules_spans.py` ordnet die beiden amtlichen LoD2-Brückenhüllen den getrennten Einträgen für Platten- und Bogenbrücke in der WSA-Tabelle zu. Das Skript benötigt Shapely 2. Es richtet die Achse des Landwehrkanals anhand von vier benannten Querungen aus und prüft je Brückenhülle, welcher WSA-Eintrag innerhalb von 10&nbsp;m liegt. Der Prüfbericht enthält die Achsenquerungen in EPSG:25833, die Originaldaten der WSA-Tabelle, den Abgleich mit der vorhandenen OSM-Route und die Prüfsummen der Eingaben.

```bash
python3 tools/dayz_terrain/native_bridge/verify_herkules_spans.py \
  --worklist "$central/central-bridge-worklist.json" \
  --nautical "$central/central-marshall-bridge-source/nautical-reference.json" \
  --wsa "$central/central-marshall-bridge-source/als-verification/wsa-2021-reported-underside-controls.json" \
  --connections "$survival_input/coverage-geodata-2/native-connection-candidates.json" \
  --lod2-cache "$source_inventory/LoD2" --out "$new_proof"
```

Die drei Unterkantenhöhen je Querung sind als Angaben der WSA-Tabelle belegt. Für ihre räumliche Zuordnung sind die Lage der Messquerschnitte und die Realisierung des Höhendatums erforderlich. Für befahrbare Übergänge werden zusätzlich Fahrbahnhöhen und Anschlüsse an beiden Enden benötigt.
