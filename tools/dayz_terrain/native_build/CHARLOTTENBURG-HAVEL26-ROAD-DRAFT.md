# Editierbare Havel-26-Fassung mit Charlottenburger Straßen

Der getrennte Entwurf übernimmt 360 Straßenmodelle aus dem signierten Charlottenburger Prüfcontainer. Die Signatur wurde mit dem Schlüssel des bestehenden signierten Havel-26-Pakets geprüft. Alle 366 ODOL-Mitglieder des Prüfcontainers wurden gegen den unabhängig gelesenen nativen Bestand abgeglichen. Der Einbau verwendet ausschließlich die 360 anhand ihrer Anker, ihrer Quellprüfsummen und ihres Roadway-LOD bestätigten Modelle außerhalb der sechs Gehwegsperren. Im Entwurf kommen 104.920 geprüfte Roadway-Dreiecke hinzu. [Geprüfte ODOL-Prüfsummen](proofs/berlin-charlottenburg-havel26-road-draft-odol-hashes.json)

Der Readback behielt alle 300.829 vorhandenen Objektdatensätze und den Terrain- und Materialpräfix bytegleich. Die 360 Ergänzungen sind einzeln mit ihren Modellpfaden und den ursprünglichen, unveränderten Platzierungsankern abgeglichen. Der Entwurf enthält 301.189 Platzierungen und 2.165 vermessene Straßen. Kein gesperrtes Gehwegmodell ist enthalten. Ein fehlender nativer Beleg, ein verschobener Anker und der Versuch, ein gesperrtes Modell zur Auswahl hinzuzufügen, wurden im Auswahltest abgewiesen. [Rückleseprüfung der editierbaren WRP](proofs/berlin-charlottenburg-havel26-road-draft-readback.json)

Die unteren Straßenzüge am Bahnhof, die offene Höhenfrage an den Stützwänden, die ausgesparte Teilfläche an der Sybelstraße und die Übergänge an den vier Fensterrändern bleiben im Prüfplan markiert. Der Entwurf benötigt einen getrennten nativen Weltbuild, ein neues signiertes Paket und die Spielprüfung. Die laufende Havel-26-Testfassung hat ihren eigenen geprüften Paket- und Spielstand.

## Reproduktion des editierbaren Entwurfs

```bash
p="$PWD/work/berlin-native"
work="$p/test-prep/berlin-charlottenburg-havel26-road-compose.uhiKky"
code="$work/MAP/tools/dayz_terrain/native_build"
havel="$p/test-prep/berlin-havel26-nine-floors-combined.eamwtV"
roads="$p/test-prep/berlin-charlottenburg-native-road-stage.bOBTMS"
survey="$p/test-prep/berlin-384-two-city-preflight.mF3xtN/havel-25-editable-world/berlinfull.wrp"
key="$havel/diagnostic-output/package/release/@BerlinFull/keys/berlintilefixture.bikey"
dayzmake="$p/dayzmake-3.2.1/binary/dayzmake-v3.2.1-debian-trixie-x86_64/dayzmake"
importer="$p/staging/native-mlod-follow-target/release/riffy-berlin-city"
PYTHONPATH="$code" PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 \
  nice -n 16 ionice -c3 "$p/survival-input/.geo-venv/bin/python" "$code/compose_charlottenburg_havel26_roads.py" \
  "$havel/combined-world" "$survey" "$roads/compile-input" "$roads/signed-road-fixture" \
  "$key" "$dayzmake" "$importer" "$work/editable-road-draft-repeat"
```
