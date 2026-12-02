"""Render a georeferenced Blender reference from the Berlin pilot LoD2 scene.

Run with Blender in background mode. GDAL command-line tools must be on PATH.
The generated scene is a Blender reference for the named pilot, with the input
LoD2 building geometry and orthophoto sampled in their shared EPSG:25833 grid.
"""

import argparse
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile

import _cycles
import bpy
from mathutils import Vector
import numpy as np


def parse_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path, required=True, help="Aligned LoD2 .blend scene")
    parser.add_argument("--ortho", type=Path, required=True, help="EPSG:25833 RGB GeoTIFF or PNG")
    parser.add_argument(
        "--bounds", type=float, nargs=4, metavar=("WEST", "SOUTH", "EAST", "NORTH"),
        help="Outer pixel edges in EPSG:25833. Required for PNG, optional assertion for TIFF.",
    )
    parser.add_argument("--dgm", type=Path, help="EPSG:25833 Berlin DGM GeoTIFF in metres")
    parser.add_argument("--lod2-manifest", type=Path, help="Add LoD2 tiles intersecting the orthophoto")
    parser.add_argument("--terrain-step", type=float, default=2.0, help="Ground mesh spacing in metres")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--width", type=int, default=1680, help="Render width in pixels")
    parser.add_argument("--samples", type=int, default=24)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--views", nargs="+", choices=("spree", "overview"), default=("spree", "overview"))
    parser.add_argument("--save-scene", action="store_true", help="Save a .blend with its packed texture")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    if not math.isfinite(args.terrain_step) or args.terrain_step < 0.5:
        parser.error("--terrain-step must be at least 0.5 m")
    if min(args.width, args.samples, args.threads) < 1:
        parser.error("--width, --samples and --threads must be positive")
    if args.lod2_manifest and not args.dgm:
        parser.error("--lod2-manifest requires --dgm to extend the ground beneath its tiles")
    return args


def command(*args):
    return subprocess.run(list(map(str, args)), check=True, text=True, capture_output=True).stdout


def raster_grid(path):
    info = json.loads(command("gdalinfo", "-json", path))
    if "geoTransform" not in info or "EPSG:25833" not in command("gdalsrsinfo", "-o", "epsg", path).split():
        raise ValueError(f"{path} must have an EPSG:25833 geotransform")
    west, x_step, x_skew, north, y_skew, y_step = info["geoTransform"]
    if x_skew != 0 or y_skew != 0 or x_step <= 0 or y_step >= 0:
        raise ValueError(f"{path} must be a north-up raster")
    width, height = info["size"]
    bounds = (west, north + height * y_step, west + width * x_step, north)
    return bounds, x_step, y_step, width, height, info["bands"]


def load_ortho(path, bounds, temporary):
    if path.suffix.casefold() in {".tif", ".tiff"}:
        actual, _, _, _, _, bands = raster_grid(path)
        if bounds is not None and not np.allclose(bounds, actual, atol=1e-4, rtol=0):
            raise ValueError("--bounds differs from the orthophoto geotransform")
        if len(bands) < 3 or any(band["type"] != "Byte" for band in bands[:3]):
            raise ValueError("Orthophoto GeoTIFF requires three 8-bit RGB bands")
        bounds = actual
        target = temporary / "Berlin-Orthophoto.png"
        command(
            "gdal_translate", "-q", "-of", "PNG", "-b", "1", "-b", "2", "-b", "3",
            "-co", "ZLEVEL=3", path, target,
        )
        path = target
    elif path.suffix.casefold() != ".png" or bounds is None:
        raise ValueError("Use a georeferenced GeoTIFF, or PNG with --bounds")

    west, south, east, north = bounds
    if not all(map(math.isfinite, bounds)) or west >= east or south >= north:
        raise ValueError("Orthophoto bounds must be finite and ordered west south east north")
    image = bpy.data.images.load(str(path), check_existing=False)
    image.name = "Berlin · Orthophoto"
    image.colorspace_settings.name = "sRGB"
    image.pack()
    return image, bounds


