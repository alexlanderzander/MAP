# Platzierungsprüfung zweier vermessener Mauern in LoD2_384_5818

Die Stadtobjekte `DEBEATKB100008S5` und `DEBEATKB100008SM` bleiben zurückgestellt. Beide gemessenen Mauern berühren den Boden im aktuellen Havel-Weltstand. Die nächstgelegenen vorhandenen Standardhäuser haben mit ihren gedrehten ODOL-Umrissen 18,807 m beziehungsweise 26,796 m Abstand zur geplanten Mauer. Die Gebäudegrundrisse der noch ausstehenden 5818-Kachel berühren die Mauern ebenfalls nicht.

Die amtlichen Straßenflächen `cm_fahrbahn.17137` und `cm_fahrbahn.19933` laufen durch beide Mauerumrisse. Die vereinigten Überlagerungsflächen betragen 8,9167 m² und 8,9909 m². Auf dieser Fläche liegt auch der Prüfpunkt 1,05 m über der tatsächlichen Geländehöhe innerhalb der jeweiligen Mauerhöhe. Die Terrainprüfung schneidet jede Dreiecksfläche des 12-m-Rasters mit dem Mauer- und Straßenumriss und berechnet die Anteile aus den unveränderten Höhenwerten. Je zwei der drei 12 m langen Querlinien schneiden die Fahrbahn und den Mauerkörper an derselben Stelle über knapp einen halben Meter. Auf Gehwegflächen betrifft der gleiche Körpertest 4,94 m² und 4,34 m². [Messwerte und Prüfsummen](proofs/berlin-lod2-384-5818-wall-placement-preflight.json)

Für die Einbauentscheidung muss die vermessene vertikale Lage der beiden Straßenflächen an diesen Überschneidungen geklärt sein. Der Straßenindex enthält Grundrisse ohne Deckhöhe. Bis eine separat gemessene Deck- oder Geländehöhe die freie Route nachweist, bleiben beide unveränderten Mauerpositionen aus der Welt. Die Freigabe erfordert einen erneuten Körpervergleich auf der gemessenen Straßen- und Gehweghöhe mit null Überlagerung. Die Querprüfung bildet statische Geometrie ab. Ein Spieltest bleibt erforderlich. [Vermessene Mauerkörper](proofs/berlin-lod2-384-5818-measured-infrastructure.json) · [DGM1-Vergleich](proofs/berlin-lod2-384-5818-wall-terrain-evidence.json)

## Prüfung wiederholen

```bash
p="$PWD/work/berlin-native"
tools="$p/MAP/tools/dayz_terrain/native_build"
held="$p/test-prep/berlin-havel-two-signed-city.ewBkBR/world-with-terrain-binding"
evidence="$p/test-prep/berlin-384-5818-missing-ground.IKTZgI"
"$p/survival-input/.geo-venv/bin/python" -B "$tools/audit_measured_wall_placement.py" \
  --world "$held/berlinfull.wrp" --world-proof "$held/verified-world.json" \
  --source-proof "$tools/proofs/berlin-lod2-384-5818-measured-infrastructure.json" \
  --terrain-proof "$tools/proofs/berlin-lod2-384-5818-wall-terrain-evidence.json" \
  --geometry "$evidence/measured-wall-models-checked/geometry.json" \
  --mlod-manifest "$evidence/wall-mlods-checked/manifest.json" \
  --buildings "$p/staging/whole-city-geometry-alkis-v2/LoD2_384_5818/placements.json" \
  --stock "$p/staging/city-source-snapshot/stock-models" \
  --street-db "$p/staging/berlin-street-index.wE1ihc/streets.sqlite" \
  --out /pfad/zur/neuen/mauerpruefung.json
```
