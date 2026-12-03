# Zusammenhängender Geländeausschnitt am Monbijoupark

Der ursprüngliche 22-Zellen-Entwurf und beide Verlängerungen bilden jetzt
eine gemeinsame Quelle für **28 Rasterzellen**. Das modellierte Flussbett
deckt **2.905,59 m²** ab. Daneben werden **1.126,41 m² kartierte
Trockenfläche** auf den ursprünglichen Geländehöhen wiederhergestellt.
Jede der 28 Zellen ist vollständig und lückenlos belegt. Beide vorherigen
Nahtlinien mit insgesamt 16 Segmenten sind höhengleich verbunden.
[Zusammengeführte Quelle](../../../DataSources/monbijou-connected-terrain-opening-fixture.json)
· [Prüfbeleg mit Quellen und Prüfsummen](../native_build/proofs/berlin-monbijou-connected-terrain-opening.json)

Die 374 geschlossenen konvexen Kollisionskörper sind auf die Rasterzellen
verteilt. An gemeinsamen Punkten entstehen bei der Float32-Simulation
keine Risse. Die größte Verschiebung durch Rundung beträgt **1,37 mm**.
Der Test mit einer einzelnen Geländeöffnung belegt die native Methode
für einen früheren separaten Prüfstand.
[Engine-Nachweis und ursprünglicher Ausschnitt](MONBIJOU-OPENING.md)

Im Modell bildet die Fläche ab 1,50 m Wassertiefe einen durchgehenden
Bereich von **1.235,81 m²** zwischen den beiden äußeren Anschlüssen.
An diesen Anschlüssen liegt das noch unveränderte Gelände höher als
die Modellsohle.

| Anschluss in DayZ | Länge | Vorhandenes Gelände über der Modellsohle |
|---|---:|---:|
| West bei X 23076 | 39,371 m | 0,15–1,96 m |
| Ost bei X 23148 | 39,659 m | 0,13–1,78 m |

Der gesamte amtlich abgegrenzte Spree-Prüfausschnitt umfasst 11.318,19 m².
Davon fallen **2.545,22 m²** in die jetzige Modellsohle. Das zusätzliche
Weststück liegt außerhalb dieses ursprünglichen Prüfausschnitts. Für
die übrigen **8.772,97 m²** fehlt weiterhin ein durchgehendes Bettmodell
einschließlich der Querung an der Eisenbahnbrücke. Der zusammengeführte
Abschnitt bleibt bis zu den anschließenden Geländelösungen eine
Offline-Quelle. [Quellen und die beiden Verlängerungen](MONBIJOU-CONTINUATION.md)

```bash
python3 tools/dayz_terrain/native_water/prepare_monbijou_connected_opening.py \
  --terrain "$havel25_editable_wrp" \
  --base-bed DataSources/monbijou-interpolated-bed-fixture.json \
  --base-opening DataSources/monbijou-terrain-opening-fixture.json \
  --east DataSources/monbijou-east-bed-continuation.json \
  --west DataSources/monbijou-west-bed-continuation.json \
  --west-constraints DataSources/monbijou-west-source-constraints.json \
  --manifest "$spree_source/surface-manifest.json" \
  --out "$new_opening_source"
```
