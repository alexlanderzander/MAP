# Surveyed roof check for the 359–390 floor sweep

The finished 32-tile entry-room sweep identified 465 unique buildings with `surveyed_roof_evidence_incomplete` across 30 tiles. The sampled 16 buildings span eight tiles and all five affected districts. The deterministic selector begins with district coverage and spreads the remaining tiles by grid distance. It picks models in opposite room-area bands where possible. The sample diagnoses failure modes. It does not estimate a citywide recovery rate.

## Observed roof coverage

Twelve whole floors passed the independent geometry and Rust editable-model audits, with zero repaired or invalid models. Their flat ceiling slabs lie entirely within the measured roof projection. Each passes the native terrain, entrance lintel, measured visuals and loot-slot checks. The largest retained microseam has an aggregate area of 0.008811 m². The greatest accepted native floor grade is 0.220469 against an unchanged 0.28 limit.

The raw survey of each sample fits the 1 mm boundary tolerance. `DEBE07YY90000EFl` still exceeds the independent area limit (0.061444 m² against 0.05 m², with maximum inscribed gap radius 0.489 mm). Its source remains held. Fifteen satisfy both coverage bounds and three of those lack clearance under the existing uniform ceiling design.

| Held building | Uniform ceiling deficit (m) | Lowest local roof-to-floor clearance (m) | Area below 2.7304 m local target (m²) |
| --- | ---: | ---: | ---: |
| `DEBE07AL15T000CE` | 0.072900 | 2.772303 | 0 |
| `DEBE01YYK0002LrZ` | 1.445443 | 1.766594 | 1.103298 |
| `DEBE01YYK0003zYn` | 2.622952 | 1.353159 | 0.462830 |

The 2.7304 m criterion includes passage clearance, slab thickness and model margins. Local height extrema were measured on the overlap of archived float32 roof planes and exact native-floor triangles. The measurement supports testing local ceiling patches at `DEBE07AL15T000CE`; the remaining 0.002652 m² seam, patch interfaces and closed collision still require verification. The other two models contain measured low roof surfaces over the proposed floor. All three original holds remain in place.

## Reproduction

Use this checkout with the same pinned source components, the prepared geospatial environment and the existing Rust editable-model reader. Run from the project workspace and choose a new output directory.

```sh
berlin="$PWD/work/berlin-native"
roof_tools=/absolute/path/to/this/roof_evidence
geo_python="$berlin/survival-input/.geo-venv/bin/python"
assets="$roof_tools/../.."
batch="$berlin/staging/whole-city-geometry-alkis-v2"
cache="$berlin/staging/whole-city-source-inventory/LoD2"
terrain="$berlin/staging/potsdamer-native-composition/berlinfull.wrp"
baseline="$berlin/test-prep/berlin-entry-room-after-358.JOCHud/sweep"
reader="$berlin/staging/native-mlod-follow-target/release/berlin-city-mlod"
out=/absolute/path/to/new/sample-output
export PYTHONPATH="$assets:$roof_tools/.."
"$geo_python" "$roof_tools/sample_new_roof_cohort.py" "$batch" "$cache" "$terrain" "$baseline" "$reader" "$out"
"$geo_python" "$roof_tools/inspect_held_sample_headroom.py" "$batch" "$terrain" \
  "$out/roof-plane-sample-proof.json" "$out/held-height-diagnosis.json"
```

The tracked proofs bind the original sweep, checked input geometry and official archives to sampled IDs, replacement source and Rust-reader receipts. Source model export and native or in-game acceptance are still separate steps.
