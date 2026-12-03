# Kollisionskörper großer Berliner Außenmodelle zusammenfassen

`compact_city_tile.py` verarbeitet ausgewählte amtliche Gebäude aus einer versiegelten LoD2-Kachel. Das Werkzeug verbindet Dreiecksprismen an gemeinsamen Rändern, wenn ihre Vereinigung konvex ist. Die Prüfung verwendet sowohl die Koordinaten der Quelle als auch die f32-Koordinaten des P3D-Formats. Die Oberfläche bleibt in beiden Fällen topologisch gleich. Modelle mit Innenboden, Eingang oder Loot werden abgewiesen. Die Ableitung erhält die amtliche ID, den Modellpfad, die Klasse, die Lage und die sichtbaren Flächen.

## LoD2_383_5824 reproduzieren

```bash
p="$PWD/work/berlin-native"
tools="$p/MAP/tools/dayz_terrain"
python="$p/survival-input/.geo-venv/bin/python"
exporter="$p/staging/native-mlod-follow-target/release/berlin-city-mlod"
tile=LoD2_383_5824
source="$p/staging/whole-city-geometry-alkis-v2/$tile"
scratch=$(mktemp -d "$p/test-prep/collision-compact.XXXXXX")
mkdir "$scratch/exported"

"$python" -B "$tools/dayz_assets/compact_city_tile.py" prepare \
  "$source" "$scratch/compacted/$tile" \
  --source-checkpoint-sha256 69700a8b95eeec525b70309646679d06d0487512e43d9b2e4e6ca3dfac46c631 \
  DEBE12YYJ0001w72
"$exporter" export "$scratch/compacted/$tile/geometry.json" "$scratch/exported/$tile"
"$python" -B "$tools/dayz_assets/compact_city_tile.py" seal-export \
  "$scratch/compacted/$tile" "$scratch/exported/$tile"
```

Alle vier Gebäude wurden exportiert. Bei `DEBE12YYJ0001w72` gingen 781 Kollisionskörper in 214 über. Die Vereinigungen der geschriebenen Geometry-, View-Geometry- und Fire-Geometry-Grundflächen stimmen exakt mit der Quelle überein. Alle 4.012 sichtbaren Flächen dieses Gebäudes, die 62 Roadway-Flächen der anderen drei Gebäude und die Originaltransformationen wurden geprüft. Die drei anderen P3Ds und die gesamte `placements.json` sind bytegleich mit ihren Ausgangsdateien. [Geometrie- und MLOD-Nachweis](proofs/large-collision-compact-383-5824.json)

## Compiler-Eingabe

```bash
seed="$p/staging/berlin-west-next-four-native-batch"
stage="$scratch/compiler-input"
"$python" -B "$tools/native_build/stage_city_batch.py" \
  "$scratch/exported" "$seed" "$stage" "$tile" --reflink
ln -sfn "$stage/project" "$stage/compat/pfx/dosdevices/p:"
ln -sfn "$stage" "$stage/compat/pfx/dosdevices/z:"
sha256sum --strict --quiet --check "$stage/inputs.sha256"
```

Im vorhandenen isolierten Build wurden die acht Eingabedateien, die geklonten Laufwerksabbildungen und die LODs aller vier Modelle erneut geprüft. Die Modelle verwenden die amtliche `placements.json`. Die spätere WRP-Zusammenstellung kann dieselbe Datei verwenden. Binarisierung, Signierung und Spielprüfung stehen aus. [Compiler-Eingabenachweis](../native_build/proofs/berlin-lod2-383-5824-compiler-ready.json)
