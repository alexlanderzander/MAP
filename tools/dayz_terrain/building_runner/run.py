"""Generate one photo-registered, georeferenced DayZ building on a CPU runner."""
import argparse
import hashlib
import json
from math import dist
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
FACADES = HERE.parent / "dayz_assets" / "photo_facades"
sys.path.insert(0, str(FACADES))
import build_haus_huth_preview as survey

from facade_texture import render_preview, write_paa
from geometry import add_door
from model import run as fit_texture
from photo import prepare_haus_huth_photo

PAA_NAME = "haus_huth_fontaneplatz_co.paa"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def product_hashes(directory):
    return {path.relative_to(directory).as_posix(): digest(path)
            for path in sorted(directory.rglob("*")) if path.is_file() and path != directory / "receipt.json"}


def run(args):
    target = args.out.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    area = HERE.parents[2] / "DataSources/berlin_dayz_area.json"
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp)
        inputs = stage / "inputs"
        subprocess.run([sys.executable, str(HERE / "geometry.py"), "--prepare-only", "--out", str(inputs)], check=True)
        doc = read(inputs / "geometry.json")
        building, = doc["buildings"]
        if building["cityGmlId"] != survey.CITY_GML_ID:
            raise ValueError("The reference photo is registered to a different building")

        args.cache.mkdir(parents=True, exist_ok=True)
        work = stage / "result"
        work.mkdir()
        preview = work / "preview"
        preview.mkdir()
        prepare_haus_huth_photo(args.cache.resolve(), preview, args.photo)
        rectified = preview / survey.TEXTURE_FILE
        fingerprint_files = [*sorted(HERE.glob("*.py")), FACADES / "build_haus_huth_preview.py", area,
                             HERE / "requirements.txt", HERE.parent / "native_doors/prepare_door.py",
                             HERE.parent / "photoreal/terrain_paa.py", preview / "photo-evidence.json",
                             inputs / "geometry.json", inputs / "placement.json", rectified, args.exporter, args.door_exporter]
        fingerprint = hashlib.sha256("".join(digest(path) for path in fingerprint_files).encode()).hexdigest()
        if target.exists():
            receipt = read(target / "receipt.json")
            if fingerprint != receipt["fingerprint"] or receipt["products"] != product_hashes(target):
                raise ValueError("Existing result differs from its inputs or checksum receipt; choose a new --out")
            print("Reused verified output:", target)
            return
        started = time.monotonic()
        for item in inputs.iterdir():
            if item.is_file():
                shutil.copy2(item, work / item.name)

        model = fit_texture(rectified, work / "model")
        selected = work / "model" / "facade.png"
        _, strip = survey.write_model(building, preview)
        material = preview / survey.MATERIAL_FILE
        material.write_text(material.read_text().replace(survey.TEXTURE_FILE, "../model/facade.png"))
        render_preview(building, strip, selected, work / "preview.png")
        building["visualSurfaces"].append({
            "kind": "registered_facade", "color": [1, 1, 1, 1], "vertices": strip,
            "faces": [[0, 1, 2], [0, 2, 3]],
            "image": {"filename": PAA_NAME, "uv": [[0, 1], [1, 1], [1, 0], [0, 0]]},
        })
        textured = work / "textured-geometry.json"
        write(textured, doc)
        native = work / "native"
        subprocess.run([str(args.exporter.resolve()), "export", str(textured), str(native)], check=True)
        p3d_info, = read(native / "manifest.json")["buildings"]
        asset = native / p3d_info["file"]
        if digest(asset) != p3d_info["sha256"] or asset.read_bytes()[:4] != b"MLOD":
            raise ValueError("Native model failed its artifact hash or MLOD check")
        texture_path = asset.with_name(PAA_NAME)
        texture_info = write_paa(selected, texture_path)
        if PAA_NAME.encode() not in asset.read_bytes():
            raise ValueError("Photo texture was omitted from the DayZ model")
        door = add_door(textured, native, work / "door", args.door_exporter)
        e, n, h = building["originUtm"]
        west, south, _, _ = read(area)["bbox"]
        expected = [e - west, h, n - south]
        documented = [21705.095, 34.624, 22820.355]
        xyz = p3d_info["dayzXYZ"]
        err = dist(expected, xyz)
        previous = dist(documented, xyz)
        if err > 0.001 or previous > 0.002:
            raise ValueError(f"DayZ anchor differs from CRS or published placement: {err}, {previous} m")
        report = {
            "cityGmlId": building["cityGmlId"], "world": "berlinfull", "dayzXYZ": xyz, "originUtm": [e, n, h],
            "crs": "EPSG:25833", "axisTransformResidualMetres": err, "knownAnchorResidualMetres": previous,
            "lods": p3d_info["lods"], "collisionComponents": p3d_info["collisionComponents"],
            "geometrySource": building.get("footprintBasis"), "photoCoverage": "upper Fontaneplatz wall strip",
            "selectedTexture": model["selected"], "test": model["evaluation"]["test"], "texture": texture_info,
            "nativeModelPath": p3d_info["nativeModelPath"], "modelSha256": digest(asset), "door": door,
            "inGameTested": False, "elapsedBuildSeconds": round(time.monotonic() - started, 3),
        }
        write(work / "result.json", report)
        write(work / "receipt.json", {"fingerprint": fingerprint, "products": product_hashes(work)})
        work.rename(target)
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--cache", type=Path, required=True)
    cli.add_argument("--photo", type=Path, help="Optional local copy of the pinned original")
    cli.add_argument("--exporter", type=Path, required=True)
    cli.add_argument("--door-exporter", type=Path, required=True)
    run(cli.parse_args())
