"""Tiled material albedos and facade normals used by the game addon and the GLB."""

from functools import lru_cache
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image


SOURCES = Path(__file__).resolve().with_name('material_sources')
FACADE_SOURCES = {'stucco': 'painted_plaster_wall', 'brick': 'red_bricks_04', 'concrete': 'precast_concrete_wall',
                  'stone': 'granite_tile_03', 'timber': 'wood_table_worn', 'metal': 'corrugated_iron'}
FINISH_SOURCES = {'wood': 'wood_table_worn', 'parquet': 'herringbone_parquet', 'paint': 'painted_plaster_wall',
                  'metal': 'metal_plate', 'stone': 'granite_tile_03', 'tile': 'interior_tiles', 'fabric': 'rough_linen', 'rug': 'quatrefoil_jacquard_fabric'}


@lru_cache(maxsize=1)
def catalogue():
    return json.loads((SOURCES / 'sources.json').read_text(encoding='utf-8'))['assets']


def scan(name, size):
    path = SOURCES / (name + '.jpg')
    if hashlib.sha256(path.read_bytes()).hexdigest() != catalogue()[name]['sha256']:
        raise ValueError(f'Changed material sample: {name}')
    with Image.open(path) as source:
        return np.asarray(source.resize((size, size), Image.Resampling.LANCZOS)).astype(np.float32)


def colorize(pixels, target, tint=1.0):
    # Keep the scan's local pigment and lighting variation while matching the selected finish.
    corrected = pixels / np.maximum(1., np.median(pixels, axis=(0, 1))) * np.asarray(target)
    return np.clip(pixels * (1.0-tint) + corrected * tint, 0, 255)


def glass(size):
    y, x = np.indices((size,size), dtype=np.float32) * (2 * np.pi / size)
    ripple = 4 * np.sin(x + .4*np.cos(y)) + 3*np.sin(3*y - 2*x)
    return np.asarray([87, 110, 116]) + ripple[..., None]


def save(pixels, path):
    Image.fromarray(np.clip(np.rint(pixels), 0, 255).astype(np.uint8)).save(path)


def facade_textures(material, rgb, output):
    size = 1024
    name = FACADE_SOURCES.get(material)
    if name is None and material != 'glass':
        raise ValueError(f'Unknown facade finish {material}')
    pixels = colorize(scan(name, size) if name else glass(size), rgb)
    save(pixels, output)
    if material == 'stucco':
        normal_name = 'painted_plaster_wall_normal'
        normals = scan(normal_name, size) / 127.5 - 1
        normal_source = catalogue()[normal_name]
    else:
        # A bounded small-scale bump approximation on materials without a paired scan.
        height = pixels.mean(axis=2) / 255
        gx = np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)
        gy = np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)
        normals = np.stack([-1.6*gx, 1.6*gy, np.ones_like(height)], axis=2)
        normal_source = {'method': 'wrapped luminance gradient', 'input': output.name}
    normals /= np.maximum(1.e-6, np.linalg.norm(normals, axis=2, keepdims=True))
    normal_file = output.with_name('facade_normal.png')
    save((normals + 1) * 127.5, normal_file)
    return {'texture_method': 'tinted CC0 base-color scan' if name else 'procedural glass',
            'texture_source': catalogue()[name] if name else {'method': 'periodic glass shading'},
            'texture_size_px': [size, size], 'tile_span_m': 2.0, 'license': 'CC0-1.0' if name else 'original',
            'normal_map': normal_file.name, 'normal_space': 'tangent OpenGL +Y', 'normal_source': normal_source,
            'normal_sha256': hashlib.sha256(normal_file.read_bytes()).hexdigest()}


def finish_textures(out_dir, design):
    # All maps are original-size or downsampled derivatives, never street-level surveys of this house.
    out = Path(out_dir)
    finish_files = {}
    tints = {'paint':[211,202,185], 'wood':[128,85,51], 'stone':[163,153,135],
             'metal':[135,132,116], 'fabric':[99,113,96], 'rug':[130,100,71], 'tile':[202,194,173]}
    for key in (*FINISH_SOURCES, 'glass'):
        name = FINISH_SOURCES.get(key)
        pixels = scan(name, 512) if name else glass(512)
        if key in tints:
            pixels = colorize(pixels, tints[key], .85)
        target = out / f'finish_{key}.png'
        save(pixels, target)
        finish_files[key] = target
    (out / 'finish_sources.json').write_text(json.dumps({
        'license': 'CC0-1.0', 'source': 'Poly Haven', 'repeat_metres': 2.0,
        'surfaces': {key: catalogue()[name] for key,name in FINISH_SOURCES.items()},
        'glass': 'Procedural tinted glass'}, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return finish_files
