"""Turn an aligned photogrammetry mesh into a universal glTF and a DayZ P3D (MLOD) with LODs and collision.

blender -b --factory-startup --python blender_landmark.py -- \
    MESH.obj ALIGN.json PARTS.json NAME OUT_DIR TEXTURE_PREFIX [A3OB_ADDON_DIR]

  MESH.obj         OpenMVS textured mesh (scene coordinates)
  ALIGN.json       align.py result (scene -> local metres, x east, y north, z up, origin at footprint centroid)
  PARTS.json       parts.py result (collision boxes, footprint rings)
  TEXTURE_PREFIX   in-game folder of the texture, e.g. riffy\\berlinfull\\models\\landmarks\\rotes_rathaus
Writes OUT_DIR/NAME.glb (LOD0 + COL_n nodes, engine-neutral), OUT_DIR/NAME.p3d (when the add-on is given),
OUT_DIR/NAME_co.png (power-of-two texture to convert to NAME_co.paa) and OUT_DIR/NAME.report.json.
"""

import json
import math
import sys
import time
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

args = sys.argv[sys.argv.index("--") + 1:]
mesh_path, align_path, parts_path, name, out_dir, tex_prefix = args[:6]
addon_dir = args[6] if len(args) > 6 else None
out = Path(out_dir)
out.mkdir(parents=True, exist_ok=True)
align = json.loads(Path(align_path).read_text())
parts = json.loads(Path(parts_path).read_text())
LOD_TRIS = (30000, 10000, 3000)          # DayZ binarize rejects LODs with too many points (60k tris failed)
CROP_BUFFER, TEX_SIZE = 2.0, 4096
t0 = time.time()
report = {"name": name}

bpy.ops.wm.read_factory_settings(use_empty=True)

