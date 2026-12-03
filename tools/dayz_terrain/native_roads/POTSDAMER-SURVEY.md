# Vermessungsmodell der Potsdamer Brücke

Das Modell verwendet die amtliche ALKIS-Fläche `DEBE01YYK0002PDv` mit 32 Punkten und 1.150,860 m², die 24 zugehörigen Widerlagerlinien und die beiden Straßenachsen `3446063A1` und `3446063A2`. Das bDOM liefert 1.152 Höhensamples im Brückenumriss. Von den bereinigten Samples leitet der Generator die Deckhöhe in Metern über NHN ab. Beide Fahrbahnachsen bleiben im Dreiecksnetz erhalten. Die amtliche Brückenliste führt zwei 30,2 × 18 m große Überbauten. [ALKIS-Datenschema](https://gdi.berlin.de/data/alkis/docs/datenformatbeschreibung_alkis_berlin.pdf) · [Detailnetz Berlin](https://daten.berlin.de/datensaetze/detailnetz-berlin-wfs-4f2045ef) · [Berliner Höhenmodell](https://daten.berlin.de/datensaetze/bdom-bildbasiertes-digitales-oberflachenmodell-967420e0)

Der Schnappschuss in [DataSources](../../../DataSources/potsdamer-bridge-survey.json) enthält ausschließlich die für die Brücke benötigten öffentlich nutzbaren Geodaten, die Abrufadressen und die SHA-256-Prüfsummen der Antworten. Die Quelldaten stammen vom Geoportal Berlin und stehen unter der Datenlizenz Deutschland – Zero 2.0. Bauwerkspläne wären erforderlich, um Maße der Unterseite, Widerlagertiefe, Geländerprofil und die innere Trennfuge zu überprüfen. Diese Bauteile sind im Modell als Annahmen ausgewiesen. [Datenlizenz](https://www.govdata.de/dl-de/zero-2-0)

## Bildreferenzen für die sichtbaren Bauteile

Für die Sichtprüfung stehen zwei Aufnahmen der Ostseite und ein Foto von unter der Brücke aus derselben Bootsfahrt vom September 2026 zur Verfügung. Ein separates Foto vom April 2025 zeigt die Überfahrt auf Straßenniveau. Diese Ansichten ergänzen einen möglichen Rundflug besonders an der Unterseite. Die Bootspositionen sind näherungsweise angegeben. Für den maßlichen Abgleich von Unterseite, Widerlagern und Geländern fehlen vermessene Bildbezugspunkte oder Bauwerkspläne. Umriss und Deckhöhen stammen weiterhin aus dem amtlichen Datensatz. [Ostseite 1, Joe Mabel](https://commons.wikimedia.org/wiki/File:Berlin_-_approaching_the_Potsdamer_Br%C3%BCcke_from_the_east_01.jpg) · [Ostseite 2, Joe Mabel](https://commons.wikimedia.org/wiki/File:Berlin_-_approaching_the_Potsdamer_Br%C3%BCcke_from_the_east_02.jpg) · [Unterseite, Joe Mabel](https://commons.wikimedia.org/wiki/File:Berlin_-_view_west_from_under_the_Potsdamer_Br%C3%BCcke.jpg) · [Straßenniveau, Roy Zuo](https://commons.wikimedia.org/wiki/File:Potsdamer_Stra%C3%9Fe_und_Potsdamer_Br%C3%BCcke,_2025-04-30.jpg)

Die Fotos stehen unter CC BY-SA 4.0 und sind hier als Referenzen verlinkt. Eine Übernahme von Bildmaterial in Workshop-Texturen braucht eine dafür passende Freigabe. [Aufnahmen für Berliner Modelle](../photoreal/DRONE-ASSETS.md) · [Creative Commons](https://creativecommons.org/licenses/by-sa/4.0/legalcode.en) · [Steam Workshop, Abschnitt 6](https://store.steampowered.com/agreement/?l=english#6)

## Erzeugen und prüfen

Verwende Python mit Shapely ab 2.1 und einen neuen Ausgabeordner. Der zweite Aufruf erzeugt das Roadway-Netz, konvexe Kollisionskörper, die Platzierung und das Prüfprofil. Der vorhandene Rust-Exporter schreibt und prüft das MLOD.

```bash
python tools/dayz_terrain/native_roads/prepare_potsdamer_survey.py build \
  DataSources/potsdamer-bridge-survey.json /tmp/potsdamer-survey
export-bridge-mlod /tmp/potsdamer-survey/bridge-geometry.json /tmp/potsdamer-survey/bridge
python -B -m unittest discover -s tools/dayz_terrain/native_roads -p test_potsdamer_survey.py
```

Der optionale Befehl `capture /tmp/potsdamer-survey-snapshot.json` liest die Geoportal-Dienste erneut. Prüfe neue Messstände und ihre Prüfsummen vor dem Ersetzen des vorhandenen Schnappschusses.

## Natives Modell und Testmission

Lege das Quellmodell im isolierten Binarize-Projekt unter `project/riffy/berlinfull/models/bridge/berlin_potsdamer_survey.p3d` ab. Verwende den üblichen vorbereiteten Proton-Präfix, ein leeres `output` und `inputs.sha256` für Quellmodell und Binarize. Führe diesen einzelnen Modellbau getrennt vom Start von DayZ aus.

```bash
bash tools/dayz_terrain/native_build/binarize-linux.sh --bridge /path/to/build berlin_potsdamer_survey.p3d
verify_survey_odol /tmp/potsdamer-survey/bridge/models/berlin_potsdamer_survey.p3d \
  /path/to/build/output/berlin_potsdamer_survey.p3d /tmp/potsdamer-survey/survey-profile.json
```

Bei einem Startproblem vor Wine kann der isolierte Präfix mit `RIFFY_PROTON_HOST=1` direkt über Proton gestartet werden. Auf dem Testrechner hat dieser Aufruf das Modell als ODOL v56 kompiliert. Der Rust-Prüfer hat den Mittelpunkt `0 0 0`, je 900 Flächen in Geometry, View Geometry und Fire Geometry, 78 aufwärts orientierte Betonflächen mit 1.150,860 m² Grundfläche und alle 16 Höhenproben innerhalb von 2 cm bestätigt.

Der Runtime-Ursprung liegt in DayZ bei `21255.784 37.230 22573.264`. Lege das native ODOL unter `models/bridge/berlin_potsdamer_survey.p3d` im signierten Paket mit dem Präfix `riffy\berlinfull` ab. Referenziere das erzeugte Brückenpaket bei `package-native.py` mit `--extra-bridge`. Verwende die aktuelle `BerlinEnvironmentObjects.c` beim Zusammenstellen der Testmission und ersetze ihre Datei `berlin_potsdamer_original_bridge.json` durch `bridge-runtime-placements.json`. Prüfe beide Fahrbahnen, die sechs äußeren Deckproben, die Uferanschlüsse und die Kollision unter dem Deck. Verwende für die Windows-Prüfung dasselbe signierte Paket und dieselbe Mission.
