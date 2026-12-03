# Amtliche Ufer als native Wasserquellen

Der erste Ausschnitt liegt an der Spree bei Monbijou. Er verwendet die amtliche Wasserfläche `e_gew_gewaesser_fl.100` im Bereich DayZ X 23085–23360 / Z 24190–24400. Der örtlich geprüfte Pegel setzt die Fläche auf 30,791 m NHN. Die großräumigen Spree- und Landwehrkanal-Umrisse haben mehrere Pegelstände und benötigen jeweils eine räumliche Abgrenzung. [Pegelregister](../../../DataSources/berlin_water_reach_gauges.json)

Der Generator schneidet die amtliche Fläche am geprüften Ausschnitt aus. Er erhält getrennte Polygone und trockene Innenflächen. Die Koordinaten liegen auf einem binären Raster von 1/256 m, damit benachbarte Modelle im DayZ-Weltkoordinatensystem dieselben Randpunkte verwenden. Jede Kachel wird trianguliert und gegen den Uferverlauf geprüft. Ein zusätzlicher Vergleich kontrolliert Punktsätze an gemeinsamen Wasserkanten, Überlappungen und Flächenabweichungen. Der Bericht hält Überschneidungen mit amtlich vermessenen positiven Tiefenbändern und die unvermessene Restfläche getrennt fest.

## Monbijou-Ausschnitt erzeugen

Der Geometrieexport benötigt Python, Shapely ab 2.1, jq und das örtliche Geoportal-Quellpaket. Starte aus dem MAP-Repository.

```bash
water=tools/dayz_terrain/native_water
inputs=/pfad/zum/survival-input
python3 "$water/prepare_surface.py" \
  --source "$inputs/city-water-hydrology-with-gauges/berlin-official-hydrology-epsg25833.geojson" \
  --activation "$inputs/city-water-activation/water-activation-index.json" \
  --gauges DataSources/berlin_water_reach_gauges.json \
  --bathymetry "$inputs/berlin-bathymetry-epsg25833.gpkg" \
  --official-id e_gew_gewaesser_fl.100 --gauge-body 6306415 \
  --name spree_monbijou --bounds 23085 24190 23360 24400 --out /data/monbijou-water
```

`surface-manifest.json` enthält die Quellenprüfsummen, die Höhenbasis und die Metriken. `placements.tsv` liefert die zukünftigen absoluten Platzierungen für die WRP. Die Tests rekonstruieren die Dreiecke aus den lokalen Modelldaten, prüfen die Rundung auf DayZ-Genauigkeit und vergleichen die Fläche mit der ursprünglichen Geometrie.

Für den MLOD-Export verwende vorhandene Rust-Bibliotheken aus denselben Toolchain-Builds. `native_deps` enthält `dayzmake_core` 0.4.0. `utility_deps` enthält `anyhow`, `serde_json` und `sha2`, etwa aus dem Berlin-Import.

```bash
rustc --edition 2021 \
  -L dependency="$native_deps" -L dependency="$utility_deps" \
  --extern dayzmake_core="$dayzmake_core_rlib" --extern anyhow="$anyhow_rlib" \
  --extern serde_json="$serde_json_rlib" --extern sha2="$sha2_rlib" \
  "$water/export_surface_mlod.rs" -o /tmp/export_surface_mlod
/tmp/export_surface_mlod /data/monbijou-water /data/monbijou-mlod
```

Der Prüfbau enthält sechs Quellenmodelle mit 139 Dreiecken. Die amtliche Fläche misst 11.318,143 m² und enthält ein trockenes Loch. Die sechs gemeinsamen Wasserkanten stimmen punktgenau überein. Das native Raster verändert 0,449 m² innerhalb des 7,8125-mm-Prüfstreifens am Umriss. Der örtliche Tiefenband-Datensatz deckt diesen Ausschnitt zu 0 m² ab. Für den Gewässergrund wird an dieser Stelle eine eigene Datenprüfung benötigt. Der Export schreibt keine Geländehöhen.

Die separate Abfrage am Wannsee-Prüfpunkt findet das amtliche Tiefenband `morphologie_gewaesser_pol.40618` mit mindestens 6,5 m. Es deckt den unabhängigen Prüfbereich von 2 × 2 m vollständig ab.

Die lokale DayZ-Datei `dz\water\ponds\lake_50x50.p3d` hat die vier nativen LODs Resolution, Geometry, Memory und Roadway. Geometry ist ohne Kollisionsflächen und trägt die Klasse `pond`. Roadway verwendet `water_ext.paa`. Die Ansicht referenziert die DayZ-Normalmap und `water_lake.rvmat`. Die erzeugten MLOD-Dateien übernehmen dieses Muster und werden nach dem Schreiben erneut eingelesen. Die Native-LOD-Prüfung nach der späteren Binarisierung muss zeigen, welche Wasserbereiche die Engine tatsächlich anhand ihrer Flächen erkennt.

Die erste Windows-Abnahme bleibt der separate fest eingebaute Stock-Teich. Danach kann ein eigener Prüfbuild die neuen Quellen binarisieren und die sichtbare Oberfläche, das Schwimmen, das trockene Loch innerhalb des Modellrechtecks und beide Seiten der Kachelfugen messen. [Wannsee-Prüfbau](STATIC-POND.md)
