"""Export and verify an editable native DayZ bridge from georeferenced mesh JSON."""

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import addon_utils
import bmesh
import bpy
from mathutils import Euler, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
from build_models import color_material, new_object


COLORS = {
    "stone": (0.50, 0.44, 0.37, 1.0),
    "dark_stone": (0.32, 0.28, 0.24, 1.0),
    "grit": (0.32, 0.33, 0.34, 1.0),
    "deck": (0.47, 0.45, 0.42, 1.0),
    "metal": (0.19, 0.24, 0.23, 1.0),
    "rail": (0.44, 0.40, 0.34, 1.0),
    "support": (0.43, 0.37, 0.30, 1.0),
    "joint": (0.29, 0.26, 0.23, 1.0),
    "granite": (0.52, 0.52, 0.49, 1.0),
    "sett": (0.39, 0.39, 0.37, 1.0),
}
ROADWAY_TEXTURE = r"dz\surfaces\data\roadway\concrete_ext.paa"
BRIDGE_TEXTURE_PATH = "riffy\\berlinfull\\models\\bridge\\"
GEOMETRY_PROPERTIES = {"class": "road", "map": "road", "autocenter": "0", "damage": "no", "canocclude": "0"}
TERRAIN_ORIGIN = (368000, 5796000)
TB_EAST = 200000
TERRAIN_SIZE = 49152
EPSILON = 0.0001
MASS = 1000


def coordinates(value, description):
    if not isinstance(value, (tuple, list)) or len(value) != 3 or not all(
        type(number) in (float, int) and math.isfinite(number) for number in value
    ):
        raise ValueError(f"{description}: expected three finite coordinates")
    return Vector(value)


def surface_mesh(source, label):
    vertices = [coordinates(point, label) for point in source["vertices"]]
    faces = source["faces"]
    if not vertices or not faces:
        raise ValueError(f"{label}: mesh is empty")
    referenced = set()
    for face in faces:
        if (len(face) not in (3, 4) or any(type(index) is not int or not 0 <= index < len(vertices) for index in face)
                or len(set(face)) != len(face)):
            raise ValueError(f"{label}: expected faces of three or four different vertex indices")
        a, b, c = (vertices[index] for index in face[:3])
        normal = (b - a).cross(c - a)
        if normal.length <= EPSILON or (len(face) == 4 and
                abs(normal.normalized().dot(vertices[face[3]] - a)) > EPSILON):
            raise ValueError(f"{label}: degenerate or nonplanar face")
        referenced.update(face)
    if len(referenced) != len(vertices):
        raise ValueError(f"{label}: mesh has unused vertices")
    return vertices, faces


def collider_planes(vertices, faces, label):
    mesh = bmesh.new()
    try:
        for vertex in vertices:
            mesh.verts.new(vertex)
        mesh.verts.ensure_lookup_table()
        for face in faces:
            mesh.faces.new(tuple(mesh.verts[index] for index in face))
        mesh.normal_update()
        if not all(edge.is_manifold and edge.is_contiguous for edge in mesh.edges):
            raise ValueError(f"{label}: collider is not closed with consistently wound faces")
        volume = mesh.calc_volume(signed=True)
        if volume <= EPSILON:
            raise ValueError(f"{label}: collider must have positive volume with outward normals")
        first = next(iter(mesh.verts))
        reached, pending = {first}, [first]
        while pending:
            for edge in pending.pop().link_edges:
                for vertex in edge.verts:
                    if vertex not in reached:
                        reached.add(vertex)
                        pending.append(vertex)
        if len(reached) != len(vertices):
            raise ValueError(f"{label}: a selection must contain one connected collider")
        planes = [(face.normal.copy(), face.verts[0].co.copy()) for face in mesh.faces]
        if any(normal.dot(point - anchor) > EPSILON for normal, anchor in planes for point in vertices):
            raise ValueError(f"{label}: collider must be convex")
        return planes, volume
    finally:
        mesh.free()


