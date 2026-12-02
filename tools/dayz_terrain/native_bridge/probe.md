# Begehbarkeit der Brücke in DayZ prüfen

Der optionale Test misst Gelände, Roadway und Wasser in einer separaten lokalen DayZDiag-Mission. Die Roadway-Messung fragt Höhe und Modellpfad der vom Spiel gefundenen Oberfläche ab. Ein Treffer auf dem Gelände oder auf einem anderen P3D reicht für einen Deckpunkt nicht aus.

## Messung starten

1. Verwende den Brücken-Testplan aus dem Export und erzeuge das Enforce-Snippet. Füge dessen Funktionen oberhalb von `main()` in die `init.c` einer Kopie der lokalen `*.berlinfull`-Mission ein. Ergänze einen Aufruf von `BerlinBridgeProbe_Start();` innerhalb von `main()`.
2. Lade die gebaute Berlin-Mod mit DayZDiag im lokalen Spiel. Sobald sich der Spieler 100 m vom Mittelpunkt der Deckpunkte entfernt oder näher befindet, schreibt der Probe einen Block in das Clientlog. Der Probe ruft die Oberflächenfunktionen ab und bewegt den Spieler nicht.
3. Beende die lokale Testsitzung und werte die RPT- oder Skriptlogdatei aus. Der Parser verwendet die letzte Messreihe für denselben Testplan. Wenn die letzte Messreihe unvollständig ist, meldet er einen Fehler.
4. Überquere die Brücke zusätzlich zu Fuß in beide Richtungen. Beobachte die Übergänge an beiden Ufern und Geometrie an den Seiten. Halte Auffälligkeiten mit der Testversion und dem Aufnahmezeitpunkt fest. Die Messung kann einen tatsächlichen Durchlauf im Spiel nicht ersetzen.

```bash
python tools/dayz_terrain/native_bridge/probe.py generate \
  --plan ProbePlan.json --out BerlinBridgeProbe.c

python tools/dayz_terrain/native_bridge/probe.py verify \
  --plan ProbePlan.json --rpt DayZDiag_x64.RPT
```

Der Bericht zeigt Brücken- und Wassermessungen getrennt. Ergänze nach dem Einbau der Wasserphysik `--require-water`, damit Abweichungen im Wasser den Teststatus bestimmen. Exitcode 1 bedeutet abweichende erforderliche Messungen. Exitcode 2 bedeutet, dass der Testplan oder Logblock ungültig oder unvollständig ist.

## Testplan

`schema` ist `1`. `world` enthält `berlinfull` und `bridge` den Modellnamen ohne `.p3d`. `points` enthält eindeutige `id`-Werte, `kind`, DayZ-Spielkoordinaten `x` und `z`, die Sollhöhe `y` und `tolerance` in Metern. Mindestens zwei `approach`-Punkte geben das trockene Gelände an den Anschlüssen vor. Mindestens drei `deck`-Punkte geben die Höhe der Roadway-Fläche vor. `minClearance` legt für Deckpunkte bei Bedarf den Mindestabstand zum Gelände fest und beträgt standardmäßig 0,25 m. Mindestens ein `water`-Punkt enthält die geplante Wasserhöhe unter der Brücke.

Die Messfunktionen entsprechen Bohemias veröffentlichten Skripten für DayZ 1.30.164423. Die Python-Prüfung wurde mit synthetischen Testlogs ausgeführt. Kompilierung und Messung im Spiel stehen bis zum lokalen DayZDiag-Lauf aus. [Bohemia · SurfaceDetectionParameters und Ergebnis](https://github.com/BohemiaInteractive/DayZ-Script-Diff/blob/dd9aaf4bc116df117b460bc77a582b2d6ae25d61/scripts/3_game/surfaceinfo.c#L87) · [Bohemia · CGame-Oberflächenfunktionen](https://github.com/BohemiaInteractive/DayZ-Script-Diff/blob/dd9aaf4bc116df117b460bc77a582b2d6ae25d61/scripts/3_game/global/game.c#L1168)
