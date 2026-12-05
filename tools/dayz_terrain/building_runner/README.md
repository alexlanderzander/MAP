# Ein Berliner Gebäude im GitHub-Runner erzeugen

Der Workflow **DayZ building pilot** erzeugt Haus Huth auf einem GitHub-gehosteten Ubuntu-CPU-Runner. Der Versuch verwendet amtliche LoD2-Geometrie, eine bereits mit der Rückfassade registrierte Aufnahme und ein kleines lernendes Texturmodell. Die geometrischen Außenmaße und der Anker sind feste Eingabedaten. Die Innenraumgeometrie am Eingang ist eine spielbare Annäherung mit dateibasierten Prüfungen.

## Eingaben und Ergebnisse

| Bestandteil | Herkunft oder Prüfung |
| --- | --- |
| Haus Huth, DEBE01YYK0002LW7 | Einzelner Auszug aus der amtlichen Kachel LoD2_389_5818, Geoportal Berlin, DL-DE-Zero 2.0. Archivadresse und SHA-256 stehen in der mitgelieferten Geometriedatei. |
| Texturausschnitt | Oberer Teil der Rückseite zum Fontaneplatz, aufgenommen von Andreas Steinhoff am 7. Juni 2006. Der perspektivisch entzerrte Ausschnitt, Registrierung, Freigabe und Prüfsummen sind unter `data/` enthalten. [Original und Freigabe](https://commons.wikimedia.org/wiki/File:Berlin-Tiergarten_-_Haus_Huth,_Linkstra%C3%9Fe.jpg) |
| Bildmodell | Vier lineare 5×5-Filter lernen auf einem Teil des Bildstreifens die zweifache Vergrößerung. Räumlich getrennte Bereiche dienen zur Auswahl gegen bikubische Vergrößerung und zum abschließenden Test. PSNR bewertet die Rekonstruktion künstlich verkleinerter Pixel. Die echten Details außerhalb der Aufnahme bleiben unbekannt. |
| Lage | Der Export übernimmt den Anker aus dem amtlichen Grundriss und der niedrigsten Bodenhöhe. Der Runner vergleicht die Position mit dem Kartenursprung und der dokumentierten DayZ-Position. Die Datei `native/terrain-builder-pilot.txt` ist für die Platzierung vorgesehen. |
| Spielmodell | Der Rust-Exporter liest die erzeugte P3D einschließlich Texturpfad und UVs zurück. Der nachgeschaltete Tür-Exporter prüft die Drehachse, den freien Schwenkbereich, die animierten Selektionen und die begehbare Fläche. |

Der Job läuft beim Push einer relevanten Änderung auf `experiment/dayz-building-runner`. Im fertigen Actions-Lauf enthält das Artefakt die Vorschau `preview.png`, die bearbeitbare P3D samt PAA, `model.cfg` und `config.cpp` unter `door/addon/`, die OBJ-Vorschau, den Platzierungsnachweis und die Messwerte in `result.json`. Für Binarisierung, PBO und einen Test in einer laufenden DayZ-Instanz kann die bestehende native Build-Pipeline des Projekts an die editierbare Ausgabe anschließen.

## Ausführen

Python 3.12 und eine Rust-Toolchain mit Edition 2024 werden benötigt. Aus dem Repository-Stamm:

```bash
pilot=tools/dayz_terrain/building_runner
native=tools/dayz_terrain/dayz_assets/native_export
python -m venv /tmp/berlin-pilot-venv
/tmp/berlin-pilot-venv/bin/pip install -r "$pilot/requirements.txt"
export CARGO_TARGET_DIR=/tmp/berlin-pilot-cargo
cargo build --release --locked --manifest-path "$native/Cargo.toml" \
  --bin berlin-city-mlod --bin berlin-building-door
/tmp/berlin-pilot-venv/bin/python "$pilot/run.py" --out /tmp/berlin-haus-huth \
  --cache /tmp/berlin-pilot-sources --exporter "$CARGO_TARGET_DIR/release/berlin-city-mlod" \
  --door-exporter "$CARGO_TARGET_DIR/release/berlin-building-door"
```

Die Bildverarbeitung, das Training, der Export und die Verifikation laufen auf demselben Runner. Der Standardlauf verwendet die kleinen, versionierten Quellausschnitte. Mit `--photo ORIGINAL.jpg` lässt sich die Registrierung aus dem vollständigen, anhand seiner Prüfsumme erkannten Originalfoto wiederholen (ImageMagick 7). Die amtliche Geometrie kann mit `geometry.py --download --prepare-only --out NEUES_VERZEICHNIS` erneut bezogen und mit der Momentaufnahme verglichen werden.

Ein fertiger Hauslauf wird atomar veröffentlicht. Beim erneuten Aufruf mit demselben Ausgabepfad werden Eingaben und Produkte über SHA-256 geprüft. Der Workflow wiederholt diesen Aufruf als Wiederanlauftest. Größere Läufe können pro amtlicher Gebäude-ID eigene Jobs und Checkpoints verwenden. Weitere Häuser benötigen jeweils passende Geometriedaten und registrierte Aufnahmen. Die automatische Suche und Zuordnung neuer Fotos, möblierte Wohnungen und ein stadtweiter Lauf sind mögliche Folgeschritte.
