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
