# Sophienstraße 5: Street-front geometry and photographic reconstruction pilot

The existing pilot CityGML ID DEBE01YYK00005P3 maps only a rear wing of the address. Commons photos of Sophienstraße 5 show a street-facing facade; they cannot be pasted onto that rear courtyard object.

## Standalone GitHub Actions experiment

Workflow: .github/workflows/front-house-test.yml

1. Read the stored OSM building-group polygon way/23816446 (source © OpenStreetMap contributors, ODbL) and its mapped street entrance node/10762941335. Attempt a fresh cross-check of the address point node/1552075065.
2. Fetch the official Berlin LoD2 tile LoD2_391_5820.zip, and report SHA-256 differences from the existing March 2026 pilot snapshot. Enumerate all LoD2 building ground polygons near that street edge. Select none if no spatial candidate passes the gates; list multiple parts rather than inventing a single whole-house ID.
3. Produce a ground-plan screenshot and an editable 3D LoD2 OBJ from matched parts. Never conflate an OSM building group with one CityGML part.
4. Fetch (temporarily) the Commons photo File:Berlin-Mitte,Sophienstraße 5.JPG, annotate a pixel grid, and record image rights. Photos are evaluation inputs, not redistributed game assets.

## Outputs (short-lived Actions artifact)

- result.json: target ID, official source hash, OSM address validation, candidate LoD2 IDs, street-edge overlap, entrance distance and ambiguity.
- front-house-groundplan.png: mapped OSM footprint versus official LoD2 ground outlines and street entrance.
- front-house-lod2.obj: source-based 3D envelope of selected street-front parts.
- street-photo-source.jpg and street-photo-grid.png: review and pixel-calibration drafts.
- photo-metadata.json: Commons image page, license, author, source hash.

## Photo-to-3D acceptance

This first stage identifies the correct 3D facade plane and collects a real photograph. It does NOT automatically verify photo camera pose, facade corner correspondences or game texture licenses. A follow-up registration stage must output independent pixel-to-world correspondences, a measured reprojection error and a perspective-rectified photo atlas with full attribution. A plausible window pattern is not proof of a real window position.

Only after photo evidence and 3D geometry are matched should facade mesh/UV and normal/roughness maps be generated for DayZ. A genuine native ODOL model and DayZServer test still require authorized DayZ Tools and a BerlinFull testworld.

### Sources

- Official Berlin LoD2: https://gdi.berlin.de/data/a_lod2/atom/LoD2_391_5820.zip
- Commons photo: https://commons.wikimedia.org/wiki/File:Berlin-Mitte,Sophienstra%C3%9Fe_5.JPG
- Wider street view: https://commons.wikimedia.org/wiki/File:Sophienstrasse_No_3_and_5_Berlin_Mitte.jpg
- Existing OSM snapshots: tools/dayz_pipeline/fixtures/DEBE01YYK00005P3-osm.json

## 3D-Fotoprojektion als überprüfbarer Prototyp

Der zusätzliche CI-Schritt `photo_registration.py` verwendet eine **manuell markierte 2012er Aufnahme** (Kvikk, Wikimedia Commons, CC BY-SA 3.0). Die vier ungeprüften Bild-Eckpunkte je Fassadenstreifen stehen reproduzierbar in `sophienstrasse5_manual_calibration.json`. Es ist **keine** automatische Kamera- oder Bildpunktregistrierung.

Die verifizierte LoD2-Straßenfront (Gebäudeteil **DEBE01YYK00006AF**, zur Adresse Sophienstraße 5) wird durch Projektion der Fotos in zwei `PNG`-Atlanten visualisiert. Der CI-Job exportiert eine `GLB` der **vollständigen amtlichen Außenhülle**, plus zwei dünne, fotografisch texturierte Flächen vor der Straßenfront. Nicht fotografisch belegte Dach- und Hofbereiche bleiben neutral. Der Export enthält außerdem:
- `photo-projection-review.png`: echte Fotovorlage und rechteckig projizierte Bildbereiche;
- `front-house-photo-projection-draft.glb`: vollständige Geometrie und die zwei texturierten Foto-Layer;
- `photo-projection-proof.json`: Adress- und ID-Abgleich, Quellen-Hashes, Bildrechte, manuelle Punkte, georeferenzierte Wandlinie, explizit ungemessener Reprojektionsfehler.

Der erzeugte GLB ist ein **technischer Fotoprojektions-Prototyp**, kein bereits auf **Spielbarkeit, Materialrechte, Augenhöhe oder historisch korrekte Ladenfront** geprüfter DayZ-Mod. Personen und Schilder aus dem historischen Foto sind noch im Atlas; die Obergeschosse sind nur teilweise fotografiert. Vor einem öffentlichen Spielmod müssen die Pixel auf die tatsächlich beobachteten Mauerfelder beschränkt, Öffnungen als Geometrie konstruiert, LODs/physische Kollisionen geprüft, Nutzungsrechte und Bohemias nativer Compiler bestätigt werden.


