"""Render matching Berlin views from native WRP terrain and the original Blender shells."""

import argparse
import csv
import math
import mmap
from pathlib import Path, PureWindowsPath
import struct
import sys

import bpy
from mathutils import Vector


def load_ground(wrp_path, bounds, origin, texture_path, texture_bounds):
    with wrp_path.open("rb") as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as wrp:
        magic, land_x, _, width, height, land_cell = struct.unpack_from("<4s4If", wrp)
        if magic != b"1WZD" or (width, height) != (4096, 4096):
            raise ValueError("Expected the editable 4096 × 4096 BerlinFull WRP")
        cell = land_cell * land_x / width
        west, south, east, north = bounds
        x_start, z_start = math.floor(west / cell), math.floor(south / cell)
        x_end, z_end = math.ceil(east / cell), math.ceil(north / cell)
        positions = [
            (x * cell - origin[0], z * cell - origin[1],
             struct.unpack_from("<f", wrp, 24 + 4 * (z * width + x))[0])
            for z in range(z_start, z_end + 1)
            for x in range(x_start, x_end + 1)
        ]
    columns = x_end - x_start + 1
    faces = []
    for z in range(z_end - z_start):
        for x in range(columns - 1):
            a = z * columns + x
            faces.extend(((a, a + 1, a + columns), (a + columns, a + 1, a + columns + 1)))

    mesh = bpy.data.meshes.new("DayZ terrain at native 12 m spacing")
    mesh.from_pydata(positions, [], faces)
    mesh.update()
    obj = bpy.data.objects.new("Terrain from BerlinFull WRP", mesh)
    bpy.context.scene.collection.objects.link(obj)
    material = bpy.data.materials.new("Berlin · DayZ satellite source")
    material.diffuse_color = (0.25, 0.3, 0.22, 1)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    image = nodes.new("ShaderNodeTexImage")
    image.image = bpy.data.images.load(str(texture_path.resolve()))
    image.image.pack()
    nodes.active = image
    material.node_tree.links.new(image.outputs["Color"], nodes["Principled BSDF"].inputs["Base Color"])
    obj.data.materials.append(material)

    west, south, east, north = texture_bounds
    uv = mesh.uv_layers.new(name="Native satellite crop")
    for loop in mesh.loops:
        x, z, _ = positions[loop.vertex_index]
        uv.uv[loop.index].vector = ((x + origin[0] - west) / (east - west),
                                    (z + origin[1] - south) / (north - south))


def attach_heights(scene, report, origin):
    visible = bpy.data.collections["LoD2 building shells"]
    models = {obj.name.removesuffix(" Visual").lower(): obj for obj in visible.objects}
    for collection in scene.collection.children:
        collection.hide_render = collection != visible
        collection.hide_viewport = collection != visible
    used = set()
    with report.open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file, delimiter="\t"):
            name = PureWindowsPath(row["model"]).stem.lower()
            obj = models.get(name)
            if obj is None:
                continue
            x, z = float(row["x"]), float(row["z"])
            if math.hypot(obj.location.x + origin[0] - x, obj.location.y + origin[1] - z) > 0.02 or name in used:
                raise ValueError(f"{name} does not match one original Blender shell")
            used.add(name)
            for frame, field in ((1, "before_origin_y"), (2, "after_origin_y")):
                obj.location.z = float(row[field])
                obj.keyframe_insert(data_path="location", index=2, frame=frame)
    if used != models.keys():
        raise ValueError(f"Missing native height report for {sorted(models.keys() - used)}")
    return len(used)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wrp", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--texture", type=Path, required=True)
    parser.add_argument("--texture-bounds", type=float, nargs=4, required=True,
                        metavar=("WEST", "SOUTH", "EAST", "NORTH"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    args.output.mkdir(parents=True, exist_ok=True)

    scene = bpy.context.scene
    origin = (23500, 24500)
    count = attach_heights(scene, args.report, origin)
    load_ground(args.wrp, (22980, 23520, 24180, 24660), origin, args.texture, args.texture_bounds)

    camera = bpy.data.objects.new("Mitte comparison camera", bpy.data.cameras.new("Mitte comparison camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.location = (-400, -690, 152)
    camera.rotation_euler = (Vector((20, -330, 39)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.lens = 36
    camera.data.clip_end = 2000
    sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", type="SUN"))
    scene.collection.objects.link(sun)
    sun.rotation_euler = (math.radians(31), math.radians(-38), math.radians(-17))
    sun.data.energy = 2.3
    sun.data.angle = math.radians(10)
    scene.world = bpy.data.worlds.new("Review sky")
    scene.world.use_nodes = True
    background = scene.world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value = (0.47, 0.56, 0.68, 1)
    background.inputs["Strength"].default_value = 0.65
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.cycles.max_bounces = 3
    scene.render.resolution_x = 1000
    scene.render.resolution_y = 680
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "Standard"
    scene.frame_start, scene.frame_end = 1, 2
    scene.timeline_markers.new("Published placement", frame=1)
    scene.timeline_markers.new("Corrected placement", frame=2)
    print(f"Matched {count} original Blender shells to native WRP placements")
    scene.frame_set(2)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str((args.output / "Berlin-Mitte-Hoehenvergleich.blend").resolve()),
                               compress=True)
    for frame, name in ((1, "Berlin-Mitte-vorher"), (2, "Berlin-Mitte-korrigiert")):
        scene.frame_set(frame)
        scene.render.filepath = str((args.output / f"{name}.png").resolve())
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    main()
