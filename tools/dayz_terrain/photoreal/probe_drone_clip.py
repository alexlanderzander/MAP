#!/usr/bin/env python3
"""Test sparse 3D reconstruction from a local drone clip or still photos."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess

import pycolmap


PHOTO_EDGE = 1920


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


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def prepare_photos(sources, images):
    images.mkdir()
    prepared = []
    for source in sources:
        output = images / source.name
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-nostdin", "-threads", "1", "-i", str(source),
                "-filter_threads", "1", "-vf",
                f"scale='min(iw,{PHOTO_EDGE})':'min(ih,{PHOTO_EDGE})':force_original_aspect_ratio=decrease",
                "-frames:v", "1", "-q:v", "2", "-threads", "1", "-update", "1", str(output),
            ],
            check=True,
        )
        prepared.append(output)
    return prepared


def reconstruct(frames, output, still_photos):
    database = output / "frames.db"
    models = output / "models"
    models.mkdir()
    cpu = pycolmap.Device.cpu
    extraction = pycolmap.FeatureExtractionOptions()
    extraction.num_threads = 2
    extraction.sift.max_num_features = 3000
    pycolmap.extract_features(
        database, frames[0].parent, image_names=[frame.name for frame in frames],
        camera_mode=pycolmap.CameraMode.AUTO if still_photos else pycolmap.CameraMode.SINGLE,
        extraction_options=extraction, device=cpu,
    )
    matching = pycolmap.FeatureMatchingOptions()
    matching.num_threads = 2
    if still_photos:
        pairing = pycolmap.ExhaustivePairingOptions()
        pairing.block_size = 10
        pycolmap.match_exhaustive(database, matching, pairing, device=cpu)
    else:
        pairing = pycolmap.SequentialPairingOptions()
        pairing.overlap = 6
        pairing.num_threads = 2
        pycolmap.match_sequential(database, matching, pairing, device=cpu)
    options = pycolmap.IncrementalPipelineOptions()
    options.num_threads = 2
    options.max_num_models = 6
    if still_photos:
        options.min_model_size = 3
    return pycolmap.incremental_mapping(database, frames[0].parent, models, options)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--still-photos", action="store_true", help="Source is a directory of 4 to 40 photos")
    parser.add_argument("--start", type=float)
    parser.add_argument("--duration", type=float)
    parser.add_argument("--interval", type=float)
    args = parser.parse_args()
    if args.still_photos:
        if not args.source.is_dir() or any(v is not None for v in (args.start, args.duration, args.interval)):
            parser.error("Still photos need a directory source and no video timing arguments")
        photos = sorted(path for path in args.source.iterdir()
                        if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg", ".png"})
        if not 4 <= len(photos) <= 40:
            parser.error("Choose 4 to 40 overlapping photos")
        report = {"photoSha256": {path.name: sha256(path) for path in photos},
                  "maximumImageEdgePixels": PHOTO_EDGE}
        args.output.mkdir()
        frames = prepare_photos(photos, args.output / "frames")
    else:
        start = 0. if args.start is None else args.start
        interval = 4. if args.interval is None else args.interval
        duration = args.duration
        if (duration is None or not all(math.isfinite(v) for v in (start, duration, interval))
                or start < 0 or interval <= 0 or not 10 <= duration / interval <= 180):
            parser.error("Choose a nonnegative start and an interval yielding 10 to 180 sampled frames")
        report = {"videoSha256": sha256(args.source), "startSeconds": start,
                  "durationSeconds": duration, "intervalSeconds": interval}
        args.output.mkdir()
        frames = extract_frames(args.source, args.output / "frames", start, duration, interval)
    models = reconstruct(frames, args.output, args.still_photos)
    report.update({
        "inputImages": len(frames),
        "colmapVersion": pycolmap.__version__,
        "isGeoreferenced": False,
        "reconstructions": [
            {"id": key, "registeredImages": model.num_reg_images(), "points3D": model.num_points3D(),
             "meanReprojectionErrorPixels": model.compute_mean_reprojection_error(),
             "meanTrackLength": model.compute_mean_track_length()}
            for key, model in sorted(models.items())
        ],
    })
    if args.still_photos:
        for result in report["reconstructions"]:
            model = models[result["id"]]
            result["registeredPhotoNames"] = sorted(model.image(key).name for key in model.reg_image_ids())
    if models:
        best = max(models.values(), key=lambda model: (model.num_reg_images(), model.num_points3D()))
        best.export_PLY(args.output / "sparse.ply")
    with (args.output / "probe.json").open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2, allow_nan=False)
        file.write("\n")
    if not models:
        raise SystemExit("COLMAP could not reconstruct a 3D model from these images")


if __name__ == "__main__":
    main()
