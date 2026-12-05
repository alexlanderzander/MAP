"""Encode facade textures as DayZ DXT1 PAA and render the registered photo on surveyed surfaces."""
from io import BytesIO
import math
from pathlib import Path
import struct
import sys

import numpy as np
from PIL import Image
from PIL.PngImagePlugin import PngInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "photoreal"))
from terrain_paa import MAX_TILE_SIZE, read_paa


def write_paa(image: Path, output: Path):
    """Preserve the full UV extent, with power-of-two storage and native DXT1 mip data."""
    with Image.open(image) as source:
        scale = min(1, MAX_TILE_SIZE / max(source.size))
        size = tuple(max(4, min(MAX_TILE_SIZE, 2 ** math.ceil(math.log2(n * scale))))
                     for n in source.size)
        level = source.convert("RGB").resize(size, Image.Resampling.LANCZOS)
    # DXT1, full RGBA range, mip offset table, no palette.
    encoded = bytearray(b"\x01\xffGGATCXAM" + struct.pack("<I", 4) + b"\xff" * 4)
    encoded.extend(b"GGATSFFO" + struct.pack("<I", 64))
    table_offset = len(encoded)
    encoded.extend(bytes(66))
    sizes = []
    while min(level.size) >= 4:
        buffer = BytesIO()
        level.save(buffer, format="DDS", pixel_format="DXT1")
        dds = buffer.getvalue()
        if dds[:4] != b"DDS " or dds[84:88] != b"DXT1":
            raise ValueError("Pillow did not return legacy DXT1 blocks")
        block_data = dds[128:]
        struct.pack_into("<I", encoded, table_offset + 4 * len(sizes), len(encoded))
        encoded.extend(struct.pack("<HH", *level.size))
        encoded.extend(len(block_data).to_bytes(3, "little"))
        encoded.extend(block_data)
        sizes.append(level.size)
        level = level.resize(tuple(n // 2 for n in level.size), Image.Resampling.LANCZOS)
    encoded.extend(bytes(6))
    if list(read_paa(bytes(encoded)).mips) != sizes:
        raise ValueError("PAA readback failed")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(encoded)
    return {"format": "DXT1", "size": list(size), "mip_sizes": sizes, "bytes": len(encoded)}


def unit(v):
    return v / np.linalg.norm(v)


def render_preview(building: dict, strip: list, image: Path, output: Path):
    """Orthographic software renderer with a depth buffer and true wall-registered UVs.

    strip corners are bottom-left, bottom-right, top-right, top-left in local ENU metres.
    """
    size = (1000, 740)
    pixels = np.empty((size[1], size[0], 3), np.uint8)
    pixels[:] = (229, 234, 236)
    depth = np.full(pixels.shape[:2], -np.inf)
    strip = np.asarray(strip, float)
    axis = unit(strip[1] - strip[0])
    up = np.array([0., 0., 1.])
    outward = unit(np.cross(axis, up))
    camera = unit(outward + 0.37 * axis + 0.34 * up)
    right = unit(np.cross(up, camera))
    sky = np.cross(camera, right)
    basis = np.column_stack((right, -sky, camera))
    colors = {"wall": (198, 190, 175), "roof": (112, 100, 95),
              "closure": (168, 161, 150), "ground": (150, 144, 131)}
    surfaces = [s for s in building["visualSurfaces"] if s.get("kind") in colors]
    bounds = np.concatenate([s["vertices"] for s in surfaces]) @ basis
    xy = bounds[:, :2]
    zoom = 0.88 * min(np.asarray(size) / np.maximum(np.ptp(xy, axis=0), 1e-9))
    center = (xy.max(axis=0) + xy.min(axis=0)) / 2
    with Image.open(image) as facade:
        texture = np.asarray(facade.convert("RGB"))
    uv = np.array([[0, 1], [1, 1], [1, 0], [0, 0]])
    light = unit(0.6 * outward - 0.45 * axis + up)

    def triangle(vertices, color=None, coords=None):
        points = vertices @ basis
        points[:, :2] = (points[:, :2] - center) * zoom + np.asarray(size) / 2
        a, b, c = points
        left, top = np.maximum(0, np.floor(points[:, :2].min(axis=0)).astype(int))
        right_px, bottom = np.minimum(size, np.ceil(points[:, :2].max(axis=0)).astype(int) + 1)
        if left >= right_px or top >= bottom:
            return
        dx1, dy1 = b[:2] - a[:2]
        dx2, dy2 = c[:2] - a[:2]
        det = dx1 * dy2 - dy1 * dx2
        if abs(det) < 1e-7:
            return
        y, x = np.ogrid[top:bottom, left:right_px]
        x = x + 0.5 - a[0]
        y = y + 0.5 - a[1]
        wb = (x * dy2 - y * dx2) / det
        wc = (y * dx1 - x * dy1) / det
        wa = 1 - wb - wc
        z = wa * a[2] + wb * b[2] + wc * c[2]
        window = np.s_[top:bottom, left:right_px]
        visible = (wa >= -1e-8) & (wb >= -1e-8) & (wc >= -1e-8) & (z >= depth[window])
        depth[window][visible] = z[visible]
        if coords is None:
            n = np.cross(vertices[1] - vertices[0], vertices[2] - vertices[0])
            intensity = 0.71 + 0.29 * abs(np.dot(unit(n), light))
            pixels[window][visible] = np.asarray(color) * intensity
        else:
            samples = (wa[visible, None] * coords[0] + wb[visible, None] * coords[1] +
                       wc[visible, None] * coords[2])
            tx, ty = np.rint(np.clip(samples, 0, 1) *
                             (np.array(texture.shape[1::-1]) - 1)).astype(int).T
            pixels[window][visible] = texture[ty, tx]

    for surface in surfaces:
        vertices = np.asarray(surface["vertices"], float)
        for face in surface["faces"]:
            triangle(vertices[face], colors[surface["kind"]])
    for indices in ([0, 1, 2], [0, 2, 3]):
        triangle(strip[indices], coords=uv[indices])
    output.parent.mkdir(parents=True, exist_ok=True)
    info = PngInfo()
    if building.get("cityGmlId") == "DEBE01YYK0002LW7":
        info.add_itxt("Attribution", "Geometry: Geoportal Berlin, LoD2 (dl-de-zero-2.0). "
                      "Upper facade: Andreas Steinhoff, Berlin-Tiergarten - Haus Huth, "
                      "Linkstraße.jpg, 2006, via Wikimedia Commons. "
                      "Perspective-corrected, resized and mapped onto the surveyed facade.")
        info.add_itxt("Photo source", "https://commons.wikimedia.org/wiki/File:"
                      "Berlin-Tiergarten_-_Haus_Huth,_Linkstra%C3%9Fe.jpg")
    Image.fromarray(pixels).save(output, pnginfo=info)
    return {"size": size, "projection": "orthographic", "photo_surface": "registered upper wall strip"}