def clip_to_collider(polygon, planes):
    for normal, anchor in planes:
        if not polygon:
            break
        inside = []
        previous = polygon[-1]
        original = normal.dot(previous - anchor)
        for point in polygon:
            distance = normal.dot(point - anchor)
            if (distance <= 0) != (original <= 0):
                inside.append(previous.lerp(point, original / (original - distance)))
            if distance <= 0:
                inside.append(point)
            previous, original = point, distance
        polygon = inside
    return polygon


def validate_roadway(vertices, faces, limits):
    for face in faces:
        points = [vertices[index] for index in face]
        normal = (points[1] - points[0]).cross(points[2] - points[0])
        if normal.z <= EPSILON:
            raise ValueError("Roadway faces must point upwards")
        for number, planes in enumerate(limits, 1):
            clipped = clip_to_collider(points, planes)
            if len(clipped) <= 2:
                continue
            origin = clipped[0]
            area = sum((left - origin).cross(right - origin).length
                       for left, right in zip(clipped[1:], clipped[2:])) / 2
            if area > 0.001:
                raise ValueError(f"Roadway overlaps Geometry component{number:02}; separate the meshes")


def bridge_materials(labels, out, converter):
    import numpy as np
    from pilot_materials import SIZE, grain, write_png

    textures = {}
    sources = out / "texture_sources"
    sources.mkdir()
    models = out / "models"
    y, x = np.indices((SIZE, SIZE), dtype=float) / SIZE
    for label in sorted(set(labels)):
        rng = np.random.default_rng(42 + list(COLORS).index(label))
        roughness = grain(rng, 8) * 5 + grain(rng, 32) * 5 + grain(rng, 128) * 3
        roughness += rng.normal(0, 3.2 if label == "grit" else 2, x.shape)
        if label in {"stone", "dark_stone", "support", "rail"}:
            courses = np.floor(y * 6).astype(int)
            blocks = (x * 3 + courses % 2 * 0.5) % 1
            joint = (y * 6 % 1 < 0.035) | (blocks < 0.03)
            roughness -= joint * 18
        if label in {"granite", "sett"}:
            columns, rows = (3, 5) if label == "granite" else (12, 16)
            courses = np.floor(y * rows).astype(int)
            blocks = (x * columns + courses % 2 * 0.5) % 1
            roughness -= ((y * rows % 1 < 0.036) | (blocks < 0.035)) * 27
        pixels = np.asarray(COLORS[label][:3]) * 255 + roughness[:, :, None]
        path = sources / f"berlin_bridge_{label}_co.png"
        write_png(path, pixels)
        paa = models / path.with_suffix(".paa").name
        subprocess.run([str(converter), "img2paa", "-t", "dxt1", str(path), str(paa)], check=True)
        with paa.open("rb") as stream:
            if stream.read(2) != b"\x01\xff":
                raise ValueError(f"Expected a DXT1 PAA: {paa}")
        mat = bpy.data.materials.new(f"Berlin bridge {label}")
        mat.diffuse_color = COLORS[label]
        mat.a3ob_properties_material.texture_type = "CUSTOM"
        mat.a3ob_properties_material.color_raw = BRIDGE_TEXTURE_PATH + paa.name
        mat.use_nodes = True
        texture = mat.node_tree.nodes.new("ShaderNodeTexImage")
        texture.image = bpy.data.images.load(str(path))
        texture.image.pack()
        texture.image.filepath = "//texture_sources/" + path.name
        shader = mat.node_tree.nodes.get("Principled BSDF")
        shader.inputs["Roughness"].default_value = 0.82
        mat.node_tree.links.new(texture.outputs["Color"], shader.inputs["Base Color"])
        textures[label] = mat
    return textures


