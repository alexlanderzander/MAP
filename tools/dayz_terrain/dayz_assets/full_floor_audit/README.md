# Existing-entrance ground-floor audit

The frozen 171-tile baseline has 53,253 whole ground floors out of 60,240 eligible buildings, with 1,695 partial entry rooms. The baseline is 88.4014% and is 963 whole ground floors short of 90%. The largest exterior-only reasons are insufficient roof clearance (1,752), an unavailable matching facade or approach (1,196), entrance steps (915), disconnected source parts (457) and ground grade requiring steps (448).

The census validates each frozen source receipt and the matching 171-tile checkpoint set. Of the 1,695 partial rooms, 1,499 have one connected buffered floor above the existing 650 m² localization threshold. A clear connected core begins behind the accepted doorway in 1,486 cases across 115 tiles. Spandau contributes 1,150, Steglitz-Zehlendorf 268, Charlottenburg-Wilmersdorf 48 and Reinickendorf 20. The other eight districts are outside this cohort.

The audit reuses each accepted doorway and collision lintel. It covers the full connected buffered room with an authored Roadway that follows the exact native terrain triangles. The ceiling stays at least 2.58 m above the supported floor and below every relevant measured roof plane. Roadway grade stays at or below 0.28. The measured roof, shell, footprint and placement stay fixed. A separate write/read check verifies each accepted geometry and checks that loot locations sit on the new floor. A failed geometry leaves the existing partial room intact.

The pilot fits 17 of 40 sample buildings from 28 frozen tiles. The completed sweep verifies 731 replacements across the 115 affected tiles. That raises the offline whole-floor count to 53,984 of 60,240 (89.615%, 232 below the 90% target). `whole-floor-proof.json` pins the source checkpoint set, per-tile audit receipts, accepted IDs and accepted replacement geometry by SHA-256. The audit verifies the source geometry. Native MLOD export, signed ODOL and client traversal are still open.

## P3D-Export für die ersten 171 Kacheln

Der Export bindet 981 ältere Geometriefreigaben aus 99 Kacheln an dieselben 171 Quellprüfsummen. Dabei sind 731 vorhandene Eingänge, drei exakt zusammengeführte Kollisionsmodelle und 247 Aufbereitungen anhand vermessener Dachflächen. Vor dem Export prüft das Skript die amtlichen Funktionscodes im originalen CityGML-Archiv erneut. Der abgeschlossene Export enthält 962 geprüfte P3Ds und 19 amtlich klassifizierte Infrastrukturausschlüsse. Eine veränderte Kopie einer P3D scheiterte beim erneuten Einlesen. [Erste Kachel und Testbeleg](cohorts/berlin-frozen-171-first-editable-tile.json) · [Vollständiger Exportbeleg](cohorts/berlin-frozen-171-complete-editable.json)

```bash
root="$PWD/work/berlin-native"
assets="$root/MAP/tools/dayz_terrain/dayz_assets"
audit="$assets/full_floor_audit"
PYTHONPATH="$assets" PYTHONDONTWRITEBYTECODE=1 "$root/survival-input/.geo-venv/bin/python" \
  "$audit/export_frozen_171_floors.py" "$root/test-prep/wholeroom-expansion-audit.ghjQMN" \
  "$root/staging/whole-city-geometry-alkis-v2" "$root/staging/whole-city-source-inventory/LoD2" \
  "$root/test-prep/berlin-zero-visual-faces.mO7axZ/cargo-target/release/berlin-city-mlod" \
  /data/frozen-171-editable --max-new-tiles 6
```

`--plan-only` erzeugt die Liste der freigegebenen Modellquellen. Weitere Aufrufe mit denselben Eingaben lesen die Prüfbelege wieder ein und exportieren die nächsten Kacheln. Die Gesamtabdeckung erhält ihre Gutschrift nach dem Abgleich der exportierten IDs mit den Folgekohorten. Die native Welt, Traversierung und der Loot bleiben separat zu prüfen.

## Replay

Run from the shared workspace. The proof uses the checked-in Python modules alongside the existing geospatial environment and the same frozen source plan. The Python virtual environment already includes Shapely.

