"""Verify official terrain samples for Detailnetz road alignment."""

from itertools import islice
import math
from pathlib import Path
from zipfile import ZipFile

import numpy as np


TILE_SIZE = 2000
NATIVE_CELL = 12.0
POINT_STEP = 4.0


def line_samples(line, origin):
    """Keep the original bends and test each crossing of the native terrain triangles."""
    coordinates = list(line.coords)
    points = [coordinates[0]]
    for (x, y), (a, b) in zip(coordinates, coordinates[1:]):
        length = math.hypot(a - x, b - y)
        if length == 0:
            continue
        splits = math.ceil(length / POINT_STEP)
        fractions = {index / splits for index in range(1, splits)}
        east, north = x - origin[0], y - origin[1]
        for start, delta in ((east, a - x), (north, b - y), (east + north, a + b - x - y)):
            if abs(delta) < 1e-8:
                continue
            lower, upper = sorted((start, start + delta))
            for grid in range(math.floor(lower / NATIVE_CELL) + 1, math.ceil(upper / NATIVE_CELL)):
                fraction = (grid * NATIVE_CELL - start) / delta
                if 1e-7 < fraction < 1 - 1e-7:
                    fractions.add(fraction)
        for fraction in sorted(fractions):
            point = (x + (a - x) * fraction, y + (b - y) * fraction)
            if math.dist(points[-1], point) > 1e-5 and math.dist(point, (a, b)) > 1e-5:
                points.append(point)
        points.append((a, b))
    return points


def raster_point(point):
    x, y = map(math.floor, point)
    easting = x // TILE_SIZE * TILE_SIZE
    northing = y // TILE_SIZE * TILE_SIZE
    return easting, northing, (y - northing) * TILE_SIZE + x - easting


def sample_dgm(archive, tile, wanted):
    """Stream a single bounded XYZ archive, returning only requested 1 m cells."""
    east, north = tile
    cells = np.asarray(sorted(wanted), dtype=np.int64)
    if not len(cells):
        return {}
    result = {}
    with ZipFile(archive) as source:
        members = source.infolist()
        if (len(members) != 1 or not members[0].filename.lower().endswith(".xyz")
                or Path(members[0].filename).name != members[0].filename
                or members[0].file_size > 200_000_000):
            raise ValueError(f"{archive}: expected one bounded DGM1 XYZ member")
        count = 0
        with source.open(members[0]) as xyz:
            while rows := list(islice(xyz, 32768)):
                count += len(rows)
                if count > TILE_SIZE * TILE_SIZE or any(len(row) > 128 for row in rows):
                    raise ValueError(f"{archive}: oversized DGM1 XYZ data")
                values = np.fromstring(b"".join(rows), sep=" ", dtype=np.float64)
                if values.size != len(rows) * 3:
                    raise ValueError(f"{archive}: malformed DGM1 XYZ values")
                x, y, z = values.reshape(-1, 3).T
                x = x - east - 0.5
                y = y - north - 0.5
                if (not np.isfinite(values).all() or not ((x >= 0) & (x < TILE_SIZE)).all()
                        or not ((y >= 0) & (y < TILE_SIZE)).all()
                        or not ((x == np.floor(x)) & (y == np.floor(y))).all()
                        or not (((z >= -100) & (z <= 500)) | (z == -9999)).all()):
                    raise ValueError(f"{archive}: sample outside the declared 1 m DGM1 grid")
                positions = x.astype(np.int64) + TILE_SIZE * y.astype(np.int64)
                matching = np.searchsorted(cells, positions)
                selection = cells[np.minimum(matching, len(cells) - 1)] == positions
                for position, height in zip(positions[selection], z[selection], strict=True):
                    cell = int(position)
                    if cell in result:
                        raise ValueError(f"{archive}: repeated DGM1 sample {cell}")
                    result[cell] = float(height) if height != -9999 else None
    return result
