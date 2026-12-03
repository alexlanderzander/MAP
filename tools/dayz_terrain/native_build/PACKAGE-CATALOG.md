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
