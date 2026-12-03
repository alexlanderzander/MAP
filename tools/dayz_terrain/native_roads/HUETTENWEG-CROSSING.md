# AVUS-Brücke am Hüttenweg

Die A115 führt auf zwei 2012 erneuerten Teilbauwerken über den Hüttenweg. Das Detailnetz führt sie als `10115_1` Richtung Zehlendorf und `10115_2` Richtung Charlottenburg. Der ALKIS-Umriss `DEBE06YYA00037JM` mit 530,85 m² und die Widerlagerlinien verorten das Bauwerk im Block `r0019-c0012`. Die örtliche Fahrbahn, der Gehweg und der Radweg folgen den jeweiligen Umrissen der Berliner Straßenbefahrung. [Detailnetz Berlin](https://daten.berlin.de/datensaetze/detailnetz-berlin-wfs-4f2045ef) · [Senatsliste der Teilbauwerke](https://pardok.parlament-berlin.de/starweb/adis/citat/VT/19/SchrAnfr/S19-23394.pdf#page=3)

Das Berliner Meter-Oberflächenmodell setzt die erhöhten Fahrbahnen auf etwa 57,9–58,1 m NHN. Das Meter-Geländemodell erfasst die tiefer liegende Straße bei etwa 52,2–52,4 m NHN. Im bisherigen 12-m-DayZ-Geländeraster sinken die Autobahnspuren in die Unterführung ab. Die tiefere Straße verschwindet stellenweise im Gelände. Der Kandidat enthält ein Modell mit den beiden Autobahnfahrbahnen und den vermessenen Widerlagern sowie ein eigenes Modell für die Straße, den Gehweg und den Radweg unter der Brücke. [Messwerte und Quellen](proofs/berlin-avus-huettenweg-crossing.json)

Die Modellprüfung misst mindestens 4,52 m freien Raum zwischen unterer Straße und modellierter Brückenunterseite. Die Dicke der Platte von 0,85 m und die Tiefe der Widerlager sind Modellannahmen. Die geprüften Vermessungsquellen enthalten keine Bauzeichnung mit der tatsächlichen Unterkante. Die erzeugten Geometrien und die gemessene Ebenentrennung sind im Prüfbeleg getrennt dokumentiert. [Messwerte und Quellen](proofs/berlin-avus-huettenweg-crossing.json)

## Anschlüsse und Höhenänderungen

Die drei Prüfspuren je Fahrtrichtung und auf dem Hüttenweg schließen an die Höhe der vorhandenen Straßenmodelle an. In den korrigierten Abschnitten werden maximal 7,23 % Längsgefälle gemessen. Der Kandidat enthält 37 gezielte Änderungen an Geländestützpunkten. Ihre alten Höhen und Bytepositionen sind an das bearbeitbare Ausgangs-WRP gebunden. Der Höhenpatch ist im Kandidaten abgelegt und im bestehenden WRP noch nicht eingetragen. [Höhenpatch](proofs/berlin-avus-huettenweg-height-patch.json)

Beim Einbau müssen obere und untere Fahrbahn gemeinsam mit dem Höhenpatch übernommen werden. Die vorhandenen bodengebundenen Straßenmodelle sind in den beiden Projektionsflächen auszusparen. Die angrenzenden Modelle behalten die Höhen an den dokumentierten Anschlüssen. Beide Modelle liegen unter `riffy/berlinfull/models/bridge/` und haben eigene vertikale Anker. Der Rust-Exporter hat beide unbinarisierten Modelle zurückgelesen. Der Einbau in die signierte Welt und der Spieltest stehen aus. [Prüfsummen und Anker](proofs/berlin-avus-huettenweg-crossing.json)

## Reproduktion

Der Prüfbeleg enthält die benötigten WFS-Merkmale und SHA-256-Prüfsummen der vollständigen Antworten. `$SURVEY_DIR` enthält die örtlichen Straßen-, Gehweg-, Radweg- und Widerlagermerkmale. `$DETAILNETZ` enthält die beiden A115-Achsen und die drei Teile der Hüttenweg-Achse. `$STRUCTURES` enthält die ALKIS-Brückenfläche. Für dieselben Ergebnisse verwende die Gelände- und Rasterdateien aus dem Beleg. Die Erzeugung schreibt ihre Dateien in ein neues Verzeichnis.

```bash
python tools/dayz_terrain/native_roads/prepare_huettenweg_crossing.py \
  --survey "$SURVEY_DIR" --detailnetz "$DETAILNETZ" --structures "$STRUCTURES" \
  --terrain "$EDITABLE_WRP" --dgm1 "$DGM1_380_5814" --bdom "$BDOM_380_5814" \
  --out "$CANDIDATE_DIR"
export-bridge-mlod "$CANDIDATE_DIR/upper-bridge-geometry.json" "$CANDIDATE_DIR/upper-mlod"
export-bridge-mlod "$CANDIDATE_DIR/lower-underpass-geometry.json" "$CANDIDATE_DIR/lower-mlod"
```
