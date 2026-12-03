# Berliner Gebäudekachel 377_5811 am AVUS-Übergang

Die bisherige Havelchaussee-WRP enthält 22 signierte Gebäudekacheln. Die lokale Dateiinventur fand dieselben 22 PBO-Namen in den Build-, Signatur- und Paketordnern. `LoD2_377_5811` ist die unmittelbar am Übergang liegende Ergänzung. Das versiegelte Quellenpaket enthält 102 Modelle, 76 geprüfte Innenraumkandidaten und 904 mögliche Loot-Stellen. Die amtliche CityGML-Quelle, Modellprüfsummen und geplanten Platzierungen stimmen exakt überein. [Paketinventur](proofs/berlin-havelchaussee-signed-shard-inventory.json) · [Vorprüfung](proofs/berlin-havelchaussee-377-5811-preflight.json)

Der Plan bindet die editierbare Havelchaussee-WRP `2cb50b0e6fd5e729b20adc884ee1b237cdc325d806dec621e035aaccabb19378`. Die Höhen an 102 Gebäudepositionen und 76 Türpunkten bleiben identisch zur Vermessungsquelle. Alle neuen Grundrisse liegen mindestens 275,55 m von den 28 bearbeiteten Höhenstützpunkten und ihren beeinflussten Geländedreiecken entfernt. Die Prüfung fand keine Flächenüberschneidung mit den 49 vorhandenen AVUS-Wegmodellen, keine doppelte Identität und keinen ungeklärten Objektanker. Bei sieben amtlichen Nachbargrundrissen entstehen an den gemeinsamen Kanten bis zu 1,74 mm breite Überlappungsstreifen. Die nächste Tür liegt mindestens 1,02 m entfernt. [Vorprüfung](proofs/berlin-havelchaussee-377-5811-preflight.json) · [Gemeinsame Gebäudekanten](proofs/berlin-havelchaussee-377-5811-footprint-adjacencies.json)

Der unabhängige Rust-Planer weist 30 überlappende Standardplatzhalter anhand ihrer WRP-IDs aus. Diese dürfen nur auf der angegebenen WRP und bei identischen Rohdatensätzen und Paketabhängigkeiten entfernt werden. Der Plan ändert die Karte während der Prüfung nicht. Die 904 möglichen Loot-Stellen sind Quellkandidaten. Sie brauchen eine getrennte Abnahme im DayZ-Zentralwirtschaftssystem. [Vorprüfung und zugehörige WRP-IDs](proofs/berlin-havelchaussee-377-5811-preflight.json)

Weitere Kandidaten im direkten Einzugsgebiet sind `LoD2_378_5810` mit 1.368 Quellenmodellen, `LoD2_375_5810` mit 259 und `LoD2_374_5810` mit 270. Diese drei haben in den versiegelten Quellenbelegen keine offenen Exportfälle. In `LoD2_377_5810` beziehungsweise `LoD2_378_5811` bleiben 13 beziehungsweise zwei Quellenfälle zu prüfen. [Nahe Gebäudekacheln](proofs/berlin-havelchaussee-nearby-model-receipts.json)

## Nativer Build und Signatur

Der direkte Proton-Start kompilierte alle 102 Modelle mit Windows- und Proton-Status 0. Die unabhängige Prüfung las Kollisions- und begehbare Flächen in den nativen ODOLs zurück. Das lokal signierte `berlin_city_lod2_377_5811.pbo` enthält exakt 103 Einträge und hat SHA-256 `35574893aa9eafe2ef93a5719ad7c1015ab0c5956d78cadde1fb80a9e299ec11`. Der erste Start über den Steam-Laufzeitwrapper hing vor dem Compiler. Für den erfolgreichen direkten Start wurde ein frischer Ordner mit denselben 106 normalisierten Eingabeprüfsummen verwendet. [Nativer Buildbeleg](proofs/berlin-havelchaussee-377-5811-native-complete.json)

Der signierte Index und alle 102 nativen Modelldateien sind an die amtlichen IDs und den exakten Havelchaussee-Platzierungsplan gebunden. Der spätere Einbau ergänzt 102 Objekte und entfernt die 30 geprüften Platzhalter. Das ergibt 299.513 Objekte und 23 signierte Gebäudekacheln. Der Einbau ins WRP und der Spieltest stehen aus. [Anbindung an den Kartenstand](proofs/berlin-havelchaussee-377-5811-signed-plan.json)

## Reproduzieren

Die Quellkachel stammt aus `whole-city-mlod-alkis-v2-winding/LoD2_377_5811`, die amtlichen Platzierungen aus `whole-city-geometry-alkis-v2/LoD2_377_5811`. Verwende die unveränderte Havelchaussee-WRP, die ursprüngliche Vermessungs-WRP, die im Prüfbeleg hinterlegten sechs Original-ODOLs und einen neuen Ausgabeordner.

```bash
"$CITY_IMPORTER" model-plan "$PLACEMENTS" "$HAVELCHAUSSEE_WRP" "$STOCK" "$PLAN"
python "$NATIVE/preflight_havelchaussee_city_377_5811.py" \
  --geometry "$GEOMETRY" --mlod "$MLOD_TILE" --archive "$OFFICIAL_CITYGML_ZIP" \
  --source-wrp "$SURVEY_WRP" --source-manifest "$GEOMETRY_ROOT/manifest.json" \
  --world "$HAVELCHAUSSEE_WORLD" --avus "$AVUS" --native-avus "$VERIFIED_AVUS" \
  --crossing "$CROSSING" --ties "$TIES" --trims "$TRIMMED_ROADS" \
  --stock "$STOCK" --plan "$PLAN" --out "$COHORT/havel-city-preflight.json"
python "$NATIVE/stage_city_batch.py" "$MLOD_ROOT" "$PRISTINE_COMPILER_SEED" \
  "$COHORT/compile-input" LoD2_377_5811 --reflink
```

Für einen wiederholbaren nativen Lauf übernimmt der neue Kohortenordner den Launcher `run_havelchaussee_city_377_5811.sh` als `run-native.sh` und die verwendeten nativen Hilfsskripte als Kopien unter `native-tools/`. `execution.sha256` bindet den Launcher, die Kopien, die Eingabe- und Quellenmanifestdateien, den Quellprüfbeleg, das physische ODOL-Prüfprogramm, DayzMake und den öffentlichen Testschlüssel. Der Launcher wartet auf die laufenden nativen Aufträge für die Havelchaussee-Straßenmodelle und `383_5824`. Er startet erst bei einem freien Compiler und geschlossenem DayZ. Anschließend prüft er alle Modelle und signiert ein einzelnes lokales Gebäude-PBO mit demselben Testschlüssel.

```bash
RIFFY_PROTON_HOST=1 bash "$COHORT/run-native.sh"
python "$NATIVE/bind_havelchaussee_city_377_5811.py" "$COHORT" "$HAVELCHAUSSEE_WORLD"
```