def create_visual(name, source, collection, lod, out, converter):
    vertices, faces = surface_mesh(source, "Resolution")
    materials = source["material"]
    if len(materials) != len(faces) or any(not isinstance(label, str) or label not in COLORS for label in materials):
        raise ValueError(f"Resolution needs one supported material per face: {', '.join(COLORS)}")
    obj = new_object(name + " Visual", vertices, faces, collection, lod)
    textures = bridge_materials(materials, out, converter) if converter else {}
    uv = obj.data.uv_layers.new() if textures else None
    indices = {}
    for face, label in zip(obj.data.polygons, materials):
        if label not in indices:
            indices[label] = len(obj.data.materials)
            obj.data.materials.append(textures[label] if textures else color_material(COLORS[label]))
        face.material_index = indices[label]
        if uv is not None:
            normal = face.normal
            if abs(normal.z) >= 0.65:
                across = (Vector((1, 0, 0)) - normal.x * normal).normalized()
            else:
                across = Vector((0, 0, 1)).cross(normal).normalized()
            up = normal.cross(across)
            for index in face.loop_indices:
                point = obj.data.vertices[obj.data.loops[index].vertex_index].co
                uv.data[index].uv = (point.dot(across) / 2, point.dot(up) / 2)
    return obj, sorted(mat.a3ob_properties_material.color_raw.rsplit("\\", 1)[-1] for mat in textures.values())


def create_geometry(name, colliders, collection, lod):
    if not colliders:
        raise ValueError("At least one collider is required")
    vertices, faces, components, limits, volumes = [], [], {}, [], []
    for number, source in enumerate(colliders, 1):
        selection = f"component{number:02}"
        points, polygons = surface_mesh(source, selection)
        planes, volume = collider_planes(points, polygons, selection)
        start = len(vertices)
        vertices.extend(points)
        faces.extend(tuple(start + index for index in face) for face in polygons)
        components[selection] = list(range(start, len(vertices)))
        limits.append(planes)
        volumes.append(volume)
    obj = new_object(name + " Geometry", vertices, faces, collection, lod.GEOMETRY)
    props = obj.a3ob_properties_object
    for key, value in GEOMETRY_PROPERTIES.items():
        prop = props.properties.add()
        prop.name, prop.value = key, value
    for kind in (lod.VIEW_GEOMETRY, lod.FIRE_GEOMETRY):
        props.copies.add().lod = str(kind)
    for selection, indices in components.items():
        obj.vertex_groups.new(name=selection).add(indices, 1, "REPLACE")
    positions = [0.0] * len(vertices)
    total_volume = sum(volumes)
    for indices, volume in zip(components.values(), volumes):
        point_mass = MASS * volume / total_volume / len(indices)
        for index in indices:
            positions[index] = point_mass
    mesh = bmesh.new()
    try:
        mesh.from_mesh(obj.data)
        layer = mesh.verts.layers.float.new("a3ob_mass")
        for vertex in mesh.verts:
            vertex[layer] = positions[vertex.index]
        mesh.to_mesh(obj.data)
    finally:
        mesh.free()
    return obj, components, limits, volumes


def create_roadway(name, source, collection, lod, limits):
    vertices, faces = surface_mesh(source, "Roadway")
    validate_roadway(vertices, faces, limits)
    obj = new_object(name + " Roadway", vertices, faces, collection, lod)
    mat = bpy.data.materials.new("DayZ exterior concrete roadway surface")
    mat.diffuse_color = (0.19, 0.57, 0.47, 1)
    props = mat.a3ob_properties_material
    props.texture_type = "CUSTOM"
    props.color_raw = ROADWAY_TEXTURE
    obj.data.materials.append(mat)
    return obj, max(math.hypot(x, y) for x, y, _ in vertices)


def face_key(indices):
    indices = tuple(indices)
    return min(indices[i:] + indices[:i] for i in range(len(indices)))


def verify_mesh(lod, obj):
    vertices = [tuple(vertex.co) for vertex in obj.data.vertices]
    if len(lod.verts) != len(vertices) or any(
        math.dist(actual[:3], expected) > EPSILON for actual, expected in zip(lod.verts, vertices)
    ):
        raise ValueError(f"{obj.name}: exported local metric coordinates or axis order differ")
    expected_faces = Counter(face_key(face.vertices) for face in obj.data.polygons)
    actual_faces = Counter(face_key(face[0]) for face in lod.faces)
    if expected_faces != actual_faces:
        raise ValueError(f"{obj.name}: exported face indices or winding differ")


