# Dachprüfung für die Kacheln 359–419

Der Plan enthält 854 Gebäude-IDs aus 59 der geprüften Kacheln. Sie stammen ausschließlich aus der ursprünglichen Kategorie `surveyed_roof_evidence_incomplete` (465 aus Kacheln 359–390, 389 aus Kacheln 391–419). Die Auswahl ist von den 1.301 bereits exportierten primären Erdgeschossen und den 509 ursprünglichen Kollisionsfällen getrennt. Das schließt die 41 darin separat bestätigten Kollisionsmodelle ein. Die 12 in der Dachstichprobe bestätigten Quellen sind Teil der 854. Sie werden erneut geprüft und erst nach dem tatsächlichen P3D-Export angerechnet.

Die Selektion wurde zweimal mit derselben Planprüfsumme erzeugt. Eine veränderte ID der Dachstichprobe wurde vor Erstellung des Plans zurückgewiesen. Die Selektion liest Eingangsberichte, Kachelbelege, Rezeptprüfsummen und den Rust-Writer. Der vollständige Lauf liest anschließend je Kachel die exakten CityGML- und Geometriedaten, prüft die vermessenen Dachflächen mit den bisherigen Grenzen und exportiert ausschließlich Modelle, die der Rust-Reader ohne Reparatur akzeptiert. Eine versiegelte Kachel enthält sowohl den Quellbeleg als auch den Exportbeleg. Der Schlusslauf liest alle angerechneten P3D-Dateien erneut. Der vollständige Geometrielauf steht aus. [Verbindlicher Plan](roof-359-419-full-plan.json)

Im ersten Lauf wurden 239 dieser ursprünglichen Dachfälle über sechs Kacheln geprüft. 197 vollständige Erdgeschosse bestanden den Rust-Export und die Rückleseprüfung der editierbaren Modelle. 41 hatten zu wenig lichte Höhe, ein weiterer Fall scheiterte an der Nachbildung vermessener Dachfugen. Fünf der 197 IDs waren zuvor ausschließlich auf Quellenebene geprüft. [Erster abgeschlossener Arbeitsabschnitt](roof-359-419-initial-progress.json)

## Reproduktion

Aus dem Projektverzeichnis ausführen. `--plan-only` erzeugt und prüft nur die Auswahl. Ohne den Schalter werden pro Aufruf bis zu sechs weitere Kacheln verarbeitet. Das Ausgabeverzeichnis muss zu einem bereits vorhandenen Plan passen.

```bash
p="$PWD/work/berlin-native"
work="$p/test-prep/berlin-entry-room-after-390.wUlfeB"
audit="$work/MAP/tools/dayz_terrain/dayz_assets/full_floor_audit"
code="$audit/roof_evidence"
python="$p/survival-input/.geo-venv/bin/python"
args=("$p/staging/whole-city-geometry-alkis-v2" "$p/staging/whole-city-source-inventory/LoD2"
      "$p/staging/potsdamer-native-composition/berlinfull.wrp"
      "$p/test-prep/berlin-entry-room-after-358.JOCHud/sweep" "$work/sweep"
      "$p/staging/native-mlod-follow-target/release/berlin-city-mlod" "$work/all-successor-roofs-sealed")
env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$audit/..:$audit" \
  "$python" "$code/sweep_successor_roofs.py" "${args[@]}" --plan-only
systemd-run --user --wait --pipe --unit=riffy-berlin-successor-roofs \
  -p CPUQuota=40% -p MemoryHigh=410M -p MemoryMax=600M -p Nice=15 -p IOWeight=12 \
  /usr/bin/ionice -c3 /usr/bin/env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$audit/..:$audit" \
  "$python" "$code/sweep_successor_roofs.py" "${args[@]}" --max-new-tiles 6
```
