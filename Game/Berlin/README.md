# Berlin · Stadtgelände

Ein eigenständiges, offline spielbares Godot-Projekt für den gesamten Berliner Kartenrahmen von 49,152 × 49,152 km im Maßstab 1:1. Du startest am Südufer der Monbijoubrücke und folgst der Route über die Museumsinsel bis zum Monbijoupark. Über die Karte kannst du in alle zwölf Bezirke springen.

## Start

Starte die ausführbare Datei aus dem Windows- oder Linux-Paket. Für Änderungen öffne `project.godot` aus dem Projektpaket in Godot 4.7.2 und drücke **F6** in `world/main.tscn` oder **F5**. Das Projektpaket enthält auch die vorbereiteten Geländekacheln und Gebäudedaten.

| Taste | Aktion |
|---|---|
| WASD oder Pfeiltasten | Gehen |
| Maus | Umsehen |
| Shift | Sprinten |
| Leertaste | Springen |
| M oder Esc | Karte und Bezirksauswahl |
| R | Zum aktuellen Startpunkt zurück |

## Welt für eigene Spiele verwenden

`world/main.tscn` verbindet die Welt mit dem Spieler und der Erkundungsoberfläche. `world/terrain.gd` lädt Fototexturen, Gelände, Nahkollisionen und Vegetation aus `assets/terrain`. `world/buildings.gd` lädt die Gebäude aus `assets/city`. `world/monbijou.gd` enthält die georeferenzierten Detailmodelle und die beiden Brücken mit begehbaren Decks.

Das Terrain umfasst 1024 Kacheln. Es nutzt das 12-m-Höhenraster und das flächendeckende amtliche Luftbild aus dem BerlinFull-Projekt. Die 924 Gebäudekacheln zeigen 641.315 vereinfachte Gebäudevolumen auf Basis amtlicher LoD2-Daten. In Mitte ersetzen echte LoD2-Geometrien 38 Bauteile an 19 Standorten. Die Brückenunterseiten sind modelliert. Straßen und Gewässer sind fotografisch im Gelände sichtbar. Innenräume und Schwimmphysik sind Teil einer möglichen weiteren Spielentwicklung.

Die Koordinaten verwenden einen lokalen Ursprung bei E 391500, N 5820500 in EPSG:25833. X zeigt nach Osten, Z nach Süden und Y nach oben. Zur Umrechnung aus BerlinFull-DayZ gilt `X = DayZ-X − 23500` und `Z = 24500 − DayZ-Z`. Modelle und Anschlüsse passen dadurch in denselben geografischen Rahmen. Der native DayZ-Build verwendet seinen eigenen Import und seine eigene Toolchain. [DayZ-Terrain-Build](https://github.com/alexlanderzander/MAP/blob/berlin-dayz/Documentation~/DAYZ_BERLIN.md)

## Prüfung

```bash
godot --headless --path . --editor --import --quit
godot --headless --path . --fixed-fps 120 -- --self-test
```

Der Selbsttest prüft die tatsächliche 3D-Kollision unter den Brücken-Wegpunkten und bewegt die Spielfigur mit demselben Controller über beide Brücken hin und zurück. Anschließend prüft er das Laden und Landen in allen zwölf Bezirken.

## Daten erneut bereitstellen

Die Exportbefehle laufen vom MAP-Repository aus. Der Terrainexport benötigt GDAL, NumPy und Pillow. Die erforderlichen Quellordner stehen im BerlinFull-Quellworkflow. [BerlinFull-Quellworkflow](https://github.com/alexlanderzander/MAP/blob/berlin-dayz/Documentation~/DAYZ_BERLIN.md)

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
  --out Game/Berlin/data/native_details
```

Die kompilierten Spielpakete werden mit den mitgelieferten Godot-Exportprofilen erzeugt. [Datenquellen](DATENQUELLEN.md)
