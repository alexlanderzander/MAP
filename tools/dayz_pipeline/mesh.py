"""Fit a small, source-anchored DayZ house and export its native model and preview."""

import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys

from shapely import union_all
from shapely.geometry import MultiPoint, Point, Polygon, box
from shapely.geometry.polygon import orient

TERRAIN = Path(__file__).resolve().parents[1] / "dayz_terrain"
for folder in ("dayz_assets", "dayz_assets/photo_facades", "native_doors"):
    sys.path.insert(0, str(TERRAIN / folder))
import city_interiors as rooms
from prepare_door import plan_for


if __package__:
    from .preview import previews, write_paa
    from .exterior import decorate, door_joinery
    from .interior_detail import furnish, finish_textures
    from .normal_map import facade_rvmat
else:
    from preview import previews, write_paa
    from exterior import decorate, door_joinery
    from interior_detail import furnish, finish_textures
    from normal_map import facade_rvmat


def dump(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def as_surface(kind, ring, color):
    # Confirm the triangle fan covers the face exactly before using it. Select
    # the dominant plane even for vertical walls and retain the measured 3D vertices.
    projected = max((Polygon([(p[i],p[j]) for p in ring]) for i,j in ((0,1),(0,2),(1,2))),
                    key=lambda polygon: polygon.area)
    if projected.area < 1e-7 or not projected.is_valid or not projected.equals(projected.convex_hull):
        raise ValueError(f"Pilot requires a convex, simple surveyed {kind} surface")
    return {"kind": kind, "vertices": ring, "color": color,
            "faces": [(0, i, i + 1) for i in range(1, len(ring) - 1)]}


def prepare(building, design):
    footprint = orient(Polygon(building["footprint"]), sign=1)
    tile = building["source"]["tile"]
    name = "berlin_" + building["id"].lower() + "_runner"
    rgb = [v / 255 for v in design["facade_rgb"]] + [1]
    walls = [as_surface("wall", ring, rgb) for ring in building["wall_surfaces"]]
    roofs = [as_surface("roof", ring, [.32,.24,.20,1]) for ring in building["roof_surfaces"]]
    for wall in walls:
        wall["tileFacade"] = True
    origin = building["origin_utm"]
    for roof in roofs:
        if building.get("roof_image"):
            w,s,e,n = building["roof_image_bounds"]
            roof["roofBoundsLocal"] = [w-origin[0],s-origin[1],e-origin[0],n-origin[1]]
    eaves = min(p[2] for roof in roofs for p in roof["vertices"])
    model = {"name": name, "cityGmlId": building["id"], "tile": tile, "className": "Land_"+name,
             "nativeModelPath": rf"riffy\berlinfull\models\city\{tile.lower()}\{name}.p3d",
             "dayzXYZ": building["dayz_xyz"], "originUtm": origin, "visualSurfaces": walls+roofs,
             "collisionBottom": -.5, "collisionTop": building["height_m"],
             "groundHeightRangeM": building.get("ground_height_range_m", 0)}
    neighbors = union_all([Polygon(ring) for ring in building.get("neighbor_footprints", [])])
    mapped_doors = MultiPoint(building.get("mapped_entrances", []))
    distance = (lambda _: 0.) if mapped_doors.is_empty else mapped_doors.distance
    interior, reason = rooms.generate(model, footprint, neighbors.intersects, distance)
    if not interior:
        raise ValueError(f"Source building cannot support a fitted ground floor: {reason}")
    model.update(interior)
    roof_slabs = []
    for roof in roofs:
        for face in roof["faces"]:
            corners = [roof["vertices"][i] for i in face]
            outline = Polygon([p[:2] for p in corners])
            if outline.area > 1e-6:
                roof_slabs.append({"top": corners if outline.exterior.is_ccw else list(reversed(corners)),
                                   "thickness": 0.15})
    model["roofCollisionSlabs"] = roof_slabs
    details = decorate(model, footprint, eaves, design["bay_width_m"], neighbors)
    details["roof_collision_triangles"] = len(roof_slabs)
    details["neighbor_footprints_checked"] = len(building.get("neighbor_footprints", []))
    if details["ground_window_openings"] < 1:
        raise ValueError("No window could be fitted to a measured wall")
    details["mapped_entrances_considered"] = len(mapped_doors.geoms)
    if not mapped_doors.is_empty:
        entrance = model["interior"]["entrance"]["localXYZ"]
        details["nearest_mapped_entrance_m"] = distance(Point(*entrance[:2]))
    details.update(furnish(model, footprint))
    details.update(door_joinery(model, plan_for(model)))
    return model, details


def build(building, design, out_dir):
    out = Path(out_dir)
    model, metrics = prepare(building, design)
    normal = out / "facade_normal.png"
    if normal.exists():
        for surface in model["visualSurfaces"]:
            if surface.get("tileFacade"):
                surface["facadeNormal"] = True
    finishes = finish_textures(out, design)
    geometry = out / "geometry.json"
    dump(geometry, {"crs":"EPSG:25833","verticalCrs":"DHHN2016","axes":"x_east_y_north_z_up_metres",
                    "attribution":"Geoportal Berlin, LoD2. Interior and facade treatment generated.",
                    "license":"dl-de/zero-2-0 (source geometry)", "buildings":[model]})
    bins = Path(os.environ["BERLIN_MLOD_BIN"]).resolve()
    native = out / "native"
    # Source already includes doorway, ceiling, integrated furniture and wall components.
    env = {**os.environ, "BERLIN_NO_PLINTH":"1"}
    subprocess.run([bins, "export", geometry, native], env=env, check=True)
    manifest_path = native/"manifest.json"
    record, = json.loads(manifest_path.read_bytes())["buildings"]
    plan = plan_for(model, digest(geometry), record["sha256"])
    moving = sorted({s["detailFinish"] for s in model["visualSurfaces"] if s.get("doorPart")})
    plan.update(tile=model["tile"].lower(), modelManifestSha256=digest(manifest_path),
                movingDoorTextures=[model["nativeModelPath"][:-4] + f"_door_{key}_co.paa" for key in moving])
    plan_path = out/"door-plan.json"
    dump(plan_path, plan)
    subprocess.run([bins.with_name("berlin-runner-door"), native/record["file"], plan_path, out/"door",
                    "--mapped", geometry, manifest_path], check=True)
    addon = out/"door/addon"
    (addon/"$PBOPREFIX$").write_text("riffy\\berlinfull\\models\\city", encoding="ascii")
    stem = addon / model["tile"].lower() / model["name"]
    texture = out / design["texture"]
    write_paa(texture, stem.with_name(stem.name + "_co.paa"))
    roof_image = Path(building["roof_image"]) if building.get("roof_image") else None
    if roof_image:
        write_paa(roof_image, stem.with_name(stem.name + "_roof_co.paa"))
    used = {(s["detailFinish"], bool(s.get("doorPart"))) for s in model["visualSurfaces"] if "detailFinish" in s}
    for key, door_part in sorted(used):
        suffix = "door" if door_part else "finish"
        write_paa(finishes[key], stem.with_name(f"{stem.name}_{suffix}_{key}_co.paa"))
    if normal.exists():
        facade_rvmat(normal, stem, model["nativeModelPath"])
    previews(out, model, plan, texture, roof_image, finishes)
    proof = json.loads((out/"door/door-source-proof.json").read_bytes())
    return {**metrics, "class_name":model["className"], "native_model_path":model["nativeModelPath"],
            "lods":record["lods"], "collision_components":record["collisionComponents"]+1,
            "animated_lods":proof["animated_lods"], "door_clearance_m":plan["proof"]["sweptWallClearanceM"],
            "clear_floor_m2":model["interior"]["clearFloorAreaM2"], "p3d_sha256":proof["source_mlod_sha256"]}
