# Amtliche Berliner Gebäude in Blender

BlenderGIS bietet eine Ortssuche im Kartenfenster. Blosm kann ein gewähltes Gebiet mit 3D-Daten aus mehreren Quellen importieren. Für die Weiterverwendung im Spiel exportiert dieses Projekt die offenen CityGML-Gebäude der Stadt Berlin. LoD2 beschreibt die äußere Gebäudehülle mit Katastergrundrissen, Gebäudehöhen und generalisierten Dachformen. [BlenderGIS](https://github.com/domlysz/BlenderGIS/wiki/Quick-start) · [Blosm](https://github.com/vvoovv/blosm) · [Berlin Open Data](https://daten.berlin.de/datensaetze/3d-gebaudemodelle-im-level-of-detail-2-lod-2-3c7c49af)

Die Google-3D-Kacheln aus Blosm unterliegen den Bedingungen der Google Maps Platform. Google schränkt den Export zur Nutzung außerhalb seiner Dienste ein. Das separate fototexturierte Berlin-3D-Mesh von 2025 hat eigene Bedingungen im Downloadportal. [Google Map Tiles API](https://developers.google.com/maps/documentation/tile/policies) · [Berlin 3D Downloadportal](https://download-berlin3d.virtualcitymap.de/)

## Ort in Blender auswählen

1. Entpacke das Kachelpaket samt `manifest.json`. Unter **Edit → Preferences → Add-ons → Install from Disk** kannst du `tools/dayz_terrain/import_berlin_lod2.py` aus diesem Repository installieren und aktivieren.
2. Öffne eine leere Szene oder die georeferenzierte Berlin-Geländedatei. Suche über **F3** nach **Berlin LoD2 Buildings** und öffne `manifest.json`.
3. Im Feld **Ort** kannst du `Hackescher Markt`, eine Kachel-ID wie `LoD2_391_5820` oder `Berlin` auswählen. Zum Modellieren kannst du einzelne Kacheln in derselben Szene nachladen. Der Import richtet sie am vorhandenen EPSG:25833-Ursprung aus.

Die Stadt besteht aus 1-km-Kacheln. Für eine Bearbeitung in Blender reichen oft die Kacheln rund um das Arbeitsgebiet. Eine Runtime kann über das Manifest die sichtbaren Kacheln einzeln nachladen.

## Export reproduzieren

Benötigt werden Python 3.11+, NumPy und Mapbox Earcut. Der Export lädt die CityGML-ZIPs aus dem amtlichen ATOM-Index und hält sie in `RawData/LoD2` für Wiederholungen vor.

```bash
python3 -m pip install numpy "mapbox-earcut>=2,<3"

python3 tools/dayz_terrain/lod2.py --place "Hackescher Markt" \
  --out GeneratedBerlin/LoD2-HackescherMarkt

python3 tools/dayz_terrain/lod2.py --place Berlin \
  --out GeneratedBerlin/LoD2-Berlin
```

Jede GLB-Kachel bündelt Wände, Dächer und Gebäudeböden mit getrennten Materialien. Dach- und Bodenpolygone mit Innenhöfen werden mit ihren Aussparungen trianguliert. Die Flächen liegen lokal um den Kachelmittelpunkt. Der Index enthält Grenzen, Weltursprung und Anzahl der Gebäude und enthält eine Meldung zu jeder fehlgeschlagenen Kachel.

## Koordinaten und Spiel-Export

Die Koordinaten bleiben in Metern. Die horizontale Projektion ist EPSG:25833 und die Höhe bleibt im Bezugssystem DHHN2016. Eine GLB-Kachel hat X nach Osten, Y nach oben und Z nach Süden. Blender importiert sie mit Z nach oben und Y nach Norden.

- **Eigene Runtime und Browser.** Pro Kachel den Ursprung aus dem Manifest abzüglich des Weltursprungs anwenden. Die Richtung der glTF-Z-Achse beim Versatz berücksichtigen. Für die erste Szene gibt es den Hackeschen Markt mit Gelände und Gebäuden zusammen als GLB.
- **DayZ.** Das Grundgelände und die Mission liegen bereits in demselben Koordinatenrahmen. Für den nativen Stadtumbau müssen Gebäudemodelle als einzelne P3D-Assets mit passenden Geometry-, View- und Fire-LODs aufgebaut werden. Danach kommen sie als Terrain-Builder-Platzierungen in das WRP. Die Kollisionsformen und Loot-Proxys benötigen einen Test in DayZDiag. [DayZ-Terrain-Build](DAYZ_BERLIN.md) · [DayZ Tools](https://store.steampowered.com/app/830640/DayZ_Tools/)

Die Berliner Gebäudedaten stehen unter Datenlizenz Deutschland – Zero – Version 2.0. Der Export bewahrt den Datenquellenhinweis in Manifest und GLB. [Amtlicher ATOM-Index](https://gdi.berlin.de/data/a_lod2/atom/0.atom) · [Lizenz](https://www.govdata.de/dl-de/zero-2-0)
