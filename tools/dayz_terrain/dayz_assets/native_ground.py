"""Sample and clip the triangle surface from an editable BerlinFull WRP."""

import math
import mmap
import struct

from shapely.geometry import Polygon


class NativeGround:
    def __init__(self, path, frame):
        self.path = path
        self.frame = frame

    def __enter__(self):
        self.file = self.path.open("rb")
        try:
            self.wrp = mmap.mmap(self.file.fileno(), 0, access=mmap.ACCESS_READ)
            signature, land_x, land_z, self.grid, north, land_cell = struct.unpack_from("<4s4If", self.wrp)
            expected = self.frame[2] - self.frame[0]
            self.step = land_cell * land_x / self.grid
            if (signature not in (b"8WVR", b"0WZD", b"1WZD") or self.grid != north or land_x != land_z
                    or self.step != 12 or self.step * self.grid != expected
                    or len(self.wrp) < 24 + 4 * self.grid ** 2):
                raise ValueError(f"{self.path}: expected editable BerlinFull WRP height grid")
        except (OSError, ValueError, struct.error, ZeroDivisionError):
            if hasattr(self, "wrp"):
                self.wrp.close()
            self.file.close()
            raise
        return self

    def __exit__(self, *_):
        self.wrp.close()
        self.file.close()

    def _vertex(self, column, row):
        return struct.unpack_from("<f", self.wrp, 24 + (row * self.grid + column) * 4)[0]

    def height(self, east, north):
        x, z = (east - self.frame[0]) / self.step, (north - self.frame[1]) / self.step
        i, j = math.floor(x), math.floor(z)
        if not (0 <= i < self.grid - 1 and 0 <= j < self.grid - 1):
            raise ValueError("An indoor floor reaches outside the triangulated native terrain")
        a, b = x - i, z - j
        h00, h10 = self._vertex(i, j), self._vertex(i + 1, j)
        h01, h11 = self._vertex(i, j + 1), self._vertex(i + 1, j + 1)
        if not all(map(math.isfinite, (h00, h10, h01, h11))):
            raise ValueError("An indoor floor covers an invalid native elevation")
        if a + b <= 1:
            return h00 + (h10 - h00) * a + (h01 - h00) * b
        return h11 + (h01 - h11) * (1 - a) + (h10 - h11) * (1 - b)

    def floor_parts(self, outline, origin):
        east, north, _ = origin
        west, south, right, top = outline.bounds
        zero_x, zero_z = self.frame[0] - east, self.frame[1] - north
        imin, jmin = math.floor((west - zero_x) / self.step), math.floor((south - zero_z) / self.step)
        imax, jmax = math.ceil((right - zero_x) / self.step), math.ceil((top - zero_z) / self.step)
        for j in range(jmin, jmax):
            z = zero_z + j * self.step
            for i in range(imin, imax):
                x = zero_x + i * self.step
                p = (x, z)
                q = (x + self.step, z)
                r = (x, z + self.step)
                s = (x + self.step, z + self.step)
                for corners in ((p, q, r), (q, s, r)):
                    overlap = outline.intersection(Polygon(corners))
                    if overlap.area > 1e-8:
                        yield overlap