```bash
p="$PWD/work/berlin-native"
checkout="$p/test-prep/wholeroom-expansion-audit.ghjQMN/MAP"
assets="$checkout/tools/dayz_terrain/dayz_assets"
script="$assets/full_floor_audit"
batch="$p/staging/whole-city-geometry-alkis-v2"
terrain="$p/staging/potsdamer-native-composition/berlinfull.wrp"
boundaries="$p/survival-input/coverage-boundaries/berlin-districts-epsg25833.geojson"
python="$p/survival-input/.geo-venv/bin/python"
run="$p/test-prep/wholeroom-expansion-replay"
mkdir -p "$run"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$assets"
"$python" "$script/census.py" "$batch" "$assets/proofs/berlin-171-tile-districts.json" \
  "$run/entry-room-census.json" "$boundaries"
"$python" "$script/expand.py" "$batch" "$terrain" "$run/entry-room-census.json" "$run/sample"
"$python" "$script/verify_expanded.py" "$batch" "$terrain" "$run/sample"
systemd-run --user --wait --pipe --unit=riffy-berlin-full-room-sweep-replay \
  -p CPUQuota=45% -p MemoryHigh=420M -p MemoryMax=550M -p Nice=14 -p IOWeight=16 \
  env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$assets" "$python" "$script/sweep.py" \
  "$batch" "$terrain" "$run/entry-room-census.json" "$run/sample" "$run/sweep"
```

Running the last command again resumes the same plan from the sealed tile directories. `--max-new-tiles 3` limits a window to three additional tiles. The original run is stored alongside this checkout in `entry-room-census.json`, `sample-first/`, and `sweep/`.

## Weitere geprüfte Kacheln

`advance_entry_rooms.py` setzt die Prüfung nach einem beliebigen versiegelten Bezirksbericht fort. Der Lauf fixiert die neuen Kacheln samt Prüfsummen, prüft die offiziellen Funktionscodes im CityGML-Archiv und verarbeitet danach einzelne Kacheln. Überdachungen, Mauern und Brücken sind als Infrastruktur erfasst und bleiben außerhalb der Erdgeschossprüfung. Die geprüften Gebäudemodelle behalten Lage, amtliche Außenflächen und vorhandene Eingänge. Der zweite Lesevorgang kontrolliert Bodenkontakt, Innenraum und Lootpunkte.

Im ersten Lauf bis zur 358. Quellkachel wurden auf sechs Kacheln 240 zusätzliche vollständige Erdgeschosse exportiert und als editierbare P3Ds geprüft. Die amtliche Klassifikation schloss zwölf Infrastrukturkandidaten aus. Sechs davon hätten die reine Geometrieprüfung bestanden. Der Beleg erfasst diese sechs Kacheln. Der native Welt- und Spieltest der neuen Innenräume steht aus. [Prüfbeleg](cohorts/berlin-172-358-six-tile-entry-room-audit.json)

```bash
python3 tools/dayz_terrain/dayz_assets/full_floor_audit/advance_entry_rooms.py \
  --batch /data/CityBuildings --terrain /data/berlinfull.wrp \
  --districts /data/berlin-districts-epsg25833.geojson \
  --after-report tools/dayz_terrain/dayz_assets/proofs/berlin-171-tile-districts.json \
  --lod2-cache /data/LoD2 --through-sealed-tiles 358 \
  --output /data/berlin-entry-room-sweep --max-new-tiles 6
```

Verwende das Verzeichnis `tools/dayz_terrain/dayz_assets` im Python-Modulpfad. Weitere Aufrufe mit denselben Eingaben bestätigen die gespeicherten Kachelergebnisse und nehmen anschließend die nächsten Kacheln auf.

## Editierbare Erdgeschosse aus dem Arbeitsfenster 172–358

Alle 171 vorgesehenen Kacheln sind geprüft. Auf 153 Kacheln erzeugte der Rust-Export 2.245 editierbare P3D-Modelle für zuvor geprüfte vollständige Erdgeschosse. Die Rückleseprüfung verglich die amtlichen Gebäude-IDs, Modellpfade und Prüfsummen aller exportierten MLOD-Dateien. Die Dateien in der zuerst geprüften Gruppe von 24 Kacheln wurden exakt reproduziert. Einbau, native Kompilierung und Spieltest dieser Serie stehen aus. [Quellenprüfung](cohorts/berlin-172-358-all-171-tile-entry-room-audit.json) · [Exportbeleg](cohorts/berlin-172-358-all-171-tile-editable-floor-proof.json)

```bash
PYTHONPATH=tools/dayz_terrain/dayz_assets \
python3 tools/dayz_terrain/dayz_assets/full_floor_audit/export_audited_entry_rooms.py \
  --audit /data/berlin-entry-room-sweep \
  --progress /data/verified-progress.json \
  --writer /data/bin/berlin-city-mlod \
  --output /data/verified-editable-floor-models
```

