"""Two stages: acquire building-specific evidence, then turn that evidence into a DayZ addon."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
from shutil import copy2
import subprocess
import struct
from tempfile import TemporaryDirectory
from time import perf_counter

from source import DEFAULT_SOURCE, HERE, load_building


def write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def seal(folder):
    write(folder / "checksums.json", {p.relative_to(folder).as_posix(): checksum(p)
          for p in sorted(folder.rglob("*")) if p.is_file() and p.name != "checksums.json"})


def verify(folder):
    recorded = json.loads((folder / "checksums.json").read_bytes())
    actual = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file() and p.name != "checksums.json"}
    if not recorded or set(recorded) != actual or any(checksum(folder / p) != digest for p, digest in recorded.items()):
        raise ValueError("Incomplete or changed stage artifact")


def enrich(args, stage):
    import evidence
    import facade_index
    import inference
    import neighbors
    import roof_evidence

    src = args.source.resolve()
    roof_evidence.prepare(src, src.parent)
    house = load_building(src)
    context = neighbors.read_context(house, src.with_name(house["id"] + "-neighbors.json"))
    # Keep inner rings in the evidence; the pilot collision check conservatively treats
    # the neighbour exterior as occupied when choosing an entrance.
    house["neighbor_footprints"] = [row["rings"][0] for row in context["neighbors"]]
    house, osm = evidence.enrich(house, src.with_name(house["id"] + "-osm.json")
                                 if src.with_name(house["id"] + "-osm.json").exists() else None)
    e, n, _ = house["origin_utm"]
    house["mapped_entrances"] = [[p["utm"][0]-e, p["utm"][1]-n] for p in osm["entrances"]]
    write(stage / "osm-match.json", osm)
    write(stage / "neighbors.json", context)
    house["facade_edge_survey"] = context.get("facade_edge_survey", [])
    facade_review = src.with_name(house["id"] + "-facade-review.json")
    review = None
    if facade_review.exists():
        review = json.loads(facade_review.read_bytes())
        if (review["building_id"] != house["id"]
                or review["geometry_archive_sha256"] != house["source"]["archive_sha256"]):
            raise ValueError("Facade evidence review does not match the surveyed building")
        write(stage / "facade-review.json", review)
    write(stage / "facades.json", facade_index.generate(house, context, review))
    copy2(src, stage / "survey.json")
    roof = Path(house["roof_image"])
    if not roof.is_absolute():
        roof = HERE.parents[1] / roof
    copy2(roof, stage / "roof.png")
    house["roof_image"] = "roof.png"
    write(stage / "building.json", house)
    design = inference.design(house, stage, args.cache)
    write(stage / "provenance.json", {
        "building_id": house["id"], "footprint_walls_roof_height_anchor": house["source"],
        "roof_image": house["roof_evidence"], "facade_material": design["material_source"],
        "facade_color": design["color_source"], "facade_pixels": design["texture_method"],
        "exterior_entrance_candidates": "osm-match.json", "obstructed_sides": "neighbors.json",
        "facade_image_review": "facade-review.json" if facade_review.exists() else None,
        "adjacent_roof_heights": "neighbors.json: 11 samples taken 5 cm outward per footprint edge, relative to the model foundation",
        "window_positions": "procedural spacing clipped to surveyed walls and usable sides",
        "interior_and_furniture": "fictional ground-floor layout fitted to the surveyed footprint",
        "game_behavior": "DayZ HouseNoDestruct; generated door bone, action point, clearance, roadway and collision LODs"
    })


def preview_materials(path, expect_normal):
    with path.open("rb") as glb:
        magic, version, length, json_bytes, chunk_type = struct.unpack("<4sIII4s", glb.read(20))
        if (magic, version, length, chunk_type) != (b"glTF", 2, path.stat().st_size, b"JSON"):
            raise ValueError("Invalid review GLB header")
        model = json.loads(glb.read(json_bytes))
    uses = {p["material"] for mesh in model["meshes"] for p in mesh["primitives"]}
    materials = [model["materials"][index] for index in uses]
    albedos = {m["pbrMetallicRoughness"]["baseColorTexture"]["index"] for m in materials
               if "baseColorTexture" in m["pbrMetallicRoughness"]}
    normals = {m["normalTexture"]["index"] for m in materials if "normalTexture" in m}
    images = model["images"]
    for index in albedos | normals:
        image = images[model["textures"][index]["source"]]
        if "bufferView" not in image:
            raise ValueError("The portable model needs embedded surface images")
    if expect_normal and not normals:
        raise ValueError("The facade normal map is missing from the exported GLB")
    return {"bytes": path.stat().st_size, "sha256": checksum(path),
            "bound_albedo_images": len(albedos), "bound_normal_images": len(normals)}


def build(args, stage):
    import sys
    sys.path.insert(0, str(HERE.parent))
    from dayz_pipeline import mesh
    verify(args.input)
    house = json.loads((args.input / "building.json").read_bytes())
    design = json.loads((args.input / "inference.json").read_bytes())
    if house["id"] != design["building_id"]:
        raise ValueError("Design and measured building IDs differ")
    house["roof_image"] = str((args.input / "roof.png").resolve())
    copy2(args.input / "facade.png", stage / "facade.png")
    if (args.input / "neighbors.json").is_file():
        copy2(args.input / "neighbors.json", stage / "neighbors.json")
    if (args.input / "facades.json").is_file():
        copy2(args.input / "facades.json", stage / "facades.json")
    if design.get("normal_map"):
        copy2(args.input / design["normal_map"], stage / design["normal_map"])
    metrics = mesh.build(house, design, stage)
    door = json.loads((stage / "door/door-source-proof.json").read_bytes())
    if math.dist(door["world_anchor"], house["dayz_xyz"]) > 0.001:
        raise ValueError("Door export changed surveyed placement")
    obj = {"name": metrics["class_name"], "pos": house["dayz_xyz"], "ypr": [0, 0, 0],
           "scale": 1.0, "enableCEPersistency": False}
    write(stage / "berlin-building-spawner.json", {"Objects": [obj]})
    pack = Path(os.environ["BERLIN_MLOD_BIN"]).resolve().with_name("berlin-building-pbo")
    packed = subprocess.check_output([pack, stage / "door/addon", stage / "source-pbo/berlin_building.pbo",
                                      metrics["class_name"], "MLOD"], text=True)
    package = json.loads(packed)
    pbo = stage / "source-pbo/berlin_building.pbo"
    package["sha256"] = checksum(pbo)
    report = {"building_id": house["id"], "world": "berlinfull", "dayz_xyz": house["dayz_xyz"],
              "height_m": house["height_m"], "roundtrip_error_m": house["roundtrip_error_m"],
              "facade_material": design["material"], "model": design["model"], "model_revision": design["revision"],
              "inference_seconds": design["inference_seconds"], "provider": design["provider"],
              "native_source": metrics, "packed_source": package,
              "portable_preview": preview_materials(stage / "preview.glb", bool(design.get("normal_map"))),
              "game_runtime": "unverified", "commit": os.environ.get("GITHUB_SHA"), "runner": os.environ.get("RUNNER_NAME")}
    if (stage / "facades.json").is_file():
        report["facade_quality_gate"] = json.loads((stage / "facades.json").read_bytes())["quality_gate"]
    write(stage / "report.json", report)
    print(json.dumps(report, ensure_ascii=False))


def available(start, limit):
    if start < 0 or not 1 <= limit <= 64:
        raise ValueError("Choose a nonnegative offset and a batch size from 1 to 64")
    ids = sorted(p.stem for p in DEFAULT_SOURCE.parent.glob("DEBE*.json") if re.fullmatch(r"DEBE[A-Za-z0-9]+", p.stem))
    batch = ids[start:start+limit]
    if not batch:
        raise ValueError("No surveyed fixtures in selected range")
    return {"id": batch}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    queue = commands.add_parser("queue")
    queue.add_argument("--start", type=int, default=0)
    queue.add_argument("--limit", type=int, default=1)
    source = commands.add_parser("enrich")
    source.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    source.add_argument("--cache", type=Path, required=True)
    source.add_argument("--out", type=Path, required=True)
    asset = commands.add_parser("build")
    asset.add_argument("--input", type=Path, required=True)
    asset.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "queue":
        print(json.dumps(available(args.start, args.limit)))
        return
    target = args.out.resolve()
    if target.exists():
        raise FileExistsError(f"Use a new stage directory: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    started = perf_counter()
    with TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / "stage"
        stage.mkdir()
        if args.command == "enrich":
            enrich(args, stage)
        else:
            build(args, stage)
        write(stage / "timing.json", {"stage": args.command, "seconds": round(perf_counter()-started, 3)})
        seal(stage)
        stage.rename(target)


if __name__ == "__main__":
    main()
