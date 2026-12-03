# BerlinFull aus amtlichen Geodaten

Der Rust-Helfer inventarisiert Berlins Quellen, lädt einen wiederholbaren Datenstand und bereitet absolute Platzierungen für BerlinFull vor. Er benötigt Cargo und curl. Die Gebäudemodelle werden mit dem vorhandenen Blender-Exporter und den DayZ Tools gebaut. [Gebäudeexport](../dayz_assets/README.md)

## Quellen sichern

```bash
cargo build --locked --release
./target/release/riffy-berlin-city inventory /data/berlin-cache
./target/release/riffy-berlin-city fetch /data/berlin-cache
./target/release/riffy-berlin-city verify /data/berlin-cache/sources-<hash>.json
```

Ohne Auswahl werden alle Quellen im vorhandenen 49.152-m-Kartenrahmen berücksichtigt. Die Inventur lädt nur die Metadaten der ATOM-Kataloge. `fetch` sichert auch die ZIP-Archive und paginiert die WFS-Daten. `--only` begrenzt den Abruf auf eine oder mehrere benannte Quellen. `--bounds` verwendet vier Werte in EPSG:25833 und begrenzt den Abruf anhand der räumlichen Metadaten; die TrueDOP-Bezirksarchive liegen als vollständiger Satz vor. Das Manifest enthält Quellen-URL, Lizenz, Abrufzeit, Größe und SHA-256. Die WFS-Prüfung zählt eindeutige Objekt-IDs und erkennt einen Datenwechsel während des Abrufs.

## Native Platzierungen vorbereiten

```bash
./target/release/riffy-berlin-city trees sources-<hash>.json korrigiert.wrp baum-platzierungen.tsv
./target/release/riffy-berlin-city model-plan gebaeude-ausgabe korrigiert.wrp odol-modellwurzel neues-modellpaket
./target/release/riffy-berlin-city compose korrigiert.wrp neues-modellpaket/import-plan.json odol-modellwurzel stadtquelle.wrp
```

Die Bäume übernehmen die Standorte aus den amtlichen Straßen- und Anlagenbaumdaten. Die Bodenhöhe stammt aus dem vorhandenen Spielraster. Die Baumhöhe skaliert das native Modell, falls sie erfasst ist. Der erste Modellbestand nutzt zwei DayZ-Baumtypen nach Gattung. Die Position und die Höhenquelle sind unabhängig von der optischen Baumart.

Für Waldflächen ergänzt `canopy-bulk` abgeleitete Baumkronen. Das Rastermanifest enthält DGM1 und bDOM. Das Vektormanifest enthält Gebäude, Gewässer sowie Straßen- und Anlagenbäume. Die erzeugte OSM-Abdeckung liefert `coverage.json` und `woodland-epsg25833.geojsonl.gz`. [OSM-Waldflächenexport](../native_coverage/README.md)

```bash
./target/release/riffy-berlin-city canopy-bulk raster-quellen.json vektor-quellen.json osm-abdeckung korrigiert.wrp wald-ausgabe
```

Jede WFS-Seite wird einmal in die berührten Kachelbereiche eingelesen. Anschließend verarbeitet der Import immer ein Rasterpaar. Das Profil erlaubt höchstens einen ergänzenden Baum pro 25-m-Zelle und verlangt einen Standort mindestens 2 m innerhalb einer kartierten Waldfläche. Zu Gebäuden und Gewässern hält es mehr als 2 m Abstand. Zu amtlich erfassten Bäumen hält es mehr als 7 m Abstand. Die geprüften Positionen werden als `canopy-placements.tsv` geschrieben. `canopy-provenance.json` enthält Prüfsummen, Zählwerte und nicht abgedeckte Kacheln.

Mit `--max-vector-blocks 1 --max-tiles 0` verarbeitet ein Lauf höchstens acht weitere Vektorseiten und pausiert vor der Rasterauswertung. Mit `--max-tiles 1` verarbeitet er nach der Vektorindexierung höchstens eine weitere Rasterkachel. Derselbe Ausgabeordner nimmt einen unterbrochenen Lauf aus dem benachbarten Verzeichnis `.<Ausgabename>.riffy-checkpoint` wieder auf. Die Eingaben und das Importverfahren müssen dieselben Prüfsummen haben. Die Ausgabe erscheint nach Abschluss aller Kacheln. `--buildings GEBÄUDE.json` lädt die Gebäudeebene aus einem eigenen geprüften Manifest und begrenzt die Auswertung auf die gemeinsame Datenabdeckung.

Mit `tree-plan` werden der Berliner Baumstand, die amtlichen Detailnetz-Straßen und das Waldprofil in denselben WRP-Plan übernommen. Das amtliche Quellenmanifest benötigt `street_trees`, `park_trees` und `roads`. Nutze die ursprüngliche Terrain-Builder-Datei `objects-trees.txt`, um Platzhalter über Modell, Position und Drehmatrix abzugleichen.

