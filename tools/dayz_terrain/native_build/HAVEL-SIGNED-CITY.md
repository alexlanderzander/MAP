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

## Weitere geprüfte Kacheln übernehmen

`compose_additive_signed_city.py` verwendet dieselbe Prüfung der editierbaren WRP. Gib für jede neue signierte Indexgruppe einen Beleg über `--batch` an. Bei einer Gruppe mit mehreren Kacheln müssen alle Kacheln und Modellpfade des tatsächlichen signierten Index im Beleg enthalten sein.

```bash
python "$NATIVE/compose_additive_signed_city.py" \
  --world "$VERIFIED_WORLD" --asset-base "$HAVEL_ASSET_BASE" \
  --importer "$CITY_IMPORTER" --batch "$SIGNED_BATCH_RECEIPT" --output "$DESCENDANT"
```

Der Gruppenbeleg `berlin-additive-city-signed-batch-1` enthält `parentWrpSha256`, `parentWorldProofSha256`, `signedGroup` und `tiles`. `signedGroup` enthält `root`, `indexSha256` und `signingProofSha256`. Jeder Eintrag unter `tiles` enthält den nativen Kachelnamen als `tile` und den geprüften Kachelbeleg als `review`. Dateiverweise bestehen aus `path` und `sha256`. Relative Pfade beziehen sich auf den jeweiligen Beleg.

Der Kachelbeleg `berlin-additive-city-tile-placement-review-1` bindet `tile`, die beiden Eltern-Prüfsummen und `parentTerrainAndMaterialPrefixSha256` an die aktuelle Welt. Er enthält `nativeIndexSha256`, `signedArchiveSha256`, `modelCount`, `importPlan`, `placementTable` und `retiredStockRecords`. Jeder Eintrag unter `retiredStockRecords` nennt `id`, `model` und `recordSha256` des zu entfernenden Standardobjekts. `placementEvidence` verweist auf die geprüften Befunde unter `terrain`, `doorways` und `existingObjects`. Erst wenn alle Befunde für die gemeinsam geplanten Kacheln geprüft sind, erhält der Beleg `placementApproved: true` und leere Listen für `unresolvedTerrainChecks`, `unresolvedDoorwayChecks` und `unresolvedExistingObjectConflicts`. Eine signierte Modelldatei allein bestätigt ihre Einbaulage noch nicht.

Die Quellen und die Prüfroutine für Compiler-Eingaben funktionieren mit mehreren zusätzlichen Gruppen. Der erneute Import der 106 bereits geprüften Gebäude erzeugte dieselbe WRP und denselben unabhängigen Platzierungsbeleg wie die ursprüngliche Zusammenführung. Ein Testbeleg mit einer offenen Türprüfung wurde vor dem Schreiben einer Welt abgewiesen. [Beleg des wiederholten Imports](proofs/berlin-havel-additive-signed-city-regression.json)

## Loot-Vorschläge für den neuen Kartenstand

Der bisherige Vorschlag mit 5.328 Gebäuden ist anhand der tatsächlichen WRP-Datensätze erhalten. Für die neu platzierten Gebäude prüft der Lauf die versiegelten Quelldateien, die signierten Modell-Mittelpunkte und die unabhängig gemessenen Platzierungen. Daraus entstehen sechs Prüfsätze mit insgesamt 5.407 Gebäuden und 51.542 Bodenpositionen. Die Positionsprüfung im DayZ-Client steht aus. [Quellen- und Platzierungsprüfung](proofs/berlin-havel-24-loot-source-extension.json)

```bash
"$GEOSPATIAL_PYTHON" "$NATIVE/extend_city_loot_batches.py" \
  --previous-batches "$PRIOR_BATCHES" --previous-proof "$PRIOR_LOOT_PROOF" \
  --previous-wrp "$PRIOR_EDITABLE_WRP" --world "$WORLD" \
  --readback "$WORLD/city-placement-readback.json" --importer "$CITY_IMPORTER" \
  --output "$NEW_BATCHES" \
  "$GEOMETRY/LoD2_377_5811/placements.json" "$GEOMETRY/LoD2_383_5824/placements.json"
```

## Südliche Gebäudekachel im 25-Kachel-Stand

Das Modellpaket `lod2_384_5810` enthält 1.107 native Gebäudemodelle. Binarize kompilierte die zwei reparierten Überdachungen. Die übrigen 1.105 Modelle und ihre physischen Prüfzeilen sind bytegleich zum vorherigen nativen Stand. Beide neuen Kollisionskörper wurden einmal für sich und erneut beim Signieren geprüft. Die lokale Signatur und alle 1.108 Paketdateien wurden verifiziert. [Signatur, native Prüfung und Karteneinbau](proofs/berlin-havel-25-signed-city-editable-world.json)

Die editierbare Welt enthält 300.368 Platzierungen in 25 signierten Gebäudekacheln. Sie behält 299.261 frühere Objektdatensätze und übernimmt die 1.107 neuen Platzierungen nach dem Ersetzen von 253 Standardobjekten. Das Gelände und alle 101 bereits geprüften Höhenkorrekturen bleiben erhalten. Für die spätere Spielprüfung gibt es sieben Loot-Quellsätze mit 6.205 Gebäuden und 60.962 Bodenpositionen. Die ursprünglichen 5.407 Loot-Anker stimmen bytegleich mit dem 24-Kachel-Stand überein. [Loot-Quellenprüfung](proofs/berlin-havel-25-loot-source-extension.json)
