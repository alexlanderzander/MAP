"""Build Blender source and editable P3D models from the Berlin geometry extract."""

import argparse
import csv
import json
import math
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

import addon_utils
import bmesh
import bpy
from mathutils import Euler, Vector


def new_object(name, vertices, faces, collection, lod):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    obj.a3ob_properties_object.is_a3_lod = True
    obj.a3ob_properties_object.lod = str(lod)
    return obj


def color_material(color):
    name = "Berlin LoD2 " + " ".join(f"{channel:.2f}" for channel in color[:3])
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials.new(name)
        material.diffuse_color = color
        props = material.a3ob_properties_material
        props.texture_type = "COLOR"
        props.color_value = color
    return material


def create_visual(model, collection, lod, flat_colors=True):
    vertices, faces, colors = [], [], []
    for surface in model["visualSurfaces"]:
        start = len(vertices)
        vertices.extend(surface["vertices"])
        faces.extend(tuple(start + i for i in face) for face in surface["faces"])
        colors.extend([tuple(surface["color"])] * len(surface["faces"]))
    obj = new_object(model["name"] + " Visual", vertices, faces, collection, lod)
    if not flat_colors:
        return obj
    color_ids = {}
    for face, color in zip(obj.data.polygons, colors):
        if color not in color_ids:
            color_ids[color] = len(obj.data.materials)
            obj.data.materials.append(color_material(color))
        face.material_index = color_ids[color]
    return obj


def prism_mesh(parts, bottom, top, limits=None):
    vertices, faces, component_vertices = [], [], []
    heights = [(bottom, top)] * len(parts) if limits is None else limits
    for outline, (low, high) in zip(parts, heights, strict=True):
        count = len(outline)
        base = len(vertices)
        roof = base + count
        vertices.extend((x, y, height) for height in (low, high) for x, y in outline)
        component_vertices.append(list(range(base, base + count * 2)))
        for i in range(1, count - 1):
            faces.extend(((base, base + i + 1, base + i), (roof, roof + i, roof + i + 1)))
        for i in range(count):
            j = (i + 1) % count
            faces.extend(((base + i, base + j, roof + j), (base + i, roof + j, roof + i)))
    return vertices, faces, component_vertices


def create_collision(model, collection, lod_types):
    vertices, faces, components = prism_mesh(model["collisionComponents"],
                                            model["collisionBottom"], model["collisionTop"],
                                            model.get("collisionLimits"))
    obj = new_object(model["name"] + " Collision", vertices, faces, collection, lod_types.GEOMETRY)
    obj.display_type = "WIRE"
    obj.hide_render = True
    for i, indices in enumerate(components, 1):
        obj.vertex_groups.new(name=f"component{i:02}").add(indices, 1, "REPLACE")
    props = obj.a3ob_properties_object
    for name, value in (("class", "house"), ("map", "house"), ("autocenter", "0")):
        prop = props.properties.add()
        prop.name, prop.value = name, value
    for lod in (lod_types.VIEW_GEOMETRY, lod_types.FIRE_GEOMETRY):
        props.copies.add().lod = str(lod)
    mesh = bmesh.new()
    try:
        mesh.from_mesh(obj.data)
        if not all(edge.is_manifold for edge in mesh.edges) or mesh.calc_volume(signed=True) <= 0:
            raise ValueError(f"{obj.name}: collision components must be closed with outward-facing normals")
        layer = mesh.verts.layers.float.new("a3ob_mass")
        for vertex in mesh.verts:
            # Nominal authoring mass for the static shell. DayZ decides actual simulation behavior.
            vertex[layer] = 1000 / len(mesh.verts)
        mesh.to_mesh(obj.data)
    finally:
        mesh.free()
    return obj


