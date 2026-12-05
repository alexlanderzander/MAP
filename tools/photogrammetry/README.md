# Landmark photogrammetry pipeline

One command turns a drone-video segment into a georeferenced, cropped, textured model:
`landmark_pipeline.py TOOLS.json segments.json NAME` → `runs/NAME/out/NAME.glb` (universal: LOD0-2 + `COL_n`
collision boxes), `NAME.p3d` (DayZ MLOD: resolutions 0/2/8, Geometry/View/Fire from the boxes) and `NAME_co.paa`.

| step | tool | what happens |
|---|---|---|
| frames | ffmpeg | fps sampling, bottom 16 % cropped (watermark), 2560 px |
| sparse | COLMAP | features, sequential matching, mapper (largest model) |
| dense | OpenMVS | undistort, densify (level 2), mesh, texture |
| align | `align.py` | up from level-horizon cameras + vertical walls, ground level, scale/heading/position by matching the official ALKIS footprint (IoU + walls on the outline) |
| align | `parts.py` | footprint covered by oriented boxes as high as the scan → collision |
| export | `blender_landmark.py` | crop to footprint + 2 m, drop floating islands, decimate, new UVs, bake the photo texture, glTF + P3D |
| export | `render_check.py` | 4-view check sheet (Cycles CPU) |
| paa | ImageToPAA | DayZ texture |

No manual step besides the segment list (`segments.json`) and the landmark point (`make_landmarks.py`).
Everything is CLI/headless: the same scripts run on the Windows PC (`tools.windows.json`) and in a Linux
container with CUDA COLMAP/OpenMVS (set `"gpu": true`, drop `image_to_paa` or use a PAA converter).
Runs with a fit score < 0.35 are marked `needs_review` in `pipeline.json` and are not placed automatically.
Run heavy steps on the PC or in the cloud, never on the laptop.
