#!/usr/bin/env python3
"""Build Haus Huth's editable DayZ source from its surveyed LoD2 surfaces."""

import argparse
import hashlib
import json
import math
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
TERRAIN = HERE.parent
ASSETS = TERRAIN / "dayz_assets"
REPO = TERRAIN.parents[1]
BUILDING_ID = "DEBE01YYK0002LW7"
TILE = "LoD2_389_5818"
SOURCE_URL = f"https://gdi.berlin.de/data/a_lod2/atom/{TILE}.zip"
SNAPSHOT = HERE / "data" / "haus_huth_geometry.json"
MANIFEST = ASSETS / "native_export" / "Cargo.toml"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, allow_nan=False, separators=(",", ":")) + "\n", encoding="utf-8")


def extract_archive(archive):
    """Preserve the existing project's coordinates, triangulation and synthetic entry-room rules."""
    sys.path.insert(0, str(ASSETS))
    from extract_city import ATTRIBUTION, LICENSE, GML, buildings, model_for, source_footprint, tile_record
    from shapely.geometry import Point, box

    from photo_facades.build_haus_huth_preview import OFFICIAL_PIN
    _, _, bounds = tile_record(TILE)
    zone = box(*bounds)
    other_footprints = []
    selected = None
    for building in buildings(archive):
        footprint, basis = source_footprint(building, {})
        if building.get(GML + "id") == BUILDING_ID:
            if selected is not None or footprint is None:
                raise ValueError("Missing footprint or ambiguous Haus Huth identifier")
            selected = building, footprint, basis
        elif footprint is not None and not footprint.is_empty:
            other_footprints.append(footprint)
    if selected is None:
        raise ValueError(f"{BUILDING_ID} is absent from {archive}")
    building, footprint, basis = selected
    if not footprint.covers(Point(*OFFICIAL_PIN)):
        raise ValueError("Haus Huth monument pin does not match the selected footprint")

    nearby = [polygon for polygon in other_footprints if polygon.distance(footprint) < 8]

    def blocked(approach):
        return not zone.covers(approach) or any(
            neighbor.intersection(approach).area > 1e-5 for neighbor in nearby
        )

    frame = json.loads((REPO / "DataSources" / "berlin_dayz_area.json").read_bytes())["bbox"]
    model, reason = model_for(building, "berlin_" + BUILDING_ID.lower(), TILE, footprint,
                              basis, frame, blocked, lambda _: 0.0, None)
    if model is None:
        raise ValueError(f"Haus Huth could not be reconstructed: {reason}")
    return {
        "crs": "EPSG:25833", "verticalCrs": "DHHN2016", "axes": "x_east_y_north_z_up_metres",
        "attribution": ATTRIBUTION, "license": LICENSE, "buildings": [model],
        "source": {"url": SOURCE_URL, "archiveSha256": digest(archive),
                   "cityGmlId": BUILDING_ID, "tile": TILE, "landmarkPinUtm": OFFICIAL_PIN,
                   "surveyed": ["CityGML footprint", "LoD2 exterior walls", "LoD2 roof surfaces"],
                   "generated": ["entrance opening", "walkable floor", "interior", "collision", "surface colors"]},
    }


def select_checkpoint(path):
    document = json.loads(path.read_bytes())
    selected = [building for building in document["buildings"] if building["cityGmlId"] == BUILDING_ID]
    if len(selected) != 1 or selected[0]["tile"] != TILE:
        raise ValueError("Exactly one Haus Huth in the expected tile is required")
    return {**document, "buildings": selected}


def prepare(document, output):
    model, = document["buildings"]
    write_json(output / "geometry.json", document)
    write_json(output / "placement.json", {
        "world": "berlinfull", "className": model["className"], "dayzXYZ": model["dayzXYZ"],
        "sourceOriginUtm": model["originUtm"], "cityGmlId": model["cityGmlId"],
        "model": model["nativeModelPath"], "status": "source placement; in-game placement untested",
    })


def export_native(document, output, exporter=None):
    model, = document["buildings"]
    geometry = output / "geometry.json"
    native = output / "native"
    command = ([str(exporter.resolve())] if exporter else
               ["cargo", "run", "--quiet", "--locked", "--manifest-path", str(MANIFEST),
                "--bin", "berlin-city-mlod", "--"])
    subprocess.run([*command, "export", str(geometry), str(native), model["name"]], check=True)
    manifest = json.loads((native / "manifest.json").read_bytes())
    record, = manifest["buildings"]
    p3d = native / record["file"]
    if (manifest["sourceGeometrySha256"] != digest(geometry) or
            record["cityGmlId"] != BUILDING_ID or record["sha256"] != digest(p3d) or
            p3d.read_bytes()[:4] != b"MLOD"):
        raise ValueError("Native export verification failed")
    return record


