"""Render an MLOD P3D's visual LOD from outside and from inside (backface culling on) to check shells.

blender -b --factory-startup --python blender_p3d_check.py -- ADDON_DIR MODEL.p3d OUT_PREFIX
"""

import math
import sys

import addon_utils
import bpy
from mathutils import Vector

addon, model, prefix = sys.argv[sys.argv.index("--") + 1:][:3]
bpy.ops.wm.read_factory_settings(use_empty=True)
sys.path.insert(0, addon)
addon_utils.enable("Arma3ObjectBuilder", default_set=True)
bpy.ops.a3ob.import_p3d(filepath=model)
scene = bpy.context.scene
objs = [o for o in scene.objects if o.type == "MESH"]
visual = next((o for o in objs if o.a3ob_properties_object.lod == "0" and abs(o.a3ob_properties_object.resolution - 1) < 1e-6), objs[0])
for o in objs:
    o.hide_render = o is not visual
mat = bpy.data.materials.new("wall"); mat.use_nodes = True
mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.8, 0.75, 0.68, 1)
mat.use_backface_culling = True
visual.data.materials.clear(); visual.data.materials.append(mat)
pts = [visual.matrix_world @ v.co for v in visual.data.vertices]
lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
c = (lo + hi) / 2
sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN")); scene.collection.objects.link(sun)
sun.rotation_euler = (math.radians(55), 0, math.radians(30)); sun.data.energy = 4
pt = bpy.data.objects.new("lamp", bpy.data.lights.new("lamp", "POINT")); scene.collection.objects.link(pt)
pt.location = (c.x, c.y, lo.z + 2.0); pt.data.energy = 3000
world = bpy.data.worlds.new("w"); world.use_nodes = True
world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.55, 0.65, 0.8, 1); scene.world = world
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam")); scene.collection.objects.link(cam); scene.camera = cam
scene.render.engine = "CYCLES"; scene.cycles.samples = 16; scene.render.resolution_x, scene.render.resolution_y = 900, 600
size = max(hi.x - lo.x, hi.y - lo.y)
for name, loc, target, lens in (("outside", (c.x + size * 1.3, c.y - size * 1.3, lo.z + size * 0.5), (c.x, c.y, lo.z + 1), 30),
                                ("inside", (c.x, c.y, lo.z + 1.7), (c.x + 10, c.y + 3, lo.z + 2.5), 14)):
    cam.location = loc
    cam.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    cam.data.lens = lens
    scene.render.filepath = f"{prefix}-{name}.png"
    bpy.ops.render.render(write_still=True)
print("rendered", prefix)