def create_roadway(model, collection, lod_types):
    settings = model["roadway"]
    obj = new_object(model["name"] + " Roadway", settings["vertices"], settings["faces"], collection, lod_types.ROADWAY)
    name = settings["surface"]
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials.new(name)
        props = material.a3ob_properties_material
        props.texture_type = "CUSTOM"
        props.color_raw = name
    obj.data.materials.append(material)
    return obj


def validate_p3d(path, model, p3d, lod_types, textures=None, far_resolution=None):
    exported = p3d.P3D_MLOD.read_file(str(path))
    near_key = (lod_types.VISUAL, 1)
    collision_lods = (lod_types.GEOMETRY, lod_types.VIEW_GEOMETRY, lod_types.FIRE_GEOMETRY)
    expected = {near_key, *((kind, 0) for kind in collision_lods)}
    if far_resolution is not None:
        expected.add((lod_types.VISUAL, far_resolution))
    if "roadway" in model:
        expected.add((lod_types.ROADWAY, 0))
    actual = {lod.resolution.get(): lod for lod in exported.lods}
    if len(exported.lods) != len(expected) or actual.keys() != expected:
        raise ValueError(f"{path}: missing or duplicate P3D LOD")
    geometry = actual[lod_types.GEOMETRY, 0]
    component_count = len(model["collisionComponents"])
    for lod_type in collision_lods:
        lod = actual[lod_type, 0]
        if len(lod.faces) != len(geometry.faces):
            raise ValueError(f"{path}: inconsistent collision faces")
        selections = {tag.name.lower() for tag in lod.taggs if tag.name.lower().startswith("component")}
        if selections != {f"component{i:02}" for i in range(1, component_count + 1)}:
            raise ValueError(f"{path}: incorrect component names")
    mass = next((tag.data.masses for tag in geometry.taggs if tag.name == "#Mass#"), [])
    if len(mass) != len(geometry.verts) or not math.isclose(sum(mass), 1000, abs_tol=0.1):
        raise ValueError(f"{path}: missing or incorrect Geometry LOD mass")
    if "roadway" in model:
        source = model["roadway"]
        roadway = actual[lod_types.ROADWAY, 0]
        if (len(roadway.faces) != len(source["faces"])
                or {face[3].replace("/", "\\").lower() for face in roadway.faces} != {source["surface"].lower()}):
            raise ValueError(f"{path}: grounded Roadway mesh or native material did not survive export")
    near = actual[near_key]
    validate_visual(path, near, textures)
    if far_resolution is not None:
        far = actual[lod_types.VISUAL, far_resolution]
        validate_visual(path, far, textures)
        if not 0 < len(far.faces) < len(near.faces):
            raise ValueError(f"{path}: secondary Resolution LOD must reduce the visual face count")
    expected_x, expected_y = zip(*(point for outline in model["collisionComponents"] for point in outline))
    for coordinates, axis in zip((expected_x, expected_y, [model["collisionBottom"], model["collisionTop"]]),
                                 zip(*(vertex[:3] for vertex in geometry.verts))):
        if not (math.isclose(min(coordinates), min(axis), abs_tol=0.001)
                and math.isclose(max(coordinates), max(axis), abs_tol=0.001)):
            raise ValueError(f"{path}: exported collision does not preserve the local model bounds")
    lods = {str(kind): {"vertices": len(lod.verts), "faces": len(lod.faces)}
            for (kind, resolution), lod in actual.items() if not resolution or (kind, resolution) == near_key}
    if far_resolution is not None:
        lods[f"{lod_types.VISUAL}:{far_resolution}"] = {"vertices": len(far.verts), "faces": len(far.faces)}
    return lods


def validate_visual(path, visual, textures):
    if textures is None:
        if not any(face[3].startswith("#(argb,") for face in visual.faces):
            raise ValueError(f"{path}: missing procedural color material")
    else:
        from pilot_materials import triangle_area

        if {face[3] for face in visual.faces} != set(textures):
            raise ValueError(f"{path}: missing or incorrect diffuse texture references")
        for indices, _, uvs, texture, _, _ in visual.faces:
            a, b, c = (Vector(visual.verts[index][:3]) for index in indices)
            if (b - a).cross(c - a).length > 1e-6 and triangle_area(uvs) <= 1e-10:
                raise ValueError(f"{path}: non-degenerate face has collapsed UVs for {texture}")