def add_door(textured_geometry: Path, native_dir: Path, out_dir: Path, door_exporter: Path):
    """Publish the checked animated door source together with its referenced PAA files."""
    geometry = json.loads(textured_geometry.read_bytes())
    source, = geometry["buildings"]
    manifest_path = native_dir / "manifest.json"
    record, = json.loads(manifest_path.read_bytes())["buildings"]
    original = native_dir / record["file"]
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    if out_dir.exists():
        raise FileExistsError(out_dir)

    with tempfile.TemporaryDirectory(dir=out_dir.parent) as temp:
        stage = Path(temp) / "door"
        plan_path = Path(temp) / "door-plan.json"
        subprocess.run([
            sys.executable, str(TERRAIN / "native_doors" / "prepare_door.py"), str(textured_geometry),
            str(plan_path), "--haus-huth-manifest", str(manifest_path),
        ], check=True)
        subprocess.run([
            str(door_exporter.resolve()), str(original), str(plan_path), str(stage),
            "--haus-huth", str(textured_geometry), str(manifest_path),
        ], check=True)
        proof = json.loads((stage / "door-source-proof.json").read_bytes())
        plan = json.loads(plan_path.read_bytes())
        addon = stage / "addon"
        relative_model = Path(*proof["native_asset"].split("\\")).relative_to(proof["root_prefix"])
        final_model = addon / relative_model
        if (proof["source_mlod_sha256"] != digest(final_model) or
                not proof["roadway_unchanged"] or not proof["original_geometry_unchanged"]):
            raise ValueError("Door source readback did not match the verified building")
        (addon / "$PBOPREFIX$").write_text(proof["root_prefix"].replace("/", "\\") + "\n", encoding="ascii")

        # same_face in export_door_source.rs compares every original texture path and per-corner UV.
        # Also confirm that each referenced file is present in the modeled addon's virtual directory.
        final_bytes = final_model.read_bytes()
        textures = {}
        names = sorted({surface["image"]["filename"] for surface in source["visualSurfaces"] if surface.get("image")})
        for name in names:
            if Path(name).name != name or "\\" in name or not name.endswith(".paa"):
                raise ValueError(f"Unexpected model texture filename: {name!r}")
            path = final_model.with_name(name)
            model_texture = proof["native_asset"].rsplit("\\", 1)[0] + "\\" + name
            if (model_texture + "\0").encode("ascii") not in final_bytes:
                raise ValueError(f"Final MLOD has no face using {name}")
            shutil.copyfile(original.with_name(name), path)
            checksum = digest(path)
            if checksum != digest(original.with_name(name)):
                raise ValueError(f"Texture copy differs: {name}")
            textures[path.relative_to(stage).as_posix()] = checksum

        plan_path.rename(stage / "door-plan.json")
        result = {
            "file": final_model.relative_to(stage).as_posix(), "sha256": proof["source_mlod_sha256"],
            "root_prefix": proof["root_prefix"], "animated_lods": proof["animated_lods"],
            "roadway_unchanged": proof["roadway_unchanged"], "original_face_uvs_preserved": True,
            "textures": textures, "swing_degrees": math.degrees(plan["openRadians"]),
            "clearance_m": proof["swept_dimensions"]["sweptWallClearanceM"], "verified_in_game": False,
        }
        stage.rename(out_dir)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New, isolated output directory")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--geometry", type=Path, help="Existing survey-derived geometry.json")
    inputs.add_argument("--archive", type=Path, help="Official LoD2_389_5818 ZIP")
    inputs.add_argument("--download", action="store_true", help="Fetch the current official LoD2 ZIP")
    parser.add_argument("--cache", type=Path, help="Cache for --download; defaults to OUTPUT parent/.lod2-cache")
    parser.add_argument("--prepare-only", action="store_true", help="Stop after source geometry and placement")
    parser.add_argument("--exporter", type=Path, help="Prebuilt berlin-city-mlod executable")
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"Output already exists: {args.out}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.download:
        sys.path.insert(0, str(TERRAIN))
        from lod2 import archive_for
        cache = args.cache or args.out.parent / ".lod2-cache"
        cache.mkdir(parents=True, exist_ok=True)
        args.archive = archive_for(TILE, SOURCE_URL, cache, offline=False)
    document = extract_archive(args.archive) if args.archive else select_checkpoint(args.geometry or SNAPSHOT)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as temporary:
        stage = Path(temporary) / "building"
        stage.mkdir()
        prepare(document, stage)
        result = None if args.prepare_only else export_native(document, stage, args.exporter)
        stage.rename(args.out)
    if result:
        print(f"{result['cityGmlId']} {result['file']} {result['sha256']}")
    else:
        print(f"{BUILDING_ID} prepared: {args.out / 'geometry.json'}")


if __name__ == "__main__":
    main()
