# Statischer Wannsee-Prüfpunkt im signierten Havel-25-Build

Der signierte Havel-25-Build enthält tatsächlich dieselbe einzelne Wasserfläche wie der separate Wannsee-Prüfbau. In beiden Welten lautet die native Platzierungs-ID `33842928`. Das originale DayZ-Modell `dz/water/ponds/lake_50x50.p3d` liegt am Sollursprung **X 7776, Z 14196 und 29,410 m NHN**. Die gespeicherten Werte berücksichtigen den Modellmittelpunkt der Stock-Datei. Der Abgleich verwendet dieselben auf Float32 gerundeten Koordinaten und dieselbe Transformationsmatrix wie der Compiler. Beide signierten Terrainpakete deklarieren `DZ_Data` und `DZ_Water`. [Prüfbeleg mit Paket- und WRP-Prüfsummen](../native_build/proofs/berlin-havel25-wannsee-static-water-deployment.json)

Die Prüfung las beide WRP aus den signierten Paketdateien und prüfte die öffentlichen Signaturen. Der Vergleich mit den editierbaren Quellen bestätigte pro Welt 16.777.216 Höhenwerte, 1.048.576 Materialzellen sowie alle Platzierungs-IDs, Transformationen und Modellreferenzen. Alle 25 Stützpunkte unter dem Modell liegen bei 22,910 m NHN. Der 52 × 52 m große Grundriss liegt vollständig im amtlichen Tiefenband `morphologie_gewaesser_pol.40618`. Der Höhenunterschied zum vorgesehenen Wasserspiegel beträgt 6,50 m. [Amtliches Gewässertiefenmodell](https://daten.berlin.de/datensaetze/morphologie-berliner-gewasser-tiefenlinienkarte-gesamtbestand-wfs-c5807b0c)

Die Modellfläche misst 2.704 m². Das entspricht rund 0,19 Prozent der kartierten Fläche des Großen Wannsees. Die bereits vorbereiteten 692 Flächen für den Großen und Kleinen Wannsee sind ein separater Datensatz. Für die Windows-Abnahme bleibt der isolierte Prüfpunkt maßgeblich. Sichtbare Oberfläche, Eintritt ins Wasser, Schwimmen und Rückkehr auf trockenes Terrain sind weiterhin im Spiel zu prüfen. [Windows-Prüfplan](STATIC-POND.md) · [Planung für beide Wannsee-Seen](../native_coverage/README.md)

## Prüfung wiederholen

Der Aufruf benötigt den nativen Compiler-Output und dessen editierbare Quelle, die dazugehörige signierte Terrain-PBO, den öffentlichen Schlüssel, die gemessene Originaldatei des Seemodells und den vorhandenen projizierten Geoportal-Abruf. Der Importer muss `check-bake --physical` unterstützen. Der Prüfer liest die Originaldateien und schreibt nur einen neuen JSON-Beleg.

```bash
python3 tools/dayz_terrain/native_water/audit_water_deployment.py \
  --archive "$release/addons/berlinfull.pbo" \
  --signature "$signature" --key "$public_key" \
  --dayzmake "$dayzmake" --importer "$riffy_berlin_city" \
  --source "$editable_wrp" --native "$compiled_wrp" \
  --stock-model "$stock_odol" --bathymetry "$wannsee_depth_geojson" \
  --expect one-stock-pilot --out "$new_report"
```