def build_ground(original, path, step, origin, temporary, extent=None):
    bounds, x_step, y_step, width, height, bands = raster_grid(path)
    west, south, east, north = bounds
    if extent is None:
        corners = [original.matrix_world @ Vector(corner) for corner in original.bound_box]
        xmin, xmax = min(v.x for v in corners), max(v.x for v in corners)
        ymin, ymax = min(v.y for v in corners), max(v.y for v in corners)
    else:
        left, bottom, right, top = extent
        xmin, xmax = left - origin[0], right - origin[0]
        ymin, ymax = bottom - origin[1], top - origin[1]
    if xmin + origin[0] < west or xmax + origin[0] > east or ymin + origin[1] < south or ymax + origin[1] > north:
        raise ValueError("DGM coverage does not include the pilot terrain")
    if min(width, height) < 2:
        raise ValueError("DGM requires at least two cells on each axis")

    binary = temporary / "dgm.bin"
    command("gdal_translate", "-q", "-of", "ENVI", "-ot", "Float32", "-b", "1", path, binary)
    source = np.fromfile(binary, dtype="<f4").reshape((height, width))
    cols = math.ceil((xmax - xmin) / step) + 1
    rows = math.ceil((ymax - ymin) / step) + 1
    if cols * rows > 2_000_000:
        raise ValueError("DGM mesh would exceed two million vertices, increase --terrain-step")
    xs = np.linspace(xmin, xmax, cols)
    ys = np.linspace(ymin, ymax, rows)
    px = np.clip((xs + origin[0] - west) / x_step - 0.5, 0, width - 1)
    py = np.clip((ys + origin[1] - north) / y_step - 0.5, 0, height - 1)
    left = np.minimum(px.astype(int), width - 2)
    top = np.minimum(py.astype(int), height - 2)
    dx, dy = px - left, (py - top)[:, None]
    nw = source[np.ix_(top, left)]
    ne = source[np.ix_(top, left + 1)]
    sw = source[np.ix_(top + 1, left)]
    se = source[np.ix_(top + 1, left + 1)]
    for values in (nw, ne, sw, se):
        if not np.isfinite(values).all() or np.any(values == bands[0].get("noDataValue")):
            raise ValueError("DGM contains invalid samples in the pilot")
    z = (nw * (1 - dx) + ne * dx) * (1 - dy) + (sw * (1 - dx) + se * dx) * dy

    mesh = bpy.data.meshes.new("Berlin · DGM terrain")
    x, y = np.meshgrid(xs, ys)
    vertices = np.stack((x, y, z), axis=-1).reshape(-1, 3).tolist()
    quads = [
        (first, first + 1, first + cols + 1, first + cols)
        for row in range(rows - 1)
        for first in range(row * cols, (row + 1) * cols - 1)
    ]
    mesh.from_pydata(vertices, (), quads)
    mesh.polygons.foreach_set("use_smooth", np.ones(len(quads), dtype=np.bool_))
    mesh.update()
    ground = bpy.data.objects.new("Berlin ground · DGM", mesh)
    ground["dgm_source"] = path.name
    ground["grid_spacing_metres"] = step
    original.users_collection[0].objects.link(ground)
    bpy.data.objects.remove(original, do_unlink=True)
    return ground


def import_context_tiles(scene, manifest_path, bounds):
    script_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(script_root))
    from import_berlin_lod2 import import_tiles

    west, south, east, north = bounds
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for tile in manifest["tiles"]:
        left, bottom, right, top = tile["bounds"]
        if tile["file"] and left < east and right > west and bottom < north and top > south:
            import_tiles(scene, manifest_path, tile["id"])


def project_ortho(obj, bounds, origin):
    mesh = obj.data
    coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", coords)
    transform = np.array(obj.matrix_world)
    world = coords.reshape((-1, 3)) @ transform[:3, :3].T + transform[:3, 3]
    west, south, east, north = bounds
    uv = np.column_stack((
        (world[:, 0] + origin[0] - west) / (east - west),
        (world[:, 1] + origin[1] - south) / (north - south),
    )).astype(np.float32)
    loops = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", loops)
    layer = mesh.uv_layers.new(name="Orthophoto EPSG:25833")
    layer.uv.foreach_set("vector", uv[loops].ravel())


def orthophoto_material(image, name, roughness):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    shader = nodes.get("Principled BSDF")
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Specular IOR Level"].default_value = 0.12
    shader.inputs["Emission Strength"].default_value = 0.25
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.extension = "EXTEND"
    texture.location = (-350, 240)
    nodes.active = texture
    uv = nodes.new("ShaderNodeUVMap")
    uv.uv_map = "Orthophoto EPSG:25833"
    uv.location = (-540, 240)
    links = material.node_tree.links
    links.new(uv.outputs["UV"], texture.inputs["Vector"])
    links.new(texture.outputs["Color"], shader.inputs["Base Color"])
    links.new(texture.outputs["Color"], shader.inputs["Emission Color"])
    return material


