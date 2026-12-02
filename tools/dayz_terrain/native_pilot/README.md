# LoD2-Gebäude gemeinsam mit den Vanilla-Platzierungen importieren

Die optionale Variante ergänzt das Berlin-Terrain um zwölf feste Außenhüllen aus dem amtlichen LoD2-Modell. Der Export lässt die ursprünglichen Terrain-Dateien bestehen und schreibt vollständige alternative Objektlisten. Er gleicht Position und Höhe der P3D-Modelle mit den CityGML-Ursprüngen ab. Die möglichen Überschneidungen verwendet er zum Aussortieren von Standardobjekten. [P3D-Quellen und Datenlizenzen](../dayz_assets/README.md)

1. Verwende beim Vorbereiten des Projektlaufwerks zusätzlich `--pilot`. Das Skript legt die Modelle unter `P:\riffy\berlinfull\models\pilot` ab. [Windows-Build](../native_build/README.md)
2. Lege in Terrain Builder für jedes Modell ein Template mit dem Namen aus `template-names.csv` an. Importiere die beiden Listen im Unterordner `pilot` und zusätzlich `terrain-builder-pilot.txt`. Wähle **Absolute** im Importdialog. [Terrain Builder · Importhöhen](https://community.bistudio.com/wiki/Arma_3:Common_Terrain_Creation_Problems)
3. Vergleiche die Überlagerungen und Fundamente in Buldozer. `removed-objects.csv` nennt die betroffenen Zeilen der ursprünglichen Listen. `foundationReview` im Manifest enthält die Differenz zwischen der Unterkante der Kollisionsflächen und dem interpolierten DGM. Negative Werte zeigen, dass das Modell im Raster in den Boden reicht.

Der Abgleich nutzt die exakten Kollisionsflächen der Pilotmodelle und geschätzte Umkreise für Standardobjekte. Im mitgelieferten Stand bleiben 129 115 der 129 132 Standardgebäude und alle 159 352 Bäume. Vanilla-Gebäude bleiben die Quelle für Gebäude-Loot. Die visuellen Übergänge und die Geometrie in der Engine werden beim Offline-Start geprüft.

## Export reproduzieren

```bash
/usr/bin/python3 tools/dayz_terrain/native_pilot/assemble.py \
  --terrain GeneratedBerlin/DayZ-PBF \
  --geometry GeneratedBerlin/DayZ-Assets/geometry.json \
  --models GeneratedBerlin/DayZ-Assets/pilot \
  --out GeneratedBerlin/DayZ-Native/Pilot
```

Diese Variante verwendet den Terrain-Export sowie die Geometrie- und P3D-Exporte aus dem Gebäudeworkflow. Python benötigt GDAL/OGR mit GEOS und NumPy. [Gebäude-Export](../dayz_assets/README.md)
