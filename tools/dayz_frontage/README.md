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
