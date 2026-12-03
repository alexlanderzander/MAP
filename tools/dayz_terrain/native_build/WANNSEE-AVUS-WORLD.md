# Berliner AVUS-Karte mit den sieben Wannsee-Gebäudekacheln

Die editierbare Welt `berlinfull.wrp` basiert auf der nachgewiesenen AVUS-Hüttenweg-WRP `dfcba0d112276612efc1f58633bd85427cc0928f655e2815a53b17eb8df578b4`. Sie enthält 5.666 neue Modellplatzierungen aus den sieben signierten Kacheln 374 bis 380 bei Nordwert 5809. Alle 3.794 westlichen Platzierungen stimmen mit dem zuvor separat geprüften West-Bau überein. 929 überlappende Standardplatzhalter wurden entfernt und 293.552 ursprüngliche Objekt-Datensätze bytegleich übernommen. Die WRP enthält jetzt 299.218 Objekte und 10.794 eigene Modellpfade.

Die unabhängige Prüfung hat die Platzierungen mit den gespeicherten Mittelpunkten aus den signierten ODOL-Modellen verglichen. Die größte Abweichung auf einer Achse beträgt beim Lesen der f32-Koordinaten 0,485 mm. Der gesamte Gelände- und Materialbereich ist im Vergleich zur AVUS-Quelle bytegleich. 54.280 Geländepunkte unter und um die Gebäude entsprechen außerdem der amtlich verankerten Gebäudequelle. Alle 3.319 geprüften Türpositionen behalten dieselbe Geländehöhe. Der nächste Bereich einer neu hinzugefügten AVUS-Fahrbahn oder Brücke liegt mindestens 340,232 m von den neuen Gebäudegrundrissen entfernt.

Für die bereits vorhandenen Straßen wurden 899 vermessene Modelle gegen die Gebäudegrundrisse geprüft. `sidewalk-repair-input.json` führt die exakten aktiven Meshdateien, SHA-256, Platzierungs-IDs, betroffenen Gebäude und Flächen auf. 25 Gehweg- und vier Fahrbahnüberschneidungen liegen über 0,001 m² und bleiben für eine gezielte Prüfung markiert. Geometrie, Material und Positionen der Straßen wurden mit diesem Bau übernommen. Ein freier Zugang an diesen Stellen muss am korrigierten Stand geprüft werden.

## Zusammenführung reproduzieren

Die Quellverzeichnisse `geometry` und `model-root` enthalten Verweise auf die exakten versiegelten Platzierungen und die kompilierten ODOLs. `AVUS_WRP` zeigt auf den oben angegebenen Stand. `STOCK_MODELS` ist die geprüfte Wurzel der Original-DayZ-Modelle. Verwende neue Zielpfade für jeden erneuten Lauf.

```bash
"$CITY_IMPORTER" model-plan "$WORLD/geometry" "$AVUS_WRP" \
  "$STOCK_MODELS" "$NEW_PLAN"
"$CITY_IMPORTER" compose "$AVUS_WRP" "$NEW_PLAN/import-plan.json" \
  "$WORLD/model-root" "$NEW_WRP"
"$CITY_IMPORTER" world-models "$NEW_WRP" "$NEW_REFERENCES"
python3 "$NATIVE/verify_city_wrp.py" \
  --source "$AVUS_WRP" --world "$NEW_WRP" --plan "$NEW_PLAN/import-plan.json" \
  --placements "$WORLD/placements.json" --model-index "$WORLD/city-model-index-audit-only.json" \
  --models "$WORLD/model-root" --stock "$STOCK_MODELS" --out "$NEW_PLACEMENT_PROOF"
```

Für das native Staging benötigt `stage_city_world.sh` die originale AVUS-Compilerbasis einschließlich der separat hergestellten AVUS-Straßenmodelle und die sechs ursprünglichen signierten Indexgruppen aus `verified-world.json`. Der zusammengeführte Audit-Index wird ausschließlich für den unabhängigen Rücklesetest verwendet. Die beiden neuen Gruppen liegen im signierten West- und Ost-Arbeitsordner. Die bisherige AVUS-Quelle hält ihre eigene Prüfspur. Kompilierung der neuen Terrain-WRP, Paketprüfung, Gehwegprüfung und Spieltest stehen aus.
