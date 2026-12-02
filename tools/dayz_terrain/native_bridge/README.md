# Südliche Monbijoubrücke für DayZ

Der Blender-Export erzeugt neben der `.blend` ein editierbares MLOD-Quellmodell, eine absolute Terrain-Builder-Platzierung und ein Manifest. Das Modell hat Resolution, Roadway, Geometry, View Geometry und Fire Geometry. Weise beim Import den Modellnamen ohne `.p3d` als Terrain-Builder-Template zu und importiere die Platzierung mit **Absolute** als Höhe. [Bohemia · LODs](https://community.bistudio.com/wiki/LOD) · [DayZ · Kartenobjekte](https://community.bistudio.com/wiki/DayZ:Configuring_2D_Map)

Die Südbrücke ist ein historischer Steinbogen mit 18 m Nennlänge und 14 m Breite. Die OSM-Gehachse einschließlich Landungen misst 24,57 m. Das Modell folgt der aus zwei amtlichen 1-m-Oberflächenmodellen abgeleiteten Deckhöhe von rund 35,97 bis 36,43 m NHN. Die Bogenunterseite und die Balustraden sind stilisiert. Die seitlichen Rampen verlängern das Modell um 8 m und 12 m, um das 12-m-Raster der Spielwelt zu treffen. Die Geländehöhen wurden an 570 Punkten mit der begehbaren Fläche abgeglichen. [Amtliche Brückenliste](https://www.berlin.de/sen/uvk/_assets/verkehr/infrastruktur/brueckenbau/masterplan-bruecken-berlin/mpb_anhang_1_brueckenliste_bestand.pdf) · [OSM-Gehachse](https://www.openstreetmap.org/way/23852038)

Verwende beim Windows-Import `--bridge .\Bridge`. Die P3D- und PAA-Dateien landen unter `P:\riffy\berlinfull\models\bridge`. `berlinfull_import\bridge\template-names.csv` und `terrain-builder-bridge.txt` enthalten die exakte Zuordnung und Platzierung. Im Spiel prüft die optionale Messung die Treffer auf dem eingebauten Roadway-Modell. Teste danach die Überquerung in beiden Richtungen. [Nativer Build](../native_build/README.md) · [DayZDiag-Probe](probe.md)

## Quelldaten und Export

Der Geometrieexport `design_bridge.py` verwendet den mitgelieferten georeferenzierten Brückenbericht. Er enthält die zwei geprüften Oberflächenprofile aus bDOM1 Sommer 2025 und dem laserbasierten DOM1 2021. Für die Anschlussrampen benötigt der Export das ursprüngliche `berlin-height.tif` und für die optionale Wasserprobe den `spree-manifest.json` aus dem Spree-Piloten.

```bash
/usr/bin/python3 tools/dayz_terrain/native_bridge/design_bridge.py \
  --survey /path/to/monbijou-bridge-evidence.json \
  --terrain GeneratedBerlin/DayZ-PBF/berlin-height.tif \
  --water GeneratedBerlin/NativeWater/Spree-Monbijou/spree-manifest.json \
  --out GeneratedBerlin/DayZ-Bridge/design
```

`name` ist der kleingeschriebene Modellname `berlin_*`. `originUtm` enthält Ost, Nord und die absolute Höhe des Modellursprungs in Metern. `visual`, `roadway` und jeder Eintrag in `colliders` enthalten `vertices` mit lokalen Meterkoordinaten in der Reihenfolge Ost, Nord, oben und `faces` mit nullbasierten, gegen den Uhrzeigersinn geordneten Dreiecks- oder Vierecksindizes. `visual.material` enthält pro Fläche einen Eintrag aus `stone`, `dark_stone`, `grit`, `deck`, `metal`, `rail`, `support` und `joint`.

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
