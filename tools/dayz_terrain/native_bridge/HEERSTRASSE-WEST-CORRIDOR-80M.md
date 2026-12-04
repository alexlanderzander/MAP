# Surveyed Heerstraße corridor west of Stößenseebrücke

The source from station −200 to −120 fits the surveyed footprints and heights of the carriageway, cycleways and sidewalks. The fit uses 1,881 paired DGM1 and classified ALS ground controls, with corroborated bDOM cells where available. The previously accepted five-metre road profile remains fixed. Its largest Float32 re-triangulation comparison was 0.054 mm.

The independent readback covers 1,042 source triangles and 213 shared edges with identical endpoint heights. The highest slope after Float32 quantization is 9.948%. The greatest plan-boundary shift is 1.035 mm and the largest accepted survey residual is 19.98 cm. The fit models flush connections at the shared paving edges. Actual kerb heights remain open.

## Lateral transitions

The 214 external edges were checked at widths of 1, 2, 3, 4, 6 and 8 m with a 10% grade limit. Each accepted width uses paired DGM1 and class-2 ALS ground samples and an exact comparison with the intersected native terrain triangles. The wider checks retain the neighboring pavement footprints.

| Edges | Finding |
| ---: | --- |
| 4 | Sidewalk edges 87, 98, 102 and 163 have 1–2 m tapers within the shallow existing-terrain envelope. |
| 32 | Measured ground supports a taper at 9 cycleway and 23 sidewalk edges. Those tapers require regrading of the current terrain. |
| 86 | The sampled widths did not yield an accepted taper. At 81 of these edges all trials with agreeing ground measurements exceeded the grade limit. |
| 65 | Mapped roads, cycleways or sidewalks occupy the available path of the tested taper. |
| 27 | Ground agreement, clear outboard direction or surveyed extent is insufficient to evaluate a taper. |

At 19 edges, three independent direct traces to the neighboring proposed paved top all need a grade over 10%. Retaining, a stepped transition or revised levels need review if those exact surface heights and the local grade limit are retained. The highest required grade in that subset is 17.33%. The figures describe the proposed surface junctions. Surveyed wall and curb heights remain unavailable.

The support problem extends beyond the seams. Against the current roadbed, the modeled road, cycleway and sidewalk surfaces rise by up to 1.770, 2.266 and 3.826 m, respectively. The road surface also crosses up to 0.330 m below the existing terrain. The pending work includes ground relief, load-bearing support and tests against the retained road. The lateral screen shows geometric opportunities for shallow transitions. Engine collision and traversability remain unverified.

## Evidence and reproduction

The compact [verification receipt](proofs/heerstrasse-west-corridor-80m.json) gives SHA-256 values for the input surveys, source geometry, independent Float32 readback, retaining-edge lines and per-edge lateral measurements. Its paths are relative to the `berlin-native` directory. The working evidence is kept alongside the MAP repository and uses the existing Berlin DGM1 tile `378_5818` and classified ALS tile `378_5819`. The authority links and tile identities are in the receipts.

From the MAP checkout, the frozen source scripts can be run in a fresh sibling directory. The live world and archived evidence remain available for independent comparison.

```bash
native=$(realpath "$(git rev-parse --show-toplevel)/..")
batch="$native/test-prep/berlin-2026-city-batch"
source="$batch/heerstrasse-three-role-corridor.77Rtgh9h"
edge="$batch/heerstrasse-west-lateral-support.GMDU8ZQm"
check=$(mktemp -d "$batch/heerstrasse-west-corridor-check.XXXXXXXX")
python="$native/survival-input/.geo-venv/bin/python"
cp "$source"/{fit_three_roles.py,verify_corridor_float32.py} "$check/"
cp "$edge"/{verify_lateral_support.py,verify_neighbour_edges.py} "$check/"
"$python" -B "$check/fit_three_roles.py" --start -200
"$python" -B "$check/verify_corridor_float32.py" 200
"$python" -B "$check/verify_lateral_support.py"
"$python" -B "$check/verify_neighbour_edges.py"
```

The first two commands use the survey and fixed source profile. The last two intentionally reference the pinned, accepted corridor files when repeating the edge tests. Solver timing is part of the proof log. Use the geometry and measurements to compare a fresh solve with the accepted receipt.
