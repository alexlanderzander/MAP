# LoD2_390_5816 covered collision component

The frozen Rust audit rejected `berlin_debe02yy400000hw` on zero-based collision component 12. Its three local plan points lie on the same straight segment at X = −8.458 m, with Z from 18.5475 to 18.5515 m. Component 19 has that full segment as an edge and the same closed Y interval, −0.5 to 15.657 m. The [machine-readable proof](berlin-390-5816-covered-collision.json) tests both authored decimal coordinates and stored Float32 coordinates using exact rational half-plane arithmetic. The removed component covers zero plan area and its entire closed vertical surface is already covered by component 19.

The derivative removes component 12 and its paired height record. It keeps all 1,243 buildings. All 1,242 other model rows, placement bytes, coverage bytes, and identity bytes match the source. The original source checkpoint remains intact. Rust reproduces the failure on the original model and accepts the corrected model. The same exporter independently recognizes the existing covered duplicate at component 1. Two separate exports produce identical MLOD bytes and read back 40 collision prisms, with all six LODs matching the authored export manifest. The complete tile native build and DayZ runtime checks remain pending.

## Reproduce the focused check

From the Berlin workspace with the original source checkpoint and frozen exporter available, run Python 3.11 or later. Set `map` to the MAP checkout containing this proof and choose a new output directory.

```bash
p="$PWD/work/berlin-native"
map="$p/MAP"
python3 "$map/tools/dayz_terrain/native_build/seal_berlin_390_5816_covered_collision.py" \
  --source-tile "$p/staging/whole-city-geometry-alkis-v2/LoD2_390_5816" \
  --exporter "$p/staging/native-mlod-follow-target/release/berlin-city-mlod" \
  --output "$p/test-prep/berlin-390-5816-covered-collision-check"
```

## Whole-tile editable readback

The repaired checkpoint passed the standard Rust batch verifier with 1,243 models and zero failures. A separate serial pass decoded every MLOD and matched all LOD counts against the export manifest. The model payloads sum to 269,126,162 bytes. The separately exported model batch and direct export have byte-identical manifests. These checks cover editable MLOD; native ODOL and in-game validation are still pending. [Full-tile receipt](berlin-390-5816-full-mlod-readback.json)

## Resume after the prior range

The prior verified range stopped at `LoD2_390_5824`, with the isolated correction filling its one failed tile. The same Rust writer and eight sealed successor checkpoints cover `LoD2_390_5824` through `LoD2_390_5831`, with 6,597 source models. Resume in a fresh output directory so the prior range and correction retain their original receipts. [Pinned successor preflight](berlin-390-5824-mlod-successor-preflight.json)

```bash
p="$PWD/work/berlin-native"
release="$p/staging/native-mlod-follow-target/release"
nice -n 19 ionice -c3 "$release/berlin-city-mlod-batch" \
  "$p/staging/whole-city-geometry-alkis-v2" \
  "$p/staging/whole-city-mlod-alkis-v2-visual-corner-from-390-5824" \
  "$release/berlin-city-mlod" --from-tile LoD2_390_5824 --max-tiles 8
```
