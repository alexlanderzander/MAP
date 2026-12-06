# Ein vermessenes Berliner Haus für DayZ

[Vorher und Nachher sowie vier Einzelansichten des Pilotgebäudes](../../Documentation~/Previews/DayZ-Hof.md)

Der Pilot baut den amtlichen Gebäudeteil `DEBE01YYK00005P3` am Hackeschen Markt auf GitHub-gehosteten CPUs. Er verarbeitet einen streng konvexen Grundriss mit ebener Gründung und einem betretbaren Erdgeschoss. Die folgenden Stufen haben eigene Jobs und überprüfbare Ausgaben.

| Stufe | Eingabe und Ergebnis |
|---|---|
| Fehlende Informationen ergänzen | Berliner LoD2 liefert Hülle, Dachflächen und Anker. Ein georeferenzierter TrueDOP-Ausschnitt liefert die Dachtextur. Die räumliche Zuordnung von OSM-Merkmalen prüft Überdeckung und Mehrdeutigkeit. Ein lokal ausgeführtes, quantisiertes MiniLM ordnet fehlenden Fassadenmaterialien sieben vordefinierte Beschreibungen zu. Für das Pilotgebäude werden gekachelte Materialaufnahmen verwendet. Herkunft, Bearbeitung und Prüfsummen stehen in der [Materialliste](material_sources/sources.json). Das Artefakt `evidence-…` enthält Bilder, Quellen, Materialrangfolge und Prüfsummen. |
| Spielobjekt generieren | Aus Hülle, Nachbargrundrissen und Material entstehen Fassadenöffnungen, ein möblierter Innenraum und eine nach innen öffnende Tür. Die Hausklasse definiert die DayZ-Aktion, Geräusche und Schadenszone. Der Export prüft Türschwenkraum, bewegliche Selektionen, Memory-Punkte, sichtbare LODs, Roadway und Geometry/View/Fire. Das Artefakt `house-…` enthält GLB, Ansichten, editierbares P3D, gepacktes Quell-PBO und Platzierung. |
| Modellansichten prüfen | Blender Cycles rendert das exportierte GLB auf dem CPU-Runner. `views-…` enthält Hofansicht, Eingang, Wohnraum und Küche sowie für den Pilotfall einen Vergleich mit dem vorherigen Modell. Die grauen Baukörper in der Hofansicht zeigen die angrenzenden Häuser mit ihren vermessenen Grundrissen und vereinfachten Höhen. Beide Modelle verwenden dieselben Kameras, Beleuchtung und Bildausschnitte. |
| Spielmod kompilieren | Bohemias Binarize schreibt das ODOL mit eingebautem Türskelett. Der Packer öffnet das fertige PBO erneut und prüft die binäre Hauskonfiguration, die Animation, native LODs und verknüpfte Texturen. Erst danach entsteht `native-mod-…`. |
| Spielverhalten prüfen | Eine isolierte DayZ-Mission lädt die BerlinFull-Karte mit dem gebauten Mod, erzeugt das Haus und prüft Position, Türzustand, Kollision und Boden im laufenden Server. Das Ergebnis ist nur bei vollständigem Nachweis im frischen Engine-Log erfolgreich. Eine vorbereitete Mission ist separat als `engine-mission-…` verfügbar. |

Für dieses Haus ist die Fassade eine gestalterische Schätzung. Grundrissaufteilung, Fensterpositionen und Möblierung sind Spielentwürfe. Die Obergeschosse sind von außen sichtbar. Für Bilder und Kennwerte bitte `preview.png`, `preview.glb`, `report.json` und `provenance.json` in den jeweiligen Artefakten öffnen. Der Rückprojektionsfehler misst die Koordinatentransformation. Vermessungsgenauigkeit, Geländesitz und Spielerlebnis benötigen eigene Belege.

## Ein weiteres Haus aufnehmen

