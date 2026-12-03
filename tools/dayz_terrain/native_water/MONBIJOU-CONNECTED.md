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
Weststück liegt außerhalb dieses ursprünglichen Prüfausschnitts. Zum
ursprünglichen Bauzeitpunkt fehlten im amtlichen Prüfausschnitt noch
**8.772,97 m²** für ein durchgehendes Bettmodell. Der anschließend geprüfte
östliche Bereich reicht bis vor die Eisenbahnbrücke.
[Quellen und die beiden Verlängerungen](MONBIJOU-CONTINUATION.md)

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

## Östlicher Anschluss bis vor die Eisenbahnbrücke

Der zusätzliche Abschnitt reicht von DayZ X 23148 bis 23184. Die 36 Meter
umfassen **1.506,82 m²** modelliertes Flussbett und **509,18 m²** wiederhergestellte
Trockenfläche auf den ursprünglichen Höhen von Havel‑26. Die 14 Rasterzellen
sind vollständig gefüllt und enthalten 184 geschlossene Kollisionskörper.
Der alte Anschluss behält alle sechs Kantensegmente ohne Höhenversatz.
Der durchgehende modellierte Bereich ab 1,50 m Wassertiefe umfasst
614,89 m². Die höchste Verschiebung durch Float32-Rundung beträgt 1,32 mm.
Der neue Abschnitt endet 10,36 m vor der amtlichen Brückengeometrie. Im
amtlichen Prüfausschnitt bleiben rund 7.266 m² einschließlich der Brückenquerung
für weitere Bettmodelle offen. Der native Einbau und ein Schwimmtest stehen aus.
[Geometrie und Rasterbeleg](../../../DataSources/monbijou-east-bridge-approach.json)

```bash
python3 tools/dayz_terrain/native_water/continue_monbijou_approach.py \
  --opening DataSources/monbijou-connected-terrain-opening-fixture.json \
  --chart-site "$spree_ienc_site_json" --chart-cell "$spree_ienc_cell" \
  --manifest "$spree_source/surface-manifest.json" \
  --terrain "$havel26_editable_wrp" --out "$new_east_approach_source"
```

Zwei Wiederholungen mit der versiegelten Geländeprobe lieferten identische
Bytes. Eine Kopie mit einer veränderten Rasterhöhe wurde vor Ausgabe abgewiesen.
