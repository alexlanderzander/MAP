# Amtliche Gebäudegrundrisse im SQLite-Index

`alkis_index.py` übernimmt die Gebäudeseiten aus einem abgeschlossenen Rust-Quellenmanifest. Er prüft ihre Reihenfolge, Koordinatenreferenz, Objektzahl, Dateigröße und SHA-256. Der Index enthält die exakte amtliche UUID, die Quell-ID, die Herkunftsseite und die Geometrie in EPSG:25833. Ohne nutzbare Fläche bleibt der Quelldatensatz für die Abdeckungsprüfung auffindbar.

```bash
python3 alkis_index.py build sources-gebäude.json alkis-index --max-pages 8
python3 alkis_index.py build sources-gebäude.json alkis-index
python3 alkis_index.py verify alkis-index
```

Jede geprüfte Seite wird als eigene Datenbanktransaktion gespeichert. Derselbe Aufruf setzt den Import fort. Die Ausgabe für den Export wird freigegeben, sobald alle amtlich gemeldeten Objekte erfasst sind und die Datenbankprüfung bestanden ist. Der veröffentlichte Eintrag `footprint-index.json` enthält den Quellstand, die Anzahl der gültigen und offenen Fälle sowie die SHA-256-Prüfsumme der Datenbank.

```python
from alkis_index import FootprintIndex

with FootprintIndex("alkis-index") as index:
    footprint = index.get(uuid)
    for entry in index.query(tile_bounds, halo=16):
        use(entry.uuid, entry.geometry)
```

UUIDs werden exakt einschließlich Groß- und Kleinschreibung gesucht. Inhaltsgleiche Mehrfacheinträge ergeben denselben Grundriss. Widersprüchliche Geometrien derselben UUID werden als Konflikt gemeldet. `records(uuid)` liefert alle Einträge und ihre Herkunft. Innenhöfe und getrennte Teilflächen bleiben in der Originalgeometrie erhalten.

Die räumliche Abfrage nutzt den SQLite-Rasterbaum zur Vorauswahl. Anschließend prüft sie die tatsächliche Überschneidung mit dem angefragten Ausschnitt. Standardmäßig verlangt sie vollständige ALKIS-Abdeckung des Ausschnitts samt Rand. `require_complete=False` schneidet die Abfrage auf den belegten Datenbereich zu. Der Export soll den Index einmal pro Lauf öffnen und die Abfragen kachelweise ausführen.

Der CityGML-Export öffnet die geprüfte Datenbank mit `--alkis-index`. Fehlende oder ungültige LoD2-Grundrisse werden über ihre amtliche UUID ergänzt. Für die Zugangsprüfung kommen amtliche Nachbargrundrisse aus einem 16-m-Rand um jede Kachel hinzu. Im Batchplan bleiben die Prüfsummen von Indexbeleg, Datenbank und amtlichem Quellenmanifest gespeichert.

```bash
python3 extract_city.py \
  --feed RawData/LoD2/source.atom --cache RawData/LoD2 \
  --alkis-index GeneratedBerlin/AlkisIndex --terrain-wrp korrigiert.wrp \
  --out GeneratedBerlin/CityBuildings --resume --max-tiles 20
```
