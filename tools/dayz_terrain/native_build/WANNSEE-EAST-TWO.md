# Berlin-Wannsee – zwei östliche Gebäudekacheln

Der isolierte Eingabeordner enthält `LoD2_379_5809` mit 814 Modellen und `LoD2_380_5809` mit 1.058 Modellen. In den beiden Kacheln sind 19 geprüfte Erdgeschoss-Erweiterungen enthalten. Alle 1.876 Eingabedateien wurden erneut mit SHA-256 gelesen. Die 1.872 MLOD-Dateien sind bytegleich mit den entsprechenden Eingaben des vollständigen Sechs-Kachel-Baus. Die beiden Quellen und der Compilerordner besitzen separate Dateikopien mittels Btrfs-Reflink.

## Bauen und prüfen

Unter `$EAST` liegt dieser Ordner. Der Prüfmodus kontrolliert die versiegelten Eingaben und Werkzeuge. Der getrennte Startmodus verwendet den vorhandenen Projektprüfer `verify_city_odol`, `dayzmake` und den öffentlichen Testschlüssel des bisherigen Berlin-Baus.

```bash
"$EAST/compile-and-sign.sh" --check "$EAST"
"$EAST/compile-and-sign.sh" --compile-sign "$EAST"
```

Nach erfolgreicher Geometrie-, Archiv- und Signaturprüfung liegen zwei PBO-Dateien samt Signaturen in `native-signed-shards/verified/`. Der Städteindex liegt in `native-signed-shards/shard/city-model-index.json` und der Paketnachweis in `native-signed-shards/proof.json`. Der Abschlussmarker `native-complete.json` folgt erst auf die Prüfung aller 1.874 PBO-Inhalte, darunter die zwei binären Konfigurationen. Der native Start wurde bei der Vorbereitung nicht ausgeführt.

## Einmalige Einbindung der West-Kacheln

`$FALLBACK` ist der getrennte Sechs-Kachel-Bau. `$WEST` ist der bereits kompilierte West-Bau mit den Kacheln 374 bis 378. Sobald sein signierter Nachweis vorliegt, überprüft die folgende Anweisung die fünf Archive und den nativen Kollisionsnachweis. Sie verlangt für die vier gemeinsamen Kacheln dieselben 2.577 MLOD-Hashes, Pfade, Klassen und amtlichen IDs in der vollständigen Sechs-Kachel-Quelle. Danach können die fünf West-Kacheln zusammen mit den zwei disjunkten Ost-Kacheln eingebunden werden. Damit wird jede Kachel einmal eingebunden. Die Signierung des Ost-Baus und der spätere WRP-Plan für alle sieben Kacheln sind eigenständige Schritte.

```bash
native="$EAST/MAP/tools/dayz_terrain/native_build"
python3 "$native/verify_wannsee_west_reuse.py" \
  "$EAST" "$FALLBACK" "$WEST" "$EAST/west-signed-handoff.json"
```