# --- import + align ------------------------------------------------------------------------------------------
bpy.ops.wm.obj_import(filepath=mesh_path, forward_axis="Y", up_axis="Z")
obj = [o for o in bpy.context.scene.objects if o.type == "MESH"][0]
obj.name = f"{name}_source"
obj.matrix_world = Matrix(align["matrix"]) @ obj.matrix_world
bpy.context.view_layer.objects.active = obj
obj.select_set(True)
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
report["faces_in"] = len(obj.data.polygons)
# --- crop to the footprint (+ buffer) and the plausible height range ------------------------------------------
rings = [np.array(r) for r in parts["footprint_rings"]]
height = float(align["height_m"])
me = obj.data
n = len(me.polygons)
cent = np.empty(n * 3)
me.polygons.foreach_get("center", cent)
cent = cent.reshape(n, 3)
px, py = cent[:, 0], cent[:, 1]
inside = np.zeros(n, bool)
near = np.full(n, np.inf)
for r in rings:
    for (x1, y1), (x2, y2) in zip(r[:-1], r[1:]):
        crosses = ((y1 > py) != (y2 > py)) & (px < (x2 - x1) * (py - y1) / (y2 - y1 + 1e-12) + x1)
        inside ^= crosses
        dx, dy = x2 - x1, y2 - y1
        t = np.clip(((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy + 1e-12), 0, 1)
        near = np.minimum(near, np.hypot(px - (x1 + t * dx), py - (y1 + t * dy)))
keep = (inside | (near < CROP_BUFFER)) & (cent[:, 2] > -1.0) & (cent[:, 2] < height * 1.35)
bm = bmesh.new()
bm.from_mesh(me)
bm.faces.ensure_lookup_table()
bmesh.ops.delete(bm, geom=[f for f, k in zip(bm.faces, keep) if not k], context="FACES")
# drop small floating islands (trees, cars, noise) - keep pieces with at least 2 % of the faces
bm.faces.ensure_lookup_table()
seen, islands = set(), []
for f in bm.faces:
    if f.index in seen:
        continue
    stack, isl = [f], []
    seen.add(f.index)
    while stack:
        g = stack.pop()
        isl.append(g)
        for e in g.edges:
            for h in e.link_faces:
                if h.index not in seen:
                    seen.add(h.index)
                    stack.append(h)
    islands.append(isl)
total = sum(len(i) for i in islands)
small = [f for isl in islands if len(isl) < 0.02 * total for f in isl]
bmesh.ops.delete(bm, geom=small, context="FACES")
bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
bm.to_mesh(me)
bm.free()

# drop sky: upper faces whose photo colour is sky blue / white-blue (ReconstructMesh closes surfaces into the sky)
_img = next((n.image for m in me.materials if m and m.node_tree for n in m.node_tree.nodes
             if n.type == "TEX_IMAGE" and n.image), None)
if _img is not None:
    W, H = _img.size
    px = np.array(_img.pixels[:], np.float32).reshape(H, W, 4)[..., :3]
    uvl = me.uv_layers.active.data
    uv = np.empty(len(uvl) * 2)
    uvl.foreach_get("uv", uv)
    uv = uv.reshape(-1, 2)
    starts = np.empty(len(me.polygons), int)
    me.polygons.foreach_get("loop_start", starts)
    counts = np.empty(len(me.polygons), int)
    me.polygons.foreach_get("loop_total", counts)
    fuv = np.add.reduceat(uv, starts) / counts[:, None]
    col = px[np.clip((fuv[:, 1] * H).astype(int), 0, H - 1), np.clip((fuv[:, 0] * W).astype(int), 0, W - 1)]
    zc = np.empty(len(me.polygons) * 3)
    me.polygons.foreach_get("center", zc)
    zc = zc.reshape(-1, 3)[:, 2]
    sky = (col[:, 2] > col[:, 0] + 0.12) & (col[:, 2] > 0.45) & (zc > 0.3 * height)
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.faces.ensure_lookup_table()
    bmesh.ops.delete(bm, geom=[f for f, s in zip(bm.faces, sky) if s], context="FACES")
    bm.to_mesh(me)
    bm.free()
    report["sky_faces_removed"] = int(sky.sum())
report["faces_cropped"] = len(me.polygons)
report["islands_removed"] = sum(1 for isl in islands if len(isl) < 0.02 * total)

# --- LODs with a clean UV layout and the photo texture baked onto it --------------------------------------------
# OpenMVS atlases consist of thousands of tiny charts; decimating such a mesh scrambles its UVs. So: decimate,
# unwrap anew (few large islands), bake the colour from the full-resolution scan onto one power-of-two texture.
if not any(n.type == "TEX_IMAGE" and n.image for m in me.materials if m and m.use_nodes for n in m.node_tree.nodes):
    raise SystemExit("mesh has no texture image")


def decimate(o, tris):
    faces = len(o.data.polygons)
    if faces > tris:
        mod = o.modifiers.new("decimate", "DECIMATE")
        mod.ratio = tris / faces
        mod.use_collapse_triangulate = True
        bpy.context.view_layer.objects.active = o
        bpy.ops.object.modifier_apply(modifier=mod.name)


def copy_of(src, suffix):
    o = src.copy()
    o.data = src.data.copy()
    o.name = f"{name}_{suffix}"
    bpy.context.scene.collection.objects.link(o)
    return o


lod0 = copy_of(obj, "LOD0")
decimate(lod0, LOD_TRIS[0])
while lod0.data.uv_layers:
    lod0.data.uv_layers.remove(lod0.data.uv_layers[0])
lod0.data.uv_layers.new(name="UVMap")
lod0.data.materials.clear()
bpy.ops.object.select_all(action="DESELECT")
bpy.context.view_layer.objects.active = lod0
lod0.select_set(True)
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.002, area_weight=1.0)
bpy.ops.object.mode_set(mode="OBJECT")

baked = bpy.data.images.new(f"{name}_co", TEX_SIZE, TEX_SIZE)
mat = bpy.data.materials.new(f"{name}_mat")
mat.use_nodes = True
nodes = mat.node_tree.nodes
tex = nodes.new("ShaderNodeTexImage")
tex.image = baked
nodes.active = tex
mat.node_tree.links.new(tex.outputs["Color"], nodes["Principled BSDF"].inputs["Base Color"])
nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.9
lod0.data.materials.append(mat)

scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 1
bake = scene.render.bake
bake.use_selected_to_active = True
bake.cage_extrusion = 0.6
bake.max_ray_distance = 1.5
bake.margin = 4
bpy.ops.object.select_all(action="DESELECT")
obj.select_set(True)
lod0.select_set(True)
bpy.context.view_layer.objects.active = lod0
tb = time.time()
bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, use_clear=True)
report["bake_seconds"] = round(time.time() - tb, 1)
tex_png = out / f"{name}_co.png"
baked.filepath_raw = str(tex_png)
baked.file_format = "PNG"
baked.save()
report["texture"] = [TEX_SIZE, TEX_SIZE]

lods = [lod0]
for i, t in enumerate(LOD_TRIS[1:], 1):
    o = copy_of(lod0, f"LOD{i}")
    decimate(o, t)
    lods.append(o)
bpy.data.objects.remove(obj)
for o in lods:
    # smooth shading shares vertex normals; flat shading makes DayZ split every triangle into 3 vertices
    # (30k tris -> 90k vertices, which binarize refuses to load)
    o.data.shade_smooth()
