# Kaiser-Friedrich-Straße am Bahnhof Charlottenburg

Für die Kachel `LoD2_384_5818` liegen am Bahnhof zwei übereinanderliegende Ebenen vor. Der amtliche LoD2-Brückenkörper `DEBEATKB100008MB` hat eine vermessene Oberseite bei 39,795 m NHN und eine Unterseite bei 38,795 m NHN. Die absolute Höhe bezieht sich auf DHHN2016. Die Lage bezieht sich auf ETRS89 / UTM 33N (EPSG:25833). Der geschlossene Körper besteht aus 36 Quellflächen. Er überdeckt in der Aufsicht 70,150 von 71,681 Metern der zugeordneten Straßenachse. [Messwerte und Quelldaten](proofs/berlin-5818-wall-and-road-elevation-evidence.json)

Die beiden erfassten Asphaltflächen `cm_fahrbahn.17137` und `cm_fahrbahn.19933` gehören zum Straßenelement `39530028_39530027.01` der Kaiser-Friedrich-Straße. Sie enthalten XY-Umrisse. Die amtliche Detailnetzangabe `verkehrsebene=0` liefert keine absolute Höhe. Die separat erfasste ALKIS-Projektion `DEBE04YY50002dQE` bezeichnet eine Brücke. Sie überlappt den LoD2-Brückenkörper auf 2.584,943 m² und hat eigene Grenzen sowie eine eigene Kennung. Der ALKIS-Grundriss `DEBE04YY50002dLW` für einen Tunnel oder eine Unterführung deckt keine der beiden Konfliktflächen ab. [Straßenbefahrung und Datenfelder](https://gdi.berlin.de/data/strassenbefahrung/docs/Datenformatbeschreibung_Stra%C3%9Fenbefahrung_2014.pdf)

| Vermessene Mauer | Überschneidung mit Fahrbahn in der Aufsicht | Davon durch die gemessene Brückenplatte abgedeckt | Befund |
| --- | ---: | ---: | --- |
| `DEBEATKB100008S5` | 8,917 m² | 0 m² | Die Mauer liegt 0,295 m außerhalb der vermessenen Platte. Die Fahrbahnhöhe über der Mauer bleibt offen. |
| `DEBEATKB100008SM` | 8,991 m² | 6,088 m² | Im belegten Bereich liegen zwischen Maueroberkante und Brückenunterseite 2,079 m. Weitere 2,903 m² liegen außerhalb der Platte. |

An allen 21 Rasterpunkten im Schnitt der Mauer- und Fahrbahngrundrisse liegt die oberste sichtbare Fläche über der jeweiligen Mauer. Das digitale Geländemodell liegt dort bei 33,85 bis 34,02 m NHN. Das bildbasierte Oberflächenmodell liefert bei S5 38,68 bis 42,11 m und bei SM 37,73 bis 39,17 m. Das stützt die Trennung der Ebenen. Die Rasterwerte können außerdem Vegetation, Fahrzeuge und andere oberirdische Objekte enthalten. Eine durchgehende Fahrbahnhöhe lässt sich daraus nicht ableiten. [Berliner bDOM](https://www.berlin.de/sen/stadt/stadtdaten/geoinformation/landesvermessung/geotopographie-atkis/bdom-digitales-bildbasiertes-oberflaechenmodell/) · [DGM1-Spezifikation](https://gdi.berlin.de/data/dgm1/docs/dgm1.pdf)

Das Berliner Landesdenkmalamt beschreibt die Kaiser-Friedrich-Straße an den Gleisen als Unterführung. Die obere und untere Fläche der vermessenen Platte belegen den Brückenkörper. Die Projektion der Straßenumrisse auf die obere Fläche dient der Geometrieprüfung. Die exakte Fahrbahnhöhe unter der Platte und in den offenen Mauerbereichen bleibt zu prüfen. Beide Mauern bleiben zurückgestellt. [Bahnhof Charlottenburg im Denkmalverzeichnis](https://denkmaldatenbank.berlin.de/daobj.php?obj_dok_nr=09096451) · [Prüfung der bisherigen Welt](BERLIN-384-5818-WALL-PLACEMENT.md)

## Geometrie der vermessenen Platte

Der exportierbare Quellentwurf enthält 98 sichtbare Flächen und 32 geschlossene konvexe Kollisionskörper. Beide Darstellungen ergeben dasselbe Volumen von 4.104,168 m³. Der Schnitt der zwei offiziellen Fahrbahnpolygone mit der vermessenen Oberseite liefert 21 Testdreiecke mit 1.287,648 m². Sie belegen den exakten Kontakt auf der oberen Kollisionsgrenze. Der Test weist dieselben Dreiecke bei einer Verschiebung um einen Millimeter in den Kollisionskörper ab. Das graue Material der Platte ist ein Platzhalter. [Geometrie](../native_bridge/fixtures/charlottenburg_kaiser_friedrich/geometry.json) · [Unabhängige Flächen- und Volumenprüfung](../native_bridge/fixtures/charlottenburg_kaiser_friedrich/source-proof.json) · [Koordinatenprüfung in Float32](../native_bridge/fixtures/charlottenburg_kaiser_friedrich/float32-check.json)

Das editierbare P3D übernimmt die Platte mit allen 32 Kollisionskörpern und ohne Roadway. Der Rücklesetest vergleicht Punkte, Flächen und Zuordnungen in den sichtbaren und physischen Ebenen. Zwei Exporte ergaben identische Modellbytes. Auch der bestehende Wannsee-Export blieb bytegleich. Die Platte ist für den späteren nativen Export vorbereitet. [MLOD-Prüfbeleg](../native_bridge/fixtures/charlottenburg_kaiser_friedrich/structure-mlod-proof.json)

```bash
export_bridge_mlod --structure-only \
  tools/dayz_terrain/native_bridge/fixtures/charlottenburg_kaiser_friedrich/geometry.json \
  /data/charlottenburg-structure
```

Für die Wiederholung erwartet `prepare_charlottenburg_deck_source.py` das amtliche LoD2-Archiv, den begrenzten WFS-Abruf der Fahrbahnen, die geprüfte Mauergeometrie und ein neues Ausgabeverzeichnis. Die Eingaben müssen mit den drei Prüfsummen in `source-proof.json` übereinstimmen. Das Werkzeug verwendet Shapely mit GEOS-Unterstützung für eine beschränkte Delaunay-Triangulierung und das lokale Modul `citygml` aus `dayz_assets`. [Vorbereitung](../native_bridge/prepare_charlottenburg_deck_source.py)
