# Charlottenburger Straßen auf Havel-26

Die signierte Havel-26-Diagnose, die editierbare WRP `acab894b…` und die Vermessungsquelle `c8dea247…` sind an denselben Terrain- und Materialstand gebunden. Die Prüfung hat beide editierbaren Dateien direkt geöffnet und ihren gemeinsamen Präfix `00c37170…` nachgerechnet. Alle 366 Anker stimmen mit dem nativen Gelände überein. Alle 105.499 Quellpunkte übernehmen den vorgesehenen Abstand von 45 mm über dem Gelände mit einer maximalen Abweichung von 1,85 × 10⁻¹⁵ m. [Platzierungsprüfung](proofs/berlin-charlottenburg-havel26-road-placement-preflight.json)

Von 300.829 vorhandenen Objektdatensätzen gehören 1.805 zu vermessenen Straßenmodellen. Keines ihrer 96-m-Fenster schneidet den Charlottenburger Prüfausschnitt. In der gesamten WRP wurde kein passender Standard-Straßen- oder Bahnmodellpfad gefunden. Daher enthält der Beleg keine freigegebenen Straßenretirements. Die 366 neuen Modellpfade kommen im vorhandenen Bestand noch nicht vor.

## Offene Anschlüsse

| Bereich | Ergebnis der Vorprüfung |
| --- | --- |
| Westlicher Fensterrand | 10 Modelle berühren Straßenübergänge zum Nachbarfenster. |
| Östlicher Fensterrand | 25 Modelle berühren Straßenübergänge zum Nachbarfenster. |
| Südlicher Fensterrand | 23 Modelle berühren Straßenübergänge zum Nachbarfenster. |
| Nördlicher Fensterrand | 23 Modelle berühren Straßenübergänge zum Nachbarfenster. |
| Bahnhof Charlottenburg | Für `cm_fahrbahn.17137` und `cm_fahrbahn.19933` fehlen absolute Höhen im unteren Durchgang. Die Stützwände `DEBEATKB100008S5` und `DEBEATKB100008SM` bleiben einzeln gebunden. |
| Sybelstraße 15 | Die ausgesparte Fahrbahnfläche `cm_fahrbahn.7639` bleibt im Modell erhalten. Der Übergang an der Gebäudestruktur braucht eine gesonderte Prüfung. |
| Gehwege | Sechs Modelle bleiben wegen belegter Überdeckungen mit sieben offenen oder zurückgestellten Quellflächen gesperrt. |

Die angegebenen Randzahlen erfassen berührte Modellflächen je Seite. Sie sind eine Prüfliste für die Übergänge und keine Abnahme der benachbarten Straßen. Die übrigen 360 Modelle haben eine positive Prüfung ihrer Position und Höhe. Für ihre Platzierung fehlen die unabhängige native ODOL-Prüfung und der abschließende Abgleich mit der Welt. Die TSV enthält Prüfgruppen und MLOD-Prüfsummen. Eine direkt einlesbare Platzierungsliste entsteht erst bei der Freigabe. [Kandidatenliste](proofs/berlin-charlottenburg-havel26-road-placement-candidates.tsv)

## Einbaupfad

`append_verified_roads.py` unterstützt das Anhängen neuer Straßen aus vollständig verifizierten ODOL-Modellen an ein editierbares Weltpaket. Sein unveränderter Aufruf verwendet den gesamten übergebenen ODOL-Bericht. Für Charlottenburg braucht er deshalb eine vorab gebundene Auswahl freigegebener Modellpfade. Die sechs gesperrten Gehwegmodelle bleiben aus dieser Auswahl ausgeschlossen. Havel-26 verwendet im Weltbeleg `terrainAndMaterialPrefixSha256`; der vorhandene Importer erwartet `preservedTerrainAndMaterialPrefixSha256`. Dieselbe nachgerechnete Prüfsumme kann bei der Anpassung übernommen werden. Der Importer erwartet außerdem `surveyedRoadModels`, dessen nachgerechneter Wert im Ausgangsstand 1.805 ist. In diesem Arbeitsstand wurde keine WRP geschrieben oder kompiliert.

## Reproduktion

```bash
p="$PWD/work/berlin-native"
work="$p/test-prep/berlin-charlottenburg-havel26-placement.0N7iIC"
code="$work/MAP/tools/dayz_terrain/native_build"
survey="$p/test-prep/berlin-384-two-city-preflight.mF3xtN"
havel="$p/test-prep/berlin-havel26-nine-floors-combined.eamwtV"
PYTHONPATH="$code/../dayz_assets:$code/../native_roads" PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 \
  nice -n 16 ionice -c3 "$p/survival-input/.geo-venv/bin/python" "$code/preflight_charlottenburg_havel26_roads.py" \
  "$survey/havel-25-editable-world/berlinfull.wrp" "$havel/combined-world" "$havel/diagnostic-output" \
  "$survey/5818-combined-street-source.oMzX9a/street-surfaces.json" \
  "$p/test-prep/berlin-charlottenburg-native-road-stage.bOBTMS/compile-input" "$work/preflight-repeat"
```
