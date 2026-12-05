"""Convert the CC BY 4.0 Codriver Fernsehturm GLB into an editable DayZ P3D (MLOD) with collision LODs.

blender -b --factory-startup --python blender_fernsehturm.py -- GLB ADDON_DIR OUT.p3d
Model credit: Berlin Fernsehturm by Codriver, CC BY 4.0 (geographic placement © OpenStreetMap contributors).
"""

import math
import sys

import addon_utils
import bmesh
import bpy

glb, addon_dir, out = sys.argv[sys.argv.index("--") + 1:][:3]
bpy.ops.wm.read_factory_settings(use_empty=True)
sys.path.insert(0, addon_dir)
if not addon_utils.enable("Arma3ObjectBuilder", default_set=True):
    raise SystemExit("Arma3ObjectBuilder add-on could not be enabled")
from Arma3ObjectBuilder.utilities.data import LOD  # noqa: E402

# glTF (+Y up, +Z south) imports as Blender Z-up with +Y north; the P3D exporter maps Blender Z-up to DayZ Y-up.
bpy.ops.import_scene.gltf(filepath=glb)
meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
bpy.ops.object.select_all(action="DESELECT")
for o in meshes:
    o.select_set(True)
bpy.context.view_layer.objects.active = meshes[0]
bpy.ops.object.join()
visual = bpy.context.view_layer.objects.active
visual.name = "Fernsehturm Visual"
bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")   # the exporter skips parented objects
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
visual.a3ob_properties_object.is_a3_lod = True
visual.a3ob_properties_object.lod = str(LOD.VISUAL)

# P3D rules: tris/quads only, at most 2 UV channels, ASCII names.
bm_v = bmesh.new()
bm_v.from_mesh(visual.data)
bmesh.ops.triangulate(bm_v, faces=[f for f in bm_v.faces if len(f.verts) > 4])
bm_v.to_mesh(visual.data)
bm_v.free()
while len(visual.data.uv_layers) > 2:
    visual.data.uv_layers.remove(visual.data.uv_layers[-1])
for i, slot in enumerate(visual.material_slots):
    if slot.material:
        slot.material.name = f"fernsehturm_mat_{i:02}"

# Flat DayZ colour textures from the glTF base colours.
for slot in visual.material_slots:
    mat = slot.material
    color = (0.7, 0.7, 0.7, 1.0)
    if mat and mat.use_nodes:
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf:
            color = tuple(bsdf.inputs["Base Color"].default_value)
    props = mat.a3ob_properties_material
    props.texture_type = "COLOR"
    props.color_value = (color[0], color[1], color[2], 1.0)

zmin = min((visual.matrix_world @ v.co).z for v in visual.data.vertices)
zmax = max((visual.matrix_world @ v.co).z for v in visual.data.vertices)
print(f"tower height {zmax - zmin:.2f} m")


def frustum(bm, z0, z1, r0, r1, sides=12):
    """Closed convex frustum; returns its vertices (one collision component)."""
    ring0 = [bm.verts.new((r0 * math.cos(2 * math.pi * i / sides), r0 * math.sin(2 * math.pi * i / sides), z0)) for i in range(sides)]
    ring1 = [bm.verts.new((r1 * math.cos(2 * math.pi * i / sides), r1 * math.sin(2 * math.pi * i / sides), z1)) for i in range(sides)]
    bm.faces.new(list(reversed(ring0)))
    bm.faces.new(ring1)
    for i in range(sides):
        j = (i + 1) % sides
        bm.faces.new((ring0[i], ring0[j], ring1[j], ring1[i]))
    return ring0 + ring1


bm = bmesh.new()
layer = bm.verts.layers.float.new("a3ob_mass")   # create before any vertex references are held
index_sets = []


def component(make):
    """Run a builder and record the index range of the vertices it appended (new verts go to the end)."""
    start = len(bm.verts)
    make()
    index_sets.append(list(range(start, len(bm.verts))))


component(lambda: frustum(bm, zmin, zmin + 30, 15.5, 8.0))          # pedestal flare
component(lambda: frustum(bm, zmin + 30, zmin + 196, 8.0, 5.5))     # lower shaft
component(lambda: frustum(bm, zmin + 228, zmin + 249, 5.0, 4.5))    # shaft above the sphere
component(lambda: frustum(bm, zmin + 249, zmax - 1, 1.8, 0.6, 8))   # antenna
component(lambda: bmesh.ops.create_icosphere(bm, subdivisions=2, radius=16.0,
                                             matrix=__import__("mathutils").Matrix.Translation((0, 0, zmin + 212.0))))
bm.verts.index_update()
bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])   # P3D allows only tris/quads
bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
mesh = bpy.data.meshes.new("Fernsehturm Geometry")
for v in bm.verts:
    v[layer] = 50000.0 / len(bm.verts)
bm.to_mesh(mesh)
bm.free()
geometry = bpy.data.objects.new("Fernsehturm Geometry", mesh)
bpy.context.scene.collection.objects.link(geometry)
for i, idx in enumerate(index_sets, 1):
    geometry.vertex_groups.new(name=f"component{i:02}").add(idx, 1.0, "REPLACE")
gp = geometry.a3ob_properties_object
gp.is_a3_lod = True
gp.lod = str(LOD.GEOMETRY)
for name, value in (("map", "tower"), ("autocenter", "0")):   # static object, no house class
    p = gp.properties.add()
    p.name, p.value = name, value
for lod in (LOD.VIEW_GEOMETRY, LOD.FIRE_GEOMETRY):
    gp.copies.add().lod = str(lod)

bpy.ops.object.select_all(action="DESELECT")
visual.select_set(True)
geometry.select_set(True)
bpy.ops.a3ob.export_p3d(filepath=out, use_selection=True, apply_transforms=False, apply_modifiers=False,
                        validate_lods=True, validate_lods_warning_errors=False, generate_components=False)
print("exported", out)