## Bezirksstand bei 358 von 925 Quellkacheln

Der Bezirksbericht liest mit `--after-report` nur neue Platzierungen. Er prüft die alte Checkpoint-Prüfsumme, Bezirksgrenzen und den Geländestand vor der Übernahme. `--through-sealed-tiles` fixiert den letzten einbezogenen Checkpoint. Eine Wiederholung an fünf amtlichen Kacheln erzeugte mit und ohne Fortsetzung dieselbe Datei. Ein alter Bericht mit geänderter Checkpoint-Prüfsumme wurde vor der Ausgabe abgewiesen. [Bezirksbericht für 358 Kacheln](../proofs/berlin-358-tile-districts.json)

Der Bericht erfasst zwölf Bezirke und weist fehlende Bezirksabdeckung separat aus. In diesem Ausschnitt liegen 159.634 geeignete Grundrisse. Die 138.725 bisherigen Erdgeschosskandidaten und die 2.245 geprüften Ersatzgrundrisse ergeben 140.970 Kandidaten beziehungsweise 88,31 Prozent im Ausschnitt. Für 90 Prozent fehlen in diesem Stand noch 2.701 Erdgeschosse. Die Quellzahlen sind von der später im Spiel bestätigten Abdeckung getrennt. [Abgleich der vollständigen Erdgeschosse pro Bezirk](../proofs/berlin-358-tile-verified-source-floors.json)

Die Fortsetzung bis Kachel 390 prüfte 32 weitere Kacheln. Sie lieferte 586 zusätzliche und als editierbare P3D zurückgelesene Modelle. Die beiden Arbeitsfenster enthalten zusammen 2.831 verschiedene Ersatzgrundrisse. Bezogen auf die nun 177.895 geeigneten Grundrisse ergeben sich auf Quellenebene 156.873 Erdgeschosskandidaten. Das sind 88,18 Prozent im geprüften Ausschnitt. [Bezirksbericht für 390 Kacheln](../proofs/berlin-390-tile-districts.json) · [Bilanz pro Bezirk](../proofs/berlin-390-tile-verified-source-floors.json) · [Export der 586 Modelle](cohorts/berlin-359-390-editable-floor-proof.json)

## Erdgeschosse aus den Kacheln 391–419

Die Quellprüfung der 29 zusätzlichen Kacheln umfasste 1.455 vorhandene Eingangsbereiche. 43 weitere Objekte wurden anhand amtlicher Funktionscodes als Infrastruktur ausgeschlossen. Die Prüfung bestätigte 715 vollständige Erdgeschosse. Alle 715 editierbaren P3Ds wurden anhand von Gebäude-ID, Modellpfad und Prüfsumme geprüft. Bei den übrigen Eingangsbereichen fehlen für 389 hinreichend belegte Dachflächen. 225 überschreiten das Limit für Kollisionskörper. 66 haben zu wenig gemessene lichte Höhe, 55 überschreiten die Bodenneigungsgrenze und 5 scheitern an der Rundung der Kollisionsflächen auf native Koordinaten. [Quellenprüfung](cohorts/berlin-391-419-entry-room-audit.json) · [P3D-Prüfung](cohorts/berlin-391-419-editable-floor-proof.json)

Bei 419 von 925 Quellkacheln sind 193.566 Grundrisse als geeignet erfasst. Zum vorhandenen Bestand von 167.074 Erdgeschosskandidaten kommen 3.546 separat geprüfte Ersatzmodelle hinzu. Damit sind in diesem Ausschnitt 170.620 Erdgeschosskandidaten auf Quellenebene abgedeckt (88,15 Prozent). Bis zur 90-Prozent-Marke fehlen hier 3.590 weitere. Einbau, native Kompilierung, Erreichbarkeit und Loot im Spiel bleiben separat zu prüfen. [Bezirksbericht](../proofs/berlin-419-tile-districts.json) · [Abgleich der geprüften Modelle](../proofs/berlin-419-tile-verified-source-floors.json)

Die Fortsetzung nimmt den Bezirksbericht für Kachel 390 als `--after-report` und fixiert mit `--through-sealed-tiles 419` den letzten Checkpoint. Nach dem Export prüft `record_verified_source_progress.py` den alten Anteil, beide Prüfreihen und die tatsächlichen P3D-Dateien, bevor es den neuen Anteil schreibt.

