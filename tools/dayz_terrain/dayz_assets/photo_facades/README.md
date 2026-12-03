# Haus Huth am Fontaneplatz

Das editierbare Vorschauobjekt `asset/haus-huth.obj` übernimmt Dach und Außenwände aus Berlins amtlichem LoD2-Modell `DEBE01YYK0002LW7`. Der DayZ-Anker lautet X 21705,095 / Y 34,624 / Z 22820,355. Die Geometrie im OBJ verwendet lokale Meter in Ost, Nord und Höhe. Das Material `haus-huth.mtl` und das zugehörige JPEG müssen im selben Ordner bleiben. [Denkmaldatenbank Berlin](https://denkmaldatenbank.berlin.de/daobj.php?obj_dok_nr=09050278)

Geometriedaten stammen aus den 3D-Gebäudemodellen LoD2 des Geoportals Berlin. [Datenlizenz Deutschland – Zero – Version 2.0](https://www.govdata.de/dl-de/zero-2-0)

Das Foto bildet den oberen Abschnitt der Rückfassade zum Fontaneplatz ab. Für die Textur wurde der Ausschnitt anhand von vier Bildpunkten perspektivisch entzerrt. Sie liegt auf einer separat editierbaren Fläche vor der gemessenen Außenwand. Die Wand ist 21,675 m breit und die Traufe liegt 22,942 m über dem Modellanker. Die Unterkante des Fotostreifens bei 15,5 m ist anhand der Aufnahme geschätzt. Der Ausschnitt konzentriert sich auf Fenster und Mauerwerk oberhalb der Reliefs. Die Vorschau enthält keine Spielfassung und deckt die übrigen Fassaden mit Platzhaltermaterial ab.

## Bildnachweis

- **In der Textur verwendet.** *Berlin-Tiergarten - Haus Huth, Linkstraße.jpg*, Andreas Steinhoff, 7. Juni 2006. Die Freigabe auf der Dateiseite gestattet Bearbeitung, kommerzielle Nutzung und Weitergabe mit Namensnennung. In dieser Vorschau wurde nur die obere Fassade ausgeschnitten und perspektivisch entzerrt. [Original und Freigabe](https://commons.wikimedia.org/wiki/File:Berlin-Tiergarten_-_Haus_Huth,_Linkstra%C3%9Fe.jpg)
- **Fotoreferenz der Straßenfront.** *Berlin - Weinhaus Huth.jpg*, Fred Romero, 18. August 2016, CC BY 2.0. Das lokale Original bleibt unverändert. [Original und Freigabe](https://commons.wikimedia.org/wiki/File:Berlin_-_Weinhaus_Huth.jpg)
- **Fotoreferenz der Straßenfront.** *Berlin-alte-potsdamer-straße-5-haus-huth.JPG*, Roland.h.bueb, 2. August 2014, CC BY 3.0. Das lokale Original bleibt unverändert. [Original und Freigabe](https://commons.wikimedia.org/wiki/File:Berlin-alte-potsdamer-stra%C3%9Fe-5-haus-huth.JPG)

`asset/proof.json` hält Anker, Bildpunkte, Quelle und Prüfsummen fest. `build_haus_huth_preview.py` erzeugt OBJ, Material und Textur erneut aus der unveränderten Aufnahme und der LoD2-Kachel.

## Vorschau neu erzeugen

Lade die Originalaufnahme von Andreas Steinhoff über die verlinkte Dateiseite. Verwende `geometry.json` aus dem vorhandenen LoD2-Export für `LoD2_389_5818`. Das Skript benötigt Python 3.11 oder neuer und ImageMagick mit dem Befehl `magick`.

```bash
python3 tools/dayz_terrain/dayz_assets/photo_facades/build_haus_huth_preview.py \
  "$GEOMETRY/LoD2_389_5818/geometry.json" "$ORIGINAL_PHOTO" "$NEW_ASSET_DIRECTORY"
```

## Modelliertes Fenster im DayZ-Quellmodell

Die LoD2-Wand bleibt der Maßbezug für die Fontaneplatz-Seite. Die lichte Öffnung des oberen Fensters ist anhand des Fotos auf 0,96 × 2,25 m geschätzt. `prepare_haus_huth_window.py` schneidet die Außenwand an dieser Stelle auf, erzeugt Laibung und einen dreidimensionalen Rahmen und passt den Kollisionskörper in der 46 cm tiefen Nische an. Der Kollisionsbeleg enthält freie Punkte in der Nische und weiterhin solide Punkte unterhalb, oberhalb und hinter dem Ausschnitt. Die restliche Außenhülle und der begehbare Eingangsraum bleiben erhalten. Die Nische reicht bis zur vorhandenen Kollision hinter dem Fenster. Für dieses Obergeschoss enthält das Prüfmodell keinen begehbaren Raum.

```bash
python3 tools/dayz_terrain/dayz_assets/photo_facades/prepare_haus_huth_window.py \
  "$GEOMETRY/LoD2_389_5818/geometry.json" "$ASSET_DIRECTORY/proof.json" "$WINDOW_SOURCE"
berlin-city-mlod export "$WINDOW_SOURCE/geometry.json" "$EDITABLE_MODELS"
```

Der Fensterschnitt benötigt zusätzlich Shapely mit `constrained_delaunay_triangles`. Verwende dasselbe `geometry.json` für die Fotovorschau und das Fenster. Der Havel-26-Quelltest bestätigte die bearbeitete Geometrie in den sichtbaren, Geometry-, View- und Fire-LODs. Der vorhandene Roadway und die Position, Klasse und Innenraumparameter des Hauses blieben unverändert. Der native ODOL-Bau und der Spieltest stehen aus.
