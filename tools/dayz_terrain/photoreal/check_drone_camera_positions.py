#!/usr/bin/env python3
"""Measure how well original DJI photo telemetry aligns a local COLMAP model."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np
import pycolmap
from pyproj import Transformer


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def camera_telemetry(path):
    keys = ["Xmp.drone-dji." + name for name in ("GpsLatitude", "GpsLongitude", "RelativeAltitude")]
    key_options = [option for key in keys for option in ("-K", key)]
    output = subprocess.run(["exiv2", *key_options, "-Pkv", str(path)],
                            capture_output=True, check=True, text=True).stdout.splitlines()
    fields = dict(line.split(maxsplit=1) for line in output)
    if fields.keys() != set(keys) or len(output) != 3:
        raise ValueError(f"Expected DJI latitude, longitude and relative altitude in {path.name}")
    latitude, longitude, height = (float(fields[key]) for key in keys)
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180 and np.isfinite(height)):
        raise ValueError(f"Invalid DJI telemetry in {path.name}")
    return longitude, latitude, height


def fit_similarity(local, target):
    local_center, target_center = local.mean(0), target.mean(0)
    left, right = local - local_center, target - target_center
    u, _, vt = np.linalg.svd(left.T @ right)
    signs = np.diag([1, 1, np.linalg.det(u @ vt)])
    rotation = u @ signs @ vt
    scale = np.sum((left @ rotation) * right) / np.sum(left ** 2)
    if np.linalg.matrix_rank(left) < 3 or not (np.isfinite(scale) and scale > 0):
        raise ValueError("DJI fit needs a nondegenerate set of camera positions")
    return scale, rotation, target_center - scale * (local_center @ rotation)


def horizontal_errors(local, target, transform):
    scale, rotation, offset = transform
    return np.linalg.norm((scale * local @ rotation + offset - target)[..., :2], axis=-1)


def roof_checks(path, transform):
    tracks = json.loads(path.read_text())
    if tracks["format"] != "berlin-grunewald-multi-view-control-probe-1":
        raise ValueError("Unrecognized triangulated roof tracks")
    residuals = {}
    for name, row in tracks["measurements"].items():
        local = np.array(row["localPointXYZ"], dtype=float)
        target = np.array(row["surveyCoordinatesENH"], dtype=float)
        if local.shape != (3,) or target.shape != (3,) or not np.isfinite([local, target]).all():
            raise ValueError(f"Invalid roof check point {name}")
        residuals[name] = {"horizontalDifferenceM": float(horizontal_errors(local, target, transform)),
                           "heldOutImageErrorsPx": row["heldOutErrorsPixels"]}
    return {"tracksSha256": sha256(path), "assumesSameLocalFrameAsModel": True,
            "checksNotUsedInFit": residuals}


def verify(args):
    reconstruction = pycolmap.Reconstruction(args.model)
    photo_probe = json.loads(args.photos.read_text())
    photos = photo_probe["probe"]["photoSha256"]
    if not reconstruction.is_valid() or len(photos) < 5:
        raise ValueError("A valid reconstruction and five or more original photos are required")
    centers = {image.name: image.projection_center() for image in reconstruction.images.values() if image.has_pose}
    if not photos.keys() <= centers.keys():
        raise ValueError("Not all original photos are registered in the reconstruction")
    project = Transformer.from_crs(4326, 25833, always_xy=True)
    names = sorted(photos)
    local, target = [], []
    for name in names:
        if Path(name).name != name or sha256(args.originals / name) != photos[name]:
            raise ValueError(f"Original source photo hash mismatch for {name}")
        lon, lat, height = camera_telemetry(args.originals / name)
        local.append(centers[name])
        target.append((*project.transform(lon, lat, errcheck=True), height))
    local, target = np.array(local), np.array(target)
    transform = fit_similarity(local, target)
    fitted = horizontal_errors(local, target, transform)
    withheld = []
    for index in range(len(names)):
        used = np.arange(len(names)) != index
        holdout_fit = fit_similarity(local[used], target[used])
        withheld.append(horizontal_errors(local[index], target[index], holdout_fit))
    return {
        "format": "riffy-drone-telemetry-alignment-check-1",
        "modelFilesSha256": {path.name: sha256(path) for path in sorted(args.model.glob("*.bin"))},
        "photoSourcesSha256": sha256(args.photos),
        "horizontalCrs": "EPSG:25833",
        "verticalDatum": "DJI relative altitude with arbitrary zero. No NHN height was calculated.",
        "modelScaleMPerUnit": float(transform[0]),
        "cameraCount": len(names),
        "fittedHorizontalRmsM": float(np.sqrt(np.mean(fitted ** 2))),
        "heldOutHorizontalRmsM": float(np.sqrt(np.mean(np.square(withheld)))),
        "heldOutHorizontalMaxM": float(max(withheld)),
        "photos": {name: {"fittedM": float(onsample), "heldOutM": float(offsample)}
                   for name, onsample, offsample in zip(names, fitted, withheld, strict=True)},
        "roofChecks": roof_checks(args.roof_tracks, transform) if args.roof_tracks else None,
        "scope": "Horizontal agreement with image GPS tags. Each held-out camera position was excluded from its own fit. "
                 "This does not validate surveyed building geometry or produce a DayZ placement.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("originals", "model", "photos", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--roof-tracks", type=Path, help="Use roof observations in the same local frame as the model")
    args = parser.parse_args()
    try:
        receipt = verify(args)
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(receipt, stream, indent=2, allow_nan=False, sort_keys=True)
            stream.write("\n")
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Camera alignment check: {error}\n")


if __name__ == "__main__":
    main()