```bash
PYTHONPATH=tools/dayz_terrain/dayz_assets \
python3 tools/dayz_terrain/dayz_assets/full_floor_audit/record_verified_source_progress.py \
  tools/dayz_terrain/dayz_assets/proofs/berlin-390-tile-verified-source-floors.json \
  /data/berlin-419-tile-districts.json /data/berlin-391-419-sweep \
  /data/verified-editable-floor-models /data/berlin-419-tile-verified-source-floors.json
```

## Collision-component probe

`collision-probe-proof.json` records a 15-case diagnostic from the 229 buildings that exceeded the 160-component limit. The sample selects three stable ID ranks from each original component band. The probe preserves the exact union on native `f32` coordinates, the height bands, the lintel and the existing cap. It merges adjacent outlines only when their original union is convex and still uses source vertices. The measured exterior and the floor/roof acceptance checks are unchanged.

Twelve cases reached the existing component limit after the merge. Three passed the complete geometry check and the independent readback. Eight had incomplete measured roof coverage, one breached the terrain grade and three still exceeded the component limit. This sample demonstrates where the merge helps and gives a reason to check roof coverage before prioritizing the remaining buildings.

With the finished sweep from the replay above, run a new isolated probe directory as follows.

```bash
"$python" "$script/exact_collision_probe.py" "$batch" "$terrain" "$run/sweep" "$run/collision-probe"
```

### Kollisionsprüfung für die Kacheln 391–419

Unter den 225 zurückgestellten Modellen beginnen 56 bei 161 bis 180 Kollisionskörpern. Der neue Test prüfte alle 21 dieser Fälle aus den drei Kacheln mit den meisten Treffern. Er verwendet die geprüfte Zusammenführung konvexer Flächen je Höhenband, die unabhängige Prüfung der amtlichen Dachflächen und die unveränderte Obergrenze von 160 Kollisionskörpern.

13 weitere Erdgeschosse bestanden die Geometrieprüfung und den Export mit Rückleseprüfung der editierbaren P3Ds. Sie haben 106 bis 150 Kollisionskörper. Alle neuen Deckenkollisionen liegen innerhalb der belegten Dachflächen. Fünf Modelle bleiben wegen fehlender lichter Höhe zurückgestellt, drei wegen Bodenneigung. Der Test betrifft 21 gezielt ausgewählte Modelle. Sein Ergebnis gilt für diese Modelle. Die übrigen 35 Fälle im selben Komponentenbereich eignen sich für den nächsten getrennten Lauf. Die 13 Modelle ergänzen die zuvor bestätigten 715. [Prüfbeleg mit Gebäude-IDs](roof_evidence/collision-391-419-near-cap-proof.json)

```bash
PYTHONPATH=tools/dayz_terrain/dayz_assets:tools/dayz_terrain/dayz_assets/full_floor_audit \
python3 tools/dayz_terrain/dayz_assets/full_floor_audit/roof_evidence/probe_successor_collision_budget.py \
  /data/CityBuildings /data/LoD2 /data/berlinfull.wrp /data/berlin-391-419-sweep \
  /data/bin/berlin-city-mlod /data/new-collision-pilot
```

Mit `--after-proof /data/new-collision-pilot/collision-budget-sample-proof.json` prüfte derselbe Lauf die übrigen 35 Objekte mit 161 bis 180 anfänglichen Kollisionskörpern. Weitere 28 Erdgeschosse bestanden bis zum editierbaren P3D. Über beide Läufe sind damit 41 von 56 Modellen bestätigt. Sie haben 106 bis 150 Kollisionskörper und ihre Deckenkollisionen bleiben innerhalb der belegten Dachfläche. Zehn Fälle bleiben wegen lichter Höhe zurückgestellt, vier wegen Bodenneigung. Der letzte Fall, `DEBE01AL1Jn0000B`, benötigt mit den exakt belegten Dachflächen 190 Kollisionskörper und bleibt oberhalb der Obergrenze von 160.

Die 41 Gebäude-IDs sind von den 715 zuvor exportierten IDs dieser 29 Kacheln getrennt. Zusammen sind das 756 weitere geprüfte Ersatzmodelle. Die ergänzte Abdeckung für die ersten 419 Kacheln liegt damit bei 170.661 von 193.566 geeigneten Grundrissen (88,17 Prozent). 3.549 Erdgeschosse fehlen bis zur 90-Prozent-Marke im Ausschnitt. Die restlichen 169 Fälle mit mehr als 180 anfänglichen Kollisionskörpern liegen außerhalb beider Läufe. [Abschlussbeleg mit allen 41 Gebäude-IDs](roof_evidence/collision-391-419-near-cap-complete-proof.json)

