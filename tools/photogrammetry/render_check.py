"""Check renders of a landmark GLB: three textured views plus the collision boxes, as one contact sheet.

blender -b --factory-startup --python render_check.py -- MODEL.glb OUT.png [--size 640]
Cycles on the CPU with few samples, so it also runs headless in containers without a GPU.
"""

import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

args = sys.argv[sys.argv.index("--") + 1:]
glb, out = args[0], args[1]
size = int(args[args.index("--size") + 1]) if "--size" in args else 640
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb)
scene = bpy.context.scene
objs = [o for o in scene.objects if o.type == "MESH"]
lod0 = [o for o in objs if "_LOD0" in o.name]
cols = [o for o in objs if o.name.startswith("COL_")]
for o in objs:
    if o not in lod0 and o not in cols:
        o.hide_render = True
pts = [o.matrix_world @ Vector(c) for o in lod0 for c in o.bound_box]
lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
centre = (lo + hi) / 2
radius = max((hi - lo).length / 2, 5)

ground = bpy.data.meshes.new("ground")
r = radius * 3
ground.from_pydata([(-r, -r, 0), (r, -r, 0), (r, r, 0), (-r, r, 0)], [], [(0, 1, 2, 3)])
g = bpy.data.objects.new("ground", ground)
scene.collection.objects.link(g)
gm = bpy.data.materials.new("ground")
gm.diffuse_color = (0.35, 0.35, 0.33, 1)
g.data.materials.append(gm)
colmat = bpy.data.materials.new("col")
colmat.use_nodes = True
bsdf = colmat.node_tree.nodes["Principled BSDF"]
bsdf.inputs["Base Color"].default_value = (0.9, 0.3, 0.1, 1)
bsdf.inputs["Alpha"].default_value = 0.35
for o in cols:
    o.data.materials.clear()
    o.data.materials.append(colmat)

world = bpy.data.worlds.new("w")
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.75, 0.82, 0.9, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 1.2
scene.world = world
sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
sun.data.energy = 3
sun.rotation_euler = (math.radians(50), 0, math.radians(30))
scene.collection.objects.link(sun)
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
scene.collection.objects.link(cam)
scene.camera = cam
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 16
scene.cycles.use_denoising = True
scene.render.resolution_x = size
scene.render.resolution_y = int(size * 0.75)
scene.render.film_transparent = False

views = [("SE", 135, 35, False), ("NW", -45, 35, False), ("SW", 225, 55, False), ("collision", 135, 35, True)]
tmp = []
for label, az, el, show_col in views:
    for o in cols:
        o.hide_render = not show_col
    for o in lod0:
        o.hide_render = show_col
    d = radius * 2.6
    a, e = math.radians(az), math.radians(el)
    cam.location = centre + Vector((d * math.cos(e) * math.sin(a), d * math.cos(e) * math.cos(a), d * math.sin(e)))
    cam.rotation_euler = (centre - cam.location).to_track_quat("-Z", "Y").to_euler()
    path = str(Path(out).with_suffix(f".{label}.png"))
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    tmp.append(path)

# contact sheet (2 x 2)
imgs = [bpy.data.images.load(p) for p in tmp]
w, h = imgs[0].size
sheet = bpy.data.images.new("sheet", w * 2, h * 2)
import numpy as np
buf = np.zeros((h * 2, w * 2, 4), np.float32)
for i, im in enumerate(imgs):
    px = np.array(im.pixels[:], np.float32).reshape(h, w, 4)
    row, col = 1 - i // 2, i % 2
    buf[row * h:(row + 1) * h, col * w:(col + 1) * w] = px
sheet.pixels = buf.ravel()
sheet.filepath_raw = out
sheet.file_format = "PNG"
sheet.save()
for p in tmp:
    Path(p).unlink()
print("rendered", out)
