# Tiefenangaben für Spree und Landwehrkanal

Die elektronischen Schifffahrtskarten der WSV vom 1. September 2025
kennzeichnen beide Wasserflächen als unterhaltene Tiefenbereiche.
Die Spree am Monbijoupark liegt im Kartenbereich **0–2,00 m**, der
Landwehrkanal an der Potsdamer Brücke im Kartenbereich **0–1,40 m**.
Geprüft sind die Zellen `1W7SO010.000` und `1W7LWK01.000` bis auf die
einzelnen Kartenobjekte und ihre Überdeckung mit den Wasserflächen.
[ELWIS · Spree-Oder-Wasserstraße](https://www.elwis.de/DE/dynamisch/IENC/Download?file=WW96_2025-09-01_1_129)
· [ELWIS · Landwehrkanal](https://www.elwis.de/DE/dynamisch/IENC/Download?file=WW103_2025-09-01_1_10)

Beide Zellen verwenden einen lokalen Niedrigwasserbezug. Die ausgewerteten
Querprofillinien enthalten Flusskilometer ohne Höhenwerte. Lotpunkte,
Tiefenlinien und eigene Tiefenbezugspolygone fehlen in beiden Zellen.
Der veröffentlichte Tiefenatlas führt für diese beiden Abschnitte keinen
Band. Die Werte der Abladetiefe in der BinSchStrO geben die zulässige
Eintauchtiefe von Fahrzeugen für diese Strecken an.
[IENC-Definitionen](https://ris.cesni.eu/docs/File/468/inland_enc_encoding_guide_edition_2_3_6.pdf#page=128)
· [Tiefenatlas](https://www.elwis.de/DE/Service/Tiefenatlas-BWaStr/Tiefenatlas-BWaStr-node)
· [Binnenwasserstraßen-Ordnung § 21.02](https://www.gesetze-im-internet.de/binschstro_2012/__21_02.html)
· [Prüfbeleg mit Quellen und Prüfsummen](../native_build/proofs/berlin-monbijou-and-potsdamer-ienc-bed-evidence.json)

Für **eine Kachel am Monbijoupark** berechnet der Offline-Prototyp ein
Modellbett mit 2 m Entwurfstiefe unter dem bisherigen Wasserspiegel
von 30,791 m NHN. Die Kartentrasse verankert den 9 m breiten Modellkern.
Die Tiefe geht bis zum amtlichen Ufergrundriss aus dem Wasserquellmesh
auf null zurück. Alle 18 Dreiecke ergeben exakt denselben Umriss wie
die Wasserfläche. Die modellierte Sohle ergäbe auf 880,88 m² mindestens
1,50 m Wassertiefe. Das bestehende Havel-25-Gelände erreicht in dieser
Kachel nirgends diese Tiefe. Für einen Spieltest müsste das Gelände
zuerst innerhalb der Wassergrenze geöffnet und das neue Bett eingebaut
werden. Der separate Wannsee-Test bleibt die erste Windows-Abnahme.
[Modellbett mit Quellenvermerk](../../../DataSources/monbijou-interpolated-bed-fixture.json)
· [Abgleich des vorhandenen Geländes](../native_build/proofs/berlin-havel25-river-terrain-coverage.json)

Der erneute Export benötigt Python mit Shapely, pyproj und Pyogrio mit
GDAL-S57-Unterstützung.

```bash
python3 tools/dayz_terrain/native_water/design_monbijou_bed.py \
  --surface-manifest "$spree_source/surface-manifest.json" \
  --enc-cell "$extracted_chart/1W7SO010.000" \
  --out "$new_model_bed"
```

Datenquelle Wasserstraßen- und Schifffahrtsverwaltung des Bundes, IENC
vom 1. September 2025. Geometrie wurde projiziert und als Referenz für
einen interpolierten DayZ-Entwurf verwendet. [GeoNutzV](https://www.gesetze-im-internet.de/geonutzv/BJNR054700013.html)

## Einpassung in das bestehende Havel-25-Gelände

Der lokale Abgleich liest 280 Byte aus der zuvor geprüften WRP, davon 64
Höhenwerte. Die Modellsohle wird mit den tatsächlich im 12‑Meter‑Raster
gebildeten Geländedreiecken geschnitten. Jeder Geländepunkt, dessen
Dreiecke über die Modellfläche hinausreichen, muss bei einem schonenden
Rasterschnitt unverändert bleiben. Eine affine Dreiecksfläche, die auf
einem flächigen Teil unverändert bleiben muss, bleibt auf dem ganzen
Dreieck unverändert.

| Geprüfter Rasterschnitt | Geänderte Höhenpunkte | Betroffene kartierte Trockenfläche | Modellfläche ab 1,50 m Tiefe mit höchstens 1 cm Geländeüberstand |
|---|---:|---:|---:|
| Unverändertes Gelände | 0 | 0 m² | 0 m² |
| Alle Punkte auf der Modellfläche absenken | 17 | 762,28 m² | 38,03 m² |
| Nur Punkte mit vollständigem Dreiecksbereich im Modellbett absenken | 4 | 0 m² | 1,88 m² |
| Dieselben vier Punkte bis zur Entwurfsgrenze von 2 m absenken | 4 | 0 m² | 91,41 m² |

Die letzte Zeile ist eine Obergrenze für den frei werdenden Teil des
Modellbetts bei unverändertem Gelände außerhalb der Kachel und maximal
2 m Entwurfstiefe. Das Quellmodell enthält insgesamt 880,88 m² mit
mindestens 1,50 m Tiefe. Am gesamten 39,66 m langen Anschluss an das
benachbarte kartierte Wasser liegt das bestehende Gelände **0,23 bis
1,89 m über** der neuen Sohle.

Ein späterer lokaler Geländeausschnitt müsste 22 Rasterzellen ersetzen.
Darin liegen 666,72 m² kartierte Trockenfläche, deren vorhandene
Dreiecke wiederherzustellen wären, und 432 m² jenseits des
Wasserausschnitts, deren Uferzuordnung zunächst geklärt werden muss.
Für einen durchgehenden Übergang muss das entworfene Bett über die
Kachelgrenze fortgesetzt oder an der Naht an das existente Profil
angeschlossen werden. Der Offline-Abgleich ändert die Weltdatei nicht.
[Raster- und Nahtprüfung](../native_build/proofs/berlin-monbijou-native-grid-feasibility.json)

```bash
python3 tools/dayz_terrain/native_water/audit_monbijou_grid.py \
  --terrain "$havel25_editable_wrp" \
  --bed DataSources/monbijou-interpolated-bed-fixture.json \
  --manifest "$spree_source/surface-manifest.json" \
  --out "$new_report"
```
