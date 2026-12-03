#!/usr/bin/env python3
"""Test whether a continuous, locally obtained drone clip supports sparse 3D."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess

import pycolmap


def extract_frames(source, images, start, duration, interval):
    images.mkdir()
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-nostdin", "-ss", str(start), "-threads", "2",
            "-i", str(source), "-t", str(duration), "-an", "-filter_threads", "1",
            "-vf", f"fps=1/{interval},scale=1280:-2:force_original_aspect_ratio=decrease",
            "-q:v", "2", "-threads", "1", str(images / "frame-%04d.jpg"),
        ],
        check=True,
    )
    frames = sorted(images.glob("frame-*.jpg"))
    if len(frames) < 10:
        raise ValueError(f"Only {len(frames)} frames decoded from the requested shot")
    return frames


def reconstruct(frames, output):
    database = output / "frames.db"
    models = output / "models"
    models.mkdir()
    cpu = pycolmap.Device.cpu
    extraction = pycolmap.FeatureExtractionOptions()
    extraction.num_threads = 2
    extraction.sift.max_num_features = 3000
    pycolmap.extract_features(
        database, frames[0].parent, camera_mode=pycolmap.CameraMode.SINGLE,
        extraction_options=extraction, device=cpu,
    )
    matching = pycolmap.FeatureMatchingOptions()
    matching.num_threads = 2
    pairing = pycolmap.SequentialPairingOptions()
    pairing.overlap = 6
    pairing.num_threads = 2
    pycolmap.match_sequential(database, matching, pairing, device=cpu)
    options = pycolmap.IncrementalPipelineOptions()
    options.num_threads = 2
    options.max_num_models = 6
    return pycolmap.incremental_mapping(database, frames[0].parent, models, options)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--start", type=float, default=0.)
    parser.add_argument("--duration", type=float, required=True)
    parser.add_argument("--interval", type=float, default=4.)
    args = parser.parse_args()
    if (not all(math.isfinite(v) for v in (args.start, args.duration, args.interval))
            or args.start < 0 or args.interval <= 0 or not 10 <= args.duration / args.interval <= 180):
        parser.error("Choose a nonnegative start and an interval yielding 10 to 180 sampled frames")
    args.output.mkdir()
    with args.source.open("rb") as source:
        checksum = hashlib.file_digest(source, "sha256").hexdigest()
    frames = extract_frames(args.source, args.output / "frames", args.start, args.duration, args.interval)
    models = reconstruct(frames, args.output)
    report = {
        "videoSha256": checksum,
        "startSeconds": args.start,
        "durationSeconds": args.duration,
        "intervalSeconds": args.interval,
        "inputImages": len(frames),
        "colmapVersion": pycolmap.__version__,
        "isGeoreferenced": False,
        "reconstructions": [
            {"id": key, "registeredImages": model.num_reg_images(), "points3D": model.num_points3D(),
             "meanReprojectionErrorPixels": model.compute_mean_reprojection_error(),
             "meanTrackLength": model.compute_mean_track_length()}
            for key, model in sorted(models.items())
        ],
    }
    if models:
        best = max(models.values(), key=lambda model: (model.num_reg_images(), model.num_points3D()))
        best.export_PLY(args.output / "sparse.ply")
    with (args.output / "probe.json").open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2, allow_nan=False)
        file.write("\n")
    if not models:
        raise SystemExit("COLMAP could not reconstruct a 3D model from the sampled shot")


if __name__ == "__main__":
    main()