def configure_viewport():
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                viewport = area.spaces.active
                viewport.shading.color_type = "MATERIAL"
                viewport.region_3d.view_distance = 975
                viewport.region_3d.view_location = (0, -180, 34)
                viewport.region_3d.view_rotation = Euler((math.radians(47), 0, math.radians(16))).to_quaternion()


def write_city_includes(buildings, out):
    with (out / "template-names.csv").open("w", newline="", encoding="ascii") as file, \
            (out / "cfgVehicles-city.hpp").open("w", encoding="ascii") as classes:
        writer = csv.writer(file)
        writer.writerow(("template", "work_drive_model"))
        classes.write("// Include inside CfgVehicles after declaring HouseNoDestruct.\n")
        for model in buildings:
            name, path = model["name"], model["nativeModelPath"]
            class_name = model.get("className", "Land_" + name)
            if (not re.fullmatch(r"berlin_[a-z0-9_]{1,41}", name) or class_name != "Land_" + name
                    or not re.fullmatch(r"riffy\\berlinfull\\models\\city\\lod2_\d{3}_\d{4}\\" + name + r"\.p3d", path)):
                raise ValueError(f"Invalid native city class or canonical model path: {name}")
            writer.writerow((name, "P:\\" + path))
            classes.write(f'class {class_name}: HouseNoDestruct\n{{\n    model = "\\{path}";\n}};\n')


