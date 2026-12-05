"""Generator: Berlin Gründerzeit mid-block house (Altbau-Mittelhaus) → universal glTF + sidecar JSON.

blender -b --factory-startup --python altbau_mittelhaus.py -- OUT_DIR [--width 18] [--depth 13] [--floors 5]
        [--seed 1] [--render]
Blender axes here: X along the street frontage, Y into the plot (front facade at y=0), Z up.
The glTF exporter converts to +Y up. Origin: frontage centre at pavement level.
"""

import json
import math
import random
import sys
from pathlib import Path

import bpy

argv = sys.argv[sys.argv.index("--") + 1:]
out = Path(argv[0]); out.mkdir(parents=True, exist_ok=True)


def opt(name, default, cast=float):
    return cast(argv[argv.index(name) + 1]) if name in argv else default


W, D, FLOORS = opt("--width", 18.0), opt("--depth", 13.0), opt("--floors", 5, int)
SEED = opt("--seed", 1, int)
rng = random.Random(SEED)
GF_H, F_H, WALL, SLAB = 4.2, 3.5, 0.5, 0.3        # Gründerzeit: high ground floor, 3.5 m storeys
BAY = 2.2                                          # one window axis
STAIR_W, STAIR_D = 3.0, 6.0                        # stairwell core at the back centre
name = f"altbau_mittelhaus_w{W:g}_d{D:g}_f{FLOORS}_s{SEED}"

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
col_root = bpy.data.collections.new(name); scene.collection.children.link(col_root)


def material(n, rgb, rough=0.85):
    m = bpy.data.materials.get(n) or bpy.data.materials.new(n)
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*rgb, 1)
    bsdf.inputs["Roughness"].default_value = rough
    return m


palette = [(0.82, 0.74, 0.60), (0.78, 0.66, 0.55), (0.70, 0.72, 0.68), (0.86, 0.80, 0.70), (0.74, 0.60, 0.50)]
M = {
    "plaster": material("facade_plaster", rng.choice(palette)),
    "stucco": material("facade_stucco", (0.92, 0.89, 0.83)),
    "base": material("facade_base_stone", (0.45, 0.42, 0.40)),
    "glass": material("window_glass", (0.15, 0.20, 0.24), 0.1),
    "frame": material("window_frame", (0.93, 0.92, 0.88)),
    "roof": material("roof_slate", (0.22, 0.22, 0.25)),
    "interior": material("interior_wall", (0.88, 0.86, 0.80)),
    "floor": material("floor_wood", (0.48, 0.34, 0.22)),
    "door": material("door_wood", (0.30, 0.20, 0.13)),
    "stairs": material("stairs_stone", (0.55, 0.53, 0.50)),
}

parts = {"LOD0": [], "LOD1": [], "LOD2": []}       # visual pieces per LOD: (verts, faces, material)
cols, navs, doors, loot, entrances = [], [], [], [], []


def box(x0, y0, z0, x1, y1, z1):
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    f = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    return v, f


def add(lods, bx, mat, collide=False, walk=False):
    for lod in lods:
        parts[lod].append((*bx, mat))
    if collide:
        cols.append(bx)
    if walk:
        v, _ = bx
        top = max(p[2] for p in v)
        xs, ys = [p[0] for p in v], [p[1] for p in v]
        navs.append(([(min(xs), min(ys), top), (max(xs), min(ys), top), (max(xs), max(ys), top), (min(xs), max(ys), top)], [(0, 1, 2, 3)]))


def floor_z(i):
    return 0.0 if i == 0 else GF_H + (i - 1) * F_H


def floor_h(i):
    return GF_H if i == 0 else F_H


