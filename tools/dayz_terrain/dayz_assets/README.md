# Berliner Gebäude für DayZ

Das Pilotpaket enthält je vier amtliche LoD2-Gebäude um die Riffy-Sektoren Monbijoupark, Hackescher Markt und Marienkirchhof. Der Export übernimmt Wände und Dächer aus CityGML. Aus den Gebäudegrundflächen entstehen vereinfachte, geschlossene Prismen mit konvexen Kollisionskomponenten. Die Gebäudepiloten sind solide Außenhüllen. [Geoportal Berlin · LoD2](https://daten.berlin.de/datensaetze/3d-gebaudemodelle-im-level-of-detail-2-lod-2-3c7c49af)

| Datei | Inhalt |
|---|---|
| `Berlin-DayZ-Gebaeude.blend` | Georeferenzierte Gebäude sowie eine Sammlung der Kollisionsobjekte. Öffne im Outliner die Augen der Kollisionsobjekte, um sie sichtbar zu machen. |
| `models/*.p3d` | Editierbare MLOD-Quellmodelle mit einem visuellen LOD sowie Geometry, View Geometry und Fire Geometry. |
| `positionen.csv` | Quellhöhe und Modellursprung in DayZ-Spielkoordinaten und Terrain-Builder-Koordinaten. |
| `terrain-builder-pilot.txt` | Importliste. Lege in Terrain Builder für jedes Modell ein Template mit dem Namen der P3D-Datei ohne Endung an. |
| `platzierungspruefung.json` | Prüfergebnis für die 15 Spawn-Anker, 11 Deckungspositionen und drei Sektorzentren. |

Die Modelle verwenden lokale Meterkoordinaten. Blender zeigt X nach Osten, Y nach Norden und Z nach oben. Der DayZ-Achsenursprung liegt bei E 368 000 / N 5 796 000 im EPSG:25833-Rahmen. Die Platzierungshöhen stammen aus CityGML. Vor dem WRP-Export in Buldozer die Übergänge zum 12-m-Geländeraster und die vorhandenen Standardgebäude auf Überlagerungen prüfen. [Berliner Terrain-Workflow](../../../Documentation~/DAYZ_BERLIN.md)

Blender 4.3.2 hat die Kollisionskomponenten auf geschlossene Kanten und positive Volumina geprüft. Jeder P3D-Export ist wieder eingelesen und auf LODs, benannte Komponenten, Geometriemasse und unveränderte lokale Koordinaten geprüft. Die binarisierte WRP und PBO, ihre Signaturen und der Ingame-Test in DayZDiag folgen mit DayZ Tools. Für betretbare Innenräume, Türen und Gebäude-Loot werden eigene Innenflächen und getestete Speicherpunkte benötigt. [Bohemia · Validating Geometries](https://community.bistudio.com/wiki/Validating_Geometries) · [Bohemia · Gebäudetüren](https://community.bistudio.com/wiki/DayZ:Doors_on_buildings)

## Gebäudetexturen

Für Fassaden, Fenster, Ziegel und Dächer gibt es eine Variante mit eigenen prozeduralen Texturen. Die Gebäudeform und Lage stammen weiterhin aus dem amtlichen LoD2. Fassadenfarben, Öffnungen und Dachbedeckung sind gestalterische Annäherungen ohne Aufnahmen der jeweiligen Gebäude. Fenster sind Teil der Textur. Die Variante enthält renderfähige Materialien in Blender, acht bearbeitbare 512 × 512-PNGs und die kompilierten DXT1-PAA-Texturen mit Mipmaps für den nativen Addon-Build. [Bohemia · Texturkonventionen](https://community.bistudio.com/wiki/Arma%3A_Texture_Naming_Rules)

Ergänze beim Blender-Export `--dayzmake /path/to/dayzmake` und verwende einen neuen Ausgabeordner. Der Export prüft die UVs und Texturreferenzen aller P3Ds nach dem erneuten Einlesen. Gib den Ausgabeordner als `--models` an die Pilot-Aufbereitung weiter. Für manuelles Staging die PAA-Dateien neben die P3Ds in `P:\riffy\berlinfull\models\pilot` legen. [dayzmake 3.2.1](https://github.com/bzed/dayzmake/tree/v3.2.1#inspecting-models-and-checking-their-textures) · [Pilot-Aufbereitung](../native_pilot/README.md)

## Zweite sichtbare Detailstufe

Ergänze `--far-lod`, damit geeignete Modelle zusätzlich den Resolution LOD `3` erhalten. Der Export übernimmt ihn ab 128 Dreiecken, wenn er mindestens 20 Prozent und mindestens 24 Dreiecke einspart. Die Vereinfachung erhält die Außenmaße und prüft die Flächen jeder Materialgruppe in beiden Richtungen. Kanten und UV-Übergänge begrenzen die Vereinfachung. Im Manifest zeigt `lods["0:3"]` die Anzahl der Dreiecke und Eckpunkte der zweiten Detailstufe. [Bohemia · Resolution LOD](https://community.bistudio.com/wiki/LOD#Resolution)

Beim Test mit dem texturierten Zwölfer-Piloten erhielten drei Gebäude den zusätzlichen Resolution LOD. Ihre Dreieckszahlen sanken von 150 auf 116, von 152 auf 116 und von 302 auf 232. Die detaillierten Modelle und die drei Kollisions-LODs stimmten nach dem erneuten Einlesen mit einem Export ohne `--far-lod` überein. Die Auswahl der Detailstufe im Spiel ist Teil des DayZDiag-Tests.

## Vermessene Mauern und Brücken in `LoD2_384_5818`

Von 29 Datensätzen ohne eigenes Bodenpolygon sind 23 als Mauern und sechs als Brückenbauwerke klassifiziert. Für 22 Mauern liefern die erfassten Wandflächen einen geschlossenen Körper mit zwei identischen waagerechten Abschlussflächen. Der Export übernimmt ihre Form und Höhen und erstellt editierbare P3Ds mit geprüfter Kollision. Eine Mauer mit komplexerer Geometrie und die sechs Brücken bleiben offen. Die Brücken benötigen eine separate Prüfung ihrer Deckhöhen und Geh- und Fahrflächen. [ALKIS-Objektartenkatalog](https://www.adv-online.de/sites/default/files/documents/2026-07/Objektartenkatalog__ALKIS_.html) · [Quell- und Modellprüfung](../native_build/proofs/berlin-lod2-384-5818-measured-infrastructure.json)

Der Vergleich an 1.692 Stellen am Fuß der Mauern verwendet das amtliche 1-m-Geländemodell und die Dreiecke des 12-m-Kartenrasters. Bei `DEBEATKBwP0000Gy` liegt der Mauerfuß an seiner tiefsten Auflagestelle knapp 2,99 m über dem Spielgelände. Im amtlichen Raster liegt die größte gemessene Lücke unter dieser Mauer bei 0,001 m. Vor einer Platzierung werden Geländeauflage und Überlagerungen geprüft. [Amtliche DGM1-Kachel](https://gdi.berlin.de/data/dgm1/atom/DGM1_384_5818.zip) · [Vergleich der Geländehöhen](../native_build/proofs/berlin-lod2-384-5818-wall-terrain-evidence.json)

## Export reproduzieren

Verwende die CityGML-ZIPs und das Manifest aus dem LoD2-Export. Für die Aufbereitung der Geometrie werden NumPy und Mapbox Earcut benötigt. Als Blender-Exporter wurde der Quellstand `9f2b8bc` von Arma 3 Object Builder verwendet. [LoD2-Workflow](../../../Documentation~/LOD2_BERLIN.md) · [Exporter](https://github.com/MrClock8163/Arma3ObjectBuilder/commit/9f2b8bc2320688a4c817be3650278c5f9122ce0d)

```bash
mkdir -p GeneratedBerlin/DayZ-Assets
python3 tools/dayz_terrain/dayz_assets/extract_models.py \
  --profile /path/to/riffy/outputs/CombatZoneBerlin.json \
  --lod2-manifest GeneratedBerlin/LoD2-Berlin/manifest.json \
  --citygml-cache RawData/LoD2 \
  --out GeneratedBerlin/DayZ-Assets/geometry.json

blender --background --factory-startup --threads 1 --python-exit-code 1 \
  --python tools/dayz_terrain/dayz_assets/build_models.py -- \
  --geometry GeneratedBerlin/DayZ-Assets/geometry.json \
  --exporter /path/to/Arma3ObjectBuilder \
  --out GeneratedBerlin/DayZ-Assets/pilot
```

Zur Standortprüfung wird zusätzlich GDAL mit Python-Bindings benötigt. `--osm` bezeichnet das aus dem Geofabrik-Extrakt gebildete GeoPackage mit der Polygon-Ebene `multipolygons`.

```bash
python3 tools/dayz_terrain/dayz_assets/check_placements.py \
  --profile /path/to/riffy/outputs/CombatZoneBerlin.json \
  --economy /path/to/riffy/outputs/berlin/economy.json \
  --lod2-manifest GeneratedBerlin/LoD2-Berlin/manifest.json \
  --citygml-cache RawData/LoD2 \
  --dem GeneratedBerlin/DayZ/berlin-height.tif \
  --osm RawData/berlin-261201.gpkg \
  --out GeneratedBerlin/DayZ-Assets/platzierungspruefung.json
```

Die Prüfung verwendet ganze 16 × 16 m große Spawn-Flächen und runde Platzierungsflächen von drei bis vier Metern für die Deckung. Sie prüft Mindestabstand zu Gebäudegrundflächen und kartiertem Wasser sowie das interpolierte Geländeraster. Ingame-Geometrie der Standardobjekte und das verarbeitete WRP sind Teil der späteren DayZDiag-Prüfung.

Gebäude aus Geoportal Berlin LoD2, bearbeitet, Datenlizenz Deutschland – Zero 2.0. Höhenraster © GeoBasis-DE/LGB, dl-de/by-2-0, und © Geoportal Berlin, dl-de/zero-2-0. Wasserflächen © OpenStreetMap contributors, ODbL 1.0. [Gebäudelizenzen](https://www.govdata.de/dl-de/zero-2-0) · [OpenStreetMap](https://www.openstreetmap.org/copyright)

## Gebäude kachelweise für BerlinFull aufbereiten

`extract_city.py` übernimmt die amtlichen CityGML-Modelle und ihre Grundrisse mit Innenringen im EPSG:25833-Rahmen. Es behält den Vermessungsbezug DHHN2016. Zum nativen Platzieren zieht es von den Quellkoordinaten E 368 000 und N 5 796 000 ab. Der Modellursprung behält die Höhe aus der Quelle. Der Export enthält echte Gebäudeteile einschließlich hoher Gebäude und verwendet eine Kachel gleichzeitig. Eine gescannte Kachel kann Gebäude enthalten, die über ihre Kachelgrenzen hinausragen. Der Export schneidet dafür keine Grundrisse ab.

```bash
python3 tools/dayz_terrain/dayz_assets/extract_city.py \
  --cache RawData/LoD2 --out GeneratedBerlin/CityBuildings \
  --tile LoD2_389_5818 --bounds 389105 5818415 389435 5818665
```

Ohne `--tile` werden die Kacheln im amtlichen ATOM-Katalog mit der `--bounds`-Fläche oder dem gesamten BerlinFull-Rahmen geschnitten. Mit `--feed` lässt sich ein bereits geprüfter Katalog verwenden. Der Cache kann ein gemeinsames Verzeichnis mit offiziellen `LoD2_*.zip`-Dateien sein. Standardmäßig meldet das Werkzeug fehlende Dateien. `--download` lädt fehlende Kacheln vom Amt. `--alkis` kann geprüfte offizielle EPSG:25833-Gebäudeumrisse per gleicher UUID ergänzen. `--roads` priorisiert Eingänge in der Nähe projizierter Straßenachsen. Beide GeoJSON-Quellen müssen die Projektion deklarieren. Für die geometrische Aufbereitung sind NumPy, Mapbox Earcut und Shapely ab 2.1 erforderlich.

Für die erste Prüfung des gesamten Quellbestands genügt `--audit-only`. Der Modus liest die amtlichen Grundrisse aus jeweils einem Archiv und prüft eindeutige Gebäude-IDs. Es entstehen weder Meshes noch P3Ds. Der folgende Aufruf verarbeitet bis zu 20 neue Kacheln und lässt sich mit identischen Eingaben wiederholen.

```bash
python3 tools/dayz_terrain/dayz_assets/extract_city.py \
  --feed RawData/LoD2/source.atom --cache RawData/LoD2 \
  --out GeneratedBerlin/CitySourceAudit --audit-only --resume --max-tiles 20
```

`--resume` eignet sich auch für die Geometrieaufbereitung. Der Batchplan hält Katalog, Optionen, Quell- und Werkzeugversionen fest. Abgeschlossene Kacheln werden mitsamt den zugehörigen Quellarchiven per SHA-256 geprüft. Ein temporärer SQLite-Index hält den Speicherbedarf für stadtweite IDs begrenzt. Amtliche IDs behalten ihre Groß- und Kleinschreibung. Wo verschiedene IDs denselben DayZ-Modellnamen ergeben, erhält das später erfasste Modell ein stabiles Suffix. Nutze für einen zusammenhängenden Export einen gemeinsamen Batch für alle Kacheln des Ausschnitts.

Der Export arbeitet in stabiler Kachelreihenfolge und beendet den Lauf am ersten fehlenden oder beschädigten Archiv. `nextTile` im Manifest nennt die Fortsetzungsstelle. Die Quell-ZIPs bleiben beim lokalen Lauf unverändert. Ein Batch lässt jeweils einen laufenden Export zu. Bei geänderten Eingaben oder Werkzeugversionen braucht der nächste Lauf ein neues Ausgabeverzeichnis.

Für die vollständige Quellenprüfung führe denselben Aufruf ohne `--max-tiles` fort. Am Ende stimmen `completedTiles` und `expectedTiles` überein. `sourceIssues` nennt die Eingabegeometrien, die geprüft oder über ALKIS ergänzt werden müssen.

| Dateiname | Inhalt |
|---|---|
| `manifest.json` | Kachelliste, Quell-Hash und Abdeckung. Fehlende Archive, nicht exportierbare Gebäude und der Fortschritt werden erfasst. |
| `<Kachel>/geometry.json` | Gebäudehüllen, konvexe Kollisionskörper, Modellursprünge und geplante Innenräume für Blender. |
| `<Kachel>/placements.json` | Modellpfad, DayZ X/Y/Z, amtliche Grundrissgeometrie in EPSG:25833 und optionale Lootpositionen. |
| `<Kachel>/coverage.json` | Gründe für offene Quellfälle und für Gebäude, die zunächst nur eine Außenhülle erhalten. |
| `batch-plan.json` und `<Kachel>/tile-state.json` | Auswahl- und Prüfdaten für die Fortsetzung. |

Der Erdgeschossgenerator öffnet eine vorhandene Fassadenfläche, prüft den Zugang gegen die Umrisse benachbarter Gebäude und erzeugt eine Roadway-Fläche aus dem echten Grundriss. Außen- und Innenring bleiben erhalten. Die Aussicht auf freie Wege und die Platzierung des Loots gehören anschließend in den Engine-Test. Die stabilen `lootSlots[].id` lassen sich bei der Missionserstellung verwenden. `localXYZ` ist X ostwärts, Y nordwärts und Z aufwärts in Metern. `dayzXYZ` ist die daraus berechnete absolute Position in DayZ.

Bei großen Gebäudeumrissen kann der Generator einen eigenen Eingangsraum vorsehen. Der amtliche Gesamtgrundriss und die übrige Fassade bleiben erhalten. Der Bericht unterscheidet `ground_floor` und `entry_room`. Mit `--terrain-wrp /pfad/zur/korrigierten/berlinfull.wrp` verteilt der Export den Innenboden entlang der Dreiecke des tatsächlichen 12-m-Geländerasterstands. Die Bodenfläche liegt mindestens 6 cm über dem Gelände und beginnt frühestens auf der vorgesehenen Höhe des Quellfundaments. Das Fenster der Fassadenöffnung folgt dieser Höhe. Die absoluten Fassaden- und Objektpositionen bleiben erhalten. Absätze, starke Neigungen und komplexe Kollisionsumrisse werden ausdrücklich als offene Fälle gemeldet. Das Manifest enthält die SHA-256-Prüfsumme der verwendeten WRP.

Übergib eine Kachel als `--geometry` an `build_models.py`. `--skip-blend` spart bei einem Serienexport die zusätzliche Szenendatei. Der Export erzeugt die editierbaren P3Ds und liest die Auflösung, die Kollisionskomponenten sowie die Roadway-Textur erneut ein. Native Modellpfade und absolute Objektpositionen stehen in `template-names.csv` und `terrain-builder-pilot.txt`. Kopiere die P3Ds unter den im Template angegebenen Pfad im Addon. `cfgVehicles-city.hpp` enthält die statischen Hausklassen einer Kachel zur Einbindung in `CfgVehicles` unterhalb der vorhandenen `HouseNoDestruct`-Deklaration. `className` stellt dieselbe Identität im Platzierungsmanifest für die Loot-Zuordnung bereit. Die geplante Fassadenöffnung ist ein freier Durchgang. Für eine animierte Tür benötigt ein Gebäude weitere Modellselektionen und eine `model.cfg`. [Bohemia · Türen und Hausklassen](https://community.bistudio.com/wiki/DayZ:Doors_on_buildings)

Im georeferenzierten Terrain müssen Eingänge und Erdgeschoss gegen die tatsächliche Bodenhöhe geprüft werden. Der Kachelbericht kennzeichnet die Innenräume bis dahin als Quellstand für die native Prüfung. Der geprüfte P3D-Export verwendet farbige Oberflächen und DayZs vorhandene Beton-Roadway-Textur. Beim optionalen Materialexport verwendet das Modell die gemeinsamen PAA-Dateien aus `riffy\berlinfull\models\pilot`.

Für die Potsdamer Probe wurden aus dem amtlichen Archiv 37 Gebäude im oben gezeigten Bereich exportiert. Zehn erhielten eine geplante Öffnung, Kollisionswände und eine Roadway-Fläche mit insgesamt 265 Lootpositionen. Das Gebäude `DEBE01YYK0002lsg` wurde in Blender als editierbares P3D mit neun Roadway-Dreiecken sowie Geometry-, View- und Fire-LODs exportiert und wieder eingelesen. Beim Abgleich am Eingang lag der Geländestand dort rund 1,13 m über dem vorgesehenen Boden. Der Kandidat `DEBE01YYK0002l26` weist an den geprüften Eingangspunkten einen Höhenunterschied zwischen −0,022 und +0,001 m auf. Im Spiel stehen Bodenauflage, Durchgang sowie Loot und KI-Wegfindung zur Prüfung an.

Mit dem exakten Gelände und den Eingangsräumen wurden im selben Ausschnitt **20 von 37** amtlichen Gebäudegeometrien als Innenraumkandidaten ausgegeben. Davon entfallen elf auf das volle Erdgeschoss und neun auf einen lokalen Eingangsraum. Es gibt 311 geprüfte Quellpositionen für Loot. Bei 14 Gebäuden ist die Grundfläche für diese Fußgängeröffnung zu klein, bei einem ist die vorhandene Fassade 1,625 m hoch und zwei benötigen eine Aufteilung der Kollisionskörper. Unter den 22 von Größe und Höhe grundsätzlich geeigneten Gebäuden liegen somit 20 Innenraumvorschläge vor.

## Gebäudekandidaten pro Bezirk prüfen

`report_city_districts.py` liest aus den verifizierten Geometrie-Batches jeweils eine Kachel. Es ordnet jeden Grundriss dem ALKIS-Bezirk mit der größten Überdeckung zu. Der Bericht weist alle zwölf Bezirke, den bearbeiteten Kartenumfang, Grundrissquellen, X/Z-Abweichungen gegenüber den amtlichen Grundrissankern und den Anteil geplanter Innenräume aus. Kandidaten an Bezirksgrenzen werden einmal gezählt. Aufteilung, Treppen und fehlende Zugänge bleiben offene Innenraumfälle.

Mit `--include-exterior-ledger` erhält jede reine Außenhülle einen eigenen Eintrag mit amtlicher ID, Kachel, Bezirkszuordnung, Grundrissfläche, DayZ-Position und dem konkreten Grund für den ausstehenden Innenraum. Der Einzelnachweis liest alle betroffenen Kachelbelege im selben Lauf.

```bash
python3 tools/dayz_terrain/dayz_assets/report_city_districts.py \
  --batch GeneratedBerlin/CityBuildings \
  --districts GeneratedBerlin/NativeCoverage/boundaries/berlin-districts-epsg25833.geojson \
  --out GeneratedBerlin/CityDistrictCandidates.json
```

Mit `--sealed-prefix` lässt sich derselbe Bericht während des Imports erstellen. Der Lauf liest die lückenlose Folge abgeschlossener Kacheln ab dem Start des Plans und prüft die Prüfsumme jeder Platzierungsdatei. Dach- und Geländedaten können dabei in späteren Kacheln weiter verarbeitet werden. Der Bericht führt vollständige Erdgeschosse und lokale Eingangsräume getrennt auf. Der 90-Prozent-Wert bezieht sich auf ganze Erdgeschosse und alle Grundrisse, die Höhe und Mindestabmessungen erfüllen. Fehlende Zugänge und andere ungelöste Innenräume zählen weiterhin zu diesen Grundrissen.

In der Potsdamer Probe ordnet der Bericht alle 37 Gebäude dem Bezirk Mitte zu. Die 20 Innenraumkandidaten und 311 geplanten Lootpositionen stimmen mit dem Kachelmanifest überein. Der Bericht führt verbleibende Platzhalter, native Modellüberschneidungen, betretbare Innenräume und Windows-Sichtprüfung als eigene Abnahmepunkte.

## Ein Obergeschoss für ausgewählte Gebäude erzeugen

`add_upper_floors.py` nimmt eine bereits mit `--terrain-wrp` erzeugte und per SHA-256 geprüfte Kachel und eine Liste amtlicher Gebäude-IDs. Es sucht in geeigneten Gebäuden einen durchgehenden Zugang vom vorhandenen Fassadendurchgang zur Treppe. Der Treppenlauf muss mit zwei Podesten in das Erdgeschoss passen. Die Prüfschritte vergleichen ihn mit den einzelnen Dreiecken des Gelände- und Roadway-Stands. Der vermessene Dachraum muss über dem gesamten Obergeschoss mindestens 2,26 m lichte Höhe plus Deckenstärke erlauben.

```bash
python3 tools/dayz_terrain/dayz_assets/add_upper_floors.py \
  --tile GeneratedBerlin/CityBuildings/LoD2_389_5818 \
  --selection tools/dayz_terrain/dayz_assets/potsdamer-upper-floors.json \
  --out GeneratedBerlin/PotsdamerUpperFloors
```

Die drei ausgewählten Potsdamer Gebäude bestehen diese Geometrieprüfungen und ergeben zehn Lootpunkt-Kandidaten im Obergeschoss. Das neue `geometry.json` enthält die Deckenöffnung, sichtbare Stufen, eine durchgehende geneigte Roadway, konvexe Kollisionskörper und Absturzsicherungen am Treppenloch. Die Platzierungsdatei übernimmt die ursprünglichen amtlichen Anker. Sie ergänzt die Obergeschoss-Punkte und entfernt Erdgeschoss-Punkte, die jetzt im Treppenbereich liegen.

`upper-floor-review.json` hält die Prüfsummen beider Eingabe- und Ausgabedateien fest. Ausgewählte Gebäude ohne sichere Treppe, Dachhöhe oder erreichbaren Lootpunkt behalten ihre ursprüngliche Geometrie und erhalten einen Grund im Bericht. Die Ausgaben bilden einen separaten Kandidaten für den Blender- und DayZ-Export. Kollisionsprüfung, Begehung und KI-Zugang stehen für diese Obergeschosse im nativen Windows-Client aus.

### Übergänge und Überschneidungen prüfen

`report_city_overlaps.py --batch <Geometriebatch> --districts <ALKIS-Grenzen> --out <neuer Ordner>` prüft Geometrie, Platzierungen und Tile-Digests und zählt überlappende Gebäudeflächen mit gemeinsamer Höhe. Ein SQLite-Index hält den Speicherbedarf auf der Größe einer Kachel. Das komprimierte Paarprotokoll nennt die offiziellen IDs, die Bezirke und das Maß der Überschneidung. Zum Prüfen bleiben Innenhöfe als Löcher erhalten. Eine Berührung von Fassaden oder übereinander liegende Höhenintervalle ohne gemeinsamen Innenbereich zählt nicht.

Im Potsdamer Dreikachel-Ausschnitt ergaben sich bei 2.615 Gebäudehüllen 2.116 Kandidatenpaare, darunter sieben mit fast gleichem Grundriss. Der Bericht misst die Grundfläche und den Höhenbereich. Ob sich die tatsächlichen Kollisionsflächen im Spiel schneiden, wird separat geprüft.
