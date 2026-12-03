# Dachprüfung für die Kacheln 172–358

Der geprüfte ältere Lauf enthält 2.245 bereits exportierte Erdgeschosse und 1.720 zurückgestellte Fälle mit unvollständiger Dachevidenz über 149 Kacheln. Die neue Auswahl bindet exakt diese 1.720 IDs an den Ausgangsbericht und alle 187 versiegelten Quellkacheln des Arbeitsfensters. Sie übernimmt die bestehenden Grenzen für lichte Höhe, Bodenneigung, vermessene Dachflächen und Kollisionskörper. Der erste Lauf an `LoD2_385_5818` prüfte 106 Fälle und bestätigte 91 editierbare Erdgeschosse. Bei 14 Fällen war die lichte Höhe zu gering. Eine Vermessungslücke war größer als die belegte Dachfläche erlaubt. [Erster Rücklesebeleg](roof-172-358-initial-progress.json)

```bash
p="$PWD/work/berlin-native"
a="$p/MAP/tools/dayz_terrain/dayz_assets"
audit="$a/full_floor_audit"
out="$p/test-prep/berlin-older-roof-audit.48vCjI/out"
env PYTHONPATH="$a:$audit" PYTHONDONTWRITEBYTECODE=1 "$p/survival-input/.geo-venv/bin/python" \
  "$audit/roof_evidence/sweep_older_roofs.py" "$p/staging/whole-city-geometry-alkis-v2" \
  "$p/staging/whole-city-source-inventory/LoD2" "$p/staging/potsdamer-native-composition/berlinfull.wrp" \
  "$p/test-prep/berlin-classified-entry-room-sweep.7yRZlT/entry-room-sweep" \
  "$p/test-prep/berlin-zero-visual-faces.mO7axZ/cargo-target/release/berlin-city-mlod" "$out" --max-new-tiles 6
```

`--plan-only` erzeugt die exakte Auswahl ohne Geometrieexport. Die Prüfungen und editierbaren Modelle bleiben je Kachel getrennt. Der vollständige Lauf und der Karteneinbau stehen aus.
