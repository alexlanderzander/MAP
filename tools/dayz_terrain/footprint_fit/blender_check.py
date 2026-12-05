"""Blender (headless) check render of an exported Berlin area: terrain mesh + building boxes.

blender -b --python blender_check.py -- SCENE.json OUT.png [--cam CX CZ HEIGHT TX TZ]
"""

import json
import math
import sys

import bpy
from mathutils import Matrix, Vector

args = sys.argv[sys.argv.index("--") + 1:]
scene_path, out = args[0], args[1]
cam = list(map(float, args[args.index("--cam") + 1:args.index("--cam") + 6])) if "--cam" in args else None
data = json.load(open(scene_path))

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

# DayZ: x east, y up, z north  ->  Blender: x east, y north, z up
grid, cell = data["grid"], data["cell"]
ox, oz = data["offset"]
rows, cols = len(grid), len(grid[0])
base = min(min(r) for r in grid)
verts = [(ox + i * cell, oz + j * cell, grid[j][i] - base) for j in range(rows) for i in range(cols)]
faces = [(j * cols + i, j * cols + i + 1, (j + 1) * cols + i + 1, (j + 1) * cols + i) for j in range(rows - 1) for i in range(cols - 1)]
mesh = bpy.data.meshes.new("terrain"); mesh.from_pydata(verts, [], faces); mesh.update()
terrain = bpy.data.objects.new("terrain", mesh); scene.collection.objects.link(terrain)


def material(name, rgb):
    mat = bpy.data.materials.new(name); mat.use_nodes = True
    mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (*rgb, 1)
    mat.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.8
    return mat


terrain.data.materials.append(material("ground", (0.36, 0.40, 0.30)))
mats = {"block": material("block", (0.72, 0.30, 0.24)), "house": material("house", (0.85, 0.58, 0.28)),
        "office": material("office", (0.30, 0.45, 0.75)), "other": material("other", (0.5, 0.5, 0.5))}

cube_verts = [(sx, sy, sz) for sx in (0, 1) for sy in (0, 1) for sz in (0, 1)]
cube_faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
by_kind = {}
for b in data["boxes"]:
    lo, hi, r = b["low"], b["high"], b["rot"]
    for sx, sy, sz in cube_verts:
        lx, ly, lz = (lo[0], hi[0])[sx], (lo[1], hi[1])[sy], (lo[2], hi[2])[sz]
        wx = b["x"] + r[0] * lx + r[3] * ly + r[6] * lz
        wy = b["y"] + r[1] * lx + r[4] * ly + r[7] * lz
        wz = b["z"] + r[2] * lx + r[5] * ly + r[8] * lz
        by_kind.setdefault(b["kind"], ([], []))[0].append((wx, wz, wy - base))
    k = by_kind[b["kind"]]
    start = len(k[0]) - 8
    k[1].extend(tuple(start + i for i in f) for f in cube_faces)
for kind, (v, f) in by_kind.items():
    m = bpy.data.meshes.new(kind); m.from_pydata(v, [], f); m.update()
    o = bpy.data.objects.new(kind, m); o.data.materials.append(mats[kind]); scene.collection.objects.link(o)

tv, tf = [], []
for x, y, z in data["trees"]:
    s = len(tv)
    tv += [(x - 2, z - 2, y - base), (x + 2, z - 2, y - base), (x, z + 2, y - base), (x, z, y - base + 9)]
    tf += [(s, s + 1, s + 3), (s + 1, s + 2, s + 3), (s + 2, s, s + 3)]
if tv:
    m = bpy.data.meshes.new("trees"); m.from_pydata(tv, [], tf); m.update()
    o = bpy.data.objects.new("trees", m); o.data.materials.append(material("tree", (0.12, 0.35, 0.12))); scene.collection.objects.link(o)

sx, sz = data["size"]
if cam is None:
    cam = [sx * 0.5, -sz * 0.15, 260, sx * 0.5, sz * 0.5]
camera = bpy.data.objects.new("cam", bpy.data.cameras.new("cam")); scene.collection.objects.link(camera)
camera.location = (cam[0], cam[1], cam[2])
direction = Vector((cam[3], cam[4], 0)) - camera.location
camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
camera.data.lens = 28
scene.camera = camera
sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN")); scene.collection.objects.link(sun)
sun.rotation_euler = (math.radians(50), 0, math.radians(35)); sun.data.energy = 4
world = bpy.data.worlds.new("w"); world.use_nodes = True
world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.62, 0.72, 0.85, 1)
world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.8
scene.world = world
scene.render.engine = "CYCLES"; scene.cycles.device = "CPU"; scene.cycles.samples = 24
scene.render.resolution_x, scene.render.resolution_y = 1600, 900
scene.render.filepath = out
bpy.ops.render.render(write_still=True)
print("rendered", out)