```bash
./target/release/riffy-berlin-city tree-plan amtliche-quellen.json korrigiert.wrp objects-trees.txt wald-ausgabe gebaeude-plan/import-plan.json gemeinsamer-plan
./target/release/riffy-berlin-city compose korrigiert.wrp gemeinsamer-plan/import-plan.json odol-modellwurzel stadtquelle.wrp
```

Waldquelle und Basisplan können jeweils mit `-` ausgelassen werden. Erfasste Baumstandorte werden übernommen. Konflikte mit amtlichen Straßenachsen stehen in `surveyed-road-conflicts.tsv`. Abgeleitete Bäume benötigen einen geprüften Straßenbereich und Abstand zum Straßenzug. Die Korridore verwenden nach Straßenklasse angenommene Abstände von 2 bis 8 m. Für bekannte Platzhalter dokumentiert `stock-removals.tsv` jede Ersetzung oder Freihaltung eines Straßenkorridors. Der neue Plan enthält auch die Platzierungen und Entfernungen des Basisplans und ist an die Prüfsumme der exakten Quell-WRP gebunden. Die Fahrbarkeit und Kollisionen werden im Spiel geprüft.

`--max-phases 1` speichert nacheinander den Abgleich amtlicher Bäume, die Waldprüfung und die Entfernungen der Platzhalter. Jeder Aufruf übernimmt den nächsten fehlenden Schritt. Eingaben einschließlich der Tabellen des Basisplans und fertige Zwischenstände werden per Prüfsumme geprüft. Der vollständige Plan erscheint nach der letzten Phase.

`model-plan` übernimmt die absoluten Gebäudeanker aus den vom Stadt-Extractor geschriebenen `placements.json`. Es prüft die tatsächlichen Quellgrundrisse gegen die gedrehten Begrenzungsmaße der bisherigen Standardmodelle und schreibt die zu ersetzenden WRP-Objekt-IDs in den Plan. Innenhöfe bleiben bei diesem Vergleich frei. `compose` kopiert Raster, Materialien und alle übrigen Objekte unverändert in eine neue 1WZD-Quelldatei. Neue Platzierungen verwenden den gemessenen Mittelpunkt des endgültigen ODOL. Die Modellwurzel muss die virtuellen Modellpfade klein geschrieben auflösen. Sie muss sowohl die verwendeten Standardmodelle aus der installierten DayZ-Version als auch die kompilierten eigenen Modelle bereitstellen.

Für den gleichen WRP können mehrere Listen im Feld `placements` des Plans kombiniert werden. Jede Liste nutzt die TSV-Spalten `id, model, x, y, z, yaw, scale, height`. `height` ist optional. `remove_ids` enthält eindeutige IDs aus genau dem gewählten Quell-WRP. Nach Binarize vergleicht `check-bake stadtquelle.wrp kompiliert.wrp` jede native Objekt-ID und Position mit dem jeweiligen Quelldatensatz. [Nativer Terrain-Build](../native_build/README.md)

## Loot-Katalog erzeugen

Der Hilfslauf für Gebäude speichert mögliche Lootpunkte als `loot-candidates.tsv`. Prüfe Boden, Türen und Item-Positionen in der nativen Engine. Die geprüfte Liste geht in `loot` ein. Die zweite Eingabe enthält die amtlichen IDs der Gebäude, die bereits von der nativen Central Economy versorgt werden. Der Katalog wird an den SHA-256 des tatsächlich signierten Gelände-PBO gebunden.

```bash
./target/release/riffy-berlin-city loot-from-probe placements.json script_native.log berlinfull.pbo gepruefte-punkte.tsv
./target/release/riffy-berlin-city loot gepruefte-punkte.tsv ce-gebaeude-ids.txt berlinfull.pbo berlin-city-loot.json
```

Der erste Befehl überprüft für das Potsdamer Prüfprofil die Gelände-Prüfsumme, Hausklasse, stabile Loot-ID und eine gemessene Bodenauflage fünf Zentimeter unter dem Item. Er schreibt Testgegenstände der Klasse `BandageDressing`. Im Prüfpaket bestanden alle 17 Innenbodenpositionen. Mit denselben Punkten verarbeitete der Rust-Relay acht simulierte Beobachter, maximal vier Aktionen pro Durchgang und eine Wiederholung nach Neustart.

Die Aktivierung und der isolierte Mehrspielertest stehen in der Loot-Dokumentation des Riffy-Repos. Rohdaten, private Signaturschlüssel, Spielstände und generierte Binärdateien liegen außerhalb des Quellverlaufs.
