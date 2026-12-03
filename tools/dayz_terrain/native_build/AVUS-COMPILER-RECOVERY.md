# Reserve-Build für die AVUS- und Charlottenburg-Welt

Der erste Lauf für den Stand mit 299.435 Objekten erzeugte `output/berlinfull.wrp` und protokollierte Windows-Compiler-Status 0. Proton meldete Status 247. Der Reserve-Ordner enthält dieselben eingefrorenen Projektdateien und Paketabhängigkeiten und einen frischen Proton-Prefix aus dem bereits geprüften Compiler-Seed. Das Prüfprotokoll bindet beide Eingabelisten über ihre relative Pfadnormalisierung.

## Isolierte Eingabe erzeugen

`SOURCE` ist der eingefrorene `combined-world-compile-input`. `SEED` verweist auf `combined-world-base-charlottenburg/compiler-seed` neben dieser Eingabe. Lege `TRIAL` als neuen absoluten Pfad auf demselben Reflink-fähigen Dateisystem an.

```bash
mkdir -m 700 -- "$TRIAL/clone-pending" "$TRIAL/clone-pending/output"
nice -n 19 ionice -c3 cp -a --reflink=always -- \
  "$SOURCE/project" "$SOURCE/dependency-artifacts" "$SOURCE/Binarize" \
  "$SOURCE/world-models.txt" "$SEED/compat" "$TRIAL/clone-pending/"
ln -sfn -- "$TRIAL/compile-input/Binarize" "$TRIAL/clone-pending/project/binarize"
ln -sfn -- "$TRIAL/compile-input/project" "$TRIAL/clone-pending/compat/pfx/dosdevices/p:"
ln -sfn -- "$TRIAL/compile-input" "$TRIAL/clone-pending/compat/pfx/dosdevices/z:"
nice -n 19 ionice -c3 python3 -B "$NATIVE/verify_world_recovery_input.py" "$SOURCE" "$SEED" "$TRIAL"
```

Die Prüfung liest alle 12.279 verzeichneten Dateien erneut und prüft das leere Ausgabeverzeichnis, die Laufwerksziele und die vollständige WRP- und Indexbindung. Die Ressourcenverknüpfungen `project/DZ` und `project/riffy/berlinfull/data` behalten ihre eingefrorenen Ziele. Ihre Dateien werden ebenfalls gegen die Projektprüfsummen gelesen. Beim Erfolg stehen `compile-input/inputs.sha256` und `recovery-ready-proof.json` im neuen Arbeitsordner. Die Routine benötigt keinen Compilerlauf.

Ein erneuter nativer Lauf nutzt diese Eingabe erst nach vollständiger Prüfung des ersten OPRW und bei freiem Compiler. Die bestehende Prüfkette für einen optionalen Diagnosebau verlangt zwei getrennte native Ergebnisse, dieselben normalisierten Eingaben, beide Windows-Exitmarker 0 und die vollständige Geometrieprüfung. Der Einsatz in DayZ benötigt einen eigenen Spieltest.

Für den späteren Fischerhüttenweg-Weltstand verweist `SOURCE` auf dessen eingefrorene Compiler-Eingabe und `SEED` auf die Compilerbasis mit den elf geprüften Fischerhüttenweg-Modellen. Verwende dieselben Reflink- und Laufwerksschritte. Gib beim abschließenden Prüfaufruf zusätzlich `--stage-proof "$FISCHER_WHOLE_WORLD_READY"` an. Dieser Beleg bindet 12.283 Eingabedateien, 299.439 platzierte Objekte, den aktualisierten Geländebereich und die sieben vorhandenen signierten Indexgruppen. [Fischerhüttenweg-Eingabebeleg](proofs/berlin-fischerhuettenweg-whole-world-compiler-ready.json)

Die separate Reserve für Fischerhüttenweg ist vorbereitet und bleibt offline. Alle 12.283 Eingabeprüfsummen entsprechen den normalisierten Pfaden des ersten Laufs. Die geklonten Projektdateien und der frische Proton-Prefix sind unabhängig. Die unveränderten offiziellen Spielressourcen und Terraintexturen bleiben über die bereits geprüften Verknüpfungen eingebunden. [Prüfbeleg der Fischerhüttenweg-Reserve](proofs/berlin-fischerhuettenweg-native-world-recovery-input.json)

## Reserve für Havelchaussee mit 24 signierten Kacheln

Für diesen Stand verweist `SOURCE` auf `test-prep/berlin-havel-two-signed-city.ewBkBR/whole-world-compile-input`. `SEED` verweist auf `staging/berlin-havelchaussee-native.GqbLZ9/world-base/compiler-seed`. Der Prüfbefehl erhält `--stage-proof "$SOURCE/../whole-world-ready.json"`. Die Reserve übernimmt den unveränderten Proton-Prefix aus dem eingefrorenen Seed und bindet `P:`, `Z:` und den Compilerpfad an die neue Eingabe. Ausgabe, Logs und Zustandsdateien des ersten Compilerlaufs werden nicht kopiert.

Die Prüfung erwartet 24 eindeutige Kacheln aus neun signierten Indexgruppen. Sie bindet jede lokale Gruppendatei an die im Weltbeleg hinterlegten Hashes und liest alle 12.403 Eingabedateien erneut. Der Reserve-Ordner wird mit leerem Ausgabeordner bereitgestellt. [Prüfbeleg der Havel-Reserve](proofs/berlin-havel-24-native-world-recovery-input.json)

Weitere Havel-Stände verwenden ihren eigenen versiegelten Compilerbeleg unter `--stage-proof`. Der Beleg muss den Eingabeordner, das verifizierte Vorgängerpaket und die neu übernommenen Kacheln binden. Die Reserve vergleicht den geerbten Compiler-Seed sowie die exakten Paketgruppen und Dateiprüfsummen mit der zugehörigen editierbaren Welt. Starte die Reserve erst nach dem Abschluss des ersten nativen Laufs und dessen Geometrieprüfung.