def verify_p3d(path, p3d, lod, visual, roadway, geo, components, textures):
    model = p3d.P3D_MLOD.read_file(str(path))
    collision_lods = (lod.GEOMETRY, lod.VIEW_GEOMETRY, lod.FIRE_GEOMETRY)
    expected = {(lod.VISUAL, 1): visual, (lod.ROADWAY, 0): roadway,
                **{(kind, 0): geo for kind in collision_lods}}
    actual = {part.resolution.get(): part for part in model.lods}
    if len(model.lods) != len(expected) or actual.keys() != expected.keys():
        raise ValueError("Unexpected or duplicate MLOD components")
    for key, obj in expected.items():
        part = actual[key]
        verify_mesh(part, obj)
        if key[0] in collision_lods:
            selections = {tag.name: tag.data.weight_verts
                          for tag in part.taggs if tag.name.startswith("component")}
            if selections != {name: [(index, 1) for index in indices] for name, indices in components.items()}:
                raise ValueError(f"LOD {key}: exported named collision components differ")
    geo_part = actual[lod.GEOMETRY, 0]
    props = {tag.data.key: tag.data.value for tag in geo_part.taggs if tag.name == "#Property#"}
    if props != GEOMETRY_PROPERTIES:
        raise ValueError("Geometry named properties differ after export")
    mass = next((tag.data.masses for tag in geo_part.taggs if tag.name == "#Mass#"), ())
    if len(mass) != len(geo_part.verts) or min(mass, default=0) <= 0 or not math.isclose(sum(mass), MASS, abs_tol=0.1):
        raise ValueError("Geometry point masses differ after export")
    road = actual[lod.ROADWAY, 0]
    if any(face[3].lstrip("\\").lower() != ROADWAY_TEXTURE or face[4] for face in road.faces):
        raise ValueError("Roadway texture or material differs after export")
    if any(road.normals[index][2] <= 0 for face in road.faces for index in face[1]):
        raise ValueError("Exported Roadway face normals must point upwards")
    expected_textures = Counter(
        (face_key(face.vertices),
         visual.data.materials[face.material_index].a3ob_properties_material.to_p3d(False)[0].lower())
        for face in visual.data.polygons
    )
    near = actual[lod.VISUAL, 1]
    if expected_textures != Counter((face_key(face[0]), face[3]) for face in near.faces):
        raise ValueError("Resolution face textures differ after export")
    if textures:
        for indices, _, uv, _, _, _ in near.faces:
            uv_area = abs(sum(u * v_next - u_next * v for (u, v), (u_next, v_next) in zip(uv, uv[1:] + uv[:1])))
            if not math.isfinite(uv_area) or uv_area <= 1e-8 or len(uv) != len(indices):
                raise ValueError("Resolution has untextured or degenerate UVs after export")
    return {f"{kind}:{resolution}": {"vertices": len(part.verts), "faces": len(part.faces)}
            for (kind, resolution), part in actual.items()}


