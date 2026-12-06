# DayZ – Außenfassaden-Pipeline: evidenzbasierte Rekonstruktion

**Ziel:** Aus der vorhandenen Georeferenz pro Haus eine optisch realistische, überprüfbare und später DayZ-kompilierbare Außenhülle erzeugen. Das System arbeitet hausweise und kann auf CPU-GitHub-Runners mehrere Tage in Batches laufen. Der Pilot ist DEBE01YYK00005P3 am Hackeschen Markt.

## Ausgangslage (bereits implementiert)

- tools/dayz_pipeline/source.py übernimmt amtliches LoD2 (Hülle, generalisierte Dachform, Lage in EPSG:25833/DHHN2016).
- neighbors.py und roof_evidence.py prüfen Nachbarbebauung und Dachfoto. Für den Piloten sind zwei Gebäudeseiten exponiert und zwei Wände an Nachbarhäuser angebaut.
- inference.py verwendet ein quantisiertes, auf der CPU laufendes MiniLM-Modell, um **Materialkategorien** zu ranken. Das ist **kein Modell zur fotoexakten 3D-Rekonstruktion**.
- exterior.py schätzt Fensterabstände, Fensterrahmen und Fassadendetails. Diese Details sind noch keine nachgewiesenen Eigenschaften des realen Hauses.
- Das Quell-PBO und die Blender-Renderings laufen auf GitHub-Runnern. Native ODOL-Kompilierung/Spieltest verlangen die offiziellen Tools und Testwelt.

## Vier getrennte Datenebenen

1. **Geometrie (amtlich):** CityGML-ID, Grundriss, LoD2-Wand- und Dachflächen, Höhen, Nachbarwände, Koordinatenursprung. **Nie** durch einen KI-Fassadengenerator überschreiben.
2. **Fassadenbelege (neue unabhängige Pipeline):** pro Fassadenkante lizenzierte Foto-Kandidaten sammeln; Quellenadresse, Zeitpunkt, Lizenz, Bild-Hash, ungefähre Kamera und konkrete Haus-/Wand-Zuordnung speichern. Mögliche Quellen: Wikimedia Commons Geosearch, amtliche Bildarchive, freigegebene Fotos, manuell kuratierte Immobilienfotos. Suchergebnisse sind **Kandidaten, keine Belege**. Drittanbieter- oder Google-Bilder nicht ohne Nutzungsrecht als DayZ-Texturen übernehmen.
3. **Merkmalsextraktion:** perspektivische Registrierung des Fotos gegen die vermessene Wand; erkennbares Fenster-/Tür-Raster, Gesimse, Sockel, Materialien, Schmutzspuren sowie verdeckte Bereiche ableiten. Speichern von Pixelboxen und Weltkoordinaten mit Transformationsmatrix, Fehlerwert, Bildquelle und Prüfstatus. Für leere/unbeobachtbare Bereiche nur explizit markierte Schätzung.
4. **Außenrekonstruktion:** beobachtete Merkmale auf **derselben** LoD2-Geometrie konstruieren, echte Maueröffnungen schneiden, UV-Atlas mit projektiven Fotoausschnitten anlegen, fehlende Flächen materialgerecht ergänzen, LODs und DayZ-Kollisionskörper generieren. Eine generierte Textur darf niemals als Originalbeleg ausgegeben werden.

## Aktueller maschinenlesbarer Vertrag

Die bereits integrierte Datei **facades.json** pro Gebäude wird von facade_index.py erstellt und in das Artefakt evidence-<building_id> geschrieben. Beispielauszug (schematisch):

~~~json
{
  "schema_version": 1,
  "building_id": "DEBE01YYK00005P3",
  "crs": "EPSG:25833",
  "geometry_archive_sha256": "<sha256>",
  "photo_authenticity": "unverified",
  "facades": [
    {
      "facade_id": "DEBE01YYK00005P3:edge-0",
      "edge_index": 0,
      "visibility": "exposed",
      "exposure_fraction_estimate": 1.0,
      "photo_candidates": [],
      "verified_photo_count": 0,
      "render_policy": "procedural_preview_only"
    }
  ],
  "quality_gate": {
    "exposed_facades": 2,
    "party_walls": 2,
    "photo_verified_facades": 0,
    "ready_for_photo_faithful_export": false
  }
}
~~~

Das Skript kennt derzeit *keine* zugelassene Fotoregistrierung. Auch das Feld approved: true in einer Kandidatenliste kann die Foto-Authentizität nicht hochstufen. Als nächster implementierbarer Schritt braucht es ein separates match_facade.py mit Kamerakalibrierung, Punktevergleich und Sichtbarkeitsprüfung. Ein Foto gilt erst nach einer messbaren Zuordnung zur exakten LoD2-Wand als bestätigt. Später wird daraus ein Pixel-zu-Wand-Projektionsatlas für Blender/DayZ.

