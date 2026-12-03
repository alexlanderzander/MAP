# BerlinFull aus amtlichen Geodaten

Der Rust-Helfer inventarisiert Berlins Quellen, lädt einen wiederholbaren Datenstand und bereitet absolute Platzierungen für BerlinFull vor. Er benötigt Cargo und curl. Die Gebäudemodelle werden mit dem vorhandenen Blender-Exporter und den DayZ Tools gebaut. [Gebäudeexport](../dayz_assets/README.md)

## Quellen sichern

```bash
cargo build --locked --release
./target/release/riffy-berlin-city inventory /data/berlin-cache
./target/release/riffy-berlin-city fetch /data/berlin-cache
./target/release/riffy-berlin-city verify /data/berlin-cache/sources-<hash>.json
```

Ohne Auswahl berücksichtigt der Abruf die bisherigen Standardquellen im vorhandenen 49.152-m-Kartenrahmen. Die Inventur lädt nur die Metadaten der ATOM-Kataloge. `fetch` sichert auch die ZIP-Archive und paginiert die WFS-Daten. `--only` wählt eine oder mehrere benannte Quellen aus. `--bounds` erwartet vier Werte in EPSG:25833 und begrenzt den Abruf anhand der räumlichen Metadaten. Die TrueDOP-Bezirksarchive werden als vollständiger Satz inventarisiert. Das Manifest enthält Quellen-URL, Lizenz, Abrufzeit, Größe und SHA-256. Die WFS-Prüfung zählt eindeutige Objekt-IDs und erkennt einen Datenwechsel während des Abrufs.

### Stadtweiter Vermessungsbestand

