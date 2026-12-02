"""Original diffuse textures and surface UVs for the Berlin building shells."""

import hashlib
from collections import defaultdict
import struct
import subprocess
import zlib

import bpy
from mathutils import Vector
import numpy as np


SIZE = 512
ADDON_PATH = r"riffy\berlinfull\models\pilot"
PREFIX = ADDON_PATH + "\\"
FACADES = {
    "plaster_oat": ((173, 158, 133), (144, 137, 122), False),
    "plaster_ochre": ((182, 152, 108), (140, 123, 102), False),
    "plaster_sage": ((143, 148, 129), (118, 124, 112), False),
    "plaster_stone": ((169, 167, 156), (128, 125, 115), False),
    "brick_russet": ((127, 89, 72), (134, 117, 101), True),
}
ROOFS = {
    "roof_clay": (108, 72, 60),
    "roof_slate": (84, 83, 79),
}


def grain(rng, frequency):
    lattice = rng.normal(0, 1, (frequency, frequency))
    sample = np.arange(SIZE) * frequency / SIZE
    a = sample.astype(int)
    b = (a + 1) % frequency
    blend = sample - a
    blend = blend ** 2 * (3 - 2 * blend)
    repeated = (1 - blend) * lattice[:, a] + blend * lattice[:, b]
    return (1 - blend[:, None]) * repeated[a] + blend[:, None] * repeated[b]


def paint(pixels, mask, color, variation):
    pixels[mask] = np.asarray(color) + variation[mask, None]


def facade_texture(rng, x, y, base, trim, brickwork):
    grit = grain(rng, 128) * 2.8 + rng.normal(0, 2.3, x.shape)
    stone = grit + grain(rng, 24) * 3 + grain(rng, 7) * 4
    pixels = np.asarray(base) + stone[:, :, None]
    if brickwork:
        row = np.floor(y * 58).astype(int)
        brick = (x * 23 + (row % 2) * 0.5) % 1
        mortar = (y * 58 % 1 < 0.12) | (brick < 0.045)
        pixels += rng.normal(0, 6, (59, 24))[row, (x * 23 + (row % 2) * 0.5).astype(int)][:, :, None]
        paint(pixels, mortar, trim, grit)
    for row in range(2):
        tile_y = (y * 2) % 1
        floor = np.floor(y * 2) == row
        band = floor & (tile_y > 0.9)
        paint(pixels, band, trim, stone + np.where(tile_y < 0.92, 12, 0))
        for column in range(2):
            tile_x = (x * 2) % 1
            bay = floor & (np.floor(x * 2) == column)
            center = 0.5 + rng.uniform(-0.027, 0.027)
            width = rng.uniform(0.20, 0.235)
            left = np.abs(tile_x - center)
            top = 0.19
            sill = 0.76
            stain = bay & (tile_y > sill) & (left < width + 0.03)
            pixels[stain] -= np.maximum(0, 13 * (1 - (tile_y[stain] - sill) / 0.24))[:, None]
            casing = bay & (left < width + 0.027) & (tile_y > top - 0.027) & (tile_y < sill + 0.018)
            paint(pixels, casing, trim, stone + 12)
            recess = bay & (left < width) & (tile_y > top) & (tile_y < sill)
            paint(pixels, recess, (38, 39, 38), grit)
            glass = bay & (left < width - 0.025) & (tile_y > top + 0.035) & (tile_y < sill - 0.026)
            light = 31 * (1 - tile_y) + stone * 0.6
            paint(pixels, glass, (38 + row * 5, 48, 52 + column * 4), light)
            recess_lit = glass & ((tile_x < center) if rng.random() > 0.45 else (tile_x > center))
            paint(pixels, recess_lit, (55, 60, 59), light * 0.78)
            frame = glass & ((left < 0.013) | (np.abs(tile_y - 0.39) < 0.012))
            paint(pixels, frame, (103, 99, 87), grit)
            ledge = bay & (left < width + 0.047) & (tile_y > sill + 0.013) & (tile_y < sill + 0.035)
            paint(pixels, ledge, trim, stone + np.where(tile_y < sill + 0.024, 21, -16))
    return pixels


def roof_texture(rng, x, y, base):
    row = np.floor(y * 16).astype(int)
    course = y * 16 % 1
    tile = (x * 12 + (row % 2) * 0.5) % 1
    tile_index = (x * 12 + (row % 2) * 0.5).astype(int)
    relief = 14 * np.sin(tile * np.pi) + 10 * course - 32 * (course < 0.10)
    weather = grain(rng, 28) * 4.5 + grain(rng, 6) * 6 + rng.normal(0, 2.2, x.shape)
    variation = rng.normal(0, 7, (16, 13))[row, tile_index]
    return np.asarray(base) + (relief + weather + variation)[:, :, None]


