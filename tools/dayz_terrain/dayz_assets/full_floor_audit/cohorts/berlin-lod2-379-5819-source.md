# Charlottenburg source cohort for LoD2_379_5819

This 278-model tile adjoins the signed LoD2_380_5819 shard to the west. It adds seven previously approved whole floors and five from the roof audit. The other 266 source records and the hashes of their reusable editable models are unchanged. The model reader accepts all 278 combined models and all twelve replacement-only models without corrections.

The signed WRP input references 14 city tiles. The five-tile west build and six-tile Wannsee promotion reserve seven other distinct tiles between them. The 278 proposed source IDs, game classes and normalized model paths have no overlap with either set. All 8,099 local native terrain vertices in the footprint search region match between the source analysis WRP and the current editable world. Both placement runs against the current editable world yielded identical transforms and the same 61 stock proxy removal IDs. This cohort contains 146 whole floors, 15 partial entry rooms and 2,616 checked source loot locations. Native loot integration and gameplay remain pending.

## Files for the next build

The staged input is under `work/berlin-native/test-prep/berlin-charlottenburg-floor-cohort-379-5819` relative to the shared workspace. The editable baseline is `work/berlin-native/staging/whole-city-mlod-alkis-v2-visual-corner/LoD2_379_5819`.

- `geometry/LoD2_379_5819/geometry.json` is the complete, verified 278-model source. SHA-256 `00f5a158e2b59e0ae0ca90c1638a01ccc18eeb206f52f66d71f1dbde96d504a3`.
- `replacement-only-geometry.json` is the twelve-model input for the existing editable MLOD writer. SHA-256 `8a6c9e4f4444dc8c008e1a9d66761b48bace594ffb08b46065fa1a9c13aef19c`.
- `unchanged-mlods.tsv` binds the 266 reusable files to the Visual-Corner baseline. SHA-256 `497e994e7bea2430ebae1806322a5cbfd9aedd76b5ac6b61721d659c0273c27a`.
- `candidate-stock-plan/` records the independent source placement check against the editable WRP with SHA-256 `955edf23eb4d33c24b4bbc2bcf4a88eb27a199602e9dd962a48e2605a094382c`.

Read `berlin-lod2-379-5819-source-proof.json` for the two exact approval sets and their source digests. Both subsets were approved against the same frozen geometry. The source stage uses their union as a replacement map by CityGML ID, with each selected model retaining its original path, class, surveyed geometry and position.

Generate the twelve editable replacements from `replacement-only-geometry.json` when the next build window is available. Replace only their rows and files in the complete editable manifest, retain the pinned baseline classes file, and bind the complete manifest to the merged `geometry.json`. Compile and sign one LoD2_379_5819 shard from that complete input. Use the same editable WRP for the prepared proxy plan or recompute it if the editable world has advanced.

`stage_source_cohort.py` recreates the source packet from the area, base export, approval files, current WRP and pinned indexes. Pass both reserved editable roots to `--reserved-mlod-root`. The stage invokes the model source reader and placement planner, then seals the directory after both checks pass.
