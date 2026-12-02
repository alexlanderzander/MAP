"""Build an editable Berlin overview and optionally a glTF tile from the terrain export."""

import argparse
import csv
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Euler
import numpy as np


ROOT = Path(__file__).resolve().parents[2]
BUILDING_STYLE = {
    "House_1W03": (6.0, (0.52, 0.39, 0.29, 1)),
    "HouseBlock_2F1": (10.0, (0.55, 0.48, 0.40, 1)),
    "HouseBlock_3F1": (15.0, (0.57, 0.54, 0.49, 1)),
    "Workshop3": (8.0, (0.38, 0.40, 0.43, 1)),
}


def mesh_object(name, vertices, faces, material, collection):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    mesh.materials.append(material)
    return obj


def ground_material(source, bounds, size):
    image = bpy.data.images.load(str(source / "satellite_lco.png"))
    tex_width, tex_height = image.size
    west, south, east, north = bounds
    u0, v0 = math.floor(west * tex_width / size), math.floor(south * tex_height / size)
    u1, v1 = math.ceil(east * tex_width / size), math.ceil(north * tex_height / size)
    if (u0, v0, u1, v1) != (0, 0, tex_width, tex_height):
        pixels = np.empty((tex_height, tex_width, 4), dtype=np.float32)
        image.pixels.foreach_get(pixels.ravel())
        tile = bpy.data.images.new("Hackescher Markt land cover", u1 - u0, v1 - v0, alpha=False)
        tile.pixels.foreach_set(np.ascontiguousarray(pixels[v0:v1, u0:u1]).ravel())
        bpy.data.images.remove(image)
        image = tile
    image.pack()
    material = bpy.data.materials.new("Berlin · OSM land-cover pattern")
    material.use_nodes = True
    texture = material.node_tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    material.node_tree.nodes.active = texture
    shader = material.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Roughness"].default_value = 0.95
    material.node_tree.links.new(texture.outputs["Color"], shader.inputs["Base Color"])
    return material, (u0 * size / tex_width, v0 * size / tex_height,
                      u1 * size / tex_width, v1 * size / tex_height)


def ground_mesh(source, heights, frame, bounds, stride, origin, collection):
    west, south, east, north = bounds
    material, (uw, vs, ue, vn) = ground_material(source, bounds, frame["boxSize"])
    xs = np.linspace(west, east, int((east - west) / stride) + 1)
    norths = np.linspace(north, south, int((north - south) / stride) + 1)
    step = frame["cellMeters"]
    cols = np.clip((xs / step).astype(int), 0, heights.shape[1] - 1)
    rows = np.clip(((frame["boxSize"] - norths) / step).astype(int), 0, heights.shape[0] - 1)
    ox, on = origin
    vertices = [(x - ox, n - on, float(heights[row, col]))
                for n, row in zip(norths, rows) for x, col in zip(xs, cols)]
    width = len(xs)
    faces = [(a, a + width, a + width + 1, a + 1)
             for a in range((len(norths) - 1) * width) if a % width != width - 1]
    obj = mesh_object("Berlin ground", vertices, faces, material, collection)
    uv = np.empty((len(vertices), 2), dtype=np.float32)
    uv[:, 0] = np.tile((xs - uw) / (ue - uw), len(norths))
    uv[:, 1] = np.repeat((norths - vs) / (vn - vs), width)
    loops = np.empty(len(obj.data.loops), dtype=np.int32)
    obj.data.loops.foreach_get("vertex_index", loops)
    obj.data.uv_layers.new(name="Land cover").uv.foreach_set("vector", uv[loops].ravel())


def buildings(source, bounds, origin, collection):
    geometry = {key: ([], []) for key in BUILDING_STYLE}
    west, south, east, north = bounds
    ox, on = origin
    box_faces = [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5),
                 (2, 3, 7, 6), (3, 0, 4, 7)]
    with (source / "placements.csv").open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            x, n = float(row["x"]), float(row["z"])
            if not (west <= x < east and south <= n < north):
                continue
            kind = row["template"]
            vertices, faces = geometry[kind]
            floor = float(row["height"])
            yaw = math.radians(float(row["yaw"]))
            dx, dy = math.sin(yaw), math.cos(yaw)
            length = float(row["length"]) * 0.39
            width = float(row["width"]) * 0.39
            corners = [(-length, -width), (length, -width), (length, width), (-length, width)]
            first = len(vertices)
            for elevation in (floor - 0.3, floor + BUILDING_STYLE[kind][0]):
                for a, b in corners:
                    vertices.append((x - ox + a * dx - b * dy, n - on + a * dy + b * dx, elevation))
            faces.extend(tuple(first + index for index in face) for face in box_faces)
    for kind, (vertices, faces) in geometry.items():
        if vertices:
            material = bpy.data.materials.new(kind)
            material.diffuse_color = BUILDING_STYLE[kind][1]
            mesh_object(f"{kind} · OSM building volumes", vertices, faces, material, collection)


def create_scene(source, heights, frame, bounds, stride):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    west, south, east, north = bounds
    origin = (west + east) / 2, (south + north) / 2
    scene.unit_settings.system = "METRIC"
    scene["horizontal_crs"] = frame["crs"]
    scene["origin_easting"] = frame["bbox"][0] + origin[0]
    scene["origin_northing"] = frame["bbox"][1] + origin[1]
    scene["attribution"] = frame["osmAttribution"] + " · " + frame["elevationAttribution"]
    collection = bpy.data.collections.new("Berlin terrain and building volumes")
    scene.collection.children.link(collection)
    ground_mesh(source, heights, frame, bounds, stride, origin, collection)
    buildings(source, bounds, origin, collection)
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                view = area.spaces.active
                view.clip_end = 200000
                view.clip_start = 1
                view.shading.color_type = "TEXTURE"
                view.region_3d.view_distance = (east - west) * 1.18
                view.region_3d.view_rotation = Euler((0.42, 0, 0.05)).to_quaternion()
                view.region_3d.view_location = (0, 0, 20)
                view.overlay.show_floor = False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terrain", type=Path, required=True)
    parser.add_argument("--blend", type=Path, required=True)
    parser.add_argument("--glb", type=Path, help="Optional 1 km Hackescher Markt glTF 2.0 asset")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source = args.terrain.resolve()
    frame = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    heights = np.loadtxt(source / "heightmap.asc", skiprows=6, dtype=np.float32)
    size = frame["boxSize"]
    create_scene(source, heights, frame, (0, 0, size, size), 96)
    bpy.context.preferences.filepaths.save_version = 0
    args.blend.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(args.blend.resolve()), compress=True)
    if args.glb:
        area = json.loads((ROOT / "DataSources/hackescher_markt_area.json").read_text(encoding="utf-8"))
        west, south, east, north = area["bbox"]
        x0, n0 = frame["bbox"][:2]
        create_scene(source, heights, frame, (west - x0, south - n0, east - x0, north - n0), 12)
        args.glb.parent.mkdir(parents=True, exist_ok=True)
        bpy.ops.export_scene.gltf(
            filepath=str(args.glb.resolve()), export_format="GLB", export_extras=True,
        )


if __name__ == "__main__":
    main()
