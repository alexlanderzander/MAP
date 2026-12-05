"""DayZ adapter: universal building glTF -> DayZ P3D (MLOD) + CE loot prototype + config snippet.

blender -b --factory-startup --python dayz_adapter.py -- BUILDING.glb A3OB_ADDON_DIR OUT_DIR GAME_FOLDER

  GAME_FOLDER  in-game folder of the model, e.g. riffy\\berlinfull\\models\\universal
Mapping of the naming conventions (see README.md):
  LOD0/LOD1/LOD2  -> visual resolutions 0 / 2 / 8 (flat material colours become procedural colour textures)
  COL_n           -> one Geometry component each; View and Fire Geometry are copies
  NAV_n           -> Roadway LOD (only the upward-facing faces, so players walk on floors and stairs)
  DOOR_n          -> left out in this version: doorways stay open (animated doors need model.cfg + memory)
  LOOT_n          -> <name>.mapgroupproto.xml (CE container points, model-local coordinates)
Writes OUT_DIR/<name>.p3d, <name>.mapgroupproto.xml, <name>.config.cpp (CfgVehicles house class).
"""

import json
import sys
from pathlib import Path

import addon_utils
import bmesh
import bpy

args = sys.argv[sys.argv.index("--") + 1:]
glb, addon_dir, out_dir, game_folder = args[:4]
name = Path(glb).stem
out = Path(out_dir)
out.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
sys.path.insert(0, addon_dir)
if not addon_utils.enable("Arma3ObjectBuilder", default_set=True):
    raise SystemExit("Arma3ObjectBuilder add-on could not be enabled")
from Arma3ObjectBuilder.utilities.data import LOD  # noqa: E402

bpy.ops.import_scene.gltf(filepath=glb)
objs = list(bpy.context.scene.objects)
for o in objs:                                   # flatten the hierarchy, keep world transforms
    if o.parent:
        mw = o.matrix_world.copy()
        o.parent = None
        o.matrix_world = mw


def base(o):
    return o.name.split(".")[0]


# group everything by name up front: joining removes objects, so later lookups must not touch them
groups = {f"LOD{i}": [o for o in objs if base(o) == f"LOD{i}" or base(o).startswith(f"LOD{i}_")] for i in range(3)}
groups["COL"] = [o for o in objs if base(o).startswith("COL_") and o.type == "MESH"]
groups["NAV"] = [o for o in objs if base(o).startswith("NAV_") and o.type == "MESH"]
loot_pos = [tuple(o.matrix_world.translation) for o in objs if base(o).startswith("LOOT_")]


def join(group, new_name):
    meshes = [o for o in group if o.type == "MESH"]
    if not meshes:
        return None
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    if len(meshes) > 1:
        bpy.ops.object.join()
    ob = bpy.context.view_layer.objects.active
    ob.name = new_name
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    return ob


def tidy(ob):
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.0005)
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
    bm.to_mesh(ob.data)
    bm.free()
    while len(ob.data.uv_layers) > 2:
        ob.data.uv_layers.remove(ob.data.uv_layers[-1])
    if not ob.data.uv_layers:
        ob.data.uv_layers.new(name="UVMap")


report = {"name": name}
export = []

# visual LODs
colors = {}
for i, res in ((0, 0), (1, 2), (2, 8)):
    ob = join(groups[f"LOD{i}"], f"{name}_LOD{i}")
    if not ob:
        continue
    tidy(ob)
    p = ob.a3ob_properties_object
    p.is_a3_lod = True
    p.lod = str(LOD.VISUAL)
    p.resolution = res
    for slot in ob.material_slots:
        mat = slot.material
        if not mat:
            continue
        c = (0.7, 0.7, 0.7, 1.0)
        if mat.use_nodes and mat.node_tree.nodes.get("Principled BSDF"):
            c = tuple(mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value)
        mat.name = "".join(ch if ch.isascii() and (ch.isalnum() or ch == "_") else "_" for ch in mat.name)
        mp = mat.a3ob_properties_material
        mp.texture_type = "COLOR"
        mp.color_value = (c[0], c[1], c[2], 1.0)
        colors[mat.name] = c
    export.append(ob)
    report[f"LOD{i}_faces"] = len(ob.data.polygons)

# geometry: one component per COL_n
cols = groups["COL"]
for k, o in enumerate(cols, 1):
    o.data = o.data.copy()
    o.data.materials.clear()
    vg = o.vertex_groups.new(name=f"component{k:03}")
    vg.add(list(range(len(o.data.vertices))), 1.0, "REPLACE")
geo = join(cols, f"{name}_Geometry")
if geo:
    tidy(geo)
    bm = bmesh.new()
    bm.from_mesh(geo.data)
    mass = bm.verts.layers.float.new("a3ob_mass")
    for v in bm.verts:
        v[mass] = 50000.0 / max(1, len(bm.verts))
    bm.to_mesh(geo.data)
    bm.free()
    gp = geo.a3ob_properties_object
    gp.is_a3_lod = True
    gp.lod = str(LOD.GEOMETRY)
    for key, val in (("class", "house"), ("map", "building"), ("damage", "no"), ("autocenter", "0")):
        pr = gp.properties.add()
        pr.name, pr.value = key, val
    for lod in (LOD.VIEW_GEOMETRY, LOD.FIRE_GEOMETRY):
        gp.copies.add().lod = str(lod)
    export.append(geo)
    report["components"] = len(cols)

# roadway: upward faces of the NAV pieces
navs = groups["NAV"]
road = join(navs, f"{name}_Roadway")
if road:
    road.data.materials.clear()
    bm = bmesh.new()
    bm.from_mesh(road.data)
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.normal.z < 0.5], context="FACES")
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
    bm.to_mesh(road.data)
    bm.free()
    rp = road.a3ob_properties_object
    rp.is_a3_lod = True
    rp.lod = str(LOD.ROADWAY)
    export.append(road)
    report["roadway_faces"] = len(road.data.polygons)

bpy.ops.object.select_all(action="DESELECT")
for o in export:
    o.select_set(True)
bpy.ops.a3ob.export_p3d(filepath=str(out / f"{name}.p3d"), use_selection=True, apply_transforms=False,
                        apply_modifiers=False, validate_lods=True, validate_lods_warning_errors=False,
                        generate_components=False)

# loot prototype (DayZ: x east, y up, z north; Blender: x east, y north, z up)
loot = loot_pos
cls = f"Land_riffy_{name}"
lines = [f'\t<group name="{cls}" lootmax="{max(2, len(loot) // 2)}">',
         '\t\t<usage name="Town" />', '\t\t<container name="lootFloor" lootmax="%d">' % max(2, len(loot) // 2)]
cats = {"residential": "Town", "kitchen": "Town", "office": "Office"}
for x, y, z in loot:
    lines.append(f'\t\t\t<point pos="{x:.3f} {z + 0.05:.3f} {y:.3f}" range="0.6" height="1.5" flags="32" />')
lines += ["\t\t</container>", "\t</group>"]
(out / f"{name}.mapgroupproto.xml").write_text("\n".join(lines) + "\n")
(out / f"{name}.config.cpp").write_text(
    f'class {cls}: HouseNoDestruct\n{{\n\tscope = 1;\n\tmodel = "{game_folder}\\{name}.p3d";\n}};\n')
report["loot_points"] = len(loot)
(out / f"{name}.dayz.json").write_text(json.dumps(report, indent=1))
print("REPORT", json.dumps(report))
