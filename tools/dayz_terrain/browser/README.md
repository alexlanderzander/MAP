# Berliner Stadtkacheln für den Browser

Der Export deckt die amtliche LoD2-Karte im 49,152 km breiten Geländerahmen ab. Aus dem Grundriss und der Höhe jedes Gebäudes entsteht ein gedrehtes Volumen für die Nähe. Auf größere Entfernung fasst die zweite Stufe kleine Gebäude in 32-m-Zellen zusammen. Die Geometrie in der Stadtansicht vereinfacht Dachformen, Fassaden und Innenhöfe. Für Hackescher Markt lässt sich stattdessen der detaillierte Pilot-GLB einsetzen. [LoD2-Daten und Export](../../../Documentation~/LOD2_BERLIN.md)

## Browserpaket erzeugen

Verwendet werden die offiziellen CityGML-ZIPs, der geprüfte LoD2-Katalog und ein vorhandener DayZ-Geländeexport. Das Programm benötigt Python 3 mit GDAL, lxml, NumPy und Pillow. Im Cloud-Workspace sind die Pakete unter `/usr/bin/python3` verfügbar.

```bash
/usr/bin/python3 tools/dayz_terrain/browser/build_city.py \
  --manifest GeneratedBerlin/LoD2-Berlin/manifest.json \
  --citygml RawData/LoD2 \
  --terrain GeneratedBerlin/DayZ-PBF \
  --pilot /workspace/library-files/HackescherMarkt-LoD2.glb \
  --out GeneratedBerlin/BrowserCity
```

Der Export vom 2. Dezember 2026 verarbeitet 925 Quellkacheln und liefert 924 belegte Kacheln mit 641.315 Nah- und 290.536 Fernvolumen. 498 sehr schmale oder entartete Quellgeometrien wurden übersprungen. Die Gebäudedaten belegen rund 10,6 MB. Das gesamte Paket einschließlich Höhen und Oberflächenfarben belegt rund 11,5 MB. Die Browserdateien bündeln je nach Lage bis zu 16 Kacheln in einer gzip-Datei.

Die Eingabedaten bleiben georeferenziert. Der lokale Nullpunkt liegt auf E 391500, N 5820500 in ETRS89 / UTM Zone 33N. X weist nach Osten, Z nach Süden und Y nach oben. Der optionale Pilot definiert die exakten Höhen am 1-km-Rand seiner Geländefläche. [Berlin-Terrain](../../../Documentation~/DAYZ_BERLIN.md)

## Streamer einbinden

```js
import { createCityStreamer } from './city-stream.mjs';

const city = await createCityStreamer({
  THREE, scene, manifestURL: './assets/berlin-city/manifest.json',
  excludeTiles: ['LoD2_391_5820'],
  excludeTerrain: [-500, -500, 500, 500],
});

city.update(camera);                      // Pro Frame aufrufen
city.prefetch(-6700, 4900);                // Gebäudedaten am Reiseziel anfordern
if (city.readyAt(-6700, 4900)) {
  const y = city.groundHeight(-6700, 4900);
  const blocked = city.collides(-6700, 4900, 0.3);
}
```

`update()` wählt beim Laufen die nahen Gebäudedaten für Kollisionen aus und schränkt die übrigen Kacheln anhand des Sichtfelds ein. Nach einem Ortswechsel entfernt der Streamer Instanzen außerhalb des Ausschnitts. Die Standardgrenzen sind 96 residente Kacheln, 65.000 Gebäudeinstanzen, vier gleichzeitige Anfragen und 12 MiB entpackte Kacheldaten. `metrics()` enthält gemessene Nutzdatenbytes, die letzte Ladezeit, sichtbare und residente Kacheln sowie die Belegung der Instanzmatrizen. Die übergeordnete Laufzeit misst die Bildrate. `dispose()` beendet laufende Anforderungen und gibt die Three.js-Ressourcen frei.

```bash
node --test tools/dayz_terrain/browser/city-stream.test.mjs
```

Gebäude aus den amtlichen 3D-Gebäudemodellen LoD2 des Geoportals Berlin unter dl-de/zero-2-0. Gelände © GeoBasis-DE/LGB unter dl-de/by-2-0, modifiziert, und © Geoportal Berlin unter dl-de/zero-2-0. Oberflächenfarben aus OpenStreetMap unter ODbL 1.0. [Geoportal Berlin](https://daten.berlin.de/) · [Datenlizenz Deutschland – Zero](https://www.govdata.de/dl-de/zero-2-0) · [OpenStreetMap](https://www.openstreetmap.org/copyright)
