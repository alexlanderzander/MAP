# BerlinFull aus mehreren signierten Paketen

Der Paketkatalog entsteht aus den kompilierten Dateien und der Modellliste der finalen WRP-Quelldatei. Jedes PBO erhält einen eigenen nativen Pfad. Der Katalog hält für jede Datei den virtuellen Pfad, die Größe und den SHA-256 fest. Die Prüfung gleicht die Dateien in allen PBOs exakt ab und kontrolliert die Signaturen. Mehrere Pakete dürfen keine Datei unter demselben virtuellen Pfad ausliefern.

Lass den Rust-Import nach der Binarisierung die nativen Objekt-IDs und Positionen mit der Quelle vergleichen. Exportiere danach die eigenen Modellpfade der Quelle.

```bash
city=tools/dayz_terrain/city_import/target/release/riffy-berlin-city
"$city" check-bake /data/Berlin/Stadtquelle.wrp /data/Berlin/compiled/terrain/berlinfull.wrp
"$city" world-models /data/Berlin/Stadtquelle.wrp /data/Berlin/world-models.txt
```

Lege einen Paketplan an. Jeder Ordner unter `compiled` enthält genau die Dateien des zugehörigen PBO. Das Paket `berlinfull.pbo` enthält das Gelände, seine binäre Konfiguration und die erzeugten PAA- und RVMAT-Layer. Weitere Pakete erhalten einen eigenen Pfad unter `riffy/berlinfull/models/` und eine zugehörige `config.bin`. Pfade in der WRP, Konfiguration und in Materialreferenzen verwenden denselben virtuellen Namen. Ergänze über `supplemental_models` bei Bedarf ausdrücklich die eigenen Modelle, die beispielsweise eine Mission lädt.

```json
{
  "packages": [
    {"archive": "berlinfull.pbo", "prefix": "riffy/berlinfull", "source": "terrain"},
    {"archive": "berlin_bridge.pbo", "prefix": "riffy/berlinfull/models/bridge", "source": "bridges"}
  ],
  "supplemental_models": []
}
```

```bash
tool=tools/dayz_terrain/native_build/package_catalog.py
python3 "$tool" manifest /data/Berlin/packages.json /data/Berlin/compiled /data/Berlin/catalog \
  --world-models /data/Berlin/world-models.txt

python3 "$tool" pack /data/Berlin/catalog /data/Berlin/compiled /data/Berlin/release/@BerlinFull \
  --dayzmake /pfad/zu/dayzmake --private-key /pfad/zu/riffy_berlin.biprivatekey \
  --public-key /pfad/zu/riffy_berlin.bikey --mod DayZ/berlinfull/mod.cpp

python3 "$tool" verify /data/Berlin/catalog /data/Berlin/release/@BerlinFull \
  --dayzmake /pfad/zu/dayzmake
```

Der native WRP-Kopf muss `OPRW` sein, die Konfiguration `raP` und jedes Modell `ODOL`. Der Mod-Ordner entsteht nach bestandener Prüfung. Die Ausgabe dokumentiert die Prüfsummen von Katalog, WRP und PBOs sowie die Zahl der geprüften Modelle. Die Navigation und die Survival-Mission übernehmen für ihre weitere Prüfung den identischen WRP- beziehungsweise Gelände-PBO-Stand. Verwahre den persönlichen Signaturschlüssel separat.

Die Paketprüfung prüft Bereitstellung, native Dateiköpfe und unveränderte Bytes. Für Kollision, Loot, Navigation und Windows-Darstellung gelten anschließend die jeweiligen Spieltests.

## Ein PBO pro LoD2-Gebäudekachel

Für statische Gebäude erzeugt `city_shards.py` aus bereits kompilierten Kacheln je ein Paket unter `riffy/berlinfull/models/city/lod2_EEE_NNNN`. Die Eingabedatei nennt die Kachel, das Verzeichnis von `binarize-linux.sh --city-group` und die zugehörigen Exportmanifeste des Rust-Modellbauers. Pfade relativ zur Eingabedatei sind ebenfalls möglich.

```json
{
  "tiles": [
    {
      "tile": "lod2_389_5818",
      "build": "/data/Berlin/native/lod2_389_5818",
      "exports": ["/data/Berlin/mlod/lod2_389_5818/manifest.json"]
    }
  ]
}
```

```bash
python3 tools/dayz_terrain/native_build/city_shards.py +  /data/Berlin/city-batch.json /data/Berlin/city-validated +  --dayzmake /pfad/zu/dayzmake --max-tiles 8
```

Lege die von `city-validated/compiled/city/` erzeugten Kachelordner unter `compiled/city/` und ergänze den Hauptpaketplan um die Pakete aus `city-packages.json`. Übergib dem Katalog bei `manifest` für jede verarbeitete Gruppe zusätzlich `--city-model-index /data/Berlin/city-validated/city-model-index.json`. Der Katalog übernimmt die Indizes und vergleicht jeden Eintrag mit den später verpackten Modellen und Konfigurationen. Die Klassen der Gebäudekacheln müssen eindeutig sein. Die finale WRP-Modellliste bleibt beim Katalogaufbau Pflicht.

Der Kachelbau gleicht MLOD-Exporte, Eingabe-Hashliste, erfolgreichen Compilerstatus und ODOL-v56-Ausgaben ab. Der Modellindex bindet den Compiler-Hash, die Hashlisten, die Modellpfade und die Konfiguration an jedes Paket. Die Quelle einer statischen Kachel enthält ausschließlich die erklärten P3Ds. Für Türen mit eigenem `model.cfg` und `CfgVehicles` braucht die Paketstufe einen separaten Konfigurationspfad, der diese Eingaben vollständig übernimmt und mitprüft.

Für `lod2_389_5818` am Potsdamer Platz wurden zwei vorhandene native ODOL-v56-Modelle und ihre binäre Konfiguration als einzelnes PBO mit einem lokalen Testschlüssel signiert. Präfix, Signatur und alle drei Dateiinhalte wurden gegen den Index geprüft. Der PBO-SHA-256 lautet `c3ba7b69b7c1511d80ff8ef520066dc420c53f740ed3cdc95bd697cc835640ec`. Der Versuch deckt Verpackung und Prüfkette ab. Die vollständige Kachel benötigt den nativen Compilerlauf für ihre übrigen Modelle und die zugehörige WRP. Danach folgen die DayZ-Prüfung mit CE und Navigation und der Windows-Spieltest.
