#!/usr/bin/env python3
"""Fit a single-image CPU upscaler on a registered facade photo and export a 2× texture.

Usage: python model.py RECTIFIED_PHOTO OUTPUT_DIR
Dependencies: numpy, Pillow. Geometry and hidden facade regions are outside this model.
"""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

import numpy as np
from PIL import Image, ImageOps


RADIUS = 2
SEED = 731
RIDGE = 0.0001
MAX_TRAIN_PATCHES = 16000
MAX_INPUT_PIXELS = 4_194_304


def source_regions(image):
    """Split before resampling, with a gap to isolate adjacent building details."""
    width, height = image.size
    length = max(width, height)
    if min(width, height) < 32 or length < 128:
        raise ValueError("Photo needs a short edge of ≥32 pixels and a long edge of ≥128.")
    first = 2 * int(length * 0.55 / 2)
    second = 2 * int(length * 0.77 / 2)
    regions = {}
    for name, begin, end in (("train", 0, first - 4), ("validation", first + 4, second - 4),
                             ("test", second + 4, length)):
        end -= (end - begin) % 2
        box = ((begin, 0, end, height - height % 2) if width >= height else
               (0, begin, width - width % 2, end))
        regions[name] = box
    return regions


def bicubic(image):
    return image.resize((2 * image.width, 2 * image.height), Image.Resampling.BICUBIC)


def to_float(image):
    return np.asarray(image, dtype=np.float32) / 255.0


def neighborhoods(image):
    pixels = to_float(image)
    padded = np.pad(pixels, ((RADIUS, RADIUS), (RADIUS, RADIUS), (0, 0)), mode="edge")
    size = 2 * RADIUS + 1
    return np.lib.stride_tricks.sliding_window_view(padded, (size, size), axis=(0, 1))


def features(patches):
    """Channel-shared linear filters on centered local 5×5 patches."""
    centered = patches - patches[..., RADIUS:RADIUS+1, RADIUS:RADIUS+1]
    return centered.reshape(-1, (2 * RADIUS + 1) ** 2)


def degraded(target):
    return target.resize((target.width // 2, target.height // 2), Image.Resampling.LANCZOS)


def fit(target):
    low = degraded(target)
    errors = to_float(target) - to_float(bicubic(low))
    # Each low-resolution pixel predicts residuals for four high-resolution pixels.
    residuals = errors.reshape(low.height, 2, low.width, 2, 3).transpose(0, 2, 4, 1, 3)
    height, width = low.height - 2 * RADIUS, low.width - 2 * RADIUS
    count = height * width
    ids = np.random.default_rng(SEED).choice(count, min(MAX_TRAIN_PATCHES, count), replace=False)
    y, x = ids // width + RADIUS, ids % width + RADIUS
    inputs = features(neighborhoods(low)[y, x]).astype(np.float64)
    outputs = residuals[y, x].reshape(-1, 4).astype(np.float64)
    gram = inputs.T @ inputs
    gram.flat[::gram.shape[0] + 1] += RIDGE * len(inputs)
    weights = np.linalg.solve(gram, inputs.T @ outputs)
    return weights.astype(np.float32), len(ids)


def predict(image, weights):
    base = to_float(bicubic(image))
    patches = neighborhoods(image)
    # Strip processing bounds the largest temporary feature array.
    rows = max(1, min(32, 40_000 // image.width))
    for y in range(0, image.height, rows):
        stop = min(y + rows, image.height)
        delta = features(patches[y:stop]) @ weights
        delta = delta.reshape(stop - y, image.width, 3, 2, 2).transpose(0, 3, 1, 4, 2)
        base[y * 2:stop * 2] += delta.reshape((stop-y) * 2, image.width * 2, 3)
    return Image.fromarray((np.clip(base, 0, 1) * 255).round().astype(np.uint8))


def measure(candidate, target):
    # Ignore four-pixel resampling borders, including the independently cropped split edges.
    expected = to_float(target)[4:-4, 4:-4]
    actual = to_float(candidate)[4:-4, 4:-4]
    mse = float(np.mean((actual - expected) ** 2, dtype=np.float64))
    return {"mse": mse, "psnr_db": -10 * math.log10(mse) if mse else None}


def run(source, output):
    with Image.open(source) as raw:
        if raw.width * raw.height > MAX_INPUT_PIXELS:
            raise ValueError(f"Split the rectified input into tiles of at most {MAX_INPUT_PIXELS} pixels.")
        image = ImageOps.exif_transpose(raw).convert("RGB")
    regions = source_regions(image)
    weights, count = fit(image.crop(regions["train"]))
    metrics = {}
    for name in ("validation", "test"):
        target = image.crop(regions[name])
        low = degraded(target)
        metrics[name] = {"bicubic": measure(bicubic(low), target),
                         "model": measure(predict(low, weights), target)}
    validation = metrics["validation"]
    selected = "model" if validation["model"]["mse"] < validation["bicubic"]["mse"] else "bicubic"
    facade = predict(image, weights) if selected == "model" else bicubic(image)
    with source.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    report = {
        "algorithm": "single-image ridge residual upscaler, four 5x5 subpixel filters",
        "trained": True, "inference_ran": True, "selected": selected, "scale": 2,
        "input_sha256": digest, "source_size": image.size, "output_size": facade.size,
        "region_xyxy": regions, "training_patches": count, "ridge": RIDGE, "seed": SEED,
        "evaluation": metrics,
        "metric_note": "PSNR in RGB on synthetic 2x downsampling of withheld original pixels; null means zero MSE.",
        "selection_rule": "Lower validation MSE wins; ties use bicubic. Test area is reporting-only.",
        "evidence_scope": "Enhanced pixels are estimates. No new real facade detail was measured.",
        "weights_25_by_4": weights.tolist(),
    }
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as staging:
        staged = Path(staging)
        facade.save(staged / "facade.png")
        (staged / "metrics.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        for filename in ("facade.png", "metrics.json"):
            os.replace(staged / filename, output / filename)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = run(args.source, args.output)
    print(json.dumps({key: report[key] for key in ("selected", "source_size", "output_size", "evaluation")}))
