# Whole floors under measured Berlin roof planes

The existing-entrance run left 348 otherwise supported ground floors with incomplete roof projections. This audit opens each original CityGML archive, checks the bytes against the frozen tile receipt and compares all original `RoofSurface` projections with the source model. In the first 24 buildings, 23 had gaps less than 1 mm across in the official point coordinates. The remaining building had 7.449 m² without proven roof coverage. Most of the small gaps are where separate surveyed roof and façade surfaces meet.

The full floor keeps its established entrance, exact native-terrain support and surveyed footprint. Ceiling collision follows the measured overhead projections. An upper façade patch can contribute only where its actual plane lies above the entire required ceiling and occupies part of an otherwise missing roof projection. The authored ceiling leaves small survey seams open. The final collision ceiling must cover the room within a maximum 1 mm distance, and the total open ceiling area cannot exceed 0.05 m². Its triangulated faces remain within the measured overhead support. Roof height must still clear 2.58 m of floor-to-ceiling height plus the established thickness and numerical margin. The 160-component limit and the 0.28 native Roadway grade stay in effect. Surveyed roofs, façade geometry, lintels and placement anchors are carried through unchanged.

The source pilot accepted 18 of 24, including Berlin CityGML ID `DEBE00YY1zS000D5` with a 15,915.517 m² whole floor. Five had insufficient measured headroom and the 7.449 m² source gap was rejected. The existing Rust MLOD reader accepted all 18 source geometries without repairs. The complete result includes the exact 171-tile denominator and the audited set of disjoint replacement IDs. Signed addons and Windows traversal remain separate validation steps.
The geometry boundary checks leave a 0.3 mm modeled seam empty, reject an 8 cm unexplained opening and reject a low wing even when its seam is only 0.3 mm.
The completed sweep accepts 247 of 348 cases across 83 verified original tile archives. All 247 pass the Rust source reader without repairs. It holds 98 lower roofs and three cases with larger gaps in the original survey. These 247 additions combine with the prior 734 offline approvals to reach 54,234 of 60,240 eligible buildings, or 90.02988% within the frozen 171-tile scope. The sorted accepted IDs and all source model digests are recorded in `roof-sweep-proof.json`.

## Replay

Use the audited branch checkout alongside the active workspace. `prior` is the output directory from the existing-entrance sweep, including `progress.json` and the sealed tile directories. The `mlod` path points to the existing compiled source reader. It runs only `audit`, which checks model source files in read-only mode.

```bash
p="$PWD/work/berlin-native"
checkout="$p/test-prep/wholeroom-expansion-audit.ghjQMN/MAP"
assets="$checkout/tools/dayz_terrain/dayz_assets"
audit="$assets/full_floor_audit"
code="$audit/roof_evidence"
batch="$p/staging/whole-city-geometry-alkis-v2"
cache="$p/staging/whole-city-source-inventory/LoD2"
terrain="$p/staging/potsdamer-native-composition/berlinfull.wrp"
python="$p/survival-input/.geo-venv/bin/python"
prior="$p/test-prep/wholeroom-expansion-audit.ghjQMN/sweep"
replay="$p/test-prep/roof-evidence-replay"
mlod="$p/staging/native-mlod-follow-target/release/berlin-city-mlod"
mkdir -p "$replay"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$assets:$audit"
systemd-run --user --wait --pipe --unit=riffy-berlin-exact-roof-sweep-replay \
  -p CPUQuota=42% -p MemoryHigh=400M -p MemoryMax=500M -p Nice=14 -p IOWeight=16 \
  env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PYTHONPATH" "$python" "$code/sweep_roofs.py" \
  "$batch" "$cache" "$terrain" "$prior" "$replay/sweep"
"$python" "$code/prove_roof_run.py" "$replay/sweep" "$audit/whole-floor-proof.json" \
  "$audit/collision-probe-proof.json" "$mlod" "$replay/roof-sweep-proof.json"
```

Replaying the sweep resumes any exact existing output folder. `--max-new-tiles 3` caps a window to three additional tiles. Tile directories seal only after the actual source geometry is written and verified again.
