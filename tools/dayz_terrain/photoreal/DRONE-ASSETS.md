# Drohnenaufnahmen für Berliner Gebäude

Überlappende Aufnahmen mit bewegter Kamera können Dächer und sichtbare Fassaden für einzelne Gebäude rekonstruieren. Ein durchgehender Rundflug um dasselbe Gebäude liefert dafür zusammenhängende Ansichten. Kontrollpunkte aus CityGML und DGM1 verankern die Rekonstruktion in EPSG:25833 und DHHN2016. Eine niedrige Abweichung im Bild sagt etwas über die Rekonstruktion der Kameras und erst ein Vergleich mit unabhängigen Messpunkten etwas über die Lagegenauigkeit in Metern. [COLMAP · Aufnahme und Geometrie](https://colmap.github.io/tutorial)

## Quellen

- **Berlin 3D-Mesh 2025**. Das Land hat aus einem Mehrwinkel-Bildflug vom 13. Juni 2025 ein flächendeckendes Stadtmesh erstellt. Die Kacheln enthalten Geometrie und Texturen im OBJ-Format mit horizontaler Referenz EPSG:25833. Das Portal liefert die ZIP-Dateien über die Gebietsauswahl nach Zustimmung zu den Anbieterbedingungen. Am 3. Dezember 2026 zeigten Portal und Lizenzlink eine Wartungsseite. Der Datenkatalog verweist für die Lizenz auf den Anbieter. Die Weitergabe bearbeiteter Workshop-Assets ist daher derzeit ungeklärt. [Datensatz](https://daten.berlin.de/datensaetze/3d-meshmodell-berlin) · [Geoportal-Metadaten](https://gdi.berlin.de/geonetwork/srv/api/records/a4144a41-90b6-3898-aeea-e2efe90f354e) · [Downloadportal](https://download-berlin3d.virtualcitymap.de/)
- **Jagdschloss Grunewald**. Der Rundflug vom 21. Juni 2019 zeigt Dächer und Fassaden aus wechselnden Blickwinkeln. Die Probe nutzt die 720p-Fassung von Wikimedia Commons. Namensnennung und Lizenz für abgeleitete Medien bleiben am einzelnen Asset. [Superbass und Raimond Spekking · CC BY-SA 4.0](https://commons.wikimedia.org/wiki/File:Jagdschloss_Grunewald_Full_HD.webm) · [Lizenz](https://creativecommons.org/licenses/by-sa/4.0/)
- **Originalfotos zum Rundflug**. Dieselbe Befliegung hat einen Satz separater, hoch aufgelöster Schrägaufnahmen. Einzelfotos können Dachkanten schärfer zeigen als die komprimierte Videofassung und ergänzen Blickwinkel. Die in den Commons-Dateiseiten angegebenen Kamerapositionen sind Näherungswerte. [Dateien und einzelne Lizenzen](https://commons.wikimedia.org/wiki/Category:Aerial_photographs_of_Jagdschloss_Grunewald)
- **Weitere Aufnahmen**. Ein eigener oder freigegebener Originalclip mit nachvollziehbarer Nachnutzung eignet sich als Eingabe. YouTube eignet sich zur Suche nach zusammenhängenden Rundflügen. Die Originaldatei beziehen wir über den Urheber oder eine autorisierte Downloadquelle. Zu jedem verwendeten Asset gehören Quelle, Namensnennung und Lizenz für die bearbeitete Fassung. [YouTube-Lizenzen](https://support.google.com/youtube/answer/2797468) · [YouTube-Nutzungsbedingungen](https://www.youtube.com/t/terms)

## Frei nutzbare Modelle und Straßenausstattung

- **Fernsehturm und Brandenburger Tor**. Die beiden GLBs von Codriver sind unter CC BY 4.0 verfügbar. Die heruntergeladenen Modelle umfassen 3.204 beziehungsweise 33.936 Dreiecke und wurden in GLBs ohne erforderliche Erweiterungen umgewandelt. Ihre Geometrie misst 368,03 m beziehungsweise 25,97 m in der Höhe. Die Formen beruhen auf publizierten Abmessungen und vereinfachen kleine Details. Beide Modelle verwenden Materialien ohne Fototexturen. Für DayZ fehlen der Bodenabgleich und die Spielgeometrie. [Fernsehturm](https://github.com/codriver-io/codriver-3d-assets/blob/main/docs/assets/top-cities-berlin-fernsehturm.md) · [Brandenburger Tor](https://github.com/codriver-io/codriver-3d-assets/blob/main/docs/assets/top-cities-brandenburg-gate.md) · [Lizenzangaben](https://github.com/codriver-io/codriver-3d-assets/blob/main/LICENSES.md)
- **Digitale Innenstadt O2**. Das amtliche 25.756.640 Byte große Archiv wurde vollständig geladen und enthält `o2.dwg` in Soldner Berlin (EPSG:3068). Der Ausschnitt umfasst unter anderem Fernsehturm, Museumsinsel, Monbijoupark und Neptunbrunnen. Das Land erlaubt Bearbeitung und Weitergabe mit Quellenvermerk und Kennzeichnung von Änderungen. SHA-256 `a0637716b5300a630633d11a777d7c8889166a321215eb794120148deeb14ed3`. [Amtlicher Download und Lizenz](https://www.berlin.de/sen/stadt/stadtdaten/stadtwissen/digitale-innenstadt/3d-modell/)
- **Straßenbefahrung und Wegweisung**. Die offenen Berliner Vermessungsdaten liefern Koordinaten und Typen für Verkehrszeichen, Poller, Bänke, Masten, Bordsteine und Werbesäulen. Die Abfrage auf 600 × 500 m um die Potsdamer Straße lieferte 228 Verkehrszeichen, 424 Poller, 3 Bänke, 10 Masten, 327 Bordsteindatensätze, 3 Werbesäulen und in diesem Ausschnitt keine Haltestellenunterstände. Die getrennte Wegweiser-Abfrage meldete 4.325 Objekte und liefert unter anderem Mastart. Schildplatten, lesbare Beschriftung sowie dokumentierte Ausrichtung erfordern zusätzliche Vorlagen. [Straßenbefahrung](https://daten.berlin.de/datensaetze/strassenbefahrung-2014-wfs-a6b235f6) · [Wegweisung](https://daten.berlin.de/datensaetze/wegweisung-wfs-55832af9)
- **Isometric Berlin** dokumentiert die Kombination amtlicher LoD2-Gebäude, Höhenmodelle, Befahrungsdaten, Luftbilder und OpenStreetMap in einer stadtweiten Darstellung. Die Projektlizenz gilt für den Code. Einzelne Geodaten und Texturen führen eigene Quellen und Lizenzen. [Datenaufbereitung](https://github.com/Klotzkette/isometric-berlin/blob/main/docs/data.md) · [Herkunft und Lizenzen](https://github.com/Klotzkette/isometric-berlin/blob/main/NOTICE.md)

## Berliner Clubmodelle und Spielreferenzen

- **@lop_bln** zeigt Berghain, Sisyphos, Renate, KitKatClub, RSO und Watergate in kurzen Animationen im San-Andreas-Look. Die Serie eignet sich als visuelle Referenz für Formen, Farbpalette und Beleuchtung. Im öffentlichen Profil ließ sich keine Freigabe der Modellquellen für einen Workshop-Import verifizieren. [Originalserie](https://www.instagram.com/lop_bln/)
- **Berlin Driving Simulator** von Aaron J. Cunningham kombiniert OpenStreetMap-Daten innerhalb der Ringbahn mit einem eigens gestalteten Berghain. Der veröffentlichte Kartendatensatz nennt ODbL 1.0 und enthält 121.048 Gebäudeeinträge. Eine gesonderte Freigabe des Berghain-Modells ist dort nicht angegeben. [Projekt des Autors](https://www.aaronjcunningham.com/berlin-driving-simulator) · [Kartendaten](https://www.aaronjcunningham.com/experiments/berlin/data/berlin.json.gz)
- **GTA: Berlin** ist ein eigenständiger älterer San-Andreas-Mod mit Berliner Bauwerken. Der geprüfte 38.445.633 Byte große Download bot ein MapCleaner-Werkzeug mit Testkarte und keine Clubmodelle. SHA-256 `4c278c18fdca72dd325fa35287fa0db6baf60cbb08395aff9575213c328b7e9d`. Zur Prüfung wurden nur die Archive und die Testkarten-Einträge gelesen. Die Rechte für eine separate Weitergabe einzelner Gebäude sind ungeklärt. [Originalprojekt](https://gtaberlin.de/en/news.html) · [Geprüfter Archiveintrag](https://www.gtainside.com/sanandreas/mods/13997-gta-berlin-10-2007/download/)

## Clip offline prüfen

`probe_drone_clip.py` liest eine lokale Datei. FFmpeg entnimmt Einzelbilder aus dem angegebenen zusammenhängenden Ausschnitt. PyCOLMAP 4.2.1 rekonstruiert mit CPU und zwei Threads die Kamerapositionen und markanten Punkte. Das Ergebnis enthält Bildabdeckung, Pixelabweichung, SHA-256 der Quelle und die größte Punktwolke als PLY. Probe, Quellmedien und Rohbilder können außerhalb des Git-Verlaufs abgelegt werden. [PyCOLMAP](https://pypi.org/project/pycolmap/4.2.1/)

```bash
python tools/dayz_terrain/photoreal/probe_drone_clip.py \
  jagdschloss-720p.webm /data/jagdschloss-probe \
  --start 8 --duration 148 --interval 4
```

Für einen Satz überlappender Originalfotos begrenzt die Probe die längste Kante auf 1.920 Pixel, vergleicht alle Bildpaare und protokolliert die registrierten Dateinamen und die Prüfsummen der Originale. Die Größengrenze hält die Verarbeitung auf dem 8-GB-Host klein. Für einen späteren Textur-Export stehen weiterhin die Originale zur Verfügung.

```bash
python tools/dayz_terrain/photoreal/probe_drone_clip.py \
  /data/jagdschloss-originalfotos /data/jagdschloss-fotoprobe --still-photos
```

In Blender erhält ein geeignetes Gebäude eine vereinfachte Sichtgeometrie oder zusätzliche Texturen aus der ausgerichteten Aufnahme. Für die Lageprüfung aufbewahrte Kontrollpunkte müssen außerhalb der Ausrichtung liegen. Die vermessene Gebäudehülle sowie die getrennten DayZ-Modelldaten für Türen, Kollision, Gehflächen, Navigation und Loot bleiben maßgeblich. Verdeckte Unterseiten und Innenräume benötigen eigene Vorlagen. Der Kartenbau kann mit den amtlichen Quellen weiterlaufen, während einzelne sichtbare Gebäude mit Bildmaterial ergänzt werden.

Vor einer Übernahme in den Workshop wird pro Quelle geprüft, ob Änderungen, Weitergabe und die vom Workshop verlangten Rechte abgedeckt sind. Für jedes übernommene Asset bleiben die Quellenangabe, Lizenz und Änderungen nachvollziehbar. [Steam Subscriber Agreement, Abschnitt 6](https://store.steampowered.com/agreement/?l=english#6)

## Ergebnis am Jagdschloss Grunewald

Ein zusammenhängender Abschnitt von 148 Sekunden lieferte 37 Bilder. COLMAP registrierte alle 37 in einer Rekonstruktion und triangulierte 8.884 Punkte. Die mittlere Reprojektionsabweichung betrug 0,449 Pixel. Die Probe lief mit einem Speicherlimit von 800 MiB bis zum Ende. Die Punktwolke befindet sich im lokalen Kamerakoordinatensystem und zeigt unter anderem die Dächer sowie die zum Hof und zum See sichtbaren Teile. Für die spätere metrische Ausrichtung und Kontrolle stehen die amtlichen Dachpunkte des Gebäudes `DEBE06YYA00008Hb` und das zugehörige DGM1 bereit. [Messwerte](../../../Documentation~/Previews/Jagdschloss-Drohnenprobe.json) · [Zwei Ansichten der Punktwolke](../../../Documentation~/Previews/Jagdschloss-Drohnenprobe.webp) · [Amtliche Referenzpunkte](fixtures/jagdschloss-grunewald/README.md)

Zwei markante Firstenden ließen sich in mehreren Bildern lokalisieren. In jeweils einem bei der Triangulation ausgelassenen Bild lagen die berechneten Positionen 2,52 beziehungsweise 3,94 Pixel neben den manuellen Markierungen. Eine südliche Dachkante lag 13,37 Pixel daneben. Die amtliche Distanz von 17,689 m zwischen den beiden Firstenden R05 und R06 ergibt einen vorläufigen Maßstab. Damit ergeben sich für die zwei Strecken von diesen Punkten zur dritten, ausgelassenen Ecke R03 10,746 m und 22,754 m. Die amtlichen Strecken betragen 12,087 m und 23,265 m. Die Differenzen von 1,342 m und 0,511 m können aus der Bildzuordnung oder dem vereinfachten LoD2 stammen. Die Distanzprobe bestimmt weder Lage noch Rotation. Für die Ausrichtung und unabhängige Kontrolle brauchen wir weitere eindeutig identifizierbare Punkte. Die Punktwolke bleibt bis dahin eine visuelle Referenz außerhalb des DayZ-Builds. [Manuelle Bildpunkte und Messwerte](fixtures/jagdschloss-grunewald/control-track-probe.json)

Bildquelle **Superbass und Raimond Spekking / Wikimedia Commons** unter **CC BY-SA 4.0**. Die Darstellung ist aus der Aufnahme rekonstruiert und bearbeitet. [Quellvideo](https://commons.wikimedia.org/wiki/File:Jagdschloss_Grunewald_Full_HD.webm) · [Lizenz](https://creativecommons.org/licenses/by-sa/4.0/)

## Originalfotos aus derselben Befliegung

Die separate Probe mit zehn JPEG-Originalen ergab zwei unverbundene Teilmodelle. Vier Bilder registrierten sich gemeinsam mit 331 Punkten, drei weitere mit 201 Punkten. Die übrigen drei ließen sich in dieser Probe keiner Rekonstruktion zuordnen. Das größere Modell hat eine mittlere Reprojektionsabweichung von 0,744 Pixel. Wegen der unterschiedlichen Bildauflösung und Abdeckung ist der Pixelwert allein kein Vergleich der metrischen Genauigkeit mit der Videoprobe. Der Lauf benötigte in der Spitze 741,5 MiB. [Einzelquellen, Prüfsummen und Messwerte](fixtures/jagdschloss-grunewald/still-photos-probe.json)

## Fotos und Rundflug gemeinsam

Anhand erkannter Bildmerkmale wurden je Foto acht Videobilder für einen geometrischen Vergleich ausgewählt. 56 der 80 Paare hatten gültige Übereinstimmungen. Anschließend ließen sich alle 10 Fotos mit den 37 vorhandenen Videobildern in einer gemeinsamen Rekonstruktion von 10.264 Punkten verbinden. Pro Foto sind 63 bis 1.062 rekonstruierte Punkte auch in Videobildern sichtbar. Die ursprünglichen Kameraposen und optischen Parameter blieben fixiert. Der gemeinsame Abgleich optimierte die 3D-Punktpositionen. Die ursprüngliche Punktwolke bleibt separat archiviert. [Messwerte und Prüfsummen](fixtures/jagdschloss-grunewald/video-stills-hybrid-probe.json) · [Bildvergleich](../../../Documentation~/Previews/Jagdschloss-Drohnenabgleich.webp)

Die gemeinsame Punktwolke dient als Vorlage für sichtbare Oberflächen. Ihre Koordinaten haben noch keinen vermessenen Maßstab und keinen bestätigten Bezug zum Berliner Kartenraster. Vor dem Export stehen die metrische Ausrichtung, die Kontrolle an unabhängigen Messpunkten und der Aufbau einer vereinfachten Oberfläche mit Texturen aus.

## Bild-GPS als Startwert für die Ausrichtung

Die zehn Originalfotos enthalten DJI-Positionen. Für die erste Ausrichtung werden ihre horizontalen Koordinaten nach EPSG:25833 umgerechnet. Die DJI-Höhen gehen als relative Höhen mit unbekannter Null ein. Jeder der zehn Bildstandorte wird einmal beim Einpassen ausgelassen. Die Abweichung vom jeweiligen Bild-GPS beträgt dabei im quadratischen Mittel 1,45 m und höchstens 2,72 m. An den beiden eindeutigeren Dachpunkten R05 und R06 bleiben gegenüber den amtlichen Koordinaten horizontale Abweichungen von 3,69 m und 2,76 m. Diese Dachpunkte gehen nicht in die Kamerapassung ein. Die Bildpositionen helfen beim groben Einordnen der Bilder. Für eine maßhaltige Platzierung dienen weiterhin die amtlichen Punkte und eine getrennte Geometrieprüfung. [Kameraprobe](fixtures/jagdschloss-grunewald/camera-telemetry-check.json) · [Dachmerkmale und Bildfehler](fixtures/jagdschloss-grunewald/control-track-probe.json)

```bash
python tools/dayz_terrain/photoreal/check_drone_camera_positions.py \
  --originals /data/jagdschloss-originalfotos \
  --model /data/jagdschloss-foto-video-modell \
  --photos tools/dayz_terrain/photoreal/fixtures/jagdschloss-grunewald/still-photos-probe.json \
  --roof-tracks tools/dayz_terrain/photoreal/fixtures/jagdschloss-grunewald/control-track-probe.json \
  --output /data/dji-kameraprobe.json
```

Die Prüfung verwendet `exiv2`, NumPy, PyCOLMAP und pyproj. Stimmen die Prüfsummen der Originale mit der Quellenliste überein, liest sie die Bildpositionen aus den Dateien. Die optionalen Dachmerkmale müssen aus demselben lokalen Koordinatensystem stammen wie das ausgerichtete Modell. In dieser Probe blieben die Videokameras beim kombinierten Abgleich fixiert, wodurch beide lokalen Koordinatensysteme übereinstimmen.

## Texturprobe auf einer einzelnen Dachfläche

Eine der amtlich erfassten Dachflächen wurde mit zwei vorhandenen Schrägfotos abgeglichen. In einem dritten Kontrollfoto lagen die vorhergesagten Dachfenster 2,88 bis 4,07 Pixel neben ihren Bildmerkmalen. Am First waren es 11,08 Pixel. Die gemessenen Abweichungen zur amtlichen Dachkontur erreichten rund einen halben Meter. Die Probe bleibt als Vergleichsansicht erhalten. Für einen späteren Textur-Export eignen sich gut sichtbare Teilflächen mit eindeutig erkennbaren Bezugspunkten. [Dachprobe und Kontrollbild](fixtures/jagdschloss-grunewald/ROOF-PLANE-PILOT.md)

## Bildprobe an der Potsdamer Brücke

Sechs separat veröffentlichte Originalfotos zeigen Anfahrten auf Straßenniveau, die Ostseite vom Kanal aus und einen Blick unter der Brücke nach Westen. COLMAP prüfte sämtliche 15 Bildpaare. Nur zwei Paare lieferten geometrisch bestätigte Übereinstimmungen, 42 zwischen zwei Straßenansichten und 16 zwischen zwei Bootsansichten. Kein gemeinsames 3D-Modell ließ sich erzeugen. Das Foto unter der Brücke liefert eine zusätzliche Sichtreferenz. Die amtlich erfasste Brückengeometrie und die im Spiel wirksamen Gehflächen bleiben unverändert. [Prüfresultat mit Quellen, Lizenzen und Prüfsummen](fixtures/potsdamer-bruecke/photo-coverage-probe.json)

Für einen späteren Pass an dieser Brücke braucht jede Zielseite eine zusammenhängende Aufnahmeserie mit sich überlappenden Bildern aus wechselnden Positionen. Aufnahmen vom Ufer oder Wasser ergänzen Brückenkanten und Unterseiten. In Blender können die freigegebenen Ansichten mit den amtlichen Deck- und Widerlagerpunkten ausgerichtet werden. Ein Teil der Messpunkte bleibt für die Gegenprobe ausgespart. Erst danach lassen sich belegte Oberflächendetails als zusätzliche Sichtgeometrie oder Textur exportieren. [COLMAP · Aufnahme und Geometrie](https://colmap.github.io/tutorial) · [DayZ-Oberflächen](https://community.bohemia.net/wiki/DayZ:Surfaces)
