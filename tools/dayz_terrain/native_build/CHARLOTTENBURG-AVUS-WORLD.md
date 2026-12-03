# Charlottenburg im AVUS-Wannsee-Kartenstand

Die signierte Kachel `LoD2_379_5819` wurde in einer neuen Kopie der editierbaren Sieben-Kachel-WRP `f29a4ba532e7a98c87fb51dff5064f676865cf64daf1dc924f0bb2efe3a33758` platziert. Die 278 Modelltransformationen und die 61 zu entfernenden Standard-Platzhalter stimmen mit dem früher geprüften Plan überein. Die 61 Objektdatensätze waren bereits in der damaligen Kartenquelle bytegleich mit den jetzigen Datensätzen. Der neue Kartenstand enthält 299.435 Objekte und 9.221 eigene Stadtmodellpfade aus 22 signierten Kacheln in sieben Indexgruppen.

Die unabhängige Rückleseprüfung hat die Gebäudeanker aus den signierten ODOL-Mittelpunkten berechnet. Die größte Abweichung auf einer Achse beträgt 0,969 mm. Alle 8.099 Geländepunkte unter und um die Kachel entsprechen dem historischen Gebäudequellstand. Die Geländehöhe an allen 161 geprüften Türpositionen ist identisch. Für die neu platzierten Gebäude wurden keine Überschneidungen mit den in diesem Bereich geprüften Straßen und Gehwegen gefunden.

`sidewalk-carry-forward-proof.json` bestätigt die unveränderten Datensätze der 21 bereits nativ geprüften Wannsee-Gehwege. Pfad, ID, vollständige Transformation und Gelände-/Materialbereich der neuen WRP sind gegenüber dem Bau dieser Gehwege bytegleich. Die Modellkorrekturen bleiben als gesonderter Arbeitsschritt erhalten. Sie wurden bei dieser Gebäudeplatzierung nicht übernommen.

## Bereitstellung

`verified-world.json` enthält die sieben ursprünglichen signierten Indexgruppen, die Quelldateien, die Platzierungsprüfungen und den Gehwegnachweis. Verwende diesen Ordner als `WORLD` für `stage_city_world.sh`. Die bereits signierte Charlottenburg-Kachel liegt in `test-prep/berlin-charlottenburg-compiler-ready-379-5819/native-signed-shards` unter dem Berliner Arbeitsverzeichnis. Für den Gehweg-Ersatz bleibt die vorherige Sieben-Kachel-WRP die Terrainquelle des nativen Prüfnachweises. Die neue Charlottenburg-WRP ist das Ziel der unveränderten Modellpfade und identischen Platzierungen.

Die erneute Kompilierung der Terrain-WRP und der Spieltest stehen aus.