def render_camera(scene, name, position, target, lens=None, ortho_scale=None):
    camera = bpy.data.objects.new(name, bpy.data.cameras.new(name))
    scene.collection.objects.link(camera)
    camera.location = position
    camera.rotation_euler = (Vector(target) - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.clip_start = 0.25
    camera.data.clip_end = 2000
    if lens is not None:
        camera.data.lens = lens
    else:
        camera.data.type = "ORTHO"
        camera.data.ortho_scale = ortho_scale
    return camera


def configure_render(scene, args):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = args.samples
    scene.cycles.use_denoising = _cycles.with_openimagedenoise
    scene.cycles.max_bounces = 5
    scene.render.threads_mode = "FIXED"
    scene.render.threads = args.threads
    scene.render.resolution_x = args.width
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.render.film_transparent = False
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.exposure = -0.15
    world = bpy.data.worlds.new("Berlin late morning")
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    background.inputs["Color"].default_value = (0.50, 0.64, 0.82, 1)
    background.inputs["Strength"].default_value = 0.6
    scene.world = world
    light = bpy.data.lights.new("Soft sunshine from southeast", type="SUN")
    light.energy = 2.25
    light.angle = math.radians(14)
    sun = bpy.data.objects.new(light.name, light)
    sun.rotation_euler = Vector((-0.41, 0.54, -0.67)).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(sun)


def main():
    args = parse_arguments()
    bpy.ops.wm.open_mainfile(filepath=str(args.scene.resolve()))
    scene = bpy.context.scene
    if scene.get("horizontal_crs") != "EPSG:25833":
        raise ValueError("Blender scene must carry an EPSG:25833 horizontal_crs property")
    origin = (float(scene["origin_easting"]), float(scene["origin_northing"]))
    ground = scene.objects.get("Berlin ground")
    if ground is None or not any(obj.get("berlin_lod2_tile") for obj in scene.objects):
        raise ValueError("Expected the Berlin ground and official LoD2 tiles in the input scene")

    with tempfile.TemporaryDirectory() as work:
        temporary = Path(work)
        ortho, bounds = load_ortho(args.ortho.resolve(), args.bounds, temporary)
        if args.dgm is not None:
            extent = bounds if args.lod2_manifest else None
            ground = build_ground(ground, args.dgm.resolve(), args.terrain_step, origin, temporary, extent)

    if args.lod2_manifest is not None:
        import_context_tiles(scene, args.lod2_manifest, bounds)

    bpy.context.view_layer.update()
    project_ortho(ground, bounds, origin)
    ground.data.materials.clear()
    ground.data.materials.append(orthophoto_material(ortho, "Ground · Berlin orthophoto", 0.92))
    ground.data.polygons.foreach_set("material_index", np.zeros(len(ground.data.polygons), dtype=np.int32))
    roof = orthophoto_material(ortho, "Roofs · Berlin orthophoto", 0.78)
    for obj in (obj for obj in scene.objects if obj.get("berlin_lod2_tile")):
        project_ortho(obj, bounds, origin)
        for slot in obj.material_slots:
            material_name = slot.name.split(".", 1)[0]
            if material_name == "Roofs":
                slot.material = roof
            elif material_name == "Façades":
                shader = slot.material.node_tree.nodes.get("Principled BSDF")
                shader.inputs["Base Color"].default_value = (0.51, 0.46, 0.39, 1)
                shader.inputs["Roughness"].default_value = 0.9

    scene["reference_context"] = "Blender visualization of Berlin LoD2, DGM terrain and orthophoto"
    provenance = args.ortho.with_name(args.ortho.stem + "-source.json")
    if provenance.is_file():
        source = json.loads(provenance.read_text(encoding="utf-8"))
        scene["orthophoto_dataset"] = source["dataset"]
        scene["orthophoto_attribution"] = source["attribution"]
        scene["orthophoto_source_url"] = source["sourceMetadata"]
    scene["orthophoto_bounds_epsg25833"] = list(bounds)
    configure_render(scene, args)
    cameras = {
        "spree": render_camera(scene, "Spree at Monbijou", (-400, -490, 197), (30, -182, 43), lens=52),
        "overview": render_camera(
            scene, "Hackescher Markt from above", (140, -520, 800), (5, -79, 43), ortho_scale=790,
        ),
    }
    names = {
        "spree": "Berlin-Spree-Blender.png",
        "overview": "Berlin-Hackescher-Markt-Blender.png",
    }
    args.out.mkdir(parents=True, exist_ok=True)
    for view in dict.fromkeys(args.views):
        scene.camera = cameras[view]
        scene.render.resolution_y = round(args.width * (0.595 if view == "spree" else 0.72))
        scene.render.filepath = str((args.out / names[view]).resolve())
        bpy.ops.render.render(write_still=True)

    if args.save_scene:
        scene.camera = cameras["spree"]
        scene.render.resolution_y = round(args.width * 0.595)
        scene.render.filepath = "//Berlin-Spree-Blender.png"
        for screen in bpy.data.screens:
            for area in screen.areas:
                if area.type == "VIEW_3D":
                    view = area.spaces.active
                    view.shading.color_type = "TEXTURE"
                    view.region_3d.view_perspective = "CAMERA"
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=str((args.out / "Berlin-Luftbild-Vorschau.blend").resolve()), compress=True)


if __name__ == "__main__":
    main()
