"""Render the exported GLB at pedestrian scale with fixed, repeatable cameras.
Run with blender -b -t 4 -P review_views.py -- ASSET_DIRECTORY OUTPUT_DIRECTORY.
"""
import argparse
import json
import math
from pathlib import Path
import sys

import bpy
import _cycles
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from review_context import courtyard_context


def aim(obj, target):
    obj.rotation_euler = (target - obj.location).to_track_quat("-Z", "Y").to_euler()


def area_light(name, point, target, power, size, color):
    lamp = bpy.data.lights.new(name, "AREA")
    lamp.energy, lamp.shape, lamp.size, lamp.color = power, "DISK", size, color
    obj = bpy.data.objects.new(name, lamp)
    bpy.context.collection.objects.link(obj)
    obj.location = point
    aim(obj, target)


def frame_survey(scene, camera, corners):
    # Lens shift keeps verticals straight at standing height. Use survey coordinates
    # for framing so new window details or furniture cannot alter a before/after view.
    def bounds():
        bpy.context.view_layer.update()
        uv = [world_to_camera_view(scene, camera, p) for p in corners]
        return [(min(p[i] for p in uv), max(p[i] for p in uv)) for i in (0, 1)]

    camera.data.shift_x = camera.data.shift_y = 0
    first = bounds()
    span = max(high - low for low, high in first)
    camera.data.lens *= .89 / span
    original = bounds()
    camera.data.shift_x = camera.data.shift_y = 1
    shifted = bounds()
    for idx, key in enumerate(("shift_x", "shift_y")):
        sensitivity = shifted[idx][0] - original[idx][0]
        setattr(camera.data, key, (.5 - sum(original[idx]) / 2) / sensitivity)


def setup(scene, glb, entrance, inward, across):
    bpy.ops.import_scene.gltf(filepath=str(glb))
    camera_data = bpy.data.cameras.new("Asset review")
    camera = bpy.data.objects.new("Asset review", camera_data)
    bpy.context.collection.objects.link(camera)
    scene.camera = camera
    camera_data.clip_start = .025
    # Uniform neutral ground for shadow and scale, independent of the building.
    bpy.ops.mesh.primitive_plane_add(size=1800, location=(0, 0, -.025))
    ground = bpy.data.materials.new("Review ground")
    ground.diffuse_color = (.21, .22, .215, 1)
    bpy.context.object.data.materials.append(ground)
    world = bpy.data.worlds.new("Review daylight")
    scene.world = world
    world.use_nodes = True
    nodes, links = world.node_tree.nodes, world.node_tree.links
    background = nodes.get("Background")
    sky = nodes.new("ShaderNodeTexSky")
    sky.sky_type = "NISHITA"
    sunlight = (-inward * .87 + across * .52 + Vector((0, 0, .84))).normalized()
    sky.sun_elevation = math.asin(sunlight.z)
    sky.sun_rotation = math.atan2(sunlight.y, sunlight.x)
    sky.sun_disc = False
    links.new(sky.outputs["Color"], background.inputs["Color"])
    background.inputs["Strength"].default_value = .24
    sun = bpy.data.lights.new("Courtyard daylight", "SUN")
    sun.energy, sun.angle = 2.1, math.radians(4)
    sun.color = (1, .91, .79)
    obj = bpy.data.objects.new("Courtyard daylight", sun)
    bpy.context.collection.objects.link(obj)
    obj.rotation_euler = (-sunlight).to_track_quat("-Z", "Y").to_euler()
    # Indirect light through opposing façades, including the rear courtyard.
    area_light("Front sky", entrance - inward * 5 + Vector((0, 0, 4)), entrance, 800, 7, (.90, .95, 1))
    area_light("Rear sky", entrance + inward * 14 + Vector((0, 0, 3.3)),
               entrance + inward * 7, 1300, 8, (1, .93, .85))

    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 32
    scene.cycles.use_denoising = _cycles.with_openimagedenoise
    scene.cycles.max_bounces = 7
    scene.cycles.seed = 19
    scene.view_settings.view_transform = "AgX" if bpy.app.version >= (4, 0) else "Filmic"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    return camera


def render(model_dir, out, scale, samples, mesh_file):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    model, = json.loads((model_dir / "geometry.json").read_bytes())["buildings"]
    entry = model["interior"]["entrance"]
    entrance = Vector(entry["localXYZ"])
    inward = Vector((*entry["inwardXY"], 0))
    across = Vector((inward.y, -inward.x, 0))
    camera = setup(scene, mesh_file or model_dir / "preview.glb", entrance, inward, across)
    scene.cycles.samples = samples
    corners = [Vector(p) for s in model["visualSurfaces"] if s.get("kind") == "roof" for p in s["vertices"]]
    corners += [Vector(p) for p in model["roadway"]["vertices"]]
    height = max(p.z for p in corners)
    out.mkdir(parents=True, exist_ok=True)

    def at(horizontal, depth, eye_height):
        return entrance + across * horizontal + inward * depth + Vector((0, 0, eye_height))

    def shot(name, size, position, target, lens, exposure, full=False):
        scene.render.resolution_x, scene.render.resolution_y = size
        scene.render.resolution_percentage = scale
        camera.location = position
        camera.data.shift_x = camera.data.shift_y = 0
        camera.data.lens = lens
        aim(camera, target)
        if full:
            frame_survey(scene, camera, corners)
        scene.view_settings.exposure = exposure
        scene.render.filepath = str(out / (name + ".png"))
        bpy.ops.render.render(write_still=True)

    neighbors = model_dir / "neighbors.json"
    with courtyard_context(neighbors if neighbors.is_file() else None, model):
        shot("courtyard", (920, 1080), at(-.27*height, -1.15*height, 2.2), at(0, 2.4, 2.2), 33, 0, True)
    shot("entrance", (1080, 860), at(1.95, -4.35, 1.58), at(.1, .05, 1.7), 33, 0)
    # Soft interior fill is shared by both comparison renders.
    area_light("Room fill", at(.75, 1.15, 2.38), at(-1.2, 4.6, .65), 155, 2.1, (.96, .97, 1))
    area_light("Rear room fill", at(-.1, 6.5, 2.46), at(2, 8.8, .55), 85, 1.8, (1, .94, .87))
    area_light("Kitchen fill", at(3.9, 1.1, 2.32), at(3.2, 5, .85), 70, 1.6, (1, .95, .88))
    shot("room", (1080, 810), at(.28, 1.25, 1.48), at(-2.76, 4.78, 1.05), 26, .65)
    shot("kitchen", (1080, 810), at(-.45, 1.02, 1.52), at(3.05, 4.87, 1.13), 26, .65)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("asset", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--scale", type=int, default=100)
    parser.add_argument("--samples", type=int, default=32)
    parser.add_argument("--mesh-file", type=Path, help="Use an earlier GLB with the same surveyed camera anchors")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    render(args.asset.resolve(), args.out.resolve(), args.scale, args.samples, args.mesh_file)
