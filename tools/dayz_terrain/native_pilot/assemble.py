#!/usr/bin/env python3
"""Stage the optional Berlin pilot shells and stock placement lists with clearance."""

import argparse
import csv
import json
import math
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

from osgeo import gdal, ogr

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
from check_placements import Terrain, point, polygon


def placement(line):
    name, *numbers = next(csv.reader([line], delimiter=";"))
    values = tuple(map(float, numbers))
    if len(values) != 7 or not all(map(math.isfinite, values)) or values[5] <= 0:
        raise ValueError(f"Invalid Terrain Builder placement: {line.rstrip()}")
    return name, values


def stage_pilot(terrain_dir, geometry_path, model_dir, out):
    terrain = json.loads((terrain_dir / "manifest.json").read_text(encoding="utf-8"))
    model_data = json.loads((model_dir / "manifest.json").read_text(encoding="utf-8"))
    geometry = json.loads(geometry_path.read_text(encoding="utf-8"))
    if terrain["crs"] != geometry["crs"] or terrain["world"] != "berlinfull":
        raise ValueError("The terrain and pilot must share the BerlinFull coordinate frame")
    west, south, east, north = terrain["bbox"]
    tb_x, tb_z = terrain["terrainBuilderOrigin"]
    dem = Terrain(terrain_dir / "berlin-height.tif")
    shapes = {}
    review = []
    with (model_dir / "terrain-builder-pilot.txt").open(encoding="ascii") as file:
        rows = [placement(line) for line in file]
    pilot_rows = dict(rows)
    built = {model["name"]: model for model in model_data["buildings"]}
    if (not built or len(built) != len(model_data["buildings"])
            or len(pilot_rows) != len(rows) or built.keys() != pilot_rows.keys()):
        raise ValueError("The editable model manifest and Terrain Builder pilot list differ")
    (out / "models").mkdir()
    with (out / "template-names.csv").open("w", newline="", encoding="ascii") as file:
        writer = csv.writer(file)
        writer.writerow(("template", "work_drive_model"))
        for model in geometry["buildings"]:
            name = model["name"]
            e, n, h = model["originUtm"]
            x, z = e - west, n - south
            if (not re.fullmatch(r"berlin_[a-z0-9_]+", name) or name in shapes
                    or not (west < e < east and south < n < north)):
                raise ValueError(f"Invalid Berlin pilot model or position: {name}")
            pos = (tb_x + x, tb_z + z, 0, 0, 0, 1, h)
            if (built[name]["originUtm"] != model["originUtm"]
                    or built[name]["collisionComponents"] != len(model["collisionComponents"])
                    or any(abs(actual - expected) > 0.001 for actual, expected in zip(pilot_rows[name], pos))):
                raise ValueError(f"Model geometry and absolute placement differ: {name}")
            p3d = model_dir / "models" / f"{name}.p3d"
            with p3d.open("rb") as stream:
                if stream.read(4) != b"MLOD":
                    raise ValueError(f"Expected an editable P3D: {p3d}")
            shutil.copyfile(p3d, out / "models" / p3d.name)
            writer.writerow((name, f"P:\\riffy\\berlinfull\\models\\pilot\\{name}.p3d"))
            parts = [[(e + dx, n + dz) for dx, dz in component] for component in model["collisionComponents"]]
            footprints = [polygon([part]) for part in parts]
            if not footprints or not all(shape.IsValid() for shape in footprints):
                raise ValueError(f"Model has empty or invalid clearance footprints: {name}")
            shapes[name] = [(shape, shape.GetEnvelope()) for shape in footprints]
            # Report foundation alignment to review in Buldozer. Keep original CityGML datum.
            limits = model.get("collisionLimits", [[model["collisionBottom"], model["collisionTop"]]] * len(parts))
            offsets = [h + bottom - dem.height(px, pz)
                       for part, (bottom, _) in zip(parts, limits, strict=True) for px, pz in part]
            review.append({"template": name, "dayzXYZ": [round(x, 3), h, round(z, 3)],
                           "foundationDeltaMetres": [round(min(offsets), 2), round(max(offsets), 2)]})
    if shapes.keys() != built.keys():
        raise ValueError("Pilot input geometry differs from exported model set")
    textures = set()
    for model in built.values():
        declared = model.get("textures", [])
        if not isinstance(declared, list):
            raise ValueError(f"Expected a list of diffuse textures: {model['name']}")
        for texture in declared:
            if not isinstance(texture, str) or not re.fullmatch(r"berlin_[a-z0-9_]+_co\.paa", texture):
                raise ValueError(f"Invalid pilot diffuse texture name: {texture}")
            textures.add(texture)
    for texture in sorted(textures):
        source = model_dir / "models" / texture
        with source.open("rb") as stream:
            if stream.read(2) != b"\x01\xff":
                raise ValueError(f"Expected a DXT1 PAA: {source}")
        shutil.copyfile(source, out / "models" / texture)
    shutil.copyfile(model_dir / "terrain-builder-pilot.txt", out / "terrain-builder-pilot.txt")

    def hits(e, n, radius):
        position = None
        for name, parts in shapes.items():
            for shape, (x0, x1, z0, z1) in parts:
                if x0 - radius <= e <= x1 + radius and z0 - radius <= n <= z1 + radius:
                    if position is None:
                        position = point(e, n)
                    if shape.Distance(position) <= radius:
                        yield name
                        break

    counts = {}
    with (out / "removed-objects.csv").open("w", newline="", encoding="ascii") as removed:
        writer = csv.writer(removed)
        writer.writerow(("list", "source_row", "template", "dayz_x", "dayz_z",
                         "estimated_clearance_metres", "overlapping_pilot_models"))
        with (terrain_dir / "placements.csv").open(newline="", encoding="ascii") as file:
            estimates = csv.DictReader(file)
            for category, expected in (("buildings", terrain["buildingProxies"]), ("trees", terrain["forestProxies"])):
                source = f"objects-{category}.txt"
                total, dropped = 0, 0
                with (terrain_dir / source).open(encoding="ascii") as lines, (out / source).open("w", encoding="ascii") as target:
                    for idx, line in enumerate(lines, 1):
                        name, (be, bn, yaw, _, _, scale, height) = placement(line)
                        x, z = be - tb_x, bn - tb_z
                        if category == "buildings":
                            record = next(estimates, None)
                            if (record is None or record["template"] != name or any(
                                    abs(float(record[key]) - value) > 0.001
                                    for key, value in (("x", x), ("z", z), ("yaw", yaw), ("height", height)))):
                                raise ValueError(f"Building estimate and placement differ at row {idx}")
                            radius = 4 + math.hypot(float(record["length"]), float(record["width"])) * scale / 2
                        else:
                            radius = 3 * scale
                        overlap = list(hits(west + x, south + z, radius))
                        if overlap:
                            dropped += 1
                            writer.writerow((source, idx, name, f"{x:.3f}", f"{z:.3f}", f"{radius:.2f}", " ".join(overlap)))
                        else:
                            target.write(line)
                        total += 1
                if total != expected:
                    raise ValueError(f"Placement count doesn't match manifest: {source}")
                counts[category] = {"baseline": total, "removed": dropped, "kept": total - dropped}
            if next(estimates, None) is not None:
                raise ValueError("Building placement estimates contain unused rows")

    result = {"world": terrain["world"], "terrainBBox": terrain["bbox"],
              "terrainBuilderOrigin": [tb_x, tb_z], "pilotBuildings": len(shapes),
              "pilotModels": [f"{name}.p3d" for name in sorted(shapes)],
              "stockPlacements": counts, "foundationReview": review,
              "attribution": [geometry["attribution"], terrain["elevationAttribution"], terrain["osmAttribution"]]}
    if textures:
        result["pilotTextures"] = sorted(textures)
        result["surfaceDetail"] = model_data["surfaceDetail"]
    if "landmarks" in model_data:
        result["landmarks"] = model_data["landmarks"]
        result["roofImagery"] = model_data["roofImagery"]
    (out / "manifest.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("terrain", "geometry", "models", "out"):
        parser.add_argument(f"--{arg}", type=Path, required=True)
    arg = parser.parse_args()
    if arg.out.exists():
        parser.error("--out must be a new directory")
    arg.out.parent.mkdir(parents=True, exist_ok=True)
    gdal.UseExceptions()
    ogr.UseExceptions()
    try:
        with TemporaryDirectory(dir=arg.out.parent) as temp:
            stage = Path(temp) / "pilot"
            stage.mkdir()
            result = stage_pilot(arg.terrain, arg.geometry, arg.models, stage)
            stage.rename(arg.out)
    except (OSError, KeyError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Could not stage the Berlin building pilot: {error}\n")
    print(json.dumps(result["stockPlacements"], indent=2))


if __name__ == "__main__":
    main()
