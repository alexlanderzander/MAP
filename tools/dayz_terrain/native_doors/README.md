# Native Testtür am Potsdamer Prüfgebäude

Der Quellprüfbau ergänzt eine einzelne Eingangstür im Gebäude `DEBE01YYK0002LSg`. Das Türblatt folgt der vorhandenen Öffnung am Weltanker DayZ X 21234,700 / Y 34,240 / Z 22453,957. Im Modell ist es geschlossen. Die Animation ist für einen Schwenk von 90 Grad nach innen eingerichtet.

Die lokale Standarddatei `House_1W03.p3d` hat die native Klasse `house` und das Skelett `Skeleton3Doors`. Ihre Tür `doors1` ist in den sichtbaren, physischen, View- und Fire-LODs ausgewählt. Die zugehörigen Memory-Selektionen umfassen Achse, Tonpunkt und Aktionspunkt. Der installierte `structures_residential.pbo` ordnet diese Auswahl in `Land_House_1W03` den Fronttürgeräuschen zu. Bohemias separates Beispielmodell bestätigt am einzelnen `door3` zwei Achspunkte sowie je einen Ton- und Aktionspunkt. [Bohemia · Gebäudetüren](https://community.bohemia.net/wiki/DayZ%3ADoors_on_buildings) · [Bohemia · offizielles Testgebäude, geprüfter Stand](https://github.com/BohemiaInteractive/DayZ-Samples/tree/da5e5437c9502620d9853fb6eed14701135ab2ea/Test_Building)

## Quelle erzeugen

Der Geometrieplan verwendet das unveränderte `geometry.json` des höhenangepassten Potsdamer Ein-Haus-Ausschnitts und das daraus erstellte MLOD. Beide Originalprüfsummen sind fest an den Prüfstand gebunden.

```bash
door=tools/dayz_terrain/native_doors
python3 "$door/prepare_door.py" /path/to/geometry.json /path/to/door-plan.json
export_door_source /path/to/berlin_debe01yyk0002lsg.p3d /path/to/door-plan.json /path/to/door-source
```

Baue `export_door_source.rs` mit Rust 2021 und den Bibliotheken `dayzmake_core` 0.4.0, `anyhow`, `serde_json` und `sha2`. Der bestehende [MLOD-Build für Wasserquellen](../native_water/SURVEYED-SURFACES.md) verwendet dieselben Rust-Bibliotheken. Der Geometrieplan benötigt Shapely.

Der Export legt `model.cfg` neben das MLOD und erzeugt die zugehörige Gebäudeklasse als `config.cpp`. Der native Modellpfad und der Gebäudeanker bleiben gleich. Für diesen getrennten Test ersetzt der neue Bestand das einzelne bestehende Modellpaket. Verwende nur eine Definition der Gebäudeklasse. Der vorhandene Terrain-, Modellpaket- und Navmesh-Bau braucht anschließend einen frisch aus genau diesem Modellstand erzeugten Nachweis. [Geometriebezogener Paketworkflow](../native_build/PACKAGE-CATALOG.md)

## Offline-Befund

- Das Türblatt misst 1,266 × 2,114 × 0,055 m. Der konservativ geprüfte Schwenk hält mindestens 8,97 mm Abstand zur vorhandenen Wandkollision, 30,0 mm zum geneigten Innenboden und 35,0 mm zum Sturz.
- Die Durchgangsfläche und alle 25 originalen Roadway-Dreiecke bleiben erhalten. Die MLOD-Leseprüfung erhält die bestehenden Punkte, Flächen, Normalen, Eigenschaften und Zuordnungen. Die neue Bewegungsauswahl und ihre eigene Kollisionskomponente lassen sich in den vorgesehenen LODs vollständig wieder einlesen. Nur die geschlossene Türfläche gehört zur neuen Kollisionskomponente.
- Beide Konfigurationen bestehen `dayzmake rapify`. Die Tests prüfen die Konvexität, die Bodeninterpolation, die ursprüngliche Höhe und die Ablehnung einer neuen Wand oder eines angehobenen Bodens in der Schwenkzone. Der Quellbericht hält Modelldatei, Plan und beide Konfigurationen mit ihren Prüfsummen fest.

## Native Einzelmodellprüfung

Der isolierte Binarize-Lauf in einer eigenen Kopie des funktionierenden Proton-Präfixes schrieb ein ODOL v56 mit SHA-256 `f863c646e4ed3c439f5ab1cbaa5accad00c54bb2bd254493b35b13149af8effc`. Das Werkzeug meldete Exitcode 0. Die umgebende Service-Ausführung endete danach mit Code 1 vor der Ausgabe ihrer eigenen Prüfsumme. Die Datei wurde deshalb separat gelesen und gehasht. Der Lauf brauchte 1:18 Minuten und in der Spitze 653,7 MiB ohne Swap. Das Eingabemanifest umfasst das Modell, beide Konfigurationen, das Binarize-Programm und die im Modell referenzierte lokale Roadway-Textur.

`verify_door_odol.rs` liest aus der nativen Datei die Drehung `Door1` mit der Quelle `door1` und dem Winkel 0 bis 1,57079637 im Bogenmaß. Die nativen Animationsblöcke benutzen die geprüfte Achse in allen sechs LODs. In Geometry, View und Fire liegen die acht Blattpunkte jeweils vollständig in `door1` und `component36`. Die visuelle Auswahl hat wie beim installierten Standardhaus keine direkte Punktliste. Ihre sechs sichtbaren Blattflächen lassen sich über die eigenständige Türfarbe im kompilierten Modell prüfen. Das Modellzentrum blieb bei [0, 0, 0], der native Roadway bei seinen ursprünglichen 25 Flächen.

Der Spieltest steht aus. Prüfe dabei die Drehrichtung, die Interaktion von beiden Seiten, den Durchgang bei geöffneter Tür und den Zustand nach erneutem Start. Die KI-Routen brauchen einen geprüften Navmesh-Stand mit der Türgeometrie.

## Haus Huth als separater Modellkandidat

Für `DEBE01YYK0002LW7` verwendet der Türplaner den vorbereiteten Geländeanschluss, den Eingang und den Innenboden der übergebenen Kachel. Er prüft das Schwenkvolumen des 1,266 m breiten Türblatts gegen sämtliche Wandkörper und die geneigte Roadway.

```bash
door=tools/dayz_terrain/native_doors
name=berlin_debe01yyk0002lw7
berlin-city-mlod export "$GEOMETRY" "$ORIGINAL" "$name"
python3 "$door/prepare_door.py" "$GEOMETRY" "$PLAN" \
  --haus-huth-manifest "$ORIGINAL/manifest.json"
export_door_source "$ORIGINAL/models/$name.p3d" "$PLAN" "$SOURCE" \
  --haus-huth "$GEOMETRY" "$ORIGINAL/manifest.json"
```

Der zweite Export prüft die Prüfsummen von Geometrie, MLOD und Manifest gemeinsam mit der Modellidentität und dem Kartenanker. Er ergänzt die Bewegungsauswahl in beiden sichtbaren Auflösungen und in Geometry, View und Fire. Die bisherige Roadway und die ursprünglichen Modellflächen bleiben in der Rückleseprüfung unverändert erhalten. Das Paket enthält die Modell- und Hauskonfiguration für einen isolierten Build derselben Gebäudeklasse.

Nach den getrennten nativen Builds prüft der Haus-Huth-Modus beide ODOL-Dateien. Verwende für beide den unveränderten Dateinamen `berlin_debe01yyk0002lw7.p3d`. Der Prüfer liest den Quellbeleg neben `addon` und das ursprüngliche Manifest neben `models`. Er prüft die Modell- und Konfigurationsdateien anhand ihrer Prüfsummen sowie die nativen Kollisions- und Roadway-Flächen anhand der jeweiligen MLOD-Quelle. Er vergleicht außerdem die LODs, die bewegte Auswahl, den Schwenkwinkel und die Achs-, Ton- und Aktionspunkte. Der Test der Türinteraktion im Spiel folgt separat.

```bash
verify_door_odol "$BASE_ODOL/$name.p3d" "$DOOR_ODOL/$name.p3d" "$PLAN" \
  --haus-huth "$SOURCE/door-source-proof.json" "$ORIGINAL/manifest.json"
```

Beide Haus-Huth-Varianten wurden mit dem isolierten Compiler nativ als ODOL geschrieben. Die Rückleseprüfung akzeptierte die fünf bewegten LODs, Achse, Aktionspunkt, Tonpunkt, den 90-Grad-Schwenk und alle zwölf ursprünglichen Roadway-Flächen. Der Beleg `odol-verification.json` bindet beide nativen Dateien an die geprüfte Fenstergeometrie und den Tür-Quellbeleg. Im Spiel werden Bedienung, Kollision am geöffneten Blatt und KI-Wegfindung noch geprüft.

`native_build/stage_haus_huth_door_tile.py` erzeugt die passende signierte Testkachel aus dem Havel-26-Diagnosepaket. Der geprüfte Austausch änderte das Haus-Huth-ODOL und dessen Konfiguration. Die übrigen 538 PBO-Einträge blieben bytegleich. Die neue Signatur und der Kachelindex gehören gemeinsam in den isolierten Testaufbau. Der Exportordner enthält keine privaten Schlüssel.

## Mehrere bewegliche Flügel prüfen

Der Modus `--opening-leaves` verwendet dieselben Modell-, Manifest- und Quellbelege für mehrere separat benannte Flügel. Die Deklaration bindet jede Animationsklasse an eine Auswahl in `model.cfg`, eine Aktion in `CfgVehicles` und einen Eintrag im Öffnungsplan. Verwende `"$"` als `planKey`, wenn der Einzelflügelplan direkt an der Wurzel des JSON steht. Die beiden kompakten Gebäudeflügel verwenden die Schlüssel `entry` und `shutter`.

```json
{
  "format": "berlin-native-opening-leaves-1",
  "skeleton": "BerlinCompactDoorSkeleton",
  "leaves": [
    {
      "planKey": "entry",
      "animation": "Door1",
      "selection": "door1",
      "texture": "#(argb,8,8,3)color(0.25,0.16,0.09,1,co)"
    },
    {
      "planKey": "shutter",
      "animation": "Door2",
      "selection": "door2",
      "texture": "#(argb,8,8,3)color(0.25,0.31,0.33,1,co)"
    }
  ]
}
```

```bash
verify_door_odol "$BASE_ODOL" "$ANIMATED_ODOL" "$PLAN_JSON" \
  --opening-leaves "$SOURCE_PROOF" "$BASE_MLOD_MANIFEST" "$DECLARATIONS_JSON"
```

In jedem nativen LOD müssen Animationsklasse, Knochenbindung und vertikale Achse aus dem Plan zusammenpassen. Der Prüfer vergleicht die bewegten und statischen Kollisionskomponenten anhand ihrer Namen und exakten Flächen. So fallen eine fehlende zweite Auswahl und zwei Auswahlen, die denselben Kollisionskörper verwenden, unterschiedlich auf. Jeder Flügel besteht aus dem bereits geprüften Grundtyp mit acht Eckpunkten und sechs sichtbaren Flächen. Verwende je Flügel ein eindeutiges sichtbares Material, damit die visuelle Zuordnung auch beim nativen Format mit abschnittsbasierter Auswahl geprüft werden kann. Die Memory-Punkte für Achse, Aktion und Ton sind den einzelnen Flügeln zugeordnet. Der statische Roadway bleibt gegenüber dem exakt gebundenen Ausgangsmodell erhalten.

Die Prüfergebnisse belegen das native Modell. Bedienung, Kollision während des Schwenks und Wegfindung werden im Spieltest geprüft.
