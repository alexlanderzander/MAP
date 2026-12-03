# Havel-25-Navigationsprüfung an drei signierten Gebäudezugängen

Der Pilot bindet drei Gebäudezugänge an den signierten Havel-25-Weltstand und den tatsächlich vorbereiteten Loot-Batch `placements-0006`. Die PBOs des Terrains und der südlichen Kachel `LoD2_384_5810` stimmen mit den Paketprüfsummen überein. Alle 798 Gebäude mit Bodenpunkten in dieser Kachel und ihre 9.420 Punkt-IDs sind in den vorbereiteten nativen Loot-Plänen vorhanden.

| Fall | Geprüfte Platzierung | Höhe von Gelände unter dem äußeren Startpunkt gegenüber der Türschwelle |
| --- | --- | ---: |
| Zugang unter den korrigierten Vordächern | `DEBE06YYB000044O`, Bodenpunkt `floor_0009` | −6,9 cm |
| Zugang mit vermessener Körperhöhenprüfung | `DEBE06YYB0000cYb`, Bodenpunkt `floor_0013` | −21,4 cm |
| Zugang im Nachbargebäude | `DEBE06YYB0000tEu`, Bodenpunkt `floor_0003` | −4,6 cm |

Die Zugangshöhen stammen aus den Dreiecken der editierbaren WRP. Die Innenziele verwenden die vollständigen Koordinaten der signierten Bodenpunkte. Der Prüfplan enthält Türmitte, Richtung, Breite, WRP-ID und die vorhandene Prüfsumme des Loot-Plans. Beim Zugang `DEBE06YYB0000cYb` enthält er zusätzlich den vermessenen Befund von 0 m blockierter Breite auf Körperhöhe. Diese Messungen gelten für die Quelle und den vorbereiteten Paketstand. [Exakte Prüffälle](proofs/havel-25-floor-nav/navigation-pilot.json)

## Abgedeckte Bereiche und Prüfkriterien

Die zwei Tabellen verwenden dasselbe 50-m-Kachelraster wie der vorhandene Berlin-Navigationserfasser. Die Bereiche umfassen 9 Kacheln am Vordach und 16 Kacheln an den beiden benachbarten Türen. Jeder Bereich enthält einen Rand von einer Kachel um die gewählten Start- und Zielpunkte. Beide TSV-Dateien wurden mit dem vorhandenen Rust-Kachelprogramm eingelesen. Die ältere Mitte-Aufzeichnung enthält die benötigten Kacheln nicht. Die Navigationserfassung für den signierten Havel-25-Stand steht aus. [Offline-Prüfbeleg](proofs/berlin-havel-25-floor-nav-pilot-proof.json)

- `*-runtime-roadway-floor` bindet eine spätere Bodenmessung an die genaue Punkt-ID und den geprüften Loot-Batch. `BerlinSurveyLootBatch` erfasst das Laufzeitobjekt an seiner Platzierung und misst die native Bodenfläche auf der erwarteten Höhe.
- `*-open-ingress` und `*-open-egress` prüfen den Weg bei offenem Durchgang in beide Richtungen. Die Abfrage erhält die vollständigen XYZ-Koordinaten des Start- und Zielpunkts. Ihr Ergebnis muss innerhalb der im Prüfplan festgelegten XZ- und Höhenabstände liegen. Damit wird ein Treffer auf einer anderen Etage erkannt. Der Zielpunkt des Wegs muss vom gefundenen Pfad erreicht werden.
- Die bestehende Prüfkette für native Navigation bindet die spätere Aufzeichnung an die Prüfsummen der exakten Havel-25-WRP, aller geladenen Modellarchive und der DayZ-Serverdatei. Die vorbereiteten Loot-Laufzeiten erhalten keine veränderten Dateien. Die getesteten drei Wege entscheiden über die ausgewählten Zugänge und Bodenpunkte.

## Eingaben reproduzieren

`$ACCEPTED_HAVEL25` enthält das verifizierte Paket und die sieben Loot-Laufzeiten. `$SOURCE_PLACEMENTS` ist die vermessene Datei `LoD2_384_5810/placements.json`. `$PLACEMENT_REVIEW` verweist auf den bestätigten signierten Kachelbeleg `5810-signed-placement-binding/tile-review.json`. Die ältere `mitte-pilot.dzgeo` dient als Referenz für das bekannte Raster und dessen Header.

```bash
python "$NATIVE/prepare_signed_floor_navigation_pilot.py" \
  --accepted "$ACCEPTED_HAVEL25" --world "$HAVEL25_EDITABLE" \
  --loot-source "$HAVEL25_LOOT_SOURCE" --placements "$SOURCE_PLACEMENTS" \
  --tile-review "$PLACEMENT_REVIEW" --nav-reference "$NAV_GRID_REFERENCE" \
  --case DEBE06YYB000044O:restored-roof-approach:roof-and-floor \
  --case DEBE06YYB0000cYb:previously-reviewed-door:adjacent-doorways \
  --case DEBE06YYB0000tEu:adjacent-house-floor:adjacent-doorways \
  --output "$PILOT_OUTPUT"
```
