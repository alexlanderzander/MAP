# Havel-24-Paket und getrennte Loot-Diagnosen

Der Offline-Ablauf verwendet die geprüfte Havel-Welt mit 24 signierten Stadtkacheln und die Terrain-Dateien aus der zugehörigen nativen Modellbasis. Der Rust-Weltleser prüft die erzeugte OPRW-Datei physisch gegen die editierbare Quelle. Die Paketstufe beginnt erst nach diesem Vergleich und dem dokumentierten Windows-Compilerstatus 0.

Bei Proton-Status 0 ist die physisch geprüfte Weltdatei für die normale Paketprüfung freigegeben. Bei Proton-Status 247 wartet die Paketstufe auf eine separat kompilierte Reserve. Der Reservebeleg muss zur ursprünglichen Eingabeliste passen. Beide OPRWs benötigen eigene Windows-Erfolgsmarker und denselben physischen Rücklesebefund. Falls beide Proton-Läufe 247 melden, wird das Paket als Diagnosepaket gekennzeichnet.

## Loot-Diagnosen vorbereiten

Die Konfigurationsdatei gibt die vorhandenen Pfade zum signierten Build, zum eingecheckten Weltbeleg, zum Havel-Terrain, zum lokalen Signaturschlüssel und zu den bereits vermessenen Loot-Quelldateien an. Der Ausgangsordner muss neu sein. Die Skripte und Schlüsseldateien der vorhandenen Riffy-Diagnose werden direkt aus dem geprüften lokalen Bestand übernommen.

```bash
python3 "$NATIVE/stage_havel_24_package_and_loot.py" "$CONFIG" --check-inputs
python3 "$NATIVE/stage_havel_24_package_and_loot.py" "$CONFIG" --wait
```

`--check-inputs` prüft die Quellbelege und die vorhandene Prüfkette. `--wait` wartet auf die echten Compiler-Ergebnisse und erstellt anschließend das Paket und die getrennten Diagnoselaufzeiten. Der Ablauf ruft keinen Compiler und keinen Spielserver auf.

Der geprüfte Havel-24-Quellstand enthält sechs Batches mit 5.407 Gebäuden und 51.542 Bodenpunkten. Die Summen und IDs stammen aus den jeweiligen überprüften Quelldateien. `prepare-loot-survey-set.py` bindet diese Quelldateien an die signierten Archive und den nativen WRP-Hash. `stage-survey-structures.sh` erzeugt pro Batch eine eigene Laufzeit mit geprüftem Plan, leerer Spawn-Konfiguration und ohne importierte Spielstände. Der abschließende Abgleich prüft alle Gebäude- und Punkt-IDs je Batch sowie die vollständigen Signatur- und Dateiprüfsummen der Laufzeit. Der tatsächliche Test der Bodenpunkte in DayZ erfolgt später separat. [Vorprüfung und erster nativer Befund](proofs/berlin-havel-24-offline-package-loot-preflight.json)

Beide nativen OPRWs bestätigten dieselben 299.514 Objekttransformationen und denselben Terrain- und Materialbestand. Das fertig signierte Diagnosepaket enthält 25 Archive. Alle sechs getrennten Loot-Laufzeiten wurden erzeugt und geprüft. DayZ blieb während des gesamten Ablaufs aus. [Paket- und Laufzeitbeleg](proofs/berlin-havel-24-offline-package-loot-result.json)
