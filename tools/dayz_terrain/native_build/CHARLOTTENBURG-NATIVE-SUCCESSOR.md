# Native Nachfolgefassung für die 360 Charlottenburger Straßenmodelle

Die geprüfte editierbare WRP `547aef09…` ersetzt in der Havel-26-Compilervorlage exakt drei Pins. Das sind die WRP, der Weltbeleg und die Modellpfadliste. Dazu kommen 360 neue ODOL-Dateien. Die normalisierte Eingabeliste enthält damit 14.595 Datei-Pins. Die Planung hat die vorhandenen signierten Kachelarchive, die Prüfsummen aller 360 neuen ODOLs, die sechs ausgeschlossenen Gehwegmodelle und den sauberen Proton-Seed abgeglichen. Der Plan entstand während des laufenden Spieltests. Der vollständige native Eingabeordner wird erst für den getrennten Compilerlauf erzeugt. [Geprüfter Nachfolgeplan](proofs/berlin-charlottenburg-native-successor-plan.json)

| Prüfpunkt | Erwarteter Wert |
| --- | --- |
| Inhalt des Terrain-PBO | 3.134 Mitglieder. Genau die WRP wird ersetzt. 360 Straßen-ODOLs kommen hinzu. |
| Signierte Kachel-PBOs | Alle 26 bestehenden Archive bleiben bytegleich. Das Gesamtpaket enthält 27 signierte Archive. |
| Eigene Modelle im Paket | 13.364 |
| Nativer WRP-Readback | 16.777.216 Höhenwerte, 1.048.576 Materialzellen, 731 geordnete Materialien, 301.189 Platzierungen und 13.371 indizierte Modellpfade |

## Getrennter Compilerlauf

Der bestehende Metadatensatz liegt unter `work/berlin-native/test-prep/berlin-charlottenburg-native-successor.mAU0HN/ready-plan`. Die dortige Datei `relative-inputs.sha256` bindet alle 14.595 Eingaben mit relativen Pfaden. Der Erzeuger kopiert Compiler, Projekt und Abhängigkeiten per Reflink und nimmt die Registrys aus dem eingefrorenen Seed. Er überprüft daraufhin sämtliche Hashes im neuen Ordner. Ein kleiner Kopiertest hat getrennte Primär- und Reserveordner sowie die unveränderte Quell-WRP bestätigt.

```bash
p="$PWD/work/berlin-native"
work="$p/test-prep/berlin-charlottenburg-native-successor.mAU0HN"
code="$work/MAP/tools/dayz_terrain/native_build"
plan="$work/ready-plan/successor-plan.json"
importer="$p/test-prep/berlin-ce-multi-build.GVI9bF/release-cache/release/riffy-berlin-city"

# Separater Lauf nach dem Spieltestfenster.
nice -n 16 ionice -c3 python "$code/plan_charlottenburg_native_successor.py" materialize "$plan" "$work/primary"
RIFFY_PROTON_HOST=1 bash "$code/binarize-linux.sh" "$work/primary/compile-input"
"$importer" check-bake "$work/primary/compile-input/project/riffy/berlinfull/berlinfull.wrp" \
  "$work/primary/compile-input/output/berlinfull.wrp" --physical > "$work/primary-physical.log"
```

Für einen Abschluss mit Windows-Status 0 und Proton-Status 247 gilt der bereits für Havel-26 geprüfte Reserveablauf. `materialize` wird mit demselben Plan und einem eigenen Ausgabeordner wiederholt. Beide Registerdateisätze und WRP-Kopien sind unabhängig. Der erfolgreiche physische Rücklesetest muss für beide Läufe dieselben Werte bestätigen. Liefert auch die Reserve Proton 247, erhält `assemble_staged_city_world.py` zusätzlich `--confirm-native-finish` mit dem Reserve-Compilerordner. Liefert die Reserve regulär Status 0, kann ihr vollständig geprüftes Ergebnis normal paketiert werden.

Die Paketphase verwendet `assemble_staged_city_world.py` mit dem bestätigten `compile-input` und dem zugehörigen `terrain-assets`-Ordner. Die Archiv- und Signaturprüfung erfolgt über `package_catalog.py verify`. Danach bindet `check-package-delta` die Prüfsumme jeder neuen Straße an den zuvor bestätigten ODOL-Bestand und lässt in der Liste der bestehenden Terrain-Mitglieder nur die Änderung an `berlinfull.wrp` zu. Beim Test mit dem tatsächlich signierten Vorgängerpaket hat die Prüfung den fehlenden Readback der neuen Welt erkannt.

```bash
python "$code/plan_charlottenburg_native_successor.py" check-package-delta \
  "$plan" "$work/signed-successor/package" "$work/primary-physical.log"
```

Bei einem Paket mit bestätigter Proton-247-Reserve kommt `--reserve-readback "$work/reserve-physical.log"` hinzu.

## Zeitpunkt für den Serverwechsel

1. Die native Weltprüfung und die Prüfung aller 27 Signaturen müssen abgeschlossen sein. Der Archivvergleich muss genau die neue WRP und 360 zusätzliche Straßen-ODOLs zeigen. Der Charlottenburger Bahnhof, die Sybelstraßen-Aussparung und die sechs zurückgestellten Gehwegmodelle bleiben Teil der dokumentierten Testgrenzen.
2. Die Überlebensmission und der SQLite-Lootkatalog müssen denselben neu signierten Terrain-PBO-Hash verwenden. Die geprüfte Havel-26-Bindung gehört zum bisherigen PBO. Das vorbereitete Testprofil muss seine eigene nachgewiesene Zuordnung von Mission, Karte und Relay haben.
3. Vor dem Serverwechsel müssen die vorgesehenen Workshop-Manifeststände herunterladbar sein und mit den im neuen Serverprofil installierten Signaturen und erforderlichen Mod-Versionen übereinstimmen. Ein getrennter Workshop-Testeintrag erlaubt die Downloadprüfung während der bisherige Server weiter erreichbar bleibt. Beim Austausch eines bestehenden Testeintrags beginnt die Wartung erst nach den beiden lokalen Freigabepunkten und im vereinbarten Spielfenster. Veröffentlichung und Neustart erfolgen dann als ein abgestimmter Wechsel.

Bis zu diesem Wechsel bleibt das bereits signierte Havel-26-Testpaket der laufende Stand. Für die Nachfolgefassung wurden bisher weder ein nativer Compiler noch ein Paket- oder Serverwechsel gestartet.
