# Statischer Wannsee-Test im Berlin-WRP

Der Prüfbau enthält eine einzelne statische Platzierung von DayZs `dz\water\ponds\lake_50x50.p3d` bei X 7776, Z 14196 und Wasserspiegel 29,410 m. Alle 25 nativen Höhenstützpunkte im 52 m breiten Modell liegen bei 22,910 m. Die erwartete Wassertiefe am Mittelpunkt beträgt damit 6,50 m. Die Vorlage ist der korrigierte Berliner 1WZD-Bau mit 288.496 Platzierungen. Bohemias Utes-Beispiel enthält ein statisch platziertes Teichmodell und belegt das native Platzierungsformat. [Bohemias Utes-Welt](https://github.com/BohemiaInteractive/DayZ-Samples/blob/da5e5437c9502620d9853fb6eed14701135ab2ea/Test_Terrain/world/utes.wrp)

```bash
rustc --edition 2021 -C opt-level=1 \
  tools/dayz_terrain/native_water/append_static_pond.rs -o /tmp/append_static_pond
/tmp/append_static_pond /path/to/corrected/berlinfull.wrp \
  /path/to/extracted/stock/lake_50x50.p3d /path/to/new/berlinfull.wrp
```

Der Helfer prüft das ODOL und den bereits korrigierten Seegrund. Er fügt einen 89-Byte-Datensatz vor dem bisherigen Endmarker ein und liest danach den gesamten Kandidaten gegen die Vorlage zurück. Die Originaldaten stimmen bytegenau überein. Das Stock-Modell bleibt in DayZ installiert und wird aus dem WRP referenziert. Für Binarize muss das Addon `DZ_Water` als Abhängigkeit deklarieren.

Teste in einer separaten Mission mit gleicher Höhe und ohne dynamische Wasserplatzierungen. Vergleiche den korrigierten Kontrollbau mit dem Kandidaten bei unveränderter Mission. Der Kandidat muss am Mittelpunkt und je 23,4 m davon entfernt auf beiden Achsen Wasser melden. Je 28,6 m entfernt muss dieser isolierte Test trocken bleiben. Prüfe Wasserhöhe und Tiefe mit höchstens 0,15 m Abweichung vom Soll. Ein Windows-Beitritt mit geprüftem Paket muss die sichtbare Oberfläche sowie Betreten, Schwimmen und Verlassen bestätigen. Die Kantenkontrollen beziehen sich auf das einzelne Modell im Prüfbau.
