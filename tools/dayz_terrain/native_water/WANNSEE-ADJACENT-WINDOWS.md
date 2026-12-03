# Windows-Abnahme der Wannsee-Erweiterung

Die Strecke gilt für den Havel-26-Kandidaten mit 24 zusätzlichen DayZ-Wasserobjekten und 13 eigenen Uferobjekten. Der vorhandene Pilot mit Objekt-ID `33842928` liegt am östlichen Ende. Die editierbare WRP hat die SHA-256 `80d2e481288210970b7cb45396a3abfe7b16429eafb197f30922c6be7af67e12`. Verwende nach dem nativen Rücklesen das dazugehörige signierte Terrainpaket und die signierte Wasserkachel in einer getrennten Windows-Testmission. Halte die Prüfsummen beider Pakete und die Clientversion im Testprotokoll fest.

Die Koordinaten liegen im DayZ-Weltmaßstab. Die Sollhöhen stammen aus den 12-m-Geländedreiecken der editierbaren WRP. Die Wassersäule ergibt sich aus dem geplanten Wasserspiegel von 29,410 m NHN und der jeweiligen Geländehöhe. Der geprüfte Geometriesatz mit der amtlichen Uferlinie hat die SHA-256 `245a3a7ac4b1a1a4357ad72ce18250955d9e0dc1662f4a9a876d9215f7dcad7a`. [Quellen und Aufbau](WANNSEE-ADJACENT-SURFACE-PLAN.md)

| Punkt | X | Z | Gelände-Y in m | Wassersäule in m | Beobachtung |
| --- | ---: | ---: | ---: | ---: | --- |
| A0 | 7355.372 | 14285.286 | 30.019 | 0.000 | Trockener Start und Ausstieg am Westufer |
| A1 | 7372.001 | 14281.756 | 29.331 | 0.079 | Sichtkontrolle direkt an der Wassergrenze |
| A2 | 7374.936 | 14281.133 | 29.177 | 0.233 | Gehen im Flachwasser |
| A3 | 7384.718 | 14279.057 | 28.713 | 0.697 | Eigenes Ufermodell vor der Naht |
| A4 | 7386.674 | 14278.641 | 28.632 | 0.778 | DayZ-Wasserobjekt hinter der Naht |
| A5 | 7414.064 | 14272.827 | 27.071 | 2.339 | Schwimmen prüfen |
| A6 | 7560.795 | 14241.681 | 23.910 | 5.500 | Abzweig zur tiefen Naht B |
| A7 | 7748.610 | 14201.814 | 22.910 | 6.500 | Erweiterung vor der Naht zum Pilot |
| A8 | 7751.545 | 14201.191 | 22.910 | 6.500 | Pilot hinter der Naht |
| A9 | 7776.000 | 14196.000 | 22.910 | 6.500 | Mitte des Piloten |
| B1 → B2 → B3 | 7555.000 | 14224 → 14222 → 14220 | 23.910 | 5.500 | Tiefe Naht vom DayZ-Modell zum eigenen Modell |
| C1 → C2 → C3 | 7440.000 | 14302 → 14304 → 14306 | 25.410 | 4.000 | Tiefe Naht zwischen den eigenen Kacheln 0148/0077 und 0149/0077 |

1. Beginne trocken bei A0 und gehe in Richtung A9. Prüfe den Übergang vom Gehen zum Waten und Schwimmen. Die Linie ist vom Pilot über A5 bis auf 413,755 m in Richtung Ufer durch Wassergeometrie abgedeckt. Auf den ersten 370 m ab dem Piloten beträgt die kleinste in Abständen von höchstens 0,25 m abgetastete Wassersäule 2,339 m. Zwischen A1 und A0 endet das Modell bei rund 4 cm rechnerischer Wassersäule. Weitere 0,77 m in Richtung A0 erreicht das Terrain die Höhe des Wasserspiegels. Beobachte diesen Rand bei A1 im Spiel.
2. Schwimme bei A6 zu B1 und über B2 nach B3, dann zurück. Der Zugang zu C1 beginnt an der Hauptlinie bei X 7440,000 und Z 14267,322. Schwimme von dort nach Norden über C1, C2 und C3 und wieder zurück. Die abgetasteten Verbindungen zu B1 und C1 bleiben mindestens 5,50 m bzw. 4,00 m tief und liegen innerhalb der Modellflächen. Beobachte an beiden Nähten Sprünge, kurzzeitigen Bodenstand und sichtbare Spalten. A7 und A8 prüfen den Übergang zum vorhandenen Pilot.
3. Kehre auf derselben Hauptlinie von A9 nach A0 zurück. Prüfe, dass die Figur aus eigener Bewegung wieder watet und trockenes Terrain erreicht. Protokolliere Schwimmen, Modellnähte, Ausstieg und Zustandswechsel jeweils mit Punkt und Richtung. Zur Abnahme gehören der beobachtete Schwimmzustand und der Rückweg aufs trockene Ufer.

Optional kann die separate Testmission die vorhandene DayZDiag-Abfrage für diese Punkte verwenden. Erwartet werden trockener Untergrund an A0 und Binnenwasser an A2 bis C3. A1 bleibt eine Sichtkontrolle, weil die Wassersäule dort nur 7,9 cm beträgt. Vergleiche `SurfaceY` mit der Tabelle und prüfe `GetWaterDepth` 5 cm über dem Gelände gegen die Tabellenwerte abzüglich 0,05 m. An den Wasserpunkten gilt eine Prüftoleranz von 0,15 m. Das Messprotokoll ergänzt den Windows-Spieltest. [DayZDiag-Abfrage](README.md#dayzdiag-probe)