def write_png(path, pixels):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    image = np.clip(np.round(pixels), 0, 255).astype(np.uint8)
    data = b"".join(b"\0" + row.tobytes() for row in image)
    header = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"sRGB", b"\0")
                     + chunk(b"IDAT", zlib.compress(data, 9)) + chunk(b"IEND", b""))


def build_materials(out, converter):
    sources = out / "texture_sources"
    sources.mkdir()
    y, x = np.indices((SIZE, SIZE), dtype=float) / SIZE
    materials = {}
    for index, name in enumerate((*FACADES, *ROOFS, "masonry")):
        rng = np.random.default_rng(42 + index)
        if name in FACADES:
            pixels = facade_texture(rng, x, y, *FACADES[name])
        elif name in ROOFS:
            pixels = roof_texture(rng, x, y, ROOFS[name])
        else:
            stone = grain(rng, 6) * 9 + grain(rng, 32) * 6 + rng.normal(0, 3.5, x.shape)
            pixels = np.asarray((137, 128, 113)) + stone[:, :, None]
        image_path = sources / f"berlin_{name}_co.png"
        write_png(image_path, pixels)
        paa = out / "models" / image_path.with_suffix(".paa").name
        subprocess.run([str(converter), "img2paa", "-t", "dxt1", str(image_path), str(paa)], check=True)
        material = bpy.data.materials.new(name.replace("_", " ").title())
        material.diffuse_color = tuple(np.mean(pixels, axis=(0, 1)) / 255) + (1,)
        props = material.a3ob_properties_material
        props.texture_type = "CUSTOM"
        props.color_raw = PREFIX + paa.name
        material.use_nodes = True
        shader = material.node_tree.nodes.get("Principled BSDF")
        shader.inputs["Roughness"].default_value = 0.80
        texture = material.node_tree.nodes.new("ShaderNodeTexImage")
        texture.image = bpy.data.images.load(str(image_path))
        texture.image.pack()
        texture.image.filepath = "//texture_sources/" + image_path.name
        material.node_tree.links.new(texture.outputs["Color"], shader.inputs["Base Color"])
        materials[name] = material
    return materials


def triangle_area(uv):
    a, b, c = uv
    return abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2


def charts(faces):
    """Recover the independently triangulated CityGML polygons from shared vertices."""
    at_vertex = defaultdict(list)
    remaining = {face.index: face for face in faces}
    for face in faces:
        for vertex in face.vertices:
            at_vertex[vertex].append(face.index)
    while remaining:
        first = next(iter(remaining))
        chart = [remaining.pop(first)]
        for face in chart:
            for vertex in face.vertices:
                for neighbor in at_vertex.pop(vertex, ()):
                    if neighbor in remaining:
                        chart.append(remaining.pop(neighbor))
        yield chart


def project(chart, mesh, color, facade, roof, floor_height):
    normal = max(chart, key=lambda face: face.area).normal
    along = Vector((normal.y, -normal.x, 0))
    if color[0] == 0.38:
        # Align tile courses with the slope of each roof face.
        along = along.normalized() if along.length > 0.05 else Vector((1, 0, 0))
        across = along.cross(normal).normalized()
        return roof, along / 3.3, across / 5.2, 0
    if color[0] == 0.66 and along.length > 0.15:
        along.normalize()
        limits = [mesh.vertices[v].co.dot(along) for face in chart for v in face.vertices]
        width = max(limits) - min(limits)
        across = Vector((0, 0, 1))
        if width >= 2.2:
            span = width * 2 / max(1, round(width / 2.8))
            return facade, along / span, across / (2 * floor_height), min(limits) / span
        return "masonry", along / 2.8, across / 2.8, 0
    return "masonry", Vector((1 / 2.8, 0, 0)), Vector((0, 1 / 2.8, 0)), 0


def apply_materials(obj, model, materials):
    seed = int.from_bytes(hashlib.sha256(model["name"].encode()).digest()[:4])
    facade = model.get("wallMaterial", tuple(FACADES)[seed % len(FACADES)])
    roof = tuple(ROOFS)[(seed // len(FACADES)) % len(ROOFS)]
    uv = obj.data.uv_layers.new(name="Diffuse")
    offset = 0
    slots = {}
    # One vertical scale per building keeps floors level around the shell.
    height = model["collisionTop"]
    floor_height = min(3.55, max(2.8, height / max(1, round(height / 3.4))))
    for surface in model["visualSurfaces"]:
        end = offset + len(surface["faces"])
        for chart in charts(obj.data.polygons[offset:end]):
            name, along, across, phase = project(chart, obj.data, surface["color"], facade, roof, floor_height)
            if name not in slots:
                slots[name] = len(obj.data.materials)
                obj.data.materials.append(materials[name])
            for face in chart:
                face.material_index = slots[name]
                for idx, vertex in zip(face.loop_indices, face.vertices):
                    point = obj.data.vertices[vertex].co
                    uv.data[idx].uv = (point.dot(along) - phase, point.dot(across))
        offset = end
    return sorted(materials[name].a3ob_properties_material.color_raw for name in slots)
