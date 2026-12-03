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

Im Westen endet der vorhandene amtliche Ausschnitt bei X 23085 mitten
in der Ausgangskachel. Keine Wasserkachel in seinem Manifest schließt
jenseits der **40,461 m** langen Grenze an. Bis zur nächsten westlichen
Rasterlinie bei X 23076 sind es 9 m. Für eine Fortsetzung mit intaktem Ufer
wird der amtliche Gewässerumriss jenseits der bisherigen Ausschnittgrenze
benötigt. [Ausgangspunkt mit Geländeausschnitt](MONBIJOU-OPENING.md)

```bash
python3 tools/dayz_terrain/native_water/continue_monbijou_bed.py \
  --opening DataSources/monbijou-terrain-opening-fixture.json \
  --chart DataSources/monbijou-east-enc-constraints.json \
  --manifest "$spree_source/surface-manifest.json" \
  --out "$new_bed_strip"
```