## Fortschreibung bis Kachel 438

Weitere 19 versiegelte Kacheln bringen die Bezirksrechnung auf 297.410 erfasste und 206.908 geeignete Grundrisse. Auf 17 dieser Kacheln wurden 250 geprüfte Erdgeschosse als editierbare P3Ds exportiert. Bei der Fortschreibung wurden die Dateien erneut geöffnet und gebäudeweise anhand von ID und Prüfsumme geprüft. Diese Hauptrechnung umfasst 182.872 Erdgeschosskandidaten (88,38 Prozent). Die getrennten Dach-, Kollisions- und Altbestandsreihen werden darin erst nach einem eigenen ID-Abgleich angerechnet. [Bezirksbericht](../proofs/berlin-438-tile-districts.json) · [Fortschreibung](../proofs/berlin-438-tile-verified-source-floors.json) · [Exportbeleg](cohorts/berlin-420-438-editable-floor-proof.json)

## Zusammengeführter Quellenstand bis Kachel 438

Die vier bisherigen Exportkohorten und fünf ergänzende Nachweise enthalten 5.589 verschiedene editierbare Modelle. Davon kommen 1.793 zu den bereits erfassten 3.796 Ersatzmodellen hinzu. Zusammen mit den 179.076 ursprünglichen Quellkandidaten ergeben sich 184.665 von 206.908 geeigneten Grundrissen (89,25 Prozent). Zur aggregierten 90-Prozent-Marke fehlen 1.553 Grundrisse in den 438 von 925 ausgewerteten Kacheln. Die Bezirke 08–11 haben in diesem Ausschnitt noch keine erfasste Grundgesamtheit. [Bezirks- und Kohortenbeleg](../proofs/berlin-438-combined-verified-source-floors.json)

Das Zusammenführen prüft die Quittungen, Modellmanifeste und amtlichen Gebäude-IDs gegen die festgeschriebenen Prüfsummen. Wo ein älterer Durchgang nur eine Teilmenge abschloss, werden ausschließlich bereits exportierte IDs gezählt. Der gesonderte Dachfall in Mitte behielt alle Kollisionskomponenten und wurde physisch aus dem MLOD zurückgelesen. Der zusammengeführte Stand beschreibt editierbare Modelle und vorhandene Quellkandidaten. Einbau, native Paketierung und Begehbarkeit in DayZ brauchen eigene Nachweise.

Aus dem Projektverzeichnis mit den bestehenden lokalen Arbeitsständen ausführen. Die optionale Indexdatei enthält pro Gebäude Manifest, Modellprüfsumme, Position und Zielpfad und kann eine spätere Auswahl nach Kachel vorbereiten.

```bash
p="$PWD/work/berlin-native"
t="$p/test-prep"
a="$p/MAP/tools/dayz_terrain/dayz_assets/full_floor_audit"
first="$t/berlin-classified-entry-room-sweep.7yRZlT"
after_358="$t/berlin-entry-room-after-358.JOCHud"
after_390="$t/berlin-entry-room-after-390.wUlfeB"
after_419="$t/berlin-entry-room-after-419.iUf4A5"
ionice -c3 nice -n19 python3 "$a/record_combined_verified_coverage.py" \
  --primary "$first/entry-room-sweep" "$first/full-171-tile-editable-mlods" \
  --primary "$after_358/sweep" "$after_358/verified-editable-floor-models" \
  --primary "$after_390/sweep" "$after_390/verified-editable-floor-models" \
  --primary "$after_419/sweep" "$after_419/verified-editable-floor-models" \
  --frozen "$t/berlin-frozen-171-editable.R2Kkz7/out" \
  --frozen-audit "$t/wholeroom-expansion-audit.ghjQMN" \
  --collision-pilot "$after_390/near-cap-pilot" \
  --collision-complete "$after_390/near-cap-complete" \
  --successor-roofs "$after_390/all-successor-roofs-sealed" \
  --older-roofs "$t/berlin-older-roof-audit.48vCjI/out" \
  --exact-roof "$t/berlin-roof-endpoint-zero-face.lzuQO4" \
  --output /tmp/berlin-438-combined-verified-source-floors.json \
  --export-index /tmp/berlin-438-editable-model-export-index.json
```
