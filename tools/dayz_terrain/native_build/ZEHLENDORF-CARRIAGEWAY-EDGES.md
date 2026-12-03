# Vier vermessene Fahrbahnkanten im Zehlendorfer Straßenblock

Der Nachweis bezieht sich auf den unveränderten Charlottenburg-Kartenstand `597b092c8bba8fcb21a1a50353148ba6d49dfbe6f67ddecd60bef675cceeed40` und den amtlich abgeleiteten Straßenblock `r0014-c0011`. Die expliziten Prüfeinträge binden den signierten Gebäudeindex, die bereits geprüften Straßen-ODOLs, die aktuellen WRP-Objekt-IDs und die zugehörigen Detailnetz-Achsen.

| Straße | Amtliche Gebäude-ID | Vorhandene Festkörperüberschneidung auf Fahrbahnhöhe |
| --- | --- | ---: |
| Kesperhof | `DEBE06YYA0000G2M` | 0,280725 m² |
| Flererhof | `DEBE06YYA00003Hr` | 0,007655 m² |
| Parforceheide | `DEBE06YYA00008II` | 0,648042 m² |
| Parforceheide | `DEBE06YYA0000IEJ` | 0,804356 m² |

Die Prüfung verschneidet die Straßenflächen in 3D mit den aus den signierten ODOL-Ursprüngen positionierten Gebäudekollisionskörpern. Der Schnitt entfernt nur den bereits von diesen Körpern belegten Rand der Fahrbahn. Gebäudegrundrisse, Türen, Straßenpositionen, Höhen des übrigen Fahrbahnbelags und die amtlichen Achsen bleiben erhalten. Die unabhängige Rückleseprüfung der für MLOD gespeicherten Float32-Koordinaten bestätigt in 65 Fahrbahnquerschnitten pro Stelle nahezu dieselbe nutzbare Breite. Die größte Abweichung beträgt 1,015 µm. Alle 32 gemessenen Belagshöhen an den Türzuwegen sind exakt erhalten. Die größte rechnerisch verbleibende Restfläche beträgt 0,000003003 m². Neun beim Schnitt neu entstandene Dreiecksreste waren jeweils weniger als einen Mikrometer breit und ließen sich in Float32 nicht mit gültiger Ausrichtung speichern; sie wurden vor dem Export entfernt. Alle vier fertigen MLODs wurden durch den Rust-Exporter erneut eingelesen.

## Nativer Build und Übernahme

`compile-input/inputs.sha256` prüft die zehn Eingabedateien des isolierten Blocks. Der vorbereitete Build verwendet `stage_road_group.py`, die vier Modelle unter `native-blocks/r0014-c0011` und denselben Compiler wie die bisherige Zehlendorfer Straßenserie. Eine neue Ausgabe des Compilers steht aus.

```bash
bash "$NATIVE/binarize-linux.sh" --street-group "$BUILD"
"$ROAD_ODOL_VERIFIER" "$BUILD/src" "$BUILD" > "$ROAD_NATIVE_PROOF"
```

Für die Übernahme in die Zusammenstellung verwendet `append_verified_roads.py` den exakten Nachweis `carriageway-mask-patch.json` und die Standardprüfung für ersetzte Straßenmodelle. `ROAD_TERRAIN` zeigt auf die oben genannte Charlottenburg-WRP. `WORLD` zeigt auf den Zielstand mit denselben Gelände- und Materialbytes und denselben Straßenplatzierungen. `NATIVE` zeigt auf `tools/dayz_terrain/native_build`.

```bash
python3 "$NATIVE/append_verified_roads.py" \
  "$WORLD" "$ROAD_TERRAIN" "$ROAD_NATIVE_PROOF" "$BUILD/output" "$NEW_WORLD" \
  --importer "$CITY_IMPORTER" --mask-patch "$COHORT/carriageway-mask-patch.json" \
  --road-source-manifest "$BUILD/src/manifest.json"
```

Das Übernahmewerkzeug prüft den Originalanker, den vollständigen Gelände-/Materialbereich und die exakten MLOD- und ODOL-Prüfsummen. Anschließend kann die Paketstufe die vier `replaced-road-package-hashes.json`-Einträge übernehmen. Bei einer geänderten Terrainbasis muss der Bezug neu verifiziert werden. Native ODOL-Prüfung, Paketbau und Spieltest sind separate Schritte.