Mit der amtlichen Kachel der gewünschten ID im lokalen Cache lassen sich die schmalen Eingaben neu erzeugen. Der Pilot mit eingecheckten Quellen benötigt diese vier Schritte beim CI-Lauf nur dann, wenn neue Quellen eingebracht werden.

```bash
p=tools/dayz_pipeline
id=DEBE01YYK00005P3
archive=RawData/LoD2/LoD2_391_5820.zip
src="$p/fixtures/$id.json"
python -m pip install -r "$p/requirements.txt"
python "$p/source.py" --archive "$archive" --building-id "$id" --out "$src"
python "$p/neighbors.py" --source "$src" --archive "$archive"
python "$p/roof_evidence.py" --source "$src" --refresh
python "$p/evidence.py" --building "$src" --out "$p/fixtures/$id-osm.json"
```

Ein Push mit geänderten Eingaben startet den ersten Pilotfall auf dem Experimentbranch. Die sortierte Liste in `run.py queue` unterstützt Teilmengen mit `offset` und `count`. Mit `workflow_dispatch` lassen sich unterschiedliche Abschnitte aufrufen, sobald der Workflow auf dem Standardbranch registriert ist. Ein Lauf verarbeitet höchstens 64 Fälle, davon zwei parallel. Der wiederverwendbare Workflow isoliert die vier Stufen pro Haus. Über GitHubs Funktion zum Wiederholen fehlgeschlagener Jobs lassen sich nach einem Abbruch noch vorhandene Artefakte desselben Laufs weiterverwenden. Für weitere Tage dienen neue Bereiche und Läufe. Der Einzelpilot belegt noch keinen stadtweiten Durchsatz.

## Zugang zu Compiler und Testwelt

Der Windows-Job sucht zuerst eine vorhandene Installation der offiziellen DayZ Tools. Ein provisioniertes privates ZIP kann `Bin/Binarize/binarize.exe` samt zugehöriger Installation am Archivstamm enthalten. Die Actions-Secrets `DAYZ_TOOLS_BUNDLE_URL` und `DAYZ_TOOLS_BUNDLE_SHA256` liefern eine zugelassene HTTPS-Quelle und den Inhalts-Hash. Ohne bereitgestellte Tools versucht der Job die offizielle Steam-App 830640 anonym. Eine fehlende Berechtigung steht im `compiler-report-…`.

Der Engine-Test nutzt eine autorisierte Serverinstallation mit derselben BerlinFull-Testwelt. Das über `DAYZ_ENGINE_BUNDLE_URL` und `DAYZ_ENGINE_BUNDLE_SHA256` bereitgestellte Archiv enthält `server/DayZServer_x64.exe`, `server/mpmissions/` und `@BerlinFull/addons/` samt benötigten Laufzeitdateien. Die proprietären Eingaben bleiben auf dem temporären Windows-Runner.

Zum Platzieren im Testausschnitt dient `berlin-building-spawner.json` in der Mission über `objectSpawnersArr` und `enableCfgGameplayFile=1`. Enthält der Kartenstand bereits einen Platzhalter für dieselbe Gebäude-ID, diesen in der Terrain-Platzierung ersetzen, damit seine Kollision den generierten Eingang freigibt. Eine dauerhafte WRP-Platzierung kann die Terrain-Builder-Ausgabe verwenden. Dieses Experiment liefert ein einzelnes Modell und seine Platzierung im Kartenbezug.

[Bohemia-Gebäudebeispiel](https://github.com/BohemiaInteractive/DayZ-Samples/tree/master/Test_Building) · [DayZ Object Spawner](https://community.bistudio.com/wiki/DayZ:Object_Spawner) · [Modding Basics](https://community.bistudio.com/wiki/DayZ:Modding_Basics) · [MiniLM-Modell](https://huggingface.co/Xenova/all-MiniLM-L6-v2/tree/751bff37182d3f1213fa05d7196b954e230abad9)
