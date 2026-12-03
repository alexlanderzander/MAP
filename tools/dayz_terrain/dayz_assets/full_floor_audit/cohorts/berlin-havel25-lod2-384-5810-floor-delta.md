# Neun vollständige Erdgeschosse für LoD2_384_5810

Von den 2.245 neu geprüften Erdgeschossmodellen liegen neun in dieser bereits signierten Havel-25-Kachel. Das ist die größte Überschneidung der neuen Serie mit einem aktiven Gebäudepaket. Die neun bisherigen Eingangsräume erhalten ihre vollständig geprüften Erdgeschosse. Modellnamen, Gebäudeklassen, amtliche Außenflächen, vorhandene Türen und ihre WRP-Platzierung bleiben exakt gleich. Die Kachel behält die beiden bereits signierten Überdachungsreparaturen sowie alle übrigen 1.098 MLODs und ODOLs. Gelände, Bestandsobjekte und die WRP selbst brauchen für diesen Änderungssatz keine neue Fassung.

Die Prüfung zählt 349 bitgleiche Geländerasterpunkte unter den neun Gebäuden. An den tatsächlichen float32-Weltankern liegt der größte Höhenfehler zwischen dem geprüften Boden und den Roadway-Stützpunkten bei 0,155 mm. Alle 37 bisherigen Lootpunkte bleiben über einem Roadway-Dreieck. Ihre größte Höhenabweichung am neuen Boden beträgt 0,060 mm. Das neue Quellmaterial enthält 1.375 geprüfte Punkte für einen späteren Loot-Abgleich. Die Traversierung im Spiel steht aus.

`compiler-delta` enthält genau neun Modelle. Der unveränderte Rest kommt aus den beiden authentifizierten Vorgängerläufen. `compiler-full` bindet alle 1.107 MLODs und ihre Quellen für die spätere vollständige Physikprüfung des signierten PBO. `floor-native-ready.json` bindet die Eingaben, die akzeptierte Ausgangskarte und die Ergebnisse dieser Prüfung. [Geprüfter Beleg](berlin-havel25-lod2-384-5810-floor-delta-proof.json)

## Signierter Stand

Binarize hat die neun Ersatzmodelle kompiliert. Das signierte Kachelarchiv enthält 1.108 geprüfte Dateien. Bei den übrigen 1.098 Modellen stimmen die Physikprotokolle mit dem Vorgänger exakt überein. Nach Extraktion aus beiden signierten Archiven sind auch die native Modellmitte und die Begrenzungen bei allen neun Modellen identisch. Dadurch kann der Austausch die bestehende WRP verwenden. [Native Archivprüfung](../../../native_build/proofs/berlin-havel25-5810-nine-floors-signed-native.json) · [Modellmittelpunkte und Grenzen](../../../native_build/proofs/berlin-havel25-5810-nine-floors-native-centres.json)

Die separate Paketprüfung hat alle 26 signierten Archive kontrolliert. Nur das Gebäude-Archiv dieser Kachel und seine zugehörigen Signatur- und Katalogdaten wurden ausgetauscht. Die übrigen 25 Archive und die native WRP sind bytegleich. Dieser Testbau bleibt bis zur Spielprüfung getrennt. [Paketprüfung](../../../native_build/proofs/berlin-havel25-5810-nine-floors-package.json)

## Offline wiederholen

```bash
p="$PWD/work/berlin-native"
t="$p/test-prep/berlin-384-two-city-preflight.mF3xtN"
a="$p/MAP/tools/dayz_terrain/dayz_assets"
out="$p/test-prep/berlin-havel25-floor-5810-replay"
nice -n 16 ionice -c3 env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$a" \
  "$p/survival-input/.geo-venv/bin/python" "$a/full_floor_audit/stage_signed_floor_delta.py" \
  --tile LoD2_384_5810 \
  --previous "$t/5810-compiler-input-delta/batch.json" \
  --previous-geometry "$t/5810-canopy-geometry/geometry.json" \
  --world "$t/havel-25-editable-world" \
  --package "$p/staging/berlin-havel-25-offline-acceptance.7CxhS3/accepted/package" \
  --audit "$p/test-prep/berlin-classified-entry-room-sweep.7yRZlT" \
  --audit-baseline-geometry "$p/staging/whole-city-geometry-alkis-v2/LoD2_384_5810/geometry.json" \
  --export-proof "$a/full_floor_audit/cohorts/berlin-172-358-all-171-tile-editable-floor-proof.json" \
  --survey-wrp "$p/staging/potsdamer-native-composition/berlinfull.wrp" \
  --mlod-tool "$p/staging/native-mlod-follow-target/release/berlin-city-mlod" \
  --output "$out"
sha256sum --strict --quiet --check "$out/compiler-delta/inputs.sha256"
```
