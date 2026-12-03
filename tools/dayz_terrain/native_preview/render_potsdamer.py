"""Render Potsdamer survey and building scenes in Blender, without a game client."""

import argparse
import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector


def material(color, label):
    result = bpy.data.materials.new(label)
    result.diffuse_color = (*color, 1)
    result.use_nodes = True
    shader = result.node_tree.nodes["Principled BSDF"]
    shader.inputs["Base Color"].default_value = (*color, 1)
    shader.inputs["Roughness"].default_value = 0.8
    return result


def mesh_object(collection, name, vertices, faces, materials, slots=None, location=(0, 0, 0)):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    obj.location = location
    for entry in materials:
        mesh.materials.append(entry)
    if slots is not None:
        mesh.polygons.foreach_set("material_index", slots)
    return obj


def triangle_mesh(collection, name, faces, materials, slots=None, location=(0, 0, 0)):
    vertices, indices = [], []
    for face in faces:
        indices.append(tuple(range(len(vertices), len(vertices) + len(face))))
        vertices.extend(face)
    return mesh_object(collection, name, vertices, indices, materials, slots, location)


def move_camera(camera, position, target, scale):
    camera.location = position
    camera.rotation_euler = (Vector(target) - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.ortho_scale = scale


def setup(scene, samples):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 3
    scene.render.resolution_x = 1100
    scene.render.resolution_y = 700
    scene.render.resolution_percentage = 100
    scene.view_settings.view_transform = "AgX"
    scene.world = bpy.data.worlds.new("Review sky")
    scene.world.use_nodes = True
    background = scene.world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value = (0.50, 0.61, 0.74, 1)
    background.inputs["Strength"].default_value = 0.45
    sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", type="SUN"))
    scene.collection.objects.link(sun)
    sun.rotation_euler = (0.50, -0.75, -0.30)
    sun.data.energy = 2.4
    sun.data.angle = 0.15
    scene.render.image_settings.file_format = "PNG"


def add_camera(scene, name, view):
    camera = bpy.data.objects.new(name, bpy.data.cameras.new(name))
    scene.collection.objects.link(camera)
    camera.data.type = "ORTHO"
    camera.data.clip_end = 2000
    move_camera(camera, *view)
    return camera


def add_karlsbad_camera(scene, origin):
    measurements = Path(__file__).resolve().parents[1] / "native_roads/proofs/potsdamer-am-karlsbad-passages.json"
    with measurements.open(encoding="utf-8") as source:
        start, end = [Vector(point) - Vector(origin) for point in json.load(source)["axisUtm"]]
    direction = (end - start).normalized()

    def viewpoint(station, elevation):
        easting, northing = start + station * direction
        return easting, northing, elevation

    camera = add_camera(scene, "Am-Karlsbad-Durchfahrt", (viewpoint(3, 36.4), viewpoint(75, 36.8), 32))
    camera.data.type = "PERSP"
    camera.data.lens = 24
    return camera


def populate(scene, data):
    collection = scene.collection
    if "nativeCityGeometrySha256" in data:
        scene["native_city_geometry_sha256"] = ",".join(data["nativeCityGeometrySha256"])
    terrain = data["terrain"]
    mesh_object(collection, "Native WRP terrain · 12 m", terrain["vertices"], terrain["faces"],
                [material((0.23, 0.24, 0.17), "Base terrain")])
    east, north = data["origin"]
    if "nativeStreets" in data:
        palette = {
            "carriageway": material((0.10, 0.105, 0.11), "Fahrbahn"),
            "cycleway": material((0.33, 0.16, 0.13), "Radweg"),
            "sidewalk": material((0.44, 0.41, 0.37), "Gehweg"),
        }
        scene["native_streets_sha256"] = data["nativeStreetsSha256"]
        for tile in data["nativeStreets"]:
            x, y, z = tile["originUtm"]
            mesh_object(collection, tile["name"], tile["vertices"], tile["faces"],
                        [palette[tile["kind"]]], location=(x - east, y - north, z))
    else:
        triangle_mesh(collection, "Official Detailnetz · indicative widths", data["roads"],
                      [material((0.07, 0.078, 0.084), "Road reference")])
    triangle_mesh(collection, "Official Landwehrkanal shoreline · map overlay", data["waterOutline"],
                  [material((0.018, 0.19, 0.25), "Hydrology reference")])
    palette = {}
    for building in data["buildings"]:
        surfaces = building["visualSurfaces"]
        colors = list(dict.fromkeys(tuple(face["color"][:3]) for face in surfaces))
        for color in colors:
            if color not in palette:
                palette[color] = material(color, f"Native model color {len(palette) + 1}")
        x, y, z = building["originUtm"]
        vertices, faces, slots = [], [], []
        for surface in surfaces:
            offset = len(vertices)
            vertices.extend(surface["vertices"])
            slot = colors.index(tuple(surface["color"][:3]))
            for face in surface["faces"]:
                faces.append(tuple(index + offset for index in face))
                slots.append(slot)
        obj = mesh_object(collection, building["cityGmlId"], vertices, faces,
                          [palette[color] for color in colors], slots, (x - east, y - north, z))
        if len(obj.data.polygons) != len(faces):
            raise ValueError(f"{obj.name} lost indexed faces during preview import")
    bridge = data["bridge"]
    visual = bridge["visual"]
    x, y, z = bridge["originUtm"]
    bridge_colors = {"deck": (0.095, 0.11, 0.13), "rail": (0.045, 0.055, 0.057),
                     "stone": (0.39, 0.35, 0.285)}
    mesh_object(collection, "Potsdamer Brücke · native survey mesh", visual["vertices"], visual["faces"],
                [material(color, name) for name, color in bridge_colors.items()],
                [list(bridge_colors).index(name) for name in visual["material"]], (x - east, y - north, z))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--view", choices=("all", "bridge", "district", "karlsbad"), default="all")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    with args.input.open(encoding="utf-8") as source:
        data = json.load(source)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    setup(scene, args.samples)
    populate(scene, data)
    args.output.mkdir(parents=True, exist_ok=True)
    cameras = {
        "district": add_camera(scene, "Potsdamer-Viertel", ((-335, -360, 565), (94, 8, 39), 605)),
        "bridge": add_camera(scene, "Potsdamer-Bruecke", ((80, -24, 134), (0, 0, 35.5), 92)),
    }
    if args.view == "karlsbad":
        cameras["karlsbad"] = add_karlsbad_camera(scene, data["origin"])
    scene.camera = cameras.get("karlsbad", cameras["district"])
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                area.spaces.active.region_3d.view_perspective = "CAMERA"
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str((args.output / "Potsdamer-Kartenstand.blend").resolve()),
                               compress=True)
    for key, camera in cameras.items():
        if args.view not in ("all", key):
            continue
        scene.camera = camera
        scene.render.filepath = str((args.output / f"{camera.name}.png").resolve())
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    main()
