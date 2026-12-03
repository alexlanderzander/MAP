# Compiler-Eingaben für eine zusätzliche signierte Havel-Kachel

Der Offline-Prüfer übernimmt einen bereits geprüften editierbaren Nachfolger. Er bindet dessen Geländebeleg, native Modellbasis und frühere signierte Stadtgruppen an die exakte eingefrorene Eingabeliste des Vorgängers. Ein vorhandener Paketbeleg kann zusätzlich die genaue Identität eines bereits kompilierten Vorgängers belegen. Für Havel-25 ist dies das lokal signierte Havel-24-Diagnosepaket.

Mit `--expected-tile lod2_384_5810=1107` muss die neue Gruppe genau die 1.107 korrigierten und signierten Modelle dieser Kachel enthalten. Der Vergleich lässt bei vorhandenen Eingaben nur die neue WRP, deren Modellliste und ihren Weltbeleg zu. Die übrigen alten Prüfsummen müssen übereinstimmen. Der neue Beleg enthält die zusätzlichen ODOLs, Kachelkonfigurationen und signierten Abhängigkeitsdateien einzeln. Das Ausgabeziel für den Compiler bleibt leer.

```bash
python "$NATIVE/stage_additive_havel_compiler_inputs.py" \
  --previous "$PREVIOUS_STAGE" --previous-ready "$PREVIOUS_READY" \
  --previous-package-acceptance "$PREVIOUS_PACKAGE_ACCEPTANCE" \
  --source "$VERIFIED_WORLD" --asset-base "$HAVEL_ASSET_BASE" \
  --importer "$CITY_IMPORTER" --stage "$NEW_STAGE" --output "$READY_PROOF" \
  --expected-tile lod2_384_5810=1107 --prepare
```

`--prepare` erstellt eine neue Compiler-Eingabe mit dem vorhandenen `stage_city_world.sh`. Ein unabhängiger Wiederholungstest desselben Snapshots kann die Option weglassen und einen neuen Pfad für `--output` verwenden. Der Prüfer startet weder Binarize noch DayZ und baut kein Paket.