x0, x1 = -W / 2, W / 2
total_h = floor_z(FLOORS)
bays = max(3, int(W // BAY))
bay_w = W / bays
door_bay = bays // 2

# --- facades with window axes (front y=0 and back y=D), solid side walls (party walls) ---------------------
for face_y, inward in ((0.0, 1), (D, -1)):
    y_out, y_in = (face_y, face_y + WALL) if inward > 0 else (face_y - WALL, face_y)
    for i in range(FLOORS):
        z0, h = floor_z(i), floor_h(i)
        sill, win_h = (0.9, 2.4) if i else (0.6, 2.8)
        for b in range(bays):
            bx0, bx1 = x0 + b * bay_w, x0 + (b + 1) * bay_w
            pier = bay_w * 0.22
            wx0, wx1 = bx0 + pier, bx1 - pier
            is_door = i == 0 and inward > 0 and b == door_bay
            mat = M["base"] if i == 0 else M["plaster"]
            add(["LOD0", "LOD1"], box(bx0, y_out, z0, wx0, y_in, z0 + h), mat, collide=True)      # left pier
            add(["LOD0", "LOD1"], box(wx1, y_out, z0, bx1, y_in, z0 + h), mat, collide=True)      # right pier
            if is_door:
                top = z0 + 3.2
                add(["LOD0", "LOD1"], box(wx0, y_out, top, wx1, y_in, z0 + h), mat, collide=True)
                doors.append(("front", (wx0, y_out + 0.05, z0, wx1, y_out + 0.15, top), (wx0, y_out + 0.1, z0)))
                entrances.append((((wx0 + wx1) / 2), y_out - 0.5, 0.0))
                continue
            add(["LOD0", "LOD1"], box(wx0, y_out, z0, wx1, y_in, z0 + sill), mat, collide=True)    # sill wall
            add(["LOD0", "LOD1"], box(wx0, y_out, z0 + sill + win_h, wx1, y_in, z0 + h), mat, collide=True)  # lintel
            g0 = y_out + (0.18 if inward > 0 else 0.30)
            add(["LOD0", "LOD1"], box(wx0, g0, z0 + sill, wx1, g0 + 0.04, z0 + sill + win_h), M["glass"], collide=True)
            if i > 0 and face_y == 0.0:                                                            # stucco frames
                add(["LOD0"], box(wx0 - 0.12, -0.08, z0 + sill - 0.12, wx1 + 0.12, 0.0, z0 + sill), M["stucco"])
                add(["LOD0"], box(wx0 - 0.15, -0.12, z0 + sill + win_h, wx1 + 0.15, 0.0, z0 + sill + win_h + 0.35), M["stucco"])
    for i in range(1, FLOORS):                                                                    # cornices
        z = floor_z(i)
        if face_y == 0.0:
            add(["LOD0", "LOD1"], box(x0, -0.25, z - 0.15, x1, 0.0, z + 0.15), M["stucco"])
for side_x in (x0, x1 - WALL):                                                                     # party walls
    add(["LOD0", "LOD1"], box(side_x, 0, 0, side_x + WALL, D, total_h), M["plaster"], collide=True)
add(["LOD2"], box(x0, 0, 0, x1, D, total_h), M["plaster"])                                         # far LOD shell

# --- floors with a stairwell opening, stairs, flats ---------------------------------------------------------
sx0, sx1, sy0, sy1 = -STAIR_W / 2, STAIR_W / 2, D - WALL - STAIR_D, D - WALL
for i in range(FLOORS + 1):
    z = floor_z(i) if i < FLOORS else total_h
    if 0 < i:
        for (ax0, ay0, ax1, ay1) in ((x0 + WALL, WALL, x1 - WALL, sy0), (x0 + WALL, sy0, sx0, sy1), (sx1, sy0, x1 - WALL, sy1)):
            add(["LOD0"], box(ax0, ay0, z - SLAB, ax1, ay1, z), M["floor"], collide=True, walk=i < FLOORS)
    else:
        add(["LOD0"], box(x0 + WALL, WALL, -0.2, x1 - WALL, D - WALL, 0.0), M["floor"], collide=True, walk=True)
# stairwell walls (interior) and stair flights: two flights per storey with a mid landing
for wx in (sx0 - 0.2, sx1):
    add(["LOD0"], box(wx, sy0, 0, wx + 0.2, sy1, total_h), M["interior"], collide=True)
for i in range(FLOORS - 1):
    z0, h = floor_z(i), floor_h(i)
    mid, half = z0 + h / 2, STAIR_W / 2
    land_y = sy1 - 1.4
    steps = 10
    for k in range(steps):                                     # flight 1: up along +Y on the left half
        t0, t1 = k / steps, (k + 1) / steps
        ya, yb = sy0 + 0.2 + t0 * (land_y - sy0 - 0.2), sy0 + 0.2 + t1 * (land_y - sy0 - 0.2)
        add(["LOD0"], box(sx0, ya, z0, sx0 + half - 0.05, yb, z0 + t1 * (h / 2)), M["stairs"], collide=True, walk=True)
    add(["LOD0"], box(sx0, land_y, mid - 0.2, sx1, sy1, mid), M["stairs"], collide=True, walk=True)  # landing
    for k in range(steps):                                     # flight 2: back along -Y on the right half
        t0, t1 = k / steps, (k + 1) / steps
        ya, yb = land_y - t1 * (land_y - sy0 - 0.2), land_y - t0 * (land_y - sy0 - 0.2)
        add(["LOD0"], box(sx0 + half + 0.05, ya, mid, sx1, yb, mid + t1 * (h / 2)), M["stairs"], collide=True, walk=True)
# flats: two per upper floor, entered from the stairwell landing; one partition wall each with a door gap
for i in range(1, FLOORS):
    z0, h = floor_z(i), floor_h(i)
    for side, (fx0, fx1) in (("L", (x0 + WALL, sx0 - 0.2)), ("R", (sx1 + 0.2, x1 - WALL))):
        dx = sx0 - 0.2 if side == "L" else sx1
        doors.append((f"flat_{i}{side}", (dx, sy0 + 1.0, z0, dx + 0.2, sy0 + 2.0, z0 + 2.1), (dx + 0.1, sy0 + 1.0, z0)))
        py = WALL + (sy0 - WALL) * 0.55                          # partition between front rooms and back rooms
        add(["LOD0"], box(fx0, py, z0, fx0 + (fx1 - fx0) * 0.4, py + 0.12, z0 + h - SLAB), M["interior"], collide=True)
        add(["LOD0"], box(fx0 + (fx1 - fx0) * 0.4 + 1.0, py, z0, fx1, py + 0.12, z0 + h - SLAB), M["interior"], collide=True)
        cx = (fx0 + fx1) / 2
        loot.append((cx, WALL + 1.5, z0 + 0.05, "residential"))
        loot.append((cx, sy0 - 1.2, z0 + 0.05, "kitchen"))

# --- mansard roof -----------------------------------------------------------------------------------------
rz, ins, top = total_h, 1.6, total_h + 4.5
rv = [(x0, 0, rz), (x1, 0, rz), (x1, D, rz), (x0, D, rz),
      (x0, ins, rz + 3.2), (x1, ins, rz + 3.2), (x1, D - ins, rz + 3.2), (x0, D - ins, rz + 3.2),
      (x0, D / 2, top), (x1, D / 2, top)]
rf = [(0, 1, 5, 4), (2, 3, 7, 6), (4, 5, 9, 8), (6, 7, 8, 9), (0, 4, 7, 3), (1, 2, 6, 5), (4, 8, 7), (5, 6, 9)]
for lod in parts:
    parts[lod].append((rv, rf, M["roof"]))
cols.append(box(x0, 0, rz, x1, D, rz + 3.2))

# --- build Blender objects with the universal naming convention -------------------------------------------
def mesh_object(obj_name, pieces, with_mats=True):
    verts, faces, mats, mat_ix = [], [], [], []
    for v, f, m in pieces:
        base = len(verts)
        verts += v
        if m not in mats:
            mats.append(m)
        for face in f:
            faces.append(tuple(base + i for i in face)); mat_ix.append(mats.index(m))
    me = bpy.data.meshes.new(obj_name); me.from_pydata(verts, [], faces); me.update()
    for m in mats:
        me.materials.append(m)
    for poly, ix in zip(me.polygons, mat_ix):
        poly.material_index = ix
    ob = bpy.data.objects.new(obj_name, me); col_root.objects.link(ob)
    return ob


for lod, pieces in parts.items():
    mesh_object(lod, pieces)
for n, (v, f) in enumerate(cols):
    ob = mesh_object(f"COL_{n:03}", [(v, f, M["interior"])]); ob.hide_render = True
for n, (v, f) in enumerate(navs):
    ob = mesh_object(f"NAV_{n:03}", [(v, f, M["floor"])]); ob.hide_render = True
for n, (tag, (a, b, c, d, e, g), hinge) in enumerate(doors):
    ob = mesh_object(f"DOOR_{n:02}", [(*box(a, b, c, d, e, g), M["door"])])
    ob["hinge"] = list(hinge); ob["open_deg"] = 95.0; ob["tag"] = tag
for n, (x, y, z, cat) in enumerate(loot):
    e = bpy.data.objects.new(f"LOOT_{n:02}", None); e.location = (x, y, z); e["category"] = cat; col_root.objects.link(e)
for n, (x, y, z) in enumerate(entrances):
    e = bpy.data.objects.new(f"ENTRANCE_{n:02}", None); e.location = (x, y, z); col_root.objects.link(e)

# origin: footprint centre at ground level
for ob in col_root.objects:
    ob.location.y -= D / 2

glb = out / f"{name}.glb"
bpy.ops.export_scene.gltf(filepath=str(glb), export_format="GLB", export_extras=True, use_visible=False)
meta = {"archetype": "altbau_mittelhaus", "name": name,
        "parameters": {"width": W, "depth": D, "floors": FLOORS, "seed": SEED},
        "dimensions_m": {"width": W, "depth": D, "eaves_height": total_h, "ridge_height": top},
        "counts": {"collision_pieces": len(cols), "walkable_surfaces": len(navs), "doors": len(doors), "loot_points": len(loot)},
        "licences": {"geometry": "project-owned", "materials": "flat colours (Poly Haven CC0 textures planned)"}}
(out / f"{name}.json").write_text(json.dumps(meta, indent=1))
print("exported", glb, json.dumps(meta["counts"]))

if "--render" in argv:
    for ob in col_root.objects:
        ob.hide_render = ob.name.startswith(("COL_", "NAV_", "LOD1", "LOD2"))
    ground = bpy.data.meshes.new("ground")
    ground.from_pydata([(-40, -40, 0), (40, -40, 0), (40, 40, 0), (-40, 40, 0)], [], [(0, 1, 2, 3)])
    g = bpy.data.objects.new("ground", ground); g.data.materials.append(material("pavement", (0.5, 0.5, 0.48)))
    scene.collection.objects.link(g)
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN")); scene.collection.objects.link(sun)
    sun.rotation_euler = (math.radians(50), 0, math.radians(-35)); sun.data.energy = 3.5
    world = bpy.data.worlds.new("w"); world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.6, 0.7, 0.85, 1); scene.world = world
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam")); scene.collection.objects.link(cam); scene.camera = cam
    scene.render.engine = "CYCLES"; scene.cycles.samples = 24
    scene.render.resolution_x, scene.render.resolution_y = 1200, 800
    from mathutils import Vector
    views = {"street": ((W * 0.9, -D * 1.9, 6.0), (0, 0, total_h * 0.45), 30),
             "stairwell": ((0.6, D / 2 - WALL - 1.2, floor_z(1) + 1.7), (-0.5, -D / 2, floor_z(1) + 1.2), 16)}
    for vname, (loc, tgt, lens) in views.items():
        cam.location = loc
        cam.rotation_euler = (Vector(tgt) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
        cam.data.lens = lens
        scene.render.filepath = str(out / f"{name}_{vname}.png")
        bpy.ops.render.render(write_still=True)
    print("rendered previews")