def build(source, out, exporter, converter=None):
    name = source["name"]
    if not isinstance(name, str) or not re.fullmatch(r"berlin_[a-z0-9_]+", name):
        raise ValueError("Expected a lowercase Berlin P3D name without extension")
    coordinates(source["originUtm"], "EPSG:25833 bridge origin")
    east, north, height = source["originUtm"]
    x, z = east - TERRAIN_ORIGIN[0], north - TERRAIN_ORIGIN[1]
    if not (0 <= x < TERRAIN_SIZE and 0 <= z < TERRAIN_SIZE):
        raise ValueError("Bridge origin falls outside BerlinFull")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sys.path.insert(0, str(exporter))
    if not addon_utils.enable("Arma3ObjectBuilder", default_set=True):
        raise RuntimeError("Unable to load Arma 3 Object Builder")
    from Arma3ObjectBuilder.io import data_p3d as p3d
    from Arma3ObjectBuilder.utilities.data import LOD

    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene["horizontal_crs"] = "EPSG:25833"
    scene["origin_utm"] = (east, north, height)
    scene["dayz_xyz"] = (x, height, z)
    scene["local_axes"] = "X east, Y north, Z up; origin is origin_utm"
    scene["roadway_texture"] = ROADWAY_TEXTURE
    scene["source_note"] = "Static editable native DayZ model before binarization"
    models = out / "models"
    models.mkdir(parents=True)
    visual, textures = create_visual(name, source["visual"], scene.collection, LOD.VISUAL, out, converter)
    geo, components, limits, volumes = create_geometry(name, source["colliders"], scene.collection, LOD)
    road, road_radius = create_roadway(name, source["roadway"], scene.collection, LOD.ROADWAY, limits)
    for obj in (geo, road):
        obj.display_type = "WIRE"
        obj.hide_render = True
    for obj in (visual, road, geo):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = visual
    p3d_path = models / f"{name}.p3d"
    bpy.ops.a3ob.export_p3d(filepath=str(p3d_path), use_selection=True, apply_transforms=False,
                           apply_modifiers=False, validate_lods=True, validate_lods_warning_errors=False,
                           generate_components=False)
    lods = verify_p3d(p3d_path, p3d, LOD, visual, road, geo, components, textures)
    for obj in (geo, road):
        obj.select_set(False)
        obj.hide_set(True)
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                viewport = area.spaces.active
                viewport.shading.color_type = "MATERIAL"
                viewport.region_3d.view_distance = max(15, road_radius * 3)
                viewport.region_3d.view_location = (0, 0, 0)
                viewport.region_3d.view_rotation = Euler((math.radians(54), 0, math.radians(33))).to_quaternion()
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(out / f"{name}.blend"), compress=True)
    placement = (TB_EAST + x, z)
    (out / "terrain-builder-bridge.txt").write_text(
        f'"{name}";{placement[0]:.3f};{placement[1]:.3f};0;0;0;1;{height:.3f}\n', encoding="ascii"
    )
    (out / "template-names.csv").write_text(
        "template,work_drive_model\n" + name + ",P:\\" + BRIDGE_TEXTURE_PATH + name + ".p3d\n",
        encoding="ascii",
    )
    report = {"world": "berlinfull", "name": name, "originUtm": source["originUtm"], "crs": "EPSG:25833",
              "bbox": [*TERRAIN_ORIGIN, TERRAIN_ORIGIN[0] + TERRAIN_SIZE, TERRAIN_ORIGIN[1] + TERRAIN_SIZE],
              "terrainBuilderOrigin": [TB_EAST, 0], "dayzXYZ": [x, height, z],
              "terrainBuilderEN": placement, "model": f"models/{name}.p3d", "roadwayTexture": ROADWAY_TEXTURE,
              "roadwayRadiusMetres": round(road_radius, 4), "geometryProperties": GEOMETRY_PROPERTIES,
              "collisionComponents": {name: round(volume, 5) for name, volume in zip(components, volumes)},
              "lods": lods}
    if textures:
        report["textures"] = textures
        report["visualStyle"] = "Original procedural diffuse textures"
    report["fileSha256"] = {}
    for path in (p3d_path, *(models / name for name in textures)):
        with path.open("rb") as stream:
            report["fileSha256"][path.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    (out / "manifest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if road_radius > 36:
        print("Check the roadway radius in DayZDiag. Bohemia's legacy tools documentation describes an approximate 36 m range.")
    print(f"Verified editable MLOD for {name} with {len(components)} convex collision components.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--geometry", type=Path, required=True)
    parser.add_argument("--exporter", type=Path, required=True, help="Checkout containing Arma3ObjectBuilder/")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dayzmake", type=Path, help="Convert optional bridge textures to DXT1 PAA files")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source = json.loads(args.geometry.read_text(encoding="utf-8"))
    target = args.out.absolute()
    if target.exists() or target.is_symlink():
        parser.error("--out must be a new directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as temp:
        staged = Path(temp) / "bridge"
        build(source, staged, args.exporter.resolve(), args.dayzmake and args.dayzmake.resolve())
        if target.exists() or target.is_symlink():
            parser.error("--out must be a new directory")
        staged.rename(target)


if __name__ == "__main__":
    main()
