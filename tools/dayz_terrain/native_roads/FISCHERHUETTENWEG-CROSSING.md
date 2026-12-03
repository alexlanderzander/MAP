# AVUS und Eisenbahn am Fischerhüttenweg

Der Fischerhüttenweg führt durch zwei getrennte Unterführungen. Die Berliner Forsten bestätigen den Verlauf zu Fuß unter der AVUS und den Bahngleisen. Der Berliner Bauwerksbestand führt die fünf A115-Teilbauwerke unter `3545065 1` bis `3545065 5`. Die amtlichen ALKIS-Brückenumrisse `DEBE06YYA00037H2` und `DEBE06YYA00037F9` haben 322,48 m² beziehungsweise 225,90 m² Grundfläche. Das TrueDOP 2025 zeigt die getrennten Trassen und die sichtbaren Wegmündungen. [Berliner Forsten](https://www.berlin.de/forsten/walderlebnis/ausflugstipps/suedwesten/kiesgrube-dahlemer-feld-und-die-duene-882718.php) · [Senatsliste der Teilbauwerke](https://pardok.parlament-berlin.de/starweb/adis/citat/VT/19/SchrAnfr/S19-23394.pdf#page=3) · [Vermessung und Bildausschnitt](proofs/berlin-avus-fischerhuettenweg-crossing.json)

Das Modell verwendet die vermessenen Fahrbahnflächen der A115 und die Straßen- und Gehwegflächen des Fischerhüttenwegs. Die obere Autobahnfläche und die getrennte Bahnbrücke folgen dem amtlichen 1-m-Oberflächenmodell. Für den tieferen Waldweg werden nur freie Straßenflächen an den jeweiligen Mündungen zur Höhenbestimmung verwendet. Zwischen den gemessenen Stellen verläuft ein stetiges Profil, da das Raster unter den Brücken auch interpolierte Werte des umliegenden Geländes enthält. Die 3D-Modelle halten die amtlich erfassten Widerlagerpositionen ein. [Quellen, Messpunkte und gespeicherte Anker](proofs/berlin-avus-fischerhuettenweg-crossing.json)

## Prüfergebnisse

Im Ausgangsgelände wurden an der A115 Steigungen bis 35,38 % gemessen. Auf den sechs geprüften Spuren des Quellmodells sind es höchstens 3,25 %. Die drei Spuren des unteren Waldwegs erreichen höchstens 7,92 %. Die modellierte lichte Höhe beträgt mindestens 4,18 m unter der A115 und 4,34 m unter der Bahnbrücke. Plattendicke und Widerlagertiefe sind angenähert. Für die tatsächlichen Unterkanten der beiden Bauwerke liegen keine Aufmaße vor. Das Bahnmodell enthält den Brückenkörper mit Widerlagern. Die Gleise selbst sind noch nicht modelliert. [Messwerte und Modellprüfung](proofs/berlin-avus-fischerhuettenweg-crossing.json)

Der Höhenpatch umfasst 36 Geländepunkte in Block `r0017-c0011`. Sein Ausgangs-WRP enthält bereits den Hüttenweg. Die 37 dort geänderten Punkte bleiben erhalten. Die neuen Modelle treffen an den geprüften Enden die Höhen der vorhandenen Straßenmodelle. Bei einer automatischen Neuerzeugung direkt auf dem geänderten Gelände können am westlichen Waldwegende bis zu 37 cm Höhenunterschied entstehen. Der Anschluss an dieser Stelle muss beim Einbau die nachgewiesene bestehende Straßenhöhe aufnehmen. Bei dem vorhandenen Kiefernmodell mit WRP-ID `33739551` senkt sich das Gelände um rund 39 cm. Für dieselbe Bodenverankerung muss seine Höhe entsprechend mitgeführt werden. [Höhenpatch](proofs/berlin-avus-fischerhuettenweg-height-patch.json) · [Unabhängige Geometrieprüfung](proofs/berlin-avus-fischerhuettenweg-crossing.json)

## Quellenbau

Der Prüfbeleg enthält die benötigten WFS-Merkmale und SHA-256-Prüfsummen der vollständigen Antworten. `$SURVEY_DIR` enthält Straßenflächen, Gehwege und Widerlagerlinien. `$DETAILNETZ` enthält die A115- und Waldwegachsen. `$STRUCTURES` enthält beide ALKIS-Brückenflächen. Verwende das im Prüfbeleg gebundene bearbeitbare Hüttenweg-WRP und die beiden amtlichen Höhenarchive. Der Ausgabepfad muss neu sein.

```bash
python tools/dayz_terrain/native_roads/prepare_fischerhuettenweg_crossing.py \
  --survey "$SURVEY_DIR" --detailnetz "$DETAILNETZ" --structures "$STRUCTURES" \
  --terrain "$INTEGRATED_HUETTENWEG_WRP" --dgm1 "$DGM1_378_5812" --bdom "$BDOM_378_5812" \
  --out "$FISCHER_CANDIDATE_DIR"
for layer in highway lower railway; do
  export-bridge-mlod "$FISCHER_CANDIDATE_DIR/$layer-geometry.json" "$FISCHER_CANDIDATE_DIR/$layer-mlod"
done
```

Bereite beim Einbau die gewöhnlichen Straßenmodelle im betroffenen Block mit den Aussparungen der drei Quellmodelle neu vor und prüfe dabei die vier A115-Anschlüsse und die beiden Waldweganschlüsse. Die drei MLODs wurden mit dem Rust-Exporter zurückgelesen. Einbau, native Kompilierung und Spieltest stehen aus.
