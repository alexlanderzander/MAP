# Windows-Abnahme für Haus Huth

Verwende in der isolierten Windows-Testmission den signierten Wannsee-Kartenstand mit der Haus-Huth-Kachel `berlin_city_lod2_389_5818.pbo`. Die SHA-256 der Kachel lautet `f4991c6c04d56f042e64cc28c78feb178b52e35c3405dd37465b05c07d427462`. Halte die Prüfsumme des Terrainpakets und die Clientversion im Protokoll fest. Das Haus hat die WRP-Objekt-ID `33843159` und die Gebäudeklasse `Land_berlin_debe01yyk0002lw7`. [Haus-Huth-Modellprüfung](README.md#haus-huth-als-separater-modellkandidat)

Die Koordinaten verwenden DayZ X / Y / Z in Metern. Die Anlauflinie folgt der Eingangsnormalen aus dem Gebäudemanifest. Außen stammt Y aus dem 12-m-Raster der geprüften WRP, innen aus der Roadway des Hauses. Türaktionspunkt und Bodenplatz verwenden die unveränderte Objektplatzierung und die geprüften lokalen Modellkoordinaten.

| Punkt | X | Y | Z | Verwendung |
| --- | ---: | ---: | ---: | --- |
| H0 | 21718.021 | 34.692 | 22809.357 | Außenstart, 2 m vor der Schwelle |
| H1 | 21716.858 | 34.697 | 22809.815 | Außenkontrolle, 0,75 m vor der Schwelle |
| H2 | 21716.160 | 34.760 | 22810.090 | Eingangsschwelle laut Gebäudemanifest |
| H3 | 21714.578 | 34.766 | 22810.713 | Innenkontrolle hinter dem Türschwenk |
| Aktion | 21716.003 | 35.834 | 22809.635 | Blickziel am geschlossenen Türblatt, `door1` |
| Bodenplatz | 21712.559 | 34.824 | 22811.508 | `berlin_debe01yyk0002lw7_floor_0001` |

1. Beginne mit frischem Missionsstand bei H0 und gehe zu H1. Prüfe, dass das geschlossene Blatt den Durchgang blockiert und beim Anvisieren die Öffnen-Aktion erscheint. Öffne mit der normalen Interaktionstaste. Das Blatt soll sich nach innen bis ungefähr 90 Grad drehen. Gehe ohne Sprung über H2 zu H3 und prüfe dabei, ob die sichtbare Tür und ihre Kollision zusammenpassen.
2. Visiere von H3 aus das geöffnete Blatt an und schließe die Tür. Prüfe von innen den blockierten Durchgang, das erneute Öffnen und den Rückweg über H2 nach H0. Protokolliere fehlenden Aktionshinweis, Klemmstelle oder abweichende Drehrichtung mit Punkt und Blickrichtung.
3. Laufe von H3 zum Bodenplatz. Der modellierte Boden liegt dort bei Y 34,774, der Loot-Anker rund 5 cm höher. Lege einen Testgegenstand aus dem Inventar dort ab und hebe ihn wieder auf. Prüfe, dass Figur und Gegenstand auf dem Innenboden bleiben. Für den separaten Central-Economy-Test prüfe die Hausklasse in `mapgrouppos.xml` und `mapgroupproto.xml` der konkreten Testmission und beobachte eine natürliche Erzeugung am zugeordneten Bodenplatz. In den geprüften Havel-26-Missionen fehlt die Gruppe für Haus Huth. Der Testgegenstand belegt nur Boden und Aufnahme.

Die Offline-Belege sind `door-source-proof.json`, `odol-verification.json` und das ursprüngliche Gebäudemanifest `original/manifest.json`. Für das gemeinsame Testprotokoll folgt der Wasserteil der [Wannsee-Abnahme](../native_water/WANNSEE-ADJACENT-WINDOWS.md).
