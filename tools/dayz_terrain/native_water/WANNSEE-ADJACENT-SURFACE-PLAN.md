# Wasserflächen zwischen dem Wannsee-Prüfpunkt und dem Ufer

Der vorhandene signierte Prüfpunkt liegt 419,958 m von der nächsten amtlichen Uferlinie des Großen Wannsees entfernt. Der 96 m breite Vergleichskorridor reicht von der unveränderten 52 × 52 m großen Prüffläche bis zu diesem Ufer. Beide Varianten verwenden weiterhin **29,410 m NHN** als repräsentatives Mittelwasser vom Pfaueninsel-Pegel. Die amtliche Uferlinie und die vorhandene Havel-25-Geländehöhe bleiben erhalten. Die amtliche Vermessung deckt im Korridor 45.044,390 m² mit positiven Tiefenbändern ab. Weitere 921,687 m² innerhalb des Gewässerumrisses besitzen im Datensatz kein solches Tiefenband und liegen außerhalb des Plans. An der Grenze bleibt der Plan bei der Rundung auf das native Koordinatenraster geringfügig innerhalb der vermessenen Fläche. [Ufer, Tiefe und Prüfsummen](../native_build/proofs/berlin-havel25-wannsee-adjacent-water-plan.json)

| Zusätzliche Flächen | Originale DayZ-Wasserobjekte | Geometrische Fläche der Originalmodelle | Maßgefertigte Oberfläche |
| --- | ---: | ---: | ---: |
| Vier Größen von 6,5 bis 52 m | 186 | 37.898,250 m² | 4.432,894 m² auf 13 Kachelquellen mit 283 Dreiecken |
| Nur Größen 26 und 52 m | 24 | 24.336,000 m² | 17.995,144 m² auf 13 Kachelquellen mit 147 Dreiecken |

Beide Varianten schließen dieselben **42.331,144 m²** zusätzlich zur bisherigen Prüffläche. Die voneinander getrennten Oberflächen überschneiden sich flächig weder untereinander noch mit dem bisherigen Modell. Die kleinen Originalmodelle bleiben mindestens einen Meter vom amtlichen Ufer entfernt. Mit den maßgefertigten Flächen liegen 17,817 m von 107,584 m Uferlinie innerhalb eines Meters der geplanten Oberfläche. Die kürzeste Distanz der Modellkontur zum vermessenen Ufer beträgt 5,87 cm. [Wasserflächen und Nahtprüfung](../native_build/proofs/berlin-havel25-wannsee-adjacent-water-plan.json)

Die Rechnung auf den unveränderten nativen Geländedreiecken ergibt für die zusätzliche Fläche auf 42.022,317 m² mindestens 5 cm und auf 38.606,010 m² mindestens 1,50 m Abstand zum Wasserspiegel. Bei beiden Tiefen bildet die modellierte Fläche zusammen mit dem bisherigen Prüfabschnitt jeweils einen verbundenen Bereich. Im 5-cm-Bereich bleibt ein Abstand von mindestens 3,025 m zum amtlichen Ufer, im 1,50-m-Bereich mindestens 38,770 m. Die Windows-Abnahme prüft den Zugang im Spiel und verwendet die konkrete Route für die 37 zusätzlichen Wasserobjekte. [Windows-Prüfplan für die Erweiterung](WANNSEE-ADJACENT-WINDOWS.md) · [Isolierter Original-Prüfpunkt](STATIC-POND.md)

## Prüfung wiederholen

Der Aufruf verwendet die vorhandenen amtlichen Kopien der Berliner Gewässerkarte und des GeoPackage mit Tiefenbändern. Er schreibt in ein neues Verzeichnis eine GeoJSON-Vergleichsansicht und zwei Dateien mit den maßgefertigten Quelldreiecken. Die getrennte Leseprüfung rekonstruiert aus beiden Quellen exakt dieselbe Fläche. Alle Weltkoordinaten der Quelldreiecke sind ohne Rundungsverlust als Float32 darstellbar. Ein neuer Lauf mit denselben Eingaben erzeugte dieselben Dateien bytegenau.

```bash
python3 tools/dayz_terrain/native_water/plan_wannsee_static_extension.py \
  --official "$raw_hydrology/e_gew_gewaesser_fl-epsg25833.geojson" \
  --bathymetry "$raw_hydrology/berlin-bathymetry-epsg25833.gpkg" \
  --terrain "$havel25_editable_wrp" \
  --pilot-proof tools/dayz_terrain/native_build/proofs/berlin-havel25-wannsee-static-water-deployment.json \
  --stages DataSources/berlin_water_stages.json --out "$new_candidate_dir"
```
