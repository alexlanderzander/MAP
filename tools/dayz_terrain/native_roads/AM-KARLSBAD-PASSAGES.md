# Am Karlsbad passages

The two residential wings carry occupied upper stories over the same street. Buildings `DEBE01YYK0002ThR` and `DEBE01YYK0003Rvu` correspond respectively to the southwest and northeast sides of the courtyard. The January 2021 street sequence shows the cobbled passage and round columns under the southwest wing, then cars, a central cobbled lane and two pedestrian bays separated by tiled square columns under the northeast wing. The northeast courtyard face shows house number 33. These images establish the ground-level through-route and distinguish the center lane from the side bays. [Southwest approach](https://kartaview.org/details/3461313/1002/track-info), [looking from beneath the southwest wing](https://kartaview.org/details/3461313/1003/track-info), [northeast courtyard face](https://kartaview.org/details/3461313/1008/track-info), [under the northeast wing](https://kartaview.org/details/3461313/1011/track-info)

The Berlin ALKIS building service records both covered strips as `BAT=2620` (passage through a building over a road). Its polygons cover the center lane and portions of the side bays. Berlin's 2014–2015 mobile mapping independently records two clearance points at each mouth and the curbs. The 2025 orthophoto and bDOM establish the footprint of the wing above. The open approaches, DGM1 and the editable WRP supply ground elevation. The bDOM samples under the roof record overhead surfaces and were excluded from the floor calculation. [ALKIS building data](https://daten.berlin.de/datensaetze/alkis-berlin-gebaude-wfs-728b368a), [Berlin ALKIS object catalogue, page 108](https://www.berlin.de/sen/sbw/_assets/service/rechtsvorschriften/bereich-geoportal/liegenschaftskataster/alkis-ok_berlin.pdf#page=108), [Berlin streets survey](https://www.youtube.com/watch?v=fFuE1kvdBKM), [Berlin bDOM](https://daten.berlin.de/datensaetze/bdom-bildbasiertes-digitales-oberflachenmodell-967420e0)

| Wing | ALKIS passage | Surveyed height at SW / NE mouths | Source-candidate center corridor |
| --- | --- | --- | --- |
| `DEBE01YYK0002ThR` | `DEBE00YYcc00009R`, 199.61 m² | 4.35 / 4.37 m and 4.42 / 4.43 m | 3.65 m wide, soffit 38.82 m NHN |
| `DEBE01YYK0003Rvu` | `DEBE01YYK0002QGp`, 174.51 m² | 4.51 / 4.54 m and 4.39 / 4.44 m | 4.45 m wide, soffit 38.81 m NHN |

[The pinned controls](proofs/potsdamer-am-karlsbad-passages.json) include the original request URLs and response hashes, exact clearance points, the ALKIS polygons, curb crossings, road and height samples, street photos and source geometry fingerprints. Station starts at the southwest Detailnetz line endpoint and offset is positive left in the direction of travel northeast. Each horizontal soffit uses the smallest DGM1 cell value plus clearance among the four corresponding points. That sum estimates underside elevation because a survey measurement and the 1 m raster can sample different road points. The 34.20 m NHN lower limit keeps buried collision below the modeled road. At sampled cross sections the center corridor stays within the surveyed curbs. Its southwest section leaves room for the neighboring ALKIS roof part `DEBE00YY1xB000AH` to retain its current collision. The clearance measurements date to 2014–2015 and the latest verified ground images in this report date to 2021. Side-column dimensions and present-day access restrictions still need a newer measured source.

## Isolated source candidate

Run from the map repository. The command opens precisely the center lane, clips intersecting geometry and indoor walkway faces, and adds a soffit and the side reveals. The side bays outside the center lane remain outside this correction. The building IDs, roof, anchors and unrelated collision, roadway and interior data are preserved. A source receipt names any generated interior records that the passage supersedes. The tool refuses an altered source for either target, a proposed cut outside the surveyed undercroft and an obstruction left within the cut by any model in the source tile.

```sh
python tools/dayz_terrain/native_roads/apply_karlsbad_passages.py \
  "$CITY_GEOMETRY" "$CANDIDATE_DIR/geometry.json" "$CANDIDATE_DIR/source-proof.json"

berlin-city-mlod export "$CANDIDATE_DIR/geometry.json" "$CANDIDATE_DIR/mlod" \
  berlin_debe01yyk0002thr berlin_debe01yyk0003rvu
```

The transformation and Rust export were repeated with identical geometry, receipt and both MLODs. The original source blocked both passage checks. The corrected source cleared both against all 539 models, preserved all 537 unrelated records exactly and retained the two model anchors, upper faces and indoor loot outside the cuts. The independent 2.50 m wide vehicle strip had zero road mesh gap to the reporting precision in either passage. The minimum vertical clearance from the WRP samples plus the authored 45 mm road offset was 4.236 m at the southwest wing and 4.264 m at the northeast wing.

| Source MLOD | SHA-256 |
| --- | --- |
| `berlin_debe01yyk0002thr.p3d` | `316016e0fdd1ca5762b70531e8a479b8bf40acadb05964acf9572b6ceee7ca0d` |
| `berlin_debe01yyk0003rvu.p3d` | `9e86805d01bd0e226378650971411860eca4f909e7b9e2629766eadc20690574` |

Binarize compiled both revised models. The independent ODOL check matched the collision and Roadway faces against the MLOD inputs. Both ODOL bounding boxes and model centres match the signed versions exactly, so the existing surveyed placement coordinates apply. Packaging with the combined world and driving through both passages in DayZ remain pending. [Native compiler and readback proof](proofs/potsdamer-am-karlsbad-odol.json)

The rebuilt Potsdamer tile includes both revised passages. All 539 compiled models passed collision readback and all 540 PBO members passed the content and signature checks with the local test key. The 537 unaffected MLOD sources stayed byte-identical. Binarize produced different ODOL bytes for 31 of the 539 models, and all 539 native bounds and centres matched their earlier values. The PBO keeps the same model paths and classes for use with the matching WRP. [Revised signed shard proof](proofs/potsdamer-am-karlsbad-signed-shard.json)