## Beabsichtigte CI-Aufteilung

| Job | Inputs | Outputs / Gate |
|---|---|---|
| geometry | LoD2-Kachel, Gebäude-ID, Nachbarn | survey.json, facades.json; Geometrie- und Positionscheck |
| photo-discovery | Fassaden-IDs, lizenzierte Bildquellen | candidates.json + Lizenz-/Hash-/Metadaten; niemals ungeprüfte Fotos als Textur |
| facade-match | Kandidaten, LoD2-Wände, Bildpunkte | registrations.json mit Pixel-zu-Meter-Transformation, Reprojektion, geprüftem Sichtfeld |
| facade-features | validierte Fotos/Registrierungen | echte Fenster, Türen, Kanten, Farb- und Materialmessungen pro Kante |
| facade-reconstruct | Quellen, Merkmale, Geometrie | UV-Atlas, Texturen, Materialkarten, vollständige Außenmesh-/LODs |
| quality | Vorlagenfotos, Screenshot, Statistik | Vergleich **gleiche Kamera**, Quellnachweis, Performance-Budgets, Sicht-/Naht-/Kollisionschecks |
| native | P3D-Quelldaten, DayZ Tools | nach Binarize geprüftes ODOL-PBO, Materialpfade, Animationen, LODs |
| engine | PBO, DayZ Server, BerlinFull | Spawn, Kollision, Türfunktion, Blick-/Schusslinien im echten Spiel |

**Heute implementiert:** die neue auditable pro-Fassade-Eingabe und Validierung innerhalb des vorhandenen enrich-Jobs; nachfolgende Jobs asset, review, native, engine bleiben bestehen. Die weiteren Jobs sind der Entwicklungsplan und werden nicht als bereits vorhanden ausgegeben.

## Qualitätsklassen / Freigaben

- **G0 – Vermessen:** Hülle, Dachtyp und Lage überprüft, keine Fassadenbelege; nur graue/prozedurale Vorschau.
- **G1 – Stilisiert:** lizenzierte Materialbibliothek und plausibles Fensterlayout; realistisch wirkend, aber nicht originalgetreu.
- **G2 – Foto-rekonstruiert:** mindestens eine exakt zugeordnete, lizenzierte Fassadenaufnahme, reprojizierbare Merkmale und dokumentierte Lücken. Nur tatsächlich sichtbare Zonen als foto-basiert bezeichnen.
- **G3 – DayZ-validiert:** zusätzlich native ODOL-Kompilierung, vollständig aufgelöste Texturpfade, sichtbare LODs, Geometry/View/Fire/Roadway, Tür-/Memory-Animation und Laufzeittest.

Für den Pilot ist **G1** der äußerliche Zustand: realistischer gestaltete Fassade, aber **keine verifizierten Originalfotos** der beiden exponierten Seiten. G3 ist aufgrund fehlendem Tools-/Engine-Bundle blockiert.

## CPU-Plan / Datenspeicherung / Kosten

- 1 Job = 1 Haus / mehrere GitHub Actions Jobs pro Haus. Für Pilot standardmäßig ein Haus, max. 2 parallel.
- Nur Bildkandidaten/Features + Checksummen/Links im Repo; große Foto- und Renderdateien in temporären Actions-Artefakten oder lizenziertem Asset-Store. Keine fremden Lizenzen in der öffentlichen Repository-Historie verankern.
- Baseline MiniLM (bereits implementiert) klassifiziert Material. Für Bildmerkmale optional zuerst klassische Geometrie-/Kantendetektion, danach ein *kleines* lokal ausführbares ONNX-Vision-Modell; beide gegen dieselbe von Hand geprüfte Referenz bewerten. Erst nach belastbarer Verbesserung stärkere Modelle evaluieren.
- Jeder Job ist wiederholbar; jede Fassade erhält unveränderliche Building-ID, Wall-ID, Quell-Hash und Eingabe-Digests. Fehlende/unklare Fotos werden als missing geführt, nicht halluziniert.

## Echte Freigabe und Grenzen

Berliner LoD2 ist ein **generalisiertes** Gebäude- und Dachmodell (dl-de-zero-2.0), keine millimetergenaue Architekturaufnahme. Das getrennte phototexturierte 2025-OBJ-Mesh hat **anbieterabhängige Nutzungsbedingungen**; eine Weitergabe im öffentlichen DayZ-Mod muss gesondert geprüft werden.

Offizielle Referenzen:
- https://daten.berlin.de/datensaetze/3d-gebaudemodelle-im-level-of-detail-2-lod-2-3c7c49af
- https://daten.berlin.de/datensaetze/3d-meshmodell-berlin
- https://commons.wikimedia.org/wiki/Commons:Search_by_location
- https://community.bistudio.com/wiki/DayZ:Doors_on_buildings
- https://github.com/BohemiaInteractive/DayZ-Samples/tree/master/Test_Building
