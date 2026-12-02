# BerlinFull unter Windows bauen

Der Helfer bereitet den Terrain-Builder-Import vor und erstellt nach dem WRP-Export mit den offiziellen DayZ Tools den signierten Mod `@BerlinFull`. Er benötigt Python 3.8 oder neuer. Für den WRP-Export und die Binarisierung brauchst du DayZ und DayZ Tools in Steam auf Windows. Richte im DayZ Tools Launcher das Arbeitslaufwerk `P:` ein und extrahiere die Spieldaten darauf. [DayZ Terrain Sample](https://community.bistudio.com/wiki/DayZ:Terrain_sample) · [DayZ Modding Basics](https://community.bistudio.com/wiki/DayZ:Modding_Basics)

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

### Mapframe und WRP

1. Speichere das Terrain-Builder-Projekt in `P:\riffy\berlinfull_import`. Importiere dort Höhenraster, Satellitenbild und Maske mit dem Mapframe bei Ost 200.000 m und Nord 0 m. Das Gelände misst 49.152 × 49.152 m bei 4096 × 4096 Höhenzellen à 12 m. Stelle die Bildgröße und Auflösung nach `textureGrid` im Importmanifest ein. Verwende zunächst Texturlayer von 48 m, Satellitenkacheln von 1024 px und einen gewünschten Overlap von 16 px. Kontrolliere den von Terrain Builder berechneten tatsächlichen Overlap.
2. Generiere die Layer aus `P:\riffy\berlinfull\source\layers.cfg` in `P:\riffy\berlinfull\data\layers`. Öffne Buldozer, kontrolliere die Geländeauflage und prüfe, ob im Ausgabeordner `.paa` und `.rvmat` vorliegen.
3. Importiere `BerlinFull.tml` aus `P:\riffy\berlinfull_import`. Für die Grundkarte liegen dort die beiden `objects-*.txt`. Beim Pilotbau verwende für beide Objektlisten den Unterordner `pilot`. Lege anhand von `template-names.csv` die zusätzlichen Terrain-Builder-Templates an. Die Modelle dafür liegen in `P:\riffy\berlinfull\models\pilot`. Importiere anschließend zusätzlich `pilot\terrain-builder-pilot.txt`. Wähle **Absolute** als Höhe für alle Objektlisten.
4. Lege je Brücke das Template aus `template-names.csv` an und importiere die zugehörige `terrain-builder-bridge.txt` mit **Absolute**. Bei einem Brückenpaket liegen beide Dateien direkt in `P:\riffy\berlinfull_import\bridge`. Bei mehreren Paketen hat jedes Modell dort seinen eigenen Unterordner. Überprüfe die Rampenübergänge und exportiere das WRP nach `P:\riffy\berlinfull\berlinfull.wrp`.

Das Staging erwartet neue Zielordner. Bereits vorhandene Terrain-Builder-Projekte können direkt ab dem WRP-Export weiterverwendet werden. [Terrain Builder und Buldozer](https://community.bistudio.com/wiki/DayZ:Buldozer_for_Terrain_Builder)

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
