# Brandenburger Tor als DayZ-Modell

Die Konvertierung erzeugt sieben editierbare Modelle. Das Haupttor besteht aus dem südlichen und nördlichen Stützenabschnitt, dem Fries, der Attika und der Quadriga. Alle fünf Teile verwenden denselben Aufstellpunkt. Der Nord- und Südflügel behalten jeweils ihr eigenes Modell. Die Vorlage ist Codrivers prozedurales Modell mit vereinfachter Quadriga, Reliefs und Dachprofilen. Der Export enthält alle 33.936 Dreiecke und fünf Grundfarben. Der Berliner Denkmalbestand dokumentiert fünf Durchgänge. [Codriver-Modell](https://github.com/codriver-io/codriver-3d-assets/blob/main/docs/assets/top-cities-brandenburg-gate.md), [Berliner Denkmaldatenbank](https://denkmaldatenbank.berlin.de/daobj.php?obj_dok_nr=09065019)

## Eingaben und Reproduktion

Die Quell- und Modelldateien liegen lokal außerhalb von Git. Die Konvertierung prüft ihre gespeicherten Prüfsummen. Lade aus Codrivers Verzeichnis `public/models/buildings` die Dateien `brandenburg-gate-near.glb` und `brandenburg-gate.json`. Lege `geometry.js`, `config.js` und `footprint.js` aus dem Quellordner in `GATE_JS`. Für die Dekompression verwende die offizielle `meshopt_decoder.mjs` aus Meshoptimizer v1.2. [Codriver-Modelle](https://github.com/codriver-io/codriver-3d-assets/tree/main/public/models/buildings), [Geometriequellen](https://github.com/codriver-io/codriver-3d-assets/tree/main/src/peregrine/landmarks/top-cities/brandenburg-gate), [Meshoptimizer v1.2](https://github.com/zeux/meshoptimizer/tree/v1.2/js)

`OFFICIAL_ZIP` verweist auf `LoD2_389_5819.zip`. `OFFICIAL_TILE` enthält `placements.json` und `tile-state.json` aus dem geprüften LoD2-Export für diese Kachel. `WORLD` enthält die editierbare WRP, ihren Ganzdatei-Prüfbeleg `whole-file-readback.json` und die darin gebundene Modellliste. `GEO_PYTHON` ist eine lokale Python-Umgebung mit NumPy, Shapely und PyProj. `MLOD_EXPORTER` zeigt auf das bestehende Rust-Programm `berlin-city-mlod`. [Geoportal Berlin LoD2-Kachel](https://gdi.berlin.de/data/a_lod2/atom/LoD2_389_5819.zip)

```bash
native=tools/dayz_terrain/native_build
node "$native/decode_brandenburg_gate_glb.mjs" \
  "$GATE_GLB" "$MESHOPT_DECODER" "$WORK/brandenburg-gate-uncompressed.glb"
"$GEO_PYTHON" "$native/prepare_brandenburg_gate.py" \
  --decoded-glb "$WORK/brandenburg-gate-uncompressed.glb" \
  --publisher-manifest "$GATE_JSON" --publisher-sources "$GATE_JS" \
  --official-zip "$OFFICIAL_ZIP" --official-placements "$OFFICIAL_TILE/placements.json" \
  --world "$WORLD/berlinfull.wrp" --world-readback "$WORLD/whole-file-readback.json" \
  --world-models "$WORLD/world-models.txt" --output "$WORK/gate-source"
"$MLOD_EXPORTER" audit "$WORK/gate-source/geometry.json" > "$WORK/gate-audit.json"
"$MLOD_EXPORTER" export "$WORK/gate-source/geometry.json" "$WORK/gate-editable"
"$GEO_PYTHON" "$native/verify_brandenburg_gate_mlod.py" \
  --source-proof "$WORK/gate-source/source-proof.json" \
  --geometry "$WORK/gate-source/geometry.json" \
  --editable "$WORK/gate-editable" --output "$WORK/gate-mlod-readback.json"
```

Für die Prüfung eines bestehenden Exports übergib dessen Verzeichnis an `--editable`. Die Konvertierung erzeugt `geometry.json` und `source-proof.json` im neuen Ausgabeverzeichnis. Die Eingaben können unter beliebigen lokalen Pfaden liegen und bleiben für diesen Quellenstand mit den folgenden Prüfsummen gebunden.

| Eingabe oder Prüfergebnis | SHA-256 |
| --- | --- |
| Codriver Original-GLB | `1483b99707550da8a076eaecaa9c105dff4f8816f1b70f5c93e93043c69cc095` |
| Codriver Modellmanifest | `886d228872c28114739d3f7525a3e00f02b53e1716df250f66445bceb6001c01` |
| Meshoptimizer Decoder | `cb08bf53ad8ad9693d8bb759b2dbade350eb38bcce63d005385e225b564c5f6a` |
| Dekomprimiertes GLB | `525efcb388792f85bc2dde13c1d8e1ec55e92823baed65819d4a6a642cdfa6fa` |
| Geoportal LoD2-Archiv | `86084bf012830c373bbcb4ac1ca2814153430bb9a1eb6d8271b1f7fc8ccecd17` |
| Geometrie mit sieben Modellen | `14c6e73806ab0b1651012cc0aceb72e6d465a9c2344bcac6ded853e05c0c0d90` |

## Prüfergebnis und Einbau

Der erste native Compilerlauf erzeugte ODOLs für beide Außenflügel und meldete für das Haupttor mit 33.429 Sichtpunkten `Too many vertices`. Die Konvertierung begrenzt jetzt jede Sichtstufe vorsorglich auf 12.000 Punkte und 24.576 Flächenecken. Die größte neue Sichtstufe hat 11.712 Punkte und 23.916 Flächenecken. Die exakte Grenze dieses Compilerfehlers wurde nicht gemessen.

Der Vergleich mit der ersten Geometrie bestätigt identische Dreiecke, Originalfarben und Aufstellpunkte. Nur der bisher gemeinsame Kollisionskörper von Attika und Sockel ist in zwei direkt aneinandergrenzende Körper geteilt. Ihr gemeinsamer Umfang stimmt mit dem ursprünglichen Körper überein. Beide P3D-Dateien der Außenflügel bleiben bytegleich.

Der unabhängige Leser prüfte sieben P3D-Dateien und ihre Float32-Positionen. Alle fünf Korridore mit 1,8 m Breite und 16 m Länge sind in den geprüften Sicht- und Kollisionsstufen frei. Der Leser prüft sowohl die Flächen als auch die räumlichen Hüllen der benannten Kollisionskörper. Der Korridor reicht bis 2,2 m über seine jeweils höchste Geländeprobe. Der native Geländeboden dient als Lauffläche.

Die drei Prüfungen für vollständige Dreieckszuordnung, Kollisionsgrenzen und Größenbudget laufen mit `"$GEO_PYTHON" "$native/test_brandenburg_gate_split.py"`.

Die Mitte liegt bei DayZ X 21.917,9362 und Z 23.699,1263. Sie liegt 0,43 m vom amtlichen LoD2-Anker `DEBE01YYK0001xqy` entfernt. Die Platzierungsdrehung beträgt null Grad, da die Vorlage bereits ausgerichtet ist. Das Modell steht auf einer gemeinsamen Höhe von 34,6104 m. Am Mitteltor kann das Gelände dadurch bis zu 32 cm des Sockels verdecken. Eine spätere optische Anpassung kann die Fundamente einzeln an die Platzhöhe anpassen und die Architekturhöhe erhalten.

Der statische Abgleich mit 300.997 Objekten in der editierbaren WRP fand einen vorhandenen Platzhalter in den Durchgängen 2, 3 und 4. Die native Modellhülle des DayZ-Standardhauses `dz/structures/residential/houses/house_1w03.p3d` schneidet diese Korridore. Der WRP-Datensatz `33672217` steht bei X 21.917,898, Y 37,622 und Z 23.699,547. Der exakte Abgleich mit `mapgrouppos.xml` ergab null passende Lootgruppen. Der Datensatz ist noch in der WRP. Die Wegprüfung in der Spielwelt steht aus.

Die Prüfsummen ordnen den Befund dem gleichen editierbaren Weltstand zu. Die WRP hat SHA-256 `817411850d76df397b8897a3d15e412208f4a0d2729617bf43f8dfea1d43c9ff`. Der Korridorabgleich `inherited-world-passage-screen.json` hat SHA-256 `bbd69ec13daabe2b7f7e28f1f0131158a6c689511d86f55c5a0243749950b537`. Der Beleg für den Platzhalter und den Missionsabgleich heißt `gate-stock-placeholder-proof.json`.

## Nativer Modelltest

Der isolierte Compiler-Eingang enthält die sieben geprüften P3D-Dateien und die Ressourcen des erfolgreichen Innenstadt-Compilers. Sein `gate-native-input-proof.json` bindet die Eingabedateien, den Geometrievergleich, den Platzhalterbefund und den ODOL-Prüfer an denselben Quellenstand. `GATE_BUILD` bezeichnet den vorbereiteten Ordner `native-input`. `GATE_MLOD_MANIFEST` bezeichnet `editable-cohort/LoD2_389_5819/manifest.json` desselben Staging-Verzeichnisses.

```bash
RIFFY_PROTON_HOST=1 bash "$native/binarize-linux.sh" --city-batch "$GATE_BUILD"
"$ODOL_VERIFIER" "$GATE_MLOD_MANIFEST" "$GATE_BUILD/output/lod2_389_5819" \
  > "$GATE_BUILD/gate-native-geometry.jsonl"
```

Nach einem erfolgreichen ODOL-Test kann der genaue Platzhalterdatensatz in einem getrennten WRP-Kandidaten entfernt werden. Danach folgen der erneute Korridorabgleich, die signierte Welt und der Spieltest aller fünf Routen in beiden Richtungen. Die Gegenprobe ist eine geschlossene Mauer. Sichtbarkeit am Platz, Schatten und Pfadfindung von KI gehören zur Abnahme. Die Binarisierung der sieben Teile, Weltintegration und Spielabnahme stehen aus.

## Weitergabe

Brandenburg Gate © 2026 Codriver. Die DayZ-Fassung entpackt und teilt das Modell, passt Koordinaten und Farben an und ergänzt vereinfachte Kollision. Modell unter [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Geografischer Fußabdruck © [OpenStreetMap-Mitwirkende, ODbL 1.0](https://www.openstreetmap.org/copyright). Amtlicher Vergleich mit Geoportal Berlin LoD2 unter [Datenlizenz Deutschland – Zero 2.0](https://www.govdata.de/dl-de/zero-2-0).
