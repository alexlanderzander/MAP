# Fortsetzung des Flussbetts am Monbijoupark

Östlich der ersten Modellkachel schließt die amtlich abgeleitete Wasserkachel
`berlin_water_spree_monbijou_0253_0241` über **39,664 m** an. Der neue
Quellstreifen reicht **12 m nach Osten** und deckt **475,94 m²** ab. Die sieben
vorhandenen Nahtsegmente bleiben in der Lage und Höhe exakt gleich. Die
Float32-Prüfung ergab an den gemeinsamen Punkten keine Trennung. Die
14 neuen Dreiecke entsprechen dem amtlichen Uferumriss innerhalb des
Streifens. [Modellquelle](../../../DataSources/monbijou-east-bed-continuation.json)
· [Prüfbeleg mit Quellprüfsummen](../native_build/proofs/berlin-monbijou-east-bed-continuation.json)

Die Schifffahrtskarte verankert die modellierte Rinne. Die Übergangshöhen
folgen zuerst der vorhandenen Modellsohle und gehen innerhalb des Streifens
in das aus der Kartenachse und dem Ufer abgeleitete Profil über. Der
Wasserspiegel bleibt bei **30,791 m NHN**, die Entwurfstiefe bei bis zu
**2 m**. Der Streifen bleibt **42,56 m** von der kartierten Eisenbahnbrücke
entfernt. [Ausgewerteter WSV-Kartenausschnitt](../../../DataSources/monbijou-east-enc-constraints.json)

Ein Einbau würde fünf weitere Rasterzellen in Spalte 1928 öffnen.
Darin müssten **244,06 m² kartierte Trockenfläche** auf ihrer ursprünglichen
Höhe erhalten bleiben. Der östliche Abschluss liegt jetzt bei X 23148
und ist 39,659 m lang. Er braucht eine weitere Fortsetzung.

## Westliche Fortsetzung

Der frühere Testausschnitt endet bei X 23085. Der zugrunde liegende
Datensatz der Berliner Gewässerkarte enthält den anschließenden
Spree-Umriss im Merkmal `e_gew_gewaesser_fl.100`. Die Originalgeometrie
in EPSG:25833 wurde am westlichen Rand neu zugeschnitten. Sie verwendet
wie der bestehende Ausschnitt das 1/256-m-Präzisionsraster und die
unveränderte Umrechnung in DayZ-Koordinaten. Die Rundung verschiebt den
ursprünglichen Umriss um höchstens 1,86 mm. Die gemeinsame Kante mit dem
bisherigen Modell passt über **40,461 m** exakt. [Berliner Gewässerverzeichnis](https://daten.berlin.de/datensaetze/gewasserverzeichnis-wfs-353f1716)
· [Geprüfter Zuschnitt mit Datenherkunft](../../../DataSources/monbijou-west-source-constraints.json)

Das modellierte Bett reicht jetzt **9 m** bis zur Rasterlinie bei X 23076.
Die 20 Dreiecke belegen **360,37 m²** und halten die Höhen aller neun
bisherigen Nahtsegmente exakt ein. Vier Zellen des vorgesehenen
Geländeausschnitts lassen sich dafür weiterverwenden. Die zusätzliche
Zelle `{1923,2030}` enthält 3,19 m² Wasserfläche des Streifens und
140,81 m² kartierte Trockenfläche, die auf ihrer ursprünglichen Höhe
bleiben muss. Am westlichen Ende bei X 23076 bleibt ein 39,371 m langer
Anschluss für die nächste Fortsetzung. [Modellquelle](../../../DataSources/monbijou-west-bed-continuation.json)
· [Prüfbeleg mit Quellprüfsummen](../native_build/proofs/berlin-monbijou-west-bed-continuation.json)
· [Ausgangspunkt mit Geländeausschnitt](MONBIJOU-OPENING.md)

```bash
python3 tools/dayz_terrain/native_water/continue_monbijou_west.py \
  --opening DataSources/monbijou-terrain-opening-fixture.json \
  --constraints DataSources/monbijou-west-source-constraints.json \
  --manifest "$spree_source/surface-manifest.json" \
  --out "$new_west_bed_strip"
```

Der ursprüngliche Oststreifen lässt sich weiter unverändert erzeugen.

```bash
python3 tools/dayz_terrain/native_water/continue_monbijou_bed.py \
  --opening DataSources/monbijou-terrain-opening-fixture.json \
  --chart DataSources/monbijou-east-enc-constraints.json \
  --manifest "$spree_source/surface-manifest.json" \
  --out "$new_bed_strip"
```
