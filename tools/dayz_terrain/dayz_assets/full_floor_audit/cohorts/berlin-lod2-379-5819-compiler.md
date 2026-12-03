# Charlottenburg compiler input for LoD2_379_5819

The standalone compiler input contains all 278 editable MLOD P3Ds in `compiler-input/project/riffy/berlinfull/models/city/lod2_379_5819/`. Twelve files were exported from the approved whole-floor delta. The other 266 files match the original Visual-Corner baseline hashes. All 278 P3Ds were physically reread through the Rust MLOD comparator, with matching LOD geometry and statistics. The complete input also matches all 278 anchored placement rows. The model paths, classes, templates and terrain-builder placement text preserve the verified source cohort.

The 278 compiler models and four compiler files use independent Btrfs reflink inodes. The cloned Proton P: and Z: drives resolve to this compiler input. `inputs.sha256` verifies all 282 files at their final paths and the compiler output is empty. The expected archive is `berlin_city_lod2_379_5819.pbo`, with 278 compiled models and one configuration. Native compilation and signing remain pending.

The previous stock plan binds the placements and 61 proxy removal IDs to editable WRP SHA `955edf23eb4d33c24b4bbc2bcf4a88eb27a199602e9dd962a48e2605a094382c`. Recompute the stock plan when using a newer editable WRP.

## Reproduce the compiler input

Run from the shared workspace. The compiler seed is the separate, completed west four-tile build. The staging helper only uses the editable MLOD reader and writer. The final checksum list contains absolute paths, so recreate this input when moving to another machine.

```bash
p="$PWD/work/berlin-native"
t="$p/test-prep"
audit="$t/berlin-charlottenburg-compiler-git/tools/dayz_terrain/dayz_assets/full_floor_audit"
out="$t/berlin-charlottenburg-compiler-ready-379-5819"
nice -n 17 ionice -c3 env PYTHONDONTWRITEBYTECODE=1 \
  "$p/survival-input/.geo-venv/bin/python" "$audit/stage_cohort_mlods.py" \
  --source "$t/berlin-charlottenburg-floor-cohort-379-5819" \
  --source-proof-sha256 bb05ac1c899fa92e7eeb3cd70bc1d9b8018a3e6e70922cb6de657d8dea6936b7 \
  --baseline "$p/staging/whole-city-mlod-alkis-v2-visual-corner/LoD2_379_5819" \
  --compiler-seed "$p/staging/berlin-west-next-four-native-batch" \
  --exporter "$p/staging/native-mlod-follow-target/release/berlin-city-mlod" \
  --output "$out"
sha256sum --strict --quiet --check "$out/compiler-input/inputs.sha256"
```

The tracked compiler receipt records the combined manifest, input pins and physical checks. The accompanying TSV lists the actual compiler input binaries and their verified transforms.