`fetch-city.sh` lädt die zusätzlichen WFS-Ebenen, TrueDOP 2026 und ALS nacheinander. Bestehende Standardaufrufe und der alte `TrueDOP`-Bestand bleiben verwendbar. Die neun TrueDOP-Archive belegen rund 20 GB, die neun vollständigen ALS-Archive rund 447 GB. Bei einem Abbruch führt derselbe Aufruf die Regionaldownloads mit denselben Quellversionen fort. Halte Archivcache und Scratch-Ausgabe getrennt. Prüfe den freien Platz für noch fehlende Archive und den nativen Build vor dem Start. [Berliner Laserscan-AToM](https://gdi.berlin.de/data/a_als/atom/0.atom) · [TrueDOP 2026](https://gdi.berlin.de/data/truedop_2026/atom/0.atom)

Nach einem Abbruch in der Rasterphase setzt `--rasters-only` beim TrueDOP- oder ALS-Cache an. Verwende diese Option, sobald der WFS-Lauf ein vollständiges Quellmanifest geschrieben hat. Nach dem vollständigen TrueDOP-Lauf setzt `--als-only` direkt beim Laserscan fort. Ein Hintergrundjob kann denselben Aufruf zeitversetzt wiederholen. Die Teildatei ist an die vom Anbieter bestätigte Länge und starke ETag gebunden.

```bash
bash tools/dayz_terrain/city_import/fetch-city.sh "$IMPORTER" "$CACHE"
bash tools/dayz_terrain/city_import/fetch-city.sh "$IMPORTER" "$CACHE" --rasters-only
bash tools/dayz_terrain/city_import/fetch-city.sh "$IMPORTER" "$CACHE" --als-only
"$IMPORTER" als-batch "$ALS_MANIFEST" "$SSD/als-evidence" "$NEW_ALS_REPORT" \
  --bounds 388000 5816000 394000 5821000
"$IMPORTER" district-coverage "$EXISTING_VECTOR_MANIFEST" "$ALKIS_INDEX" \
  "$OFFICIAL_HYDROLOGY" "$DEPTH_BANDS_GPKG" "$NEW_DISTRICT_REPORT"
"$IMPORTER" style-buildings "$NEW_VECTOR_MANIFEST" "$CITY_GEOMETRY_ROOT" \
  "$SSD/facade-style" "$NEW_STYLE_REPORT"
```

`als-batch` liest ein LAS-Mitglied gleichzeitig aus dem jeweiligen ZIP64-Archiv. Es schreibt 1-m-Raster und Prüfbelege auf die SSD und verwendet verifizierte Raster bei Wiederholung. Die Oberfläche enthält gemischte Punktklassen oberhalb des Bodens. Baumkronen brauchen zusätzlich einen Vegetationsnachweis. Ein LAS-Raster liefert Höhenbelege, die in den jeweiligen Gelände-, Brücken- und Gebäudeschritten verwendet werden können.

`district-coverage` zählt die zugrunde liegenden Gebäude-, Straßen- und Bauwerkseinträge. Die Tiefenklassen werden mit den amtlichen Wasserflächen geschnitten und über zwei versetzte Raster ausgewertet. Das ist eine flächenbezogene Schätzung. Fahrbare Strecken und Schwimmtiefen gehören in den DayZ-Test.

`style-buildings` erzeugt gekennzeichnete Fassadenfarben aus dem amtlichen Stadtstrukturtyp und ergänzenden Baualtersdaten. Es bearbeitet generische Außenwandflächen der bestehenden Geometrie und erhält die restlichen Modelldaten. Der Bericht nennt den inhaltsadressierten Pfad jeder `geometry.json`. Verwende diese Datei als Eingang für den vorhandenen Rust-MLOD-Exporter. Ein unveränderter Lauf verwendet denselben Pfad. Der Modell-Bake und der Test in DayZ sind weitere Schritte. [MLOD-Exporter](../dayz_assets/native_export/README.md)

Die Berliner ALS-Kachel `389_5818` am Potsdamer Platz wurde vom Originalarchiv bis zum 1-m-Raster geprüft. Aus 18.934.326 Punkten entstanden 678.951 Zellen mit gemessener Bodenhöhe, 749.817 Zellen mit erfasster Oberfläche und 453.956 Zellen mit positiver Höhe über gemessenem Boden. Für die Kombination mit Geländehöhen oder Gebäudehöhen gelten die im Rasterbeleg genannten Beobachtungsgrenzen.

Im 30-km²-Prüffenster von EPSG:25833 `[388000, 5816000, 394000, 5821000]` lieferten die amtlichen WFS-Dienste 28.286 Bordsteinobjekte, 185 Tram-Gleiskörper, 1.326 Durchfahrtshöhen, 1.337 Stadtstrukturblöcke, 608 Baualtersobjekte, 52.923 Gebäudehöhen, 187 Tiefenlinien und 20 Tiefenflächen. Das sind Objektzahlen des Abrufs. Für jedes native Kartenpaket werden die tatsächlich übernommenen Modelle und Platzierungen separat ausgewiesen.

Die Durchfahrtshöhen geben den historischen Abstand zur unteren Fahrspur an. Im Prüffenster gehören 314 Messpunkte zu Brücken und 8 zu Tunneln. Bei 228 dieser 322 Punkte lässt sich das untere Straßenelement im aktuellen Netz eindeutig zuordnen. In den Testfenstern an der Monbijoubrücke und der Potsdamer Brücke über den Landwehrkanal liegt kein solcher Punkt. Für die absolute Z-Höhe, die Wasserpassage und die Fahrzeugfreiheit am DayZ-Modell braucht der Build eigene Geometrie und Laufzeitproben. [Berlin · Spezifikation der Straßenbefahrung](https://gdi.berlin.de/data/strassenbefahrung/docs/Datenformatbeschreibung_Stra%C3%9Fenbefahrung_2014.pdf#page=19)

Die Fassadenprobe auf `LoD2_389_5818` wählte für 398 von 540 Gebäuden eine Palette. Am Modell `berlin_debe00yy11v0000o` änderte sich der P3D-Inhalt, während Klassendefinition, Template und Platzierung im Vorher-Nachher-Export bytegleich blieben. Die Palette ist eine Rekonstruktion aus Blockmerkmalen. Für originale Fassadentexturen braucht der Kartenbau Gebäudefotos mit passender Freigabe.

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

Der Hilfslauf für Gebäude speichert mögliche Lootpunkte als `loot-candidates.tsv`. Prüfe Boden, Türen und Item-Positionen in der nativen Engine. Die geprüfte Liste geht in `loot` ein. Der Katalog wird an den SHA-256 des tatsächlich signierten Gelände-PBO gebunden.

```bash
./target/release/riffy-berlin-city loot-from-probe placements.json script_native.log berlinfull.pbo gepruefte-punkte.tsv
./target/release/riffy-berlin-city ce-loot-plan ce-eingaben.json ce-auswahl
./target/release/riffy-berlin-city loot gepruefte-punkte.tsv ce-auswahl berlinfull.pbo berlin-city-loot.json
```

Der erste Befehl überprüft für das Potsdamer Prüfprofil die Gelände-Prüfsumme, Hausklasse, stabile Loot-ID und eine gemessene Bodenauflage fünf Zentimeter unter dem Item. Er schreibt Testgegenstände der Klasse `BandageDressing`. Im Prüfpaket bestanden alle 17 Innenbodenpositionen. Mit denselben Punkten verarbeitete der Rust-Relay acht simulierte Beobachter, maximal vier Aktionen pro Durchgang und eine Wiederholung nach Neustart.

Die CE-Auswahl verarbeitet einen bereits zusammengeführten Bestand von Standardgebäuden und geprüfte Berliner Gebäude. Die Eingabepfade können relativ zur Eingabedatei angegeben werden.

```json
{
  "version": 1,
  "groupLimit": 12000,
  "terrainPbo": "native/berlinfull.pbo",
  "sourceWrp": "source/berlinfull.wrp",
  "stockMission": "stock-mission",
  "modelPbos": [{"path":"native/berlin_city.pbo","sha256":"SHA-256 des geprüften Modellarchivs"}],
  "modelIndexes": [{"path":"native/city-model-index.json","sha256":"SHA-256 des geprüften Modellindex"}],
  "probes": [{"placements":"proof/placements.json","scriptLog":"proof/script_native.log"}]
}
```

Die OPRW im Gelände-PBO muss mit der Quell-WRP in Objekt-IDs, Positionen und Transformationen übereinstimmen. Standardgruppen brauchen einen Stock-Prototyp mit Lootpunkten und dieselbe Klasse, Position und Drehung in der WRP. Für ein Berliner Modell werden alle gewählten Bodenpunkte mit dem Native-Probe-Log abgeglichen. Der Modell-PBO muss der im Input festgehaltenen Version entsprechen. Der gebaute Mittelpunkt muss zur Platzierung und zum ODOL passen. Die Berliner Gruppen unterstützen zunächst die unverändert orientierten, unskalierten Platzierungen des Stadt-Exports. `modelIndexes` verbindet die amtliche Gebäude-ID, den exakten Modellpfad und die Klassenbezeichnung mit dem SHA-256 der ODOL-Datei im geprüften PBO. Mit diesem Eintrag akzeptiert der Planer auch amtliche Modellnamen mit einem Zusatz zur eindeutigen Zuordnung. Wenn der Eintrag vorhanden ist, muss der Index alle ausgewählten Berliner Modelle abdecken. Ältere Eingaben mit den aus der Gebäude-ID abgeleiteten Standardnamen bleiben gültig. Die Auswahl nimmt aus 500-m-Zellen reihum geprüfte Gruppen auf und bevorzugt geprüfte Berliner Modelle innerhalb einer Zelle.

Der Ordner enthält die zusammengehörigen Dateien `mapgrouppos.xml`, `mapgroupproto.xml`, `ce-building-ids.txt` und `ce-plan.json`. Setze beide XML-Dateien gemeinsam im zugehörigen Terrain-Profil ein. Übergib für den zusätzlichen Loot den gesamten Ordner. Der Katalogprüfer kontrolliert den Gelände-Hash und die Hashes beider XML-Dateien und der ID-Liste. Er überspringt nur die im CE-Plan ausgewählten Berliner Gebäude. Die frühere Übergabe einer einzelnen ID-Datei wird weiter unterstützt. Wenn der Katalog keine weiteren Lootpunkte enthält, läuft die Mission ohne die optionale Loot-Datei.

Die Offline-Prüfung mit dem Potsdamer Native-Testpaket bestätigte 288.498 WRP-Objekttransformationen und 12.000 passende Standardgruppen. Die Auswahl enthielt 11.999 Standardgruppen und das Gebäude `DEBE01YYK0002LSg` in insgesamt 3.310 belegten Zellen. Alle 17 CE-Offsets dieses Gebäudes ergaben nach Rückrechnung die geprüften Weltkoordinaten. Mit dem 12.000er-Limit übersprang der Rust-Katalog alle 17 Punkte korrekt. Bei einem zweiten Test mit fünf geografisch verteilten Standardgruppen gingen dieselben 17 Punkte in den ergänzenden Katalog ein. Der 12.000er-Export war bei Wiederholung byteidentisch. Eine geänderte Ausschlussliste wurde abgewiesen.

Das historische Prüflog hält den Gelände-Hash fest. Der Modell-PBO des archivierten Prüflaufs wird zusätzlich aus der damaligen Testinstallation übernommen und im Plan per Hash festgeschrieben. Ein neues Gelände oder eine überarbeitete Modellgeometrie erfordert neue Native-Probe-Daten. Die Prüfung der neu erzeugten CE-Prototypen im DayZ-Mehrspielerbetrieb steht aus.

### Mehrere Gebäude in einem Diagnose-Lauf

Verwende denselben CE-Eingabeplan mit den geprüften `modelPbos`, `modelIndexes`, der 1WZD-Quell-WRP und dem fertig signierten Terrain. Ersetze `probes` durch `probePlacements` mit einer Liste der amtlichen `placements.json`. Übergib den vollständigen PBO-Satz der Berlin-Mod. Die Planung verlangt eindeutige Gebäude und Loot-IDs, begrenzt einen Lauf auf 1.024 Gebäude und 12.288 Punkte und prüft die kompletten WRP-Transformationen. Sie erzeugt einen unveränderlichen Plan für die isolierte Riffy-Diagnose.

```bash
./target/release/riffy-berlin-city loot-probe-plan ce-eingaben.json berlin-survey-loot-plan.json
```

Der zugehörige Stager ist `stage-survey-structures.sh --batch` im Riffy-Repo. Nach einem vollständigen Engine-Lauf ergänzt du im Eingabeplan `"nativeBatch": {"plan": "berlin-survey-loot-plan.json", "results": "berlin-survey-loot-results.json"}`. Der Rust-Importer baut den erwarteten Plan aus den Quelldateien erneut auf. Er verlangt dieselben Prüfsummen, einen genau einmal erfassten Befund für jedes Gebäude und jeden Punkt und eine passende aktuelle Gebäudeklasse, Position und Orientierung. Innerhalb eines vollständigen Laufs werden nur Bodenpunkte mit passender Höhe übernommen. Abgebrochene Läufe oder unerwartete IDs liefern keine Freigabe.

Für größere Gebäudegruppen enthält der gleiche Eingabeplan `nativeBatches`. Jeder Eintrag enthält seine eigenen `probePlacements`, die zu erzeugende Datei `plan` und die spätere Ergebnisdatei `results`. Die Planpfade stehen im gemeinsamen neuen Ausgabeordner. Der Importer liest die gepinnte WRP und die Modellarchive einmal pro Aufruf und weist wiederholte Gebäude oder Punkte über alle Kacheln gemeinsam ab. Alle Enginesichtungen müssen zu demselben signierten Kartenstand gehören.

`loot-source-batches` verteilt mehrere `placements.json` auf diese Gruppen, bevor das native Paket verfügbar ist. Der Beleg `placement-batches.json` enthält die SHA-256 der Eingaben und Ausgaben sowie die Gebäude- und Punktzahl je Gruppe. Ein Gebäude bleibt vollständig in einer Gruppe. Ein Gebäude mit mehr als 128 Punkten benutzt dasselbe Gesamtlimit von 12.288 Punkten je Diagnose-Lauf. Die Quelle allein bestätigt noch keine nutzbare Bodenauflage, und der nachfolgende `loot-probe-plan` prüft weiterhin die signierten Archive und WRP-Transformationen.

```bash
./target/release/riffy-berlin-city loot-source-batches loot-quellgruppen placements-west.json placements-ost.json
```

```json
{
  "nativeBatches": [
    { "probePlacements": ["ost.json"], "plan": "plaene/ost.json", "results": "ost/profiles/berlin-survey-loot-results.json" },
    { "probePlacements": ["west.json"], "plan": "plaene/west.json", "results": "west/profiles/berlin-survey-loot-results.json" }
  ]
}
```

Mit `loot-probe-plan ce-eingaben.json plaene` werden alle Pläne gemeinsam vorbereitet. Das Engine-Diagnoseprofil bleibt je Plan separat. Sobald alle Ergebnisse vorliegen, fassen `ce-loot-plan` und `loot-from-batch-probe` ausschließlich die gemeinsam geprüften Bodenpunkte zusammen. `ce-plan.json` dokumentiert die Prüfsummen aller Plan- und Ergebnispaare.

Am signierten 13-Kachel-Stand waren die beiden gemeinsamen Pläne für 1.670 Gebäude und 14.393 Punkte bytegleich mit den Einzelergebnissen. Der Offline-Test mit synthetischen Ergebnissen übernahm je einen passenden Bodenpunkt aus beiden Plänen und wies unvollständige Ergebnisse sowie doppelte Gebäude ab. Die echte Messung in DayZ steht aus. [Offline-Prüfnachweis](proofs/native-model-loot-probe-multi-regression.json)

```bash
./target/release/riffy-berlin-city ce-loot-plan ce-eingaben.json ce-auswahl
./target/release/riffy-berlin-city loot-from-batch-probe ce-eingaben.json gepruefte-punkte.tsv
./target/release/riffy-berlin-city loot gepruefte-punkte.tsv ce-auswahl berlinfull.pbo berlin-city-loot.json
```

Die letzte Zeile ist optional, wenn die CE-Auswahl bereits alle geprüften Gebäude übernimmt. Ob sich Türen öffnen lassen und Items nach dem Spawn aufsammeln lassen, wird separat in DayZ geprüft.

Die Aktivierung und der isolierte Mehrspielertest stehen in der Loot-Dokumentation des Riffy-Repos. Rohdaten, private Signaturschlüssel, Spielstände und generierte Binärdateien liegen außerhalb des Quellverlaufs.