## Neue Stufe: echte DayZ-Bauteile statt Foto auf einer Wand

Ab \`dayz_arch_model.py\` wird die fotografische Folie **komplett verworfen**. Der Generator verwendet die geprüfte amtliche LoD2-Gebäude-ID \`DEBE01YYK00006AF\`, 15,032 m Straßenfront, ca. 14,65 m Traufhöhe sowie dieselbe Lage/gesamte Dachform wie zuvor. Der Generator ersetzt exakt acht ungeteilte Frontwand-Dreiecke durch **echte Wandgeometrie mit Aussparungen**. Die Wandmasse und jede Öffnung sind innerhalb 0,025 Quadratmetern flächengleich mit der vermessenen Straßenwand.

### Getrennte Daten und Schritte

1. **Amtlich/verortet:** \`result.json\`, \`front-house-lod2.obj\`. Aus der amtlichen Geometrie werden keine Maße frei erfunden.
2. **Beobachtet, aber noch manuell geschätzt:** \`sophienstrasse5_architecture.json\` enthält für alle 23 Öffnungen einen Typ, die ungefähren Fensterachsen, relative Höhen, Herkunft und Unsicherheit. Die Fotos dienen ausschließlich als Stil- und Proportionenvorlage – ihre Pixel werden **nicht** als Textur übernommen.
3. **Echte Geometrie:** \`dayz_arch_model.py\` erzeugt Mauerzellen, 18 physische Fensteröffnungen mit zurückliegenden Scheiben, 4 Schaufensteröffnungen, 1 Portal, 3D-Laibungen, Fenstersprossen, Fensterbänke, profilierten Gesimse, Reliefpfeiler und Ziergiebel. Das Dach und die Rück-/Seitengeometrie stammen unverändert aus dem amtlichen LoD2. Die Architektur der nicht fotografisch sichtbaren Seiten bleibt noch detailarm.
4. **Originale Materialbibliothek:** 9 wiederholbare, eigenständig prozedural erzeugte Materialien (off-weiße Klinker, Putz, Stein, Zierstein, Holz, Glas, Metall, Dach, Boden), jeweils Farb-, Normal-, Rauheits- und für glTF gepackte Metallic-Roughness-Karte. Es befinden sich **keine Commons-Fotopixel** im Spielmaterial. \`native_materials.py\` schreibt zusätzlich native PAA-Quelltexturen, PBO-Präfix und eine einfache statische Hauskonfiguration.
5. **DayZ-Export / QA:** \`real-geometry-house-sophienstrasse-5\` enthält das **echte** \`sophienstrasse5-real-geometry.glb\`, \`dayz-native-source.json\`, PAA-Texturen, Designmanifest, \`validation.json\` und, wenn der Rust-Exporter erfolgreich war, ein editierbares MLOD-P3D mit Resolution-, Geometry-, View- und Fire-LODs. Tests prüfen Wandflächenbilanz, Fensterkörper, Koordinaten, 3D-Teilgruppen, Materialdateien und Kollisionszerlegung.

### Ausführung

\`\`\`bash
python tools/dayz_frontage/dayz_arch_model.py \
  --asset-dir /tmp/frontage-pilot \
  --manifest tools/dayz_frontage/sophienstrasse5_architecture.json \
  --out /tmp/dayz-real-house
cd tools/dayz_frontage
FRONTAGE_TEST_PILOT=/tmp/frontage-pilot FRONTAGE_TEST_OUTPUT=/tmp/dayz-real-house \
  python -m unittest -v test_dayz_arch_model.py
cd ../..
python tools/dayz_frontage/native_materials.py --model-dir /tmp/dayz-real-house
cargo run --locked --manifest-path tools/dayz_terrain/dayz_assets/native_export/Cargo.toml \
  --bin berlin-city-mlod -- export /tmp/dayz-real-house/dayz-native-source.json /tmp/dayz-real-house/native
\`\`\`

**Grenzen (keine Freigabe behauptet):** Es ist eine technisch aufgebaute Fassadenrekonstruktion, keine nachgeprüfte historische Vermessung der Fenster. Das Erdgeschoss enthält bislang eine **statische** Tür; es fehlen animierte Türen, begehbare Obergeschosse, Roadway/AI-Pfade und der native ODOL/Binarize/DayZServer-Abnahmelauf. Die aktuellen Quellen müssen als MLOD-Kandidaten behandelt werden, bis ein offizieller Compiler und die BerlinFull-Testwelt sie prüfen. Die Renderings der neuen GLB-Datei sind **keine Ingame-Screenshots**.
