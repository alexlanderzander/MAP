# Sechs eigenständige Wannsee-Gebäudekacheln

Der getrennte Bauordner enthält sechs vollständige Gebäudekacheln von `LoD2_375_5809` bis `LoD2_380_5809`. Von 4.449 editierbaren MLODs enthalten 29 die bestätigten erweiterten Erdgeschosse. Die Kopien verwenden Btrfs-Reflinks mit separaten Inodes. Der Proton-Prefix und die Compiler-Eingaben liegen im neuen Arbeitsordner. Die ursprünglichen Modelle, Compiler-Eingaben und laufenden Dienste wurden nicht geändert.

Die bereits geprüften 4.449 Platzierungen und 694 zu entfernenden Platzhalter sind an die editierbare Brücken-WRP `955edf23eb4d33c24b4bbc2bcf4a88eb27a199602e9dd962a48e2605a094382c` gebunden. Sechs Kacheln ergänzen die 14 bereits signierten Kacheln dieser WRP ohne Namens-, Klassen- oder Modellpfadüberschneidung. Vier Kacheln mit 2.577 bytegleichen Eingabemodellen überschneiden sich mit dem getrennten West-Bau. Bei späterer Kombination darf jede Kachel nur einmal eingebunden werden. Die Spalten 379 und 380 liegen außerhalb des West-Baus.

`source/mlods` enthält versiegelte Modellmanifeste. `source/geometry` und `source/promoted-stock-plan` enthalten die dazugehörigen Platzierungen und den unveränderten Bereitstellungsplan. Der lokale Compiler benutzt `compile-input/batch.json` und `compile-input/inputs.sha256`. Die Eingabeprüfung führt aktuelle Hashes der Prüfwerkzeuge und den erwarteten WRP-Stand über `execution.sha256` mit.

Unter `$COHORT` liegt dieses Verzeichnis. Der Prüfmodus kann unabhängig vom nativen Build ausgeführt werden.

```bash
"$COHORT/compile-and-sign.sh" --check "$COHORT"
```

Sobald der andere native Bau abgeschlossen ist, kompiliert und prüft der Startmodus alle sechs Kacheln in einer isolierten Sitzung. Das Skript verwendet den vorhandenen Projektprüfer `verify_city_odol`, `dayzmake` und denselben öffentlichen Testschlüssel wie die vier bisherigen Indexgruppen.

```bash
"$COHORT/compile-and-sign.sh" --compile-sign "$COHORT"
```

Nach erfolgreicher nativer Prüfung enthält `native-signed-shards/verified/` die sechs PBO-Archive mit ihren Signaturen. Der Modellindex liegt unter `native-signed-shards/shard/city-model-index.json` und der Paketnachweis unter `native-signed-shards/proof.json`. Die Verpackungsprüfung erwartet 4.455 PBO-Einträge einschließlich der sechs Konfigurationen. Der native Start wurde für diese Eingabestufe nicht ausgeführt.