report["lod_faces"] = [len(o.data.polygons) for o in lods]

# --- collision boxes ---------------------------------------------------------------------------------------------
cols = []
for i, p in enumerate(parts["parts"], 1):
    bm = bmesh.new()
    lo = [bm.verts.new((x, y, p["z0"])) for x, y in p["base"]]
    hi = [bm.verts.new((x, y, p["z1"])) for x, y in p["base"]]
    bm.faces.new(list(reversed(lo)))
    bm.faces.new(hi)
    for k in range(4):
        bm.faces.new((lo[k], lo[(k + 1) % 4], hi[(k + 1) % 4], hi[k]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    m = bpy.data.meshes.new(f"COL_{i}")
    bm.to_mesh(m)
    bm.free()
    o = bpy.data.objects.new(f"COL_{i}", m)
    bpy.context.scene.collection.objects.link(o)
    cols.append(o)

# --- universal glTF: LOD0..2 + COL_n with extras ------------------------------------------------------------------
root = bpy.data.objects.new(name, None)
bpy.context.scene.collection.objects.link(root)
root["universal_building"] = json.dumps({"kind": "landmark_scan", "origin_utm33": align["origin_utm"],
                                         "frame": "x east, y north, z up, metres, origin at footprint centroid on the ground",
                                         "lods": [o.name for o in lods], "collision": [o.name for o in cols]})
for o in lods + cols:
    o.parent = root
for o in cols:
    o["collision"] = "convex_box"
bpy.ops.object.select_all(action="DESELECT")
for o in [root] + lods + cols:
    o.select_set(True)
bpy.ops.export_scene.gltf(filepath=str(out / f"{name}.glb"), use_selection=True, export_extras=True,
                          export_format="GLB", export_yup=True, export_image_format="JPEG")
for o in lods + cols:
    o.parent = None

# --- DayZ P3D via Arma 3 Object Builder ----------------------------------------------------------------------------
if addon_dir:
    import addon_utils
    sys.path.insert(0, addon_dir)
    if not addon_utils.enable("Arma3ObjectBuilder", default_set=True):
        raise SystemExit("Arma3ObjectBuilder add-on could not be enabled")
    from Arma3ObjectBuilder.utilities.data import LOD
    tex_game = f"{tex_prefix}\\{name}_co.paa"
    for i, o in enumerate(lods):
        p = o.a3ob_properties_object
        p.is_a3_lod = True
        p.lod = str(LOD.VISUAL)
        p.resolution = (0, 2, 8)[i]
        for mat in o.data.materials:
            mp = mat.a3ob_properties_material
            mp.texture_type = "TEX"
            mp.texture_path = tex_game
    # one Geometry object made of the boxes, each box a component
    bpy.ops.object.select_all(action="DESELECT")
    for o in cols:
        o.select_set(True)
    bpy.context.view_layer.objects.active = cols[0]
    for o in cols:
        vg = o.vertex_groups.new(name=f"component{int(o.name.split('_')[1]):02}")
        vg.add(list(range(len(o.data.vertices))), 1.0, "REPLACE")
    bpy.ops.object.join()
    geo = bpy.context.view_layer.objects.active
    geo.name = f"{name}_Geometry"
    bm = bmesh.new()
    bm.from_mesh(geo.data)
    layer = bm.verts.layers.float.new("a3ob_mass")
    for v in bm.verts:
        v[layer] = 200000.0 / len(bm.verts)
    bm.to_mesh(geo.data)
    bm.free()
    gp = geo.a3ob_properties_object
    gp.is_a3_lod = True
    gp.lod = str(LOD.GEOMETRY)
    for k, v in (("map", "building"), ("autocenter", "0")):
        pr = gp.properties.add()
        pr.name, pr.value = k, v
    for lod in (LOD.VIEW_GEOMETRY, LOD.FIRE_GEOMETRY):
        gp.copies.add().lod = str(lod)
    bpy.ops.object.select_all(action="DESELECT")
    for o in lods + [geo]:
        o.select_set(True)
    bpy.ops.a3ob.export_p3d(filepath=str(out / f"{name}.p3d"), use_selection=True, apply_transforms=False,
                            apply_modifiers=False, validate_lods=True, validate_lods_warning_errors=False,
                            generate_components=False)
    report["p3d"] = str(out / f"{name}.p3d")

report["seconds"] = round(time.time() - t0, 1)
(out / f"{name}.report.json").write_text(json.dumps(report, indent=1))
print("REPORT", json.dumps(report))
