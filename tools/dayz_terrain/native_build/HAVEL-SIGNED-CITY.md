# Zwei signierte Gebäudekacheln auf der Havelchaussee-Welt

Die editierbare Havelchaussee-Welt erhält beide geprüften Gebäudekacheln in einem gemeinsamen Importplan. Der Plan ist an dieselbe Quell-WRP gebunden wie die beiden einzelnen Vermessungsprüfungen. Er übernimmt die 102 Gebäude aus `LoD2_377_5811` und die vier Gebäude aus `LoD2_383_5824` an ihren geprüften Positionen. 33 überprüfte Standardobjekte werden ersetzt. Alle übrigen 299.408 vorhandenen Objektdatensätze bleiben bytegleich. Die neue Welt enthält 299.514 Platzierungen und 24 signierte Stadtkacheln in neun Indexgruppen.

Die unabhängige Rückleseprüfung berechnet die Gebäudeanker aus den signierten ODOL-Mittelpunkten. Die größte Abweichung auf einer Achse beträgt 0,547 mm. Die 28 Havelchaussee-Höhenkorrekturen und die 73 früheren Korrekturen bleiben erhalten. Die 28 Höhenunterschiede im historischen Geländevergleich der Kachel `LoD2_377_5811` entsprechen exakt den bereits übernommenen Havelchaussee-Korrekturen. Die Geländehöhen an den zugehörigen Gebäudeankern und 76 geprüften Türpositionen entsprechen ihrer ursprünglichen Referenz. Die Vermessungsprüfung hat keine Überschneidung mit den geprüften AVUS-Fahrbahnflächen festgestellt. [Einbau- und Geländeprüfbeleg](proofs/berlin-havel-two-signed-city-editable-world.json)

## Getrennte Compiler-Eingabe

`$SOURCE` bezeichnet den ursprünglichen Havelchaussee-Weltordner. `$HAVEL_ASSET_BASE` ist seine geprüfte native Modellbasis. `$PILOT` und `$HAVEL_COHORT` enthalten die jeweiligen signierten Archive, Modellindizes und geprüften Importpläne. `$SHARD_ROOTS` bezeichnet hier das Bash-Array mit den neun geprüften Wurzeln für die signierten Archive. Verwende den Rust-Weltleser mit `check-bake --physical`.

```bash
python "$NATIVE/compose_havel_signed_city.py" \
  --world "$SOURCE" --asset-base "$HAVEL_ASSET_BASE" --pilot "$PILOT" \
  --cohort "$HAVEL_COHORT" --importer "$CITY_IMPORTER" --output "$WORLD"

bash "$NATIVE/stage_city_world.sh" "$HAVEL_ASSET_BASE/compiler-seed" "$WORLD" \
  "${SHARD_ROOTS[0]}" "$CITY_IMPORTER" "$NEW_STAGE" "${SHARD_ROOTS[@]:1}"

python "$NATIVE/verify_havel_signed_city_stage.py" \
  --previous "$ORIGINAL_22_TILE_STAGE" --stage "$NEW_STAGE" --source "$WORLD" \
  --asset-base "$HAVEL_ASSET_BASE" --output "$READY_PROOF"
```

In der neuen Compiler-Eingabe kommen ausschließlich 106 ODOLs, zwei native Kachelkonfigurationen und die zehn signierten Abhängigkeitsdateien der beiden Kacheln hinzu. Von den vorhandenen Prüfsummen ändern sich nur Weltdatei, Modellliste und Weltbeleg. [Prüfbeleg der 24-Kachel-Compiler-Eingabe](proofs/berlin-havel-two-signed-city-compiler-ready.json)
