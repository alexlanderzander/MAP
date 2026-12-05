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
from prepare_haus_huth_window import cut_collision, cut_wall, detail_mesh, solid, window_details

if __package__:
    from .preview import previews, write_paa
else:
    from preview import previews, write_paa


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


def add_solid(model, kind, shape, bottom, top, color):
    ring = list(orient(shape, sign=1).exterior.coords)[:-1]
    corners = [(*xy, z) for z in (bottom, top) for xy in ring]
    n = len(ring)
    quads = [[i, (i + 1) % n, n + (i + 1) % n, n + i] for i in range(n)]
    quads.extend((list(reversed(range(n))), list(range(n, n * 2))))
    faces = [[q[0], q[i], q[i + 1]] for q in quads for i in range(1, len(q) - 1)]
    model["visualSurfaces"].append({"kind": kind, "color": color, "vertices": corners, "faces": faces})
    model["collisionComponents"].append(ring)
    model["collisionLimits"].append([bottom, top])


def furnish(model, footprint):
    entry = model["interior"]["entrance"]
    ex, ey, threshold = entry["localXYZ"]
    inward = tuple(entry["inwardXY"])
    across = inward[1], -inward[0]
    def rect(lo, hi, near, far):
        center = (ex + across[0] * (lo + hi) / 2, ey + across[1] * (lo + hi) / 2)
        return rooms.rectangle(center, across, inward, (hi-lo) / 2, near, far)
    clearance = footprint.buffer(-0.30, join_style=2)
    distances = [(x-ex)*inward[0] + (y-ey)*inward[1] for x, y in footprint.exterior.coords]
    depth = max(distances)
    # Split the rear portion with two solid partitions and a clear central doorway.
    divider = depth * 0.52
    added = 0
    for lo, hi in [(-100., -0.7), (0.7, 100.)]:
        panel = footprint.intersection(rect(lo, hi, divider, divider+0.12))
        if panel.geom_type == "Polygon" and panel.area > 0.1 and panel.equals(panel.convex_hull):
            add_solid(model, "partition", panel, threshold, threshold + 2.57, [.69,.63,.52,1])
            added += 1
    # Keep a metre-wide clear corridor and reserve the full door swing at the front.
    for side in (-1, 1):
        center = side * 2.25
        near = depth * 0.67
        top = rect(center-.7, center+.7, near, near+.72)
        seat = rect(center-.62, center+.62, near+1.06, near+1.44)
        if near < divider+.6 or not all(clearance.covers(s) for s in (top, seat)):
            continue
        wood = [.38,.235,.14,1]
        add_solid(model, "table", top, threshold+.70, threshold+.77, wood)
        for along in (center-.60, center+.60):
            for d in (near+.09, near+.63):
                add_solid(model, "table", rect(along-.045,along+.045,d-.045,d+.045), threshold, threshold+.70, wood)
        add_solid(model, "bench", seat, threshold+.40, threshold+.46, wood)
        for along in (center-.49, center+.49):
            add_solid(model, "bench", rect(along-.05,along+.05,near+1.10,near+1.40), threshold, threshold+.40, wood)
        return {"partitions": added, "furniture": ["table", "bench"]}
    return {"partitions": added, "furniture": []}


