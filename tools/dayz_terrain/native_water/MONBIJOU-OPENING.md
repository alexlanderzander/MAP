# Lokaler Geländeausschnitt am Monbijoupark

DayZ hat den Geländeausschnitt mit `CfgWorlds.berlinfull.Holes` in einem
separaten Test bereits für eine 12‑Meter‑Zelle bestätigt. Der Server erkannte
die Zelle als offen, maß am Wasserpunkt 2,029 m Tiefe und verzeichnete
den nativen Schwimmmodus sowie 4,010 m Bewegung auf dem trockenen Ufer.
Der Oberflächenstrahl erkannte dabei die Roadway des damaligen
Testmodells nicht. [Vorhandener Engine-Prüfstand](../../../../headless-export/SUBCELL-CHANNEL.md)

Die neue Quelle bildet die **22 zuvor ermittelten Zellen** am Monbijoupark
aus dem modellierten Flussbett und aus den ursprünglichen
12‑Meter‑Geländedreiecken. Die Aufnahme umfasst **2.069,28 m² Bett** und
**1.098,72 m² wiederhergestellte Oberfläche**. Davon sind 666,72 m² kartierte
Trockenfläche. Die übrigen 432 m² bleiben auf der ursprünglichen Höhe
außerhalb des kartierten Prüfausschnitts. Der Abgleich liest dieselben 280
Byte aus Havel‑25 wie die Rasterprüfung. [Modellquelle](../../../DataSources/monbijou-terrain-opening-fixture.json)
· [Prüfbeleg mit Quellen und Prüfsummen](../native_build/proofs/berlin-monbijou-terrain-opening-source.json)

Die 264 Dreiecke belegen die Öffnung vollständig und überschneidungsfrei.
Jedes Dreieck trägt einen geschlossenen, konvexen Kollisionskörper. Pro
Zelle entstehen höchstens 25 Körper. Die Float32-Simulation lässt kein
Dreieck kollabieren und erhält die gemeinsamen Stützpunkte benachbarter
Zellen. Ihr maximaler Rundungsfehler beträgt 1,37 mm.

Auf **200,34 m des 240 m langen Maskenrands** schließt das rekonstruierte
Gelände höhengleich an. Die Quelle weist die natürliche Uferkante über
104,57 m und beide noch offenen Gewässeranschlüsse getrennt aus. Die
Absätze am 39,66 m langen Anschluss innerhalb der kartierten Spree
und am 40,46 m langen Rand des Prüfausschnitts brauchen eine Fortsetzung
des Flussbetts. Erst dann ist der Ausschnitt ein Kandidat für einen
eigenen nativen Prüfbuild. Die vorhandene Weltdatei bleibt unverändert.

```bash
python3 tools/dayz_terrain/native_water/prepare_monbijou_opening.py \
  --terrain "$havel25_editable_wrp" \
  --bed DataSources/monbijou-interpolated-bed-fixture.json \
  --manifest "$spree_source/surface-manifest.json" \
  --raster-proof tools/dayz_terrain/native_build/proofs/berlin-monbijou-native-grid-feasibility.json \
  --out "$new_opening_source"
```
