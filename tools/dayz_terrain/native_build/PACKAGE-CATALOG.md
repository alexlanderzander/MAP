# BerlinFull aus mehreren signierten Paketen

Der Paketkatalog entsteht aus den kompilierten Dateien und der Modellliste der finalen WRP-Quelldatei. Jedes PBO erhält einen eigenen nativen Pfad. Der Katalog hält für jede Datei den virtuellen Pfad, die Größe und den SHA-256 fest. Die Prüfung gleicht die Dateien in allen PBOs exakt ab und kontrolliert die Signaturen. Mehrere Pakete dürfen keine Datei unter demselben virtuellen Pfad ausliefern.

Lass den Rust-Import nach der Binarisierung die nativen Objekt-IDs, Transformationsmatrizen und Modellpfade mit der Quelle vergleichen. `--full` gleicht die Modellindizes über die Modellpfadtabelle der geprüften DayZ-Version OPRW 32 ab. Exportiere danach die eigenen Modellpfade der Quelle. [Bohemia-Wiki · WRP-Modellindizes älterer Formate](https://community.bohemia.net/wiki/Wrp_File_Format_-_OPRWv17_to_24)

```bash
city=tools/dayz_terrain/city_import/target/release/riffy-berlin-city
"$city" check-bake /data/Berlin/Stadtquelle.wrp /data/Berlin/compiled/terrain/berlinfull.wrp --full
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
python3 tools/dayz_terrain/native_build/city_shards.py /data/Berlin/city-batch.json /data/Berlin/city-validated --dayzmake /pfad/zu/dayzmake --max-tiles 8
```

Lege die von `city-validated/compiled/city/` erzeugten Kachelordner unter `compiled/city/` und ergänze den Hauptpaketplan um die Pakete aus `city-packages.json`. Übergib dem Katalog bei `manifest` für jede verarbeitete Gruppe zusätzlich `--city-model-index /data/Berlin/city-validated/city-model-index.json`. Der Katalog übernimmt die Indizes und vergleicht jeden Eintrag mit den später verpackten Modellen und Konfigurationen. Die Klassen der Gebäudekacheln müssen eindeutig sein. Die finale WRP-Modellliste bleibt beim Katalogaufbau Pflicht.

Der Kachelbau gleicht MLOD-Exporte, Eingabe-Hashliste, erfolgreichen Compilerstatus und ODOL-v56-Ausgaben ab. Der Modellindex bindet den Compiler-Hash, die Hashlisten, die Modellpfade und die Konfiguration an jedes Paket. Die Quelle einer statischen Kachel enthält ausschließlich die erklärten P3Ds. Für Türen mit eigenem `model.cfg` und `CfgVehicles` braucht die Paketstufe einen separaten Konfigurationspfad, der diese Eingaben vollständig übernimmt und mitprüft.

Mehrere fertig exportierte Kacheln können dieselbe Proton-Sitzung und dieselbe Compiler-Hashliste verwenden. Binarize arbeitet die Kacheln nacheinander unter ihren späteren Paketpfaden ab und schreibt je ein Ausgabeverzeichnis. Das Staging stoppt bei geänderten Modelldateien, wiederholt verwendeten Namen, zusätzlichen Ausgaben oder einem fehlgeschlagenen Windows-Compiler. `COMPILER_SEED` enthält die vorhandenen Ordner `Binarize` und `compat` mit einem vorbereiteten isolierten Prefix.

```bash
native=tools/dayz_terrain/native_build
python3 "$native/stage_city_batch.py" "$MLOD_ROOT" "$COMPILER_SEED" "$BUILD" LoD2_371_5809 LoD2_371_5812
bash "$native/binarize-linux.sh" --city-batch "$BUILD"
python3 "$native/city_shards.py" "$BUILD/batch.json" "$SHARDS" --dayzmake "$DAYZMAKE"
```

Für die Übernahme in die WRP fasst `sign_staged_city_shards.py` das Staging, die Kollisionsprüfung, die Signatur und den PBO-Inhaltsvergleich zusammen. Der erzeugte Ordner enthält die kompilierten Kacheln, signierten Archive, Modellindizes und Prüfberichte.

```bash
python3 "$native/sign_staged_city_shards.py" "$BUILD/batch.json" "$SIGNED_SHARDS" \
  --dayzmake "$DAYZMAKE" --verifier "$ODOL_VERIFIER" \
  --private-key "$PRIVATE_KEY" --public-key "$PUBLIC_KEY"
```

Der erste gemeinsame Compilerlauf verarbeitete acht Kacheln mit 854 Modellen, 500 Roadway-Ebenen und drei exakten Kollisions-LODs pro Modell. Der Rücklesetest bestätigte die Kollisionsflächen. Die acht PBOs wurden lokal signiert und anhand von 862 nativen Dateien einschließlich Konfigurationen verifiziert. [Compiler- und Paketprüfsummen](proofs/berlin-first-eight-native-shards.json)

Für `lod2_389_5818` am Potsdamer Platz wurden zwei vorhandene native ODOL-v56-Modelle und ihre binäre Konfiguration als einzelnes PBO mit einem lokalen Testschlüssel signiert. Präfix, Signatur und alle drei Dateiinhalte wurden gegen den Index geprüft. Der PBO-SHA-256 lautet `c3ba7b69b7c1511d80ff8ef520066dc420c53f740ed3cdc95bd697cc835640ec`. Der Versuch deckt Verpackung und Prüfkette ab. Die vollständige Kachel benötigt den nativen Compilerlauf für ihre übrigen Modelle und die zugehörige WRP. Danach folgen die DayZ-Prüfung mit CE und Navigation und der Windows-Spieltest.

Der nachfolgende vollständige Compilerlauf für `lod2_389_5818` meldete sowohl unter Windows als auch in Proton den Status 0. Die unabhängige Kollisionsprüfung bestand für 539 Modelle. Bei 315 davon stimmte auch die vorhandene Roadway-Ebene mit dem Quellmodell überein. Das separate Kachel-PBO und seine Testsignatur wurden geprüft. Alle 540 Einträge einschließlich der binären Konfiguration passen zum verwendeten Modellindex. Der Archiv-SHA-256 lautet `3f7da60bc02529f517ae6dbf7828f35f68733599f839d3ce15955e9bcf9a0c76`. Der Nachweis gilt für dieses Kachelpaket. [Prüfsummen und Dateizahlen](proofs/potsdamer-city-tile.json)

### Lokales Testpaket mit der vollständigen Potsdamer Kachel

Für die WRP mit 539 platzierten Gebäuden meldeten Proton und der Windows-Compiler jeweils Status 0. Die Rust-Prüfung und das unabhängige Auslesen der OPRW bestätigten bei allen 288.811 Objekten dieselbe ID, dieselbe vollständige Transformationsmatrix und denselben Modellpfad. Die Modellpfadtabelle hat 587 Einträge. Darunter sind alle 539 neuen Häuser. Ein Gegenversuch mit unveränderter Platzierung und getauschtem Modellindex scheiterte am erwarteten Objekt.

Der Paketkatalog verifizierte das lokale Paar aus `berlinfull.pbo` und dem bereits signierten `berlin_city_lod2_389_5818.pbo`. Die Kachel samt Testsignatur wurde bytegleich übernommen. Im Terrain-PBO wurde genau das WRP ersetzt. Die früheren binären Konfigurationen und übrigen Assets wurden wiederverwendet. `DZ_Data` und `DZ_Water` aus der Geländekonfiguration sowie `DZ_Structures` aus dem Gebäudepaket wurden in den installierten Originalpaketen gefunden. Beide PBOs sind mit dem öffentlichen Testschlüssel im lokalen Paket prüfbar. Die Prüfung umfasst 580 eigene Modelle. DayZ-Spieltest, Navigation und CE folgen mit genau diesem Kartenstand. [Prüfsummen des lokalen Pakets](proofs/potsdamer-compiled-world.json)

Eine zweite Fassung ergänzt die 92 vermessenen Straßenmodelle einschließlich der korrigierten Brückenlandung. Die 288.811 zuvor vorhandenen Objektdatensätze und der Geländeteil der editierbaren WRP sind bytegleich erhalten. Das native Rücklesen bestätigt alle 288.903 Objekt-IDs, Transformationen und Modellpfade. Der lokale Paketvergleich weist exakt 92 neue P3Ds sowie die neue WRP aus. Das bereits signierte Gebäudepaket blieb bytegleich. Die isolierte Prüffassung benötigt die Mission ohne die alten Straßen- und Brückenüberlagerungen. Der Fahrtest, CE und Navigation gehören zur Abnahme der neuen WRP. [Prüfsummen von Welt und Paketen](proofs/potsdamer-city-streets.json) · [Korrektur am südlichen Brückenanschluss](../native_roads/proofs/potsdamer-a2-corrected.json)

Die gemeinsame Prüffassung ergänzt 854 Gebäude aus acht weiteren Kacheln. Sie enthält jetzt 1.393 amtliche Gebäudemodelle und die 92 vermessenen Straßenmodelle. Bei der Übernahme wurden 155 überlappende Altobjekte entfernt. Gelände, Materialdaten und 288.748 vorausgehende Objektdatensätze blieben bytegleich. Nach einem ersten Proton-Fehlerstatus meldete der getrennte Wiederholungslauf zweimal Status 0. Das Rücklesen bestätigte für alle 289.602 Objekte dieselben IDs, Transformationen und Modellpfade. Der Paketkatalog verifizierte alle zehn lokal signierten PBOs und 1.526 eigene Modelle. Dieser Stand verwendet die bisherige Potsdamer Gebäudekachel. Die zwei separat geprüften Durchfahrtsmodelle folgen mit der nächsten Kachelfassung. [Prüfsummen der gemeinsamen WRP und aller PBOs](proofs/berlin-nine-shard-world.json)

## Kompilierte Welt mit den signierten Kacheln verpacken

Der Paketbau liest die Kachelindizes und Originalsignaturen aus dem vorbereiteten Build-Ordner. Er prüft beide Compilerstatus, vergleicht die vollständigen WRP-Transformationen und ermittelt die referenzierten Modellpfade erneut. Der Terrainordner liefert die kompilierten Materialien, Konfigurationen und übrigen Assets für denselben Kartenstand. Die neu kompilierte WRP ersetzt die WRP aus diesem Ordner. Der Paketbau signiert das Terrain-PBO und prüft darin sowie in den unverändert übernommenen Kachelpaketen jeden Eintrag.

```bash
native=tools/dayz_terrain/native_build
python3 "$native/assemble_staged_city_world.py" "$BUILD" "$COMPILED_TERRAIN_ASSETS" "$NEW_PACKAGE" \
  --importer "$CITY_IMPORTER" --dayzmake "$DAYZMAKE" --mod "$MOD_CPP" \
  --private-key "$PRIVATE_KEY" --public-key "$PUBLIC_KEY"
```

Der neu verifizierte Build enthält beide korrigierten Durchfahrtsmodelle. Acht Kachel-PBOs, alle 92 Straßenmodelle und die übrigen Terrain-Dateien wurden bytegleich übernommen. Die WRP und das Potsdamer Kachel-PBO sind neu. Der Prüfbericht umfasst zehn signierte PBOs und 289.602 vollständig abgeglichene Objektplatzierungen. [Prüfbericht der Welt mit den Durchfahrten](proofs/berlin-nine-shard-karlsbad-world.json)

Die editierbare WRP verbindet 13 signierte Gebäudekacheln mit 2.966 amtlichen Gebäuden und 286 Straßenmodellen. Die vier zusätzlichen Gebäudepakete enthalten 1.573 nativ geprüfte Modelle. Für die 194 eingefügten Straßenmodelle aus zwei Wannsee-Blöcken bestätigte die ODOL-Prüfung alle 28.178 sichtbaren und befahrbaren Dreiecke. Die Terrain- und Materialdaten wurden bytegleich übernommen. [Prüfbericht der editierbaren WRP und der neuen Modelle](proofs/berlin-thirteen-shard-wannsee-editable.json)

Binarize hat dieses Weltpaket erstellt. Die Rückleseprüfung der kompilierten WRP bestätigte 291.159 Objekt-IDs samt Transformationen und Modellverweisen sowie 3.293 eigene Modelle. Das lokale Paket umfasst 14 geprüfte PBO-Signaturen. Die neun bisherigen Gebäudepakete wurden bytegleich übernommen. Im Terrainarchiv ändern sich die WRP und der Bestand um genau 194 neue Straßenmodelle. Die Windows-Spielprüfung und der Workshop-Test stehen aus. [Prüfbericht des signierten Weltpakets](proofs/berlin-thirteen-shard-wannsee-world.json)

## Weitere Straßenblöcke übernehmen

`stage_road_group.py` übernimmt ein oder mehrere MLOD-Blockverzeichnisse aus demselben Vermessungslauf. Jede Quelldatei wird mit dem Blockmanifest abgeglichen. Der Compilerordner enthält eine gemeinsame, nach Modellnamen sortierte Liste und bindet beide Kopien der Quellen an die Prüfsummen. `verify_road_odol` vergleicht nach Binarize die gerichteten Flächen der Modelle und des Roadway-LOD. Der nachfolgende Import prüft das vollständige native Ergebnis und hängt ausschließlich neue Straßenmodelle an.

```bash
native=tools/dayz_terrain/native_build
python3 "$native/stage_road_group.py" "$SEED" "$ROAD_BUILD" "$MLOD_BLOCK_1" "$MLOD_BLOCK_2"
bash "$native/binarize-linux.sh" --street-group "$ROAD_BUILD"
"$ROAD_VERIFIER" "$ROAD_BUILD/src" "$ROAD_BUILD" > "$ROAD_PROOF"
python3 "$native/append_verified_roads.py" "$BASE_WORLD" "$SURVEY_WRP_SOURCE" \
  "$ROAD_PROOF" "$ROAD_BUILD/output" "$NEW_WORLD" --importer "$CITY_IMPORTER"
```

Im Basisordner liegen die editierbare WRP, `world-models.txt` und `verified-world.json`. Die Straßenvermessung und die WRP müssen denselben Terrain- und Materialstand haben. Der Import prüft, dass alle vorherigen Objektbytes erhalten bleiben und jede neue Platzierung exakt der Roadway-Prüfung entspricht. Er schreibt die neuen nativen Straßenmodelle und ihre Inventarliste in den neuen Ordner. Der nächste Weltbuild übernimmt die Modelle in den Compiler- und Terrainordner und verwendet alle vorhandenen, signierten Gebäudepakete weiter.

In Wannsee bestanden 446 zusätzliche Straßenmodelle mit 91.651 Roadway-Dreiecken den nativen Vergleich. Die editierbare WRP verbindet insgesamt 732 vermessene Straßenmodelle mit 1.579 Baumstandorten auf zwölf Quadratkilometern. Sechs eindeutig identifizierte Baumplatzhalter wurden ersetzt. Die vorbereitete Kompilierung bindet 293.178 Objekte und 3.739 eigene Modellpfade an dieselben 13 signierten Gebäudepakete. Die Ansicht zeigt die sechs geprüften Straßenblöcke und die 1.210 Baumstandorte des ersten Ausschnitts. [Vermessungsvorschau](../../../Documentation~/Previews/Wannsee-Strassen-Baumstandorte.webp) · [Prüfbericht der editierbaren Karte](proofs/berlin-wannsee-roads-and-surveyed-trees-source.json)

Die Brücke und ihre beiden Zufahrten ersetzen sechs betroffene Straßenmodelle. `stage_street_mask_patch.py` vergleicht die neu gerechneten Blockflächen mit dem ursprünglichen Stand. Unterschiede außerhalb der messbaren Aussparung lassen das ursprüngliche Modell im Bestand. Der Import mit `--mask-patch` und `--road-source-manifest` prüft die Prüfsummen vom Maskenexport bis zum nativen Modell und behält die vorhandenen WRP-Platzierungen bytegleich.

Die editierbare Gesamtprobe enthält die Wannseebrücke, 1.439 Straßenmodelle, 1.579 vermessene Baumstandorte und die signierte Gebäudekachel `LoD2_380_5819`. Die darin erfassten 308 amtlichen Gebäude ergeben 311 physische Modelle. Die neue WRP enthält 294.111 Platzierungen und 4.758 eigene Modellpfade. Beim vorigen Zehlendorf-Lauf war die native Rückleseprüfung der 293.885 Platzierungen vollständig. Die Windows-Kompilierung meldete 0, während Proton 247 meldete. Der neue Paketlauf prüft beide Statuswerte erneut. [Prüfbericht der Brücke und Gebäudekachel](proofs/berlin-wannsee-bridge-recovered-city-source.json)

## Kompilierte Kollisionsflächen prüfen

`verify_city_odol.rs` verlangt bei statischen Gebäuden Geometry, View Geometry und Fire Geometry jeweils einmal in Quelle und kompiliertem Modell. Bei einem Gebäude ohne begehbaren Innenraum kann Roadway in beiden Dateien fehlen. Sobald die Quelle Roadway enthält, muss der Compiler diese Ebene samt Betonbelag und gerichteten Flächen erhalten. Zusätzlich prüft das Werkzeug Modellklasse, Kollisionsmasse und `autocenter=0` sowie die exakten lokalen Positionen und die Zuordnung der gerichteten Flächen zu den benannten Kollisionskörpern. Erfolgreich geprüfte Modelle erhalten die SHA-256-Werte von MLOD und ODOL für den Abgleich mit dem Paketkatalog.

Die beiden nativen Potsdamer Häuser belegen eine einheitliche Umkehr der Eckreihenfolge von MLOD zu ODOL. Der Vergleich berücksichtigt diese Umkehr, zyklische Eckreihenfolgen und geänderte Indizes. Er vergleicht alle übrigen Koordinaten bitgenau und behandelt `+0` und `-0` gleich. Ein Millimeterraster hätte sechs unterschiedliche Kollisionspunkte im kleineren Modell zusammengelegt. Jeder Kollisions-LOD umfasst beim ersten Haus 35 Kollisionskörper und insgesamt 280 Flächen, beim zweiten 101 Körper und insgesamt 900 Flächen. Die Roadway-LODs enthalten 25 beziehungsweise 54 Flächen. Objekte und Geländehöhen in der WRP sowie die Kollisionsreaktion im Spiel werden separat geprüft.

Kompiliere mit den bereits lokal gebauten Rust-Bibliotheken `dayzmake_core` 0.4.0, `forest_core` mit ODOL-LOD-Decoder, `dz_core`, `anyhow`, `serde_json` und `sha2`. `native_deps` und `forest_deps` bezeichnen die Dependency-Verzeichnisse der beiden Builds, die Variablen mit Suffix `_rlib` die jeweiligen Bibliotheksdateien.

```bash
rustc --edition 2021 -C opt-level=1 \
  -L dependency="$native_deps" -L dependency="$forest_deps" \
  --extern dayzmake_core="$dayzmake_core_rlib" --extern forest_core="$forest_core_rlib" \
  --extern dz_core="$dz_core_rlib" --extern anyhow="$anyhow_rlib" \
  --extern serde_json="$serde_json_rlib" --extern sha2="$sha2_rlib" \
  tools/dayz_terrain/native_build/verify_city_odol.rs -o /tmp/verify_city_odol
/tmp/verify_city_odol /data/Berlin/mlod/lod2_389_5818/manifest.json \
  /data/Berlin/native/lod2_389_5818/output > /data/Berlin/lod2_389_5818-physics.jsonl
```

Die JSONL-Datei enthält pro Modell `status: "verified"` oder `status: "failed"`. Bei einer Abweichung meldet das Werkzeug die Ursache und prüft die übrigen Modelle. Es endet mit einem Fehlerstatus, sobald mindestens ein Modell fehlgeschlagen ist. Die Prüfung deckt lokale Modelldaten ab. Der Paketbau verlangt außerdem einen erfolgreichen Compilerlauf.

Mit `--bridge` prüft das Werkzeug ein vermessenes Brückenmodell anhand seines eigenen MLOD-Manifests. Die native Road-Klasse, positive Masse und der feste Ursprung kommen aus dem ODOL-Header. Der Vergleich kontrolliert die gerichteten Flächen der drei Kollisions-LODs und der Roadway. Die Wannseebrücke mit beiden Zufahrten bestand diese Prüfung mit 806 Roadway-Dreiecken und je 634 Kollisionskörpern in Geometry, View Geometry und Fire Geometry. [Natives Prüfergebnis der Wannseebrücke](proofs/wannsee-survey-native-roadwork.json)

Im Gegenversuch verschob ein geänderter MLOD-Kontrollpunkt im kleineren Potsdamer Haus die Geometrie um 0,1 mm. Auch mit aktualisierter Quellprüfsumme lehnte das Werkzeug den Vergleich ab und zeigte `Geometry`, `component01` und die abweichenden Punkte oder Flächen an.

Der vollständige Prüfstand `lod2_389_5818` vom 3. Dezember 2026 lieferte 539 gültige Modellberichte. Alle SHA-256-Werte stimmen mit den Modelllisten des Exports und des Compilerlaufs überein. Je 539 Modelle enthalten Geometry, View Geometry und Fire Geometry. Bei 315 Modellen ist Roadway auf beiden Seiten vorhanden und bei 224 auf beiden Seiten abwesend. Das JSONL-Protokoll hat die SHA-256 `7ae52adbb2920542243f48ded4050a00d4edfaddca5a9697039d0c5668978611`. Der Compilerlauf lieferte über Proton den Status 247 und bleibt für die Paketierung gesperrt. Die unabhängige Modellprüfung endete mit Status 0.
