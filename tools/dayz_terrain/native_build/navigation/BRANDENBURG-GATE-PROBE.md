# Brandenburger Tor im nativen Spiel prüfen

Die isolierte Mission prüft fünf vermessene Durchgänge auf dem signierten BerlinFull-Kandidaten. Sie übernimmt je Durchgang Eingang, Mitte und Ausgang aus dem Quellenbeleg. Der Start prüft die SHA-256-Werte der geladenen Terrain- und Modellarchive sowie der kompilierten WRP. Die Mission selbst gehört nur zum Test und verändert keine Kartendaten.

## Abnahme

- Pro Durchgang müssen 27 native Geländeabfragen trockenen Boden finden. Drei vermessene Punkte müssen mit der Geländehöhe übereinstimmen. 48 Strahlen in den nativen Geometry- und Fire-Geometry-Schichten müssen frei sein. Separate Abwärtsstrahlen prüfen die Bodenhöhe als zusätzliche Diagnose.
- Beide Kollisionsschichten müssen die bekannte südliche Trennwand in ungefähr einem Meter Entfernung treffen. Beim Bewegungsversuch muss die serverseitige DayZ-Figur sich vorwärts bewegen und an der Wand zum Stillstand kommen.
- Eine DayZ-Figur muss jeden Durchgang in beide Richtungen mit dem nativen Bewegungsbefehl durchlaufen. Jede Figur startet am vorgesehenen Eingang, überquert die Mitte und muss mindestens 15,55 der 16 Meter innerhalb des gemessenen Korridors trocken zurücklegen. Die Prüfung kontrolliert seitliche Abweichung und Schrittweite. Der Missionscode versetzt die Figur nach dem Start nicht.

Der Prüfbeleg weist Physikstrahlen und tatsächlich zurückgelegte Wege getrennt aus. Die vorhandenen Geometrienachweise und die synthetischen Prüfer-Fixtures belegen keinen Spieltest. Die isolierte Figur hat keinen verbundenen Steam-Spieler. Ein Windows-Beitritt und das manuelle Durchlaufen werden separat geprüft.

Auf der signierten WRP mit SHA-256 `983e46d638dbd18bb041bc2c75c9a886d88b982de3348d897d0ee312776af639` hat die native Figur alle zehn Richtungsfälle bestanden. Die gemessenen Wege betrugen 15,597 bis 15,8684 m. Alle 135 Geländeabfragen, 135 zusätzlichen Abwärtsstrahlen, 15 vermessenen Höhenpunkte und 240 horizontalen Strahlen bestanden. An der geprüften Trennwand trafen beide Kollisionsschichten und die Figur kam nach 0,5584 m zum Stehen. Der [vollständige native Prüfbeleg](proofs/berlin-brandenburg-native-traversal.json) hat SHA-256 `c25c15d9066618111cabe0c0f3741189f2d17f9ee56edf8bf74de1e11e57d9d1`.

Die separate Bodenabfrage berücksichtigt, dass DayZ Kontakt-Normalen nur für Objektkontakte bereitstellt. `GetSurface` liefert die Geländehöhe. Die zusätzlichen Abwärtsstrahlen verwenden den Kontaktpunkt.

## Ablauf

```bash
probe=tools/dayz_terrain/native_build/navigation/prepare_brandenburg_gate_probe.py
"$GEO_PYTHON" "$probe" stage \
  --signed "$GATE_SIGNED" --native-build "$GATE_BUILD" \
  --preflight "$REPLACEMENT_PREFLIGHT" --source "$GATE_SOURCE_PROOF" \
  --output "$WORK/brandenburgGateProbe.berlinfull"

"$GEO_PYTHON" "$probe" run \
  --runtime-tools "$RIFFY_NATIVE_DEPLOY" --server "$STOCK_DAYZ_SERVER" \
  --addon "$GATE_SIGNED/release/@BerlinFull" --public-key "$GATE_KEY" \
  --dayzmake "$DAYZMAKE" --mission "$WORK/brandenburgGateProbe.berlinfull" \
  --output "$WORK/native-run" --geometry-unit riffy-berlin-geometry-alkis-v2-full.service

"$GEO_PYTHON" "$probe" verify --mission "$WORK/brandenburgGateProbe.berlinfull" \
  --run "$WORK/native-run" --output "$WORK/traversal-verification.json"
```

Führe `run` nach den anderen nativen Tests aus. Der Runner verwendet die vorhandene exklusive Testplatzsperre, prüft die inaktiven LAN-Dienste und startet den Server in einem isolierten Netzwerk ohne Workshop-Dienste. Eine aus diesem Lauf stammende Pause der LoD2-Aufbereitung wird beim Beenden wieder aufgehoben. Protokoll und Prüfbeleg liegen getrennt vom signierten Kartenpaket.
