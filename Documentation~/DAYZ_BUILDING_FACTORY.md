# Qualität zuerst: BerlinFull Building Factory

Status: V4 Referenzhaus; keine flächige Freigabe. Dieses Dokument trennt implementierte Funktionen von geplanten Modulen.

## Referenz und Qualitätsgrenzen

Sophienstraße 5, DEBE01YYK00006AF. Amtliche LoD2-Hülle, 42 Fensteröffnungen, 4 Schaufenster, Eingang, neun getrennte CO/NOHQ/SMDI/RVMAT-Materialfamilien, echter Erdgeschoss-Innenausbau. Fensterpositionen, Hofdetails und Innenausbau bleiben teilweise abgeleitete Architektur. V4 optimiert die P3D-Resolution-LODs: planare Paare werden exakt zu Quads zusammengefügt; im Fern-LOD entfallen nur kleine Innenausstattungsgruppen. Eine explizite Bodenplatte verhindert, dass die Altlogik Möbelkollisionen 2,5 m nach unten extrudiert. Kollisions-LODs, Außenhülle, Tür und Roadway bleiben erhalten. Die geländebezogene Gründung muss im Spiel geprüft werden.

| Gate | Kriterien |
|---|---|
| G0 Identity | Amtliche Objekt-ID, CRS, Gebäudeteile, Nachbarn, Terrain-WRP, unveränderte Weltposition; prüfbare Quellenhashes |
| G1 Evidence | Georeferenzierte Fotos/Videos, Rechte, Aufnahmezeit, Kamera-Registrierung, Abdeckung der freiliegenden Wände, unabhängige Kontrollpunkte. Unbeobachtete Details bleiben inferred. |
| G2 Architecture | Echte Wand-/Fenster-/Türbauteile, Innenaufteilung, Treppen und begehbare Geschosse, Loot, Kollisions- und Sichtmodell; vollständige Materialfamilien. |
| G3 Source | MLOD/PAA/RVMAT/PBO erneut einlesen; Öffnungen, konvexe Kollision, UVs, Flächenbilanz, Route und LOD-Budgets prüfen. |
| G4 Native | Lizenzierte offizielle DayZ Tools: ODOL, PBO, DayZServer/Client; Terrain, Tür, Geschosse, Treffer/Sicht, AI/Loot und Interaktionen live prüfen. |
| G5 Art & performance | Vergleich mit freigegebenen DayZ-Hausreferenzen aus identischen Kamerawinkeln; Ingame-Material/Alterung, Schatten, LOD-Wechsel, CPU/GPU/VRAM, Speicher/Serverlast und dichte Straßenzüge messen. Menschliche Freigabe an exakten Build-Hash binden. |

Aktuelle Implementierung: G0 teilweise (Terrainabnahme ausstehend), G2 Grundgeschoss, G3 automatisiert. G1 nicht vollständig; G4/G5 blockiert. Die Automatik erzeugt reference-quality.json und scale-plan-2km.json; letztere ist immer PLAN_ONLY_BLOCKED. Kein automatischer Massenbuild.

## Video-Referenzen

1. Nur rechtmäßig nutzbare lokale Videos, dokumentierte Herkunft/Rechte/Aufnahmedatum, SHA-256 und Gebäude-ID. Rohvideos und sensible Originalframes privat; keine ungeprüften Videopixel in öffentlichen Assets.
2. Implementiert: video_reference.py selektiert auf CPUs zeitlich geordnete, scharfe, nicht nahezu identische Frames mit festem Budget. Offline-Test mit synthetischem Video. Das Ergebnis ist ausdrücklich UNREGISTERED_KEYFRAMES_ONLY.
3. Geplant: Kamera-Intrinsics und SfM (COLMAP CPU-SIFT, sequenzielles Matching, optional geprüftes ONNX-Modell), Bildmaskierung von Personen/Fahrzeugen, Registrierung an LoD2 mit unabhängigen 2D/3D-Kontrollpunkten. Keine Geometrie-Freigabe ohne reprojizierbare Wandzuordnung und Messunsicherheit. Mehrere Blickrichtungen und hohe Überlappung; keine reine Kamerarotation.
4. Architekturmerkmale als normalisierte Wandkoordinaten in Metern: Öffnungsrechteck/Kontur, Tiefe, Stockwerk, Rahmen/Sprossen, Material, Konfidenz, Evidenz-IDs. Keine direkt aufgekleben Hausfotos. Visuelle Messwerte erzeugen Geometrie, Materialproben erzeugen rechtlich getrennte gekachelte Texturen.

Offizielle SfM-Dokumentation: https://colmap.github.io/tutorial.html

## Skalierung: gemeinsame Architektur statt Kopieren des Pilot-Skripts

- Vorhandene Infrastruktur weiterverwenden: tools/dayz_terrain/dayz_assets/extract_city.py, city_batch.py (offizielle 1-km-Quellkacheln, SQLite-Identitäten, resumable Audits), citygml.py und Rust native_export. Nicht neu erfinden.
- Geplant: immutable BuildingRecipe (ID, Quell-Hash, Welt/CRS, 3D-Hülle, Wandflächen, Nachbar-Exposition, Merkmals-/Evidenz-IDs, Materialfamilien, Grundriss/Stockwerke, LOD-/Gameplay-Profil); gemeinsame Validatoren. Pilot hat derzeit noch fest kodierte Parameter. Erst auf fünf unterschiedlichen Gebäude-Archetypen nachweisen, dann generisch machen.
- Content-addressed Cache je Stufe: hash(Quellen + normalisierte Recipe + Tool-/Modellversion + Parameter). CPU-Stufen getrennt: Import/Identität → Bild/Video-Analyse → Wandmerkmale → Geometrie → Materialien → MLOD/QA. Windows-Worker ausschließlich lizenzierte Binarize- und native Tests. Keine Abhängigkeit von GPU im Basispfad. GPU optional für Forschung, nicht Voraussetzung.
- Kachelplanung: 1-km-Quellkacheln mit Nachbarschafts-Halo (für party walls und Terrain). Modell-Identität global deduplizieren; Gebäude, die Kachelgrenzen schneiden, als ganzes verarbeiten. Tile-Assembly erstellt Platzierung, gemeinsame Materialbibliothek, PBO/WRP-Referenzen, Coverage-Manifest; atomarer Publish erst bei validen Abhängigkeiten, Wiederaufnahme pro Gebäude und Content-Hash.
- Vorgeschlagene 2 x 2 km Pilotregion: EPSG:25833 [391000,5820000,393000,5822000], vier 1-km-Quellkacheln (391/392 × 5820/5821). 4 km². Gebäudeanzahl erst nach offiziellem Quellaudit; keine hochgerechneten Laufzeiten. Zunächst 250x250 m Block zur Speicher-/LOD-Messung, dann 2-km-Region. Anschließend wiederaufnehmbare Kacheln für die restliche Karte.

Für Durchsatz und Laufzeit je Stufe getrennt messen: p50/p95 Zeit, Peak-RSS, Modell-/PBO-Größe, Texture-Dedupe, Cache-Hit-Rate, Fehlschläge und manuelle Prüfquote. Server-/Client-Performance bei realer Objektanzahl messen, nicht aus Dreieckzahlen allein ableiten. Kein Multi-Haus-Release mit offenen Pflichtprüfungen. 
