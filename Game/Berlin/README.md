# Berlin · Stadtgelände

Ein eigenständiges, offline spielbares Godot-Projekt für den gesamten Berliner Kartenrahmen von 49,152 × 49,152 km im Maßstab 1:1. Du startest am Südufer der Monbijoubrücke und folgst der Route über die Museumsinsel bis zum Monbijoupark. Über die Karte kannst du in alle zwölf Bezirke reisen oder mit **Zum Spreeufer** direkt an der Schwimmstrecke starten.

## Start

Starte die ausführbare Datei aus dem Windows- oder Linux-Paket. Für Änderungen öffne `project.godot` aus dem Projektpaket in Godot 4.7.2 und drücke **F6** in `world/main.tscn` oder **F5**. Das Projektpaket enthält auch die vorbereiteten Geländekacheln und Gebäudedaten.

| Taste | Aktion |
|---|---|
| WASD oder Pfeiltasten | Gehen |
| Maus | Umsehen |
| Shift | Sprinten |
| Leertaste | Springen oder im Wasser auftauchen |
| C | Tauchen |
| M oder Esc | Karte und Bezirksauswahl |
| R | Zum aktuellen Startpunkt zurück |

## Welt für eigene Spiele verwenden

`world/main.tscn` verbindet die Welt mit dem Spieler und der Erkundungsoberfläche. `world/terrain.gd` lädt Fototexturen, Gelände, Nahkollisionen und Vegetation aus `assets/terrain`. `world/buildings.gd` lädt die Gebäude aus `assets/city`. `world/exact_city.gd` lädt die amtlichen Gebäudegeometrien in Mitte. `world/monbijou.gd` enthält die texturierten Detailmodelle und die beiden begehbaren Brücken. `world/spree.gd` stellt Wasseroberfläche und Uferzugänge bereit.

Das Terrain umfasst 1.024 Kacheln. Es nutzt das 12-m-Höhenraster und das flächendeckende amtliche Luftbild aus dem BerlinFull-Projekt. Die 924 Basiskacheln enthalten 641.315 vereinfachte Gebäudevolumen mit Außenkollisionen. Neun zusätzliche Quadratkilometer in Mitte zeigen 9.909 Gebäude mit amtlichen Dach- und Wandgeometrien sowie prozeduralen Oberflächen. An 19 Standorten kommen 38 detailliert texturierte Gebäudeteile hinzu. Für sieben Dachtexturen verwendet das Spiel Berliner TrueDOP-Luftbilder. Die Gebäudedaten bilden die äußeren Hüllen ab. Die Brückenunterseiten sind modelliert.

Der 292 m lange Spielabschnitt der Spree hat eine georeferenzierte Wasserfläche, einen für das Spiel modellierten Flussgrund und zwei begehbare Uferzugänge. Du kannst vom einen Ufer ins Wasser gehen, tauchen und am anderen Ufer aussteigen. Rund um die Spree und beide Brücken nutzt das Gelände ein amtliches Luftbild mit 20 cm Bodenauflösung. Weitere Straßen und Gewässer erscheinen im flächendeckenden Luftbild der Karte.

Die Koordinaten verwenden einen lokalen Ursprung bei E 391500, N 5820500 in EPSG:25833. X zeigt nach Osten, Z nach Süden und Y nach oben. Zur Umrechnung aus BerlinFull-DayZ gilt `X = DayZ-X − 23500` und `Z = 24500 − DayZ-Z`. Modelle und Anschlüsse passen dadurch in denselben geografischen Rahmen. Der native DayZ-Build verwendet seinen eigenen Import und seine eigene Toolchain. [DayZ-Terrain-Build](https://github.com/alexlanderzander/MAP/blob/berlin-dayz/Documentation~/DAYZ_BERLIN.md)

## Prüfung

```bash
godot --headless --path . --editor --import --quit
godot --headless --path . --fixed-fps 120 -- --self-test
```

Der Selbsttest prüft die Deckkollisionen beider Brücken und läuft sie in beide Richtungen ab. Er prüft das Laden der neun Detailkacheln und die Landung in allen zwölf Bezirken. Mit dem Spielercontroller geht er danach ins Wasser, taucht ab, taucht wieder auf und verlässt den Fluss über die gegenüberliegende Rampe.

## Daten erneut bereitstellen

Die Exportbefehle laufen vom MAP-Repository aus. Der Terrainexport benötigt GDAL, NumPy und Pillow. Für die Gebäude- und Wassergeometrie wird zusätzlich `mapbox-earcut` verwendet. Der Wasserexport benötigt auch die GDAL-Python-Bindings. Die erforderlichen Quellordner stehen im BerlinFull-Quellworkflow. [BerlinFull-Quellworkflow](https://github.com/alexlanderzander/MAP/blob/berlin-dayz/Documentation~/DAYZ_BERLIN.md)

```bash
/usr/bin/python3 Game/Berlin/tools/export_terrain.py \
  --terrain GeneratedBerlin/DayZ-PBF \
  --orthophoto GeneratedBerlin/DayZ-Photoreal/Textures/8K \
  --out Game/Berlin/assets/terrain
python3 Game/Berlin/tools/stage_city.py
```

```bash
python3 Game/Berlin/tools/export_native_details.py \
  --south GeneratedBerlin/DayZ-Bridge/design-final \
  --north GeneratedBerlin/DayZ-Bridge/design-north \
  --bridge-textures GeneratedBerlin/DayZ-Bridge/Bridge-final/texture_sources \
    GeneratedBerlin/DayZ-Bridge/BridgeNorth/texture_sources \
  --landmarks GeneratedBerlin/DayZ-Landmarks/geometry.json \
  --facade-textures GeneratedBerlin/DayZ-Landmarks/buildings/texture_sources \
  --roof-atlases GeneratedBerlin/DayZ-Landmarks/RoofAtlases \
  --out Game/Berlin/data/native_details
python3 Game/Berlin/tools/export_exact_city.py
python3 Game/Berlin/tools/export_spree.py \
  --source GeneratedBerlin/NativeWater/Spree-Monbijou \
  --out Game/Berlin/data/spree.json
```

Die kompilierten Spielpakete werden mit den mitgelieferten Godot-Exportprofilen erzeugt. [Datenquellen](DATENQUELLEN.md)
