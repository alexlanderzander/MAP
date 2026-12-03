# Wannseebrücke an der Königstraße

Die Königstraße (B1) überquert den Griebnitzkanal zwischen Kleinem und Großem Wannsee. Das amtliche Berliner Detailnetz führt die Brücke als `07466-0010` (`b_bauwerke.43439`) und die beiden Straßenachsen als `c_strassenabschnitte.8466` und `.8467`. Die genaue Modellposition stammt aus dem ALKIS-Umriss `DEBE06YYD00002mJ` und den Widerlagerlinien `bauwerkelinien.92474` und `.92813`. Entlang der Straßenachse misst das Deck 56,09 m, seine Grundfläche beträgt 1.643,72 m². Die veröffentlichte Bauwerksliste der Wasserstraßen- und Schifffahrtsverwaltung (WSV) führt zwei Teilbauwerke bei Kanalkilometer 3,840. [Detailnetz Berlin](https://daten.berlin.de/datensaetze/detailnetz-berlin-wfs-4f2045ef) · [WSV-Bauwerksliste](https://pardok.parlament-berlin.de/starweb/adis/citat/VT/19/SchrAnfr/S19-23418.pdf#page=8) · [ELWIS-Position](https://www.elwis.de/DE/dynamisch/Nfb/NfbDetailview:elwis_nfb_search:2026/0891)

In der überprüften DayZ-Welt endet die Fahrbahn an der amtlichen Wasserfläche und setzt 27,57 m weiter wieder ein. Im bearbeitbaren Ausgangs-WRP und im Kandidaten mit Straßen und Bäumen liegt kein Objektanker auf dem vermessenen Deck. An seinen Enden liegt das DayZ-Gelände unter der vermessenen Fahrbahn. Ein Deck mit trockenen Zufahrten stellt den Übergang an dieser Stelle wieder her. [Quellen und Messprotokoll](proofs/wannsee-bridge-survey.json)

| Probe entlang der Königstraße | DayZ-Gelände (m NHN) | Oberflächenmodell (m NHN) |
| --- | ---: | ---: |
| Westliches Deckende | 30,88 | 36,65 |
| Deckmitte | 29,67 | 36,44 |
| Östliches Deckende | 33,97 | 36,29 |

## Modell und geprüfte Maße

Der Generator leitet die Deckhöhe und das Gefälle aus 1.389 amtlichen bDOM-Höhenpunkten auf der Fahrbahn und den Zufahrten ab. Bei 95 % der verwendeten Punkte weicht die berechnete Fläche um höchstens 6,73 cm von der Messung ab. Das Modell führt die Fahrbahn auf beiden Seiten über trockenen Grund zum vorhandenen Gelände. Die drei geprüften Spuren über 108,23 m erreichen höchstens 5,15 % Längsgefälle. Die rechnerischen Übergänge zur vorhandenen Fahrbahn liegen an allen sechs Endpunkten unter 1 mm. [Messprotokoll](proofs/wannsee-bridge-survey.json)

Die WSV gibt für die 13 m breite Schifffahrtsöffnung Unterkanten von links 35,21 m, mittig 35,43 m und rechts 35,34 m NHN an. Die Referenzhöhe des mittleren Wassers beträgt 29,42 m NHN. Eine unabhängige Prüfung an 713 Positionen bestätigt die Öffnung im Kollisionsmodell. Aus historischen Fotos stammen die sichtbare Trägerform, die Stützenreihe mit sechs Betonstützen am abgebildeten Ufer und die Geländerform. Maße und Positionen der übrigen Stützen, Trägerquerschnitte, Geländerprofile und Fuge zwischen den Teilbauwerken sind angenähert. Der Sanierungsbetrieb dokumentiert Arbeiten an Betonuntersichten, Stützen und Geländer im Zeitraum 2014–2015. [WSA-Durchfahrtshöhen](https://www.binnenvaartkennis.nl/wp-content/uploads/2022/01/durchfahrt_breiten_bruecken_2021_03_16berlijn.pdf#page=6) · [Foto Biberbaer, 2008](https://commons.wikimedia.org/wiki/File:Wannseebr%C3%BCcke_01.JPG) · [Foto Fridolin freudenfett/Peter Kuley, 2013](https://commons.wikimedia.org/wiki/File:Wannsee_K%C3%B6nigsstra%C3%9Fe_Wannseebr%C3%BCcke.JPG) · [Sanierung](https://www.matthaei.de/projekte/2016/betoninstandsetzung-wannseebr%C3%BCcke)

## Reproduktion und Einbau

Das [Messprotokoll](proofs/wannsee-bridge-survey.json) enthält die vollständigen Abrufadressen und SHA-256-Prüfsummen für die örtlichen WFS-Daten, die beiden Höhenarchive, das bearbeitbare Ausgangs-WRP, die amtliche Wassermaske und das erzeugte Modell. `$SURVEY_DIR` enthält die WFS-Antworten unter den protokollierten Layernamen mit der Endung `.json`. Das Zielverzeichnis muss neu sein. Die Erzeugung direkt aus den beiden unveränderten Höhenarchiven hat identische Geometrie und identische Messwerte ergeben.

```bash
python tools/dayz_terrain/native_roads/prepare_wannsee_bridge.py \
  --survey "$SURVEY_DIR" --terrain "$EDITABLE_WRP" \
  --water "$OFFICIAL_WATER_GEOJSON" \
  --dgm1 "$DGM1_374_5808" --bdom "$BDOM_374_5808" \
  --out "$CANDIDATE_DIR"
export-bridge-mlod "$CANDIDATE_DIR/bridge-geometry.json" "$CANDIDATE_DIR/mlod"
```

Der Rust-Exporter hat alle fünf Modell-LODs zurückgelesen. In `Roadway` liegen 806 Dreiecke mit der nativen Betonoberfläche, das Modell hat 634 geschlossene Kollisionskörper. Der Ursprung für DayZ liegt bei `7654.152816785 36.445412130 13416.061527125`. Für den Einbau liefert `bridge-geometry.json` auch die Aussparung in den terrestrischen Straßenmodellen. Sie berührt ausschließlich `r0013-c0007` und `r0013-c0008`. Die trockenen Zufahrten wurden gegen die amtliche Wassermaske geprüft. Native Kompilierung, signierte Welt und der Fahrtest in DayZ folgen im Einbauschritt.
