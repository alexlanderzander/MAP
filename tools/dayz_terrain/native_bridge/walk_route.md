# Beide Monbijoubrücken zu Fuß prüfen

Der optionale Recorder beobachtet die lokale Spielfigur in DayZDiag. Er verwendet die Position aus der Client-Engine, den normalen Bewegungsbefehl zu Fuß und die Oberflächenabfrage für Roadway-Modelle.

1. Erzeuge das Enforce-Snippet mit dem Testplan aus dem Export. Füge es oberhalb von `main()` in die `init.c` einer separaten lokalen `*.berlinfull`-Mission ein. Ergänze einen Aufruf von `BerlinBridgeWalk_Start();` innerhalb von `main()`.
2. Lade die gebaute Mod einschließlich beider Brücken. Gehe vom Südufer über das südliche Deck, die Museumsinsel und das nördliche Deck zum Monbijoupark. Gehe auf derselben Route zurück. Halte dich an den Kontrollpunkten nahe der Deckmitte. Der Recorder schreibt etwa fünf Positionsmessungen pro Sekunde, solange sich dein Spieler im Testbereich befindet.
3. Beende die lokale Spielsitzung und werte die RPT- oder Skriptlogdatei aus. Ein bestandener Bericht erfordert alle Kontrollpunkte in Reihenfolge und Hin- und Rückweg innerhalb einer zusammenhängenden Messreihe. Prüfe zusätzlich im Spiel, ob beide Decks, die Inselquerung und die Übergänge ohne Hängenbleiben begehbar sind.

```bash
python tools/dayz_terrain/native_bridge/walk_route.py generate \
  --route WalkPlan.json --out BerlinMonbijouWalk.c

python tools/dayz_terrain/native_bridge/walk_route.py verify \
  --route WalkPlan.json --rpt DayZDiag_x64.RPT
```

Der Bericht prüft den Abstand zur Route, Untergrund unter den Füßen, Bewegungsabstände und Zeitabstände. Ein Deck-Kontrollpunkt muss das passende P3D als Roadway-Oberfläche zurückgeben. Die Zeitwerte stammen aus der Spielengine. Sie erfassen keine Tastatur- oder Controller-Eingaben. RPT und Beobachtung aus dem Spiel dokumentieren die Überquerung gemeinsam.

## Routenplan

`schema` ist `1`. `world` enthält `berlinfull`. `route` ist eine kurze Kennung. `checkpoints` enthält in Reihenfolge Startufer, erstes Deck, Inselweg, zweites Deck und Zielufer. Jeder Punkt enthält eine eindeutige `id`, `kind` (`ground` oder `deck`), die Spielkoordinaten `x` und `z`, die Sollhöhe `y`, den horizontalen `radius` und die vertikale `tolerance` in Metern. Deckpunkte benötigen außerdem `model` mit dem P3D-Namen ohne Endung. Pro Deck sind mindestens zwei Punkte erforderlich. Benachbarte Kontrollkreise dürfen sich nicht überschneiden.

Das Werkzeug wurde mit synthetischen Positions- und Oberflächenwerten geprüft. Die Kompilierung des Enforce-Snippets und die tatsächliche Überquerung erfolgen beim lokalen DayZDiag-Test. [Bohemia · HumanCommandMove](https://github.com/BohemiaInteractive/DayZ-Script-Diff/blob/dd9aaf4bc116df117b460bc77a582b2d6ae25d61/scripts/3_game/human.c#L1479) · [Bohemia · SurfaceDetectionParameters](https://github.com/BohemiaInteractive/DayZ-Script-Diff/blob/dd9aaf4bc116df117b460bc77a582b2d6ae25d61/scripts/3_game/surfaceinfo.c#L87)