def windows(model, footprint, eaves, bay_width, neighbors):
    entry = model["interior"]["entrance"]["localXYZ"]
    edges = list(footprint.exterior.coords)
    ground = upper = 0
    for start, end in zip(edges, edges[1:]):
        length = math.dist(start, end)
        if length < 3:
            continue
        axis = ((end[0]-start[0])/length, (end[1]-start[1])/length)
        inward = -axis[1], axis[0]
        bays = max(1, min(6, int(length / bay_width)))
        floors = max(1, min(12, round(eaves / 3.2)))
        for index in range(bays):
            u = length * (index+.5) / bays
            cx, cy = start[0]+u*axis[0], start[1]+u*axis[1]
            # Apply a ground-level party-wall mask to all floors until per-storey
            # neighbour heights are available.
            front = rooms.rectangle((cx,cy), axis, inward, .59, -.6, -.025)
            if neighbors.intersects(front):
                continue
            for floor in range(floors):
                if floor == 0 and math.dist(entry[:2], (cx,cy)) < 2.15:
                    continue
                bottom = 0.98 + floor * eaves / floors
                top = bottom + 1.26
                if top + .24 >= eaves:
                    continue
                aperture = (u-.53, bottom, u+.53, top)
                for i, mesh in enumerate(model["visualSurfaces"]):
                    if mesh.get("kind") != "wall":
                        continue
                    try:
                        clipped, _ = cut_wall(mesh, start, axis, inward, box(*aperture))
                    except ValueError:
                        continue
                    model["visualSurfaces"][i] = clipped
                    break
                else:
                    continue
                reveal, trim = window_details(start, axis, inward, aperture)
                trim["color"] = [.66,.61,.52,1]
                model["visualSurfaces"].extend((reveal,trim))
                # Exterior stone sill remains visible at street level.
                sill = [(u-.62,-.10,bottom-.07),(u+.62,-.10,bottom-.07),
                        (u+.62,-.10,bottom),(u-.62,-.10,bottom)]
                shelf = [(u-.62,-.10,bottom),(u+.62,-.10,bottom),
                         (u+.62,.04,bottom),(u-.62,.04,bottom)]
                model["visualSurfaces"].append(detail_mesh("sill", [.68,.64,.54,1],
                                                           [sill,shelf],start,axis,inward))
                if floor == 0:
                    pocket = rooms.rectangle((cx,cy), axis, inward, .53, -.05, .54)
                    parts, limits = cut_collision(model, pocket, bottom, top)
                    if solid(parts, limits, [cx+inward[0]*.12, cy+inward[1]*.12, (bottom+top)/2]):
                        raise ValueError("Window center remains blocked after cutting collision")
                    model.update(collisionComponents=parts, collisionLimits=limits)
                    ground += 1
                else:
                    # Unmodeled upper floors have a recessed opaque pane behind each measured-wall cut.
                    inset = .23
                    quad = [(u-.53,inset,bottom),(u+.53,inset,bottom),(u+.53,inset,top),(u-.53,inset,top)]
                    model["visualSurfaces"].append(detail_mesh("pane", [.215,.31,.35,1], [quad], start, axis, inward))
                    sash = [(u-.45,.195,bottom+.81),(u+.45,.195,bottom+.81),
                            (u+.45,.195,bottom+.86),(u-.45,.195,bottom+.86)]
                    mullion = [(u-.026,.195,bottom+.07),(u+.026,.195,bottom+.07),
                               (u+.026,.195,top-.07),(u-.026,.195,top-.07)]
                    model["visualSurfaces"].append(detail_mesh("sash", [.68,.64,.55,1],
                                                               [sash,mullion],start,axis,inward))
                    upper += 1
    return {"ground_window_openings": ground, "upper_window_recesses": upper}


def prepare(building, design):
    footprint = orient(Polygon(building["footprint"]), sign=1)
    origin = building["origin_utm"]
    tile = building["source"]["tile"]
    name = "berlin_" + building["id"].lower() + "_runner"
    rgb = [v / 255 for v in design["facade_rgb"]] + [1]
    walls = [as_surface("wall", ring, rgb) for ring in building["wall_surfaces"]]
    roofs = [as_surface("roof", ring, [.32,.24,.20,1]) for ring in building["roof_surfaces"]]
    for wall in walls:
        wall["tileFacade"] = True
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
    details = windows(model, footprint, eaves, design["bay_width_m"], neighbors)
    details["roof_collision_triangles"] = len(roof_slabs)
    details["neighbor_footprints_checked"] = len(building.get("neighbor_footprints", []))
    if details["ground_window_openings"] < 1:
        raise ValueError("No window could be fitted to a measured wall")
    details["mapped_entrances_considered"] = len(mapped_doors.geoms)
    if not mapped_doors.is_empty:
        entrance = model["interior"]["entrance"]["localXYZ"]
        details["nearest_mapped_entrance_m"] = distance(Point(*entrance[:2]))
    details.update(furnish(model, footprint))
    return model, details


def build(building, design, out_dir):
    out = Path(out_dir)
    model, metrics = prepare(building, design)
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
    plan.update(tile=model["tile"].lower(), modelManifestSha256=digest(manifest_path))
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
    previews(out, model, plan, texture, roof_image)
    proof = json.loads((out/"door/door-source-proof.json").read_bytes())
    return {**metrics, "class_name":model["className"], "native_model_path":model["nativeModelPath"],
            "lods":record["lods"], "collision_components":record["collisionComponents"]+1,
            "animated_lods":proof["animated_lods"], "door_clearance_m":plan["proof"]["sweptWallClearanceM"],
            "clear_floor_m2":model["interior"]["clearFloorAreaM2"], "p3d_sha256":proof["source_mlod_sha256"]}