def build(extract, out, addon, converter=None, far_lod=False, roof_atlases=None, save_scene=True):
    if roof_atlases is not None and converter is None:
        raise ValueError("Roof atlases require a texture converter")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sys.path.insert(0, str(addon))
    if not addon_utils.enable("Arma3ObjectBuilder", default_set=True):
        raise RuntimeError("Unable to load Arma 3 Object Builder")
    from Arma3ObjectBuilder.io import data_p3d as p3d
    from Arma3ObjectBuilder.utilities.data import LOD

    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    ox, oy, oz = extract["originUtm"]
    scene["horizontal_crs"] = extract["crs"]
    scene["origin_easting"] = ox
    scene["origin_northing"] = oy
    scene["source"] = extract["attribution"]
    scene["source_license"] = extract["license"]
    visual_collection = bpy.data.collections.new("LoD2 building shells")
    scene.collection.children.link(visual_collection)
    collision_collection = bpy.data.collections.new("Convex collision components")
    scene.collection.children.link(collision_collection)
    if far_lod:
        from resolution_lod import create_far_visual

        far_collection = bpy.data.collections.new("Secondary Resolution LODs")
        scene.collection.children.link(far_collection)
    if roof_atlases is not None:
        from landmark_materials import apply_roof_atlas
    models = out / "models"
    models.mkdir(parents=True)
    summary = {k: v for k, v in extract.items() if k != "buildings"}
    summary["buildings"] = []
    materials = None
    if converter:
        from pilot_materials import apply_materials, build_materials

        materials = build_materials(out, converter)
        summary["surfaceDetail"] = "Original procedural diffuse detail. Facades do not reproduce the surveyed buildings' appearance."
        scene["surface_detail"] = summary["surfaceDetail"]

    for model in extract["buildings"]:
        visual = create_visual(model, visual_collection, LOD.VISUAL, flat_colors=materials is None)
        textures = apply_materials(visual, model, materials) if materials else None
        if roof_atlases is not None:
            textures = apply_roof_atlas(visual, model, out, converter, roof_atlases)
        far = create_far_visual(visual, far_collection) if far_lod else None
        collider = create_collision(model, collision_collection, LOD)
        roadway = create_roadway(model, collision_collection, LOD) if "roadway" in model else None
        bpy.ops.object.select_all(action="DESELECT")
        visual.select_set(True)
        collider.select_set(True)
        if roadway is not None:
            roadway.select_set(True)
        if far is not None:
            far.select_set(True)
        bpy.context.view_layer.objects.active = visual
        filename = model["name"] + ".p3d"
        path = models / filename
        bpy.ops.a3ob.export_p3d(filepath=str(path), use_selection=True, apply_transforms=False,
                               apply_modifiers=False, validate_lods=True,
                               validate_lods_warning_errors=False, generate_components=False)
        far_resolution = far.a3ob_properties_object.resolution if far is not None else None
        lods = validate_p3d(path, model, p3d, LOD, textures, far_resolution=far_resolution)
        x, y, z = model["originUtm"]
        visual.location = collider.location = (x - ox, y - oy, z - oz)
        visual["sourceCityGmlId"] = collider["sourceCityGmlId"] = model["cityGmlId"]
        collider.hide_set(True)
        if roadway is not None:
            roadway.location = visual.location
            roadway["sourceCityGmlId"] = model["cityGmlId"]
            roadway.hide_set(True)
        if far is not None:
            far.location = visual.location
            far["sourceCityGmlId"] = model["cityGmlId"]
            far.hide_set(True)
        record = {k: v for k, v in model.items() if k not in ("visualSurfaces", "collisionComponents", "roadway")}
        record.update(file="models/" + filename, lods=lods, collisionComponents=len(model["collisionComponents"]))
        if textures is not None:
            record["textures"] = [texture.rsplit("\\", 1)[-1] for texture in textures]
        summary["buildings"].append(record)

    if save_scene:
        bpy.ops.object.select_all(action="DESELECT")
        configure_viewport()
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=str(out / "Berlin-DayZ-Gebaeude.blend"), compress=True)
    (out / "manifest.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with (out / "positionen.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(("model", "dayz_x", "dayz_y", "dayz_z", "terrain_builder_east", "terrain_builder_north", "yaw"))
        for model in summary["buildings"]:
            x, y, z = model["dayzXYZ"]
            writer.writerow((model["file"], x, y, z, 200000 + x, z, 0))
    with (out / "terrain-builder-pilot.txt").open("w", encoding="ascii") as file:
        for model in summary["buildings"]:
            x, y, z = model["dayzXYZ"]
            file.write(f'"{model["name"]}";{200000 + x:.3f};{z:.3f};0;0;0;1;{y:.3f}\n')
    if summary["buildings"] and all("nativeModelPath" in model for model in summary["buildings"]):
        write_city_includes(summary["buildings"], out)
    print(f"Verified the editable P3D files of {len(summary['buildings'])} Berlin buildings.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--geometry", type=Path, required=True)
    parser.add_argument("--exporter", type=Path, required=True, help="Checkout containing Arma3ObjectBuilder/")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dayzmake", type=Path, help="Enable textured models and convert diffuse maps to PAA with this dayzmake executable")
    parser.add_argument("--far-lod", action="store_true", help="Add a simpler Resolution LOD to qualifying visual meshes")
    parser.add_argument("--roof-atlases", type=Path, help="Use projected orthophoto atlases for landmark roofs")
    parser.add_argument("--skip-blend", action="store_true", help="Write native models and placements without saving a .blend scene")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    if args.roof_atlases and not args.dayzmake:
        parser.error("--roof-atlases requires --dayzmake")
    extract = json.loads(args.geometry.read_text(encoding="utf-8"))
    target = args.out.resolve()
    if target.exists():
        parser.error("--out must be a new directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp) / "buildings"
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        build(extract, stage, args.exporter.resolve(), args.dayzmake and args.dayzmake.resolve(),
              far_lod=args.far_lod, roof_atlases=args.roof_atlases and args.roof_atlases.resolve(),
              save_scene=not args.skip_blend)
        stage.rename(target)


if __name__ == "__main__":
    main()
