"""Fit full rooms to native terrain and surveyed roof triangles."""

import math

import shapely
from shapely.geometry import Polygon, box


CEILING_CLEARANCE = 2.58
CEILING_THICKNESS = 0.15
MODEL_MARGIN = 0.0002
PLANAR_AREA_TOLERANCE = 1e-6


def affine_height(triangle, heights):
    (x, z), (bx, bz), (cx, cz) = triangle
    y, by, cy = heights
    determinant = (bx - x) * (cz - z) - (bz - z) * (cx - x)
    dx = ((by - y) * (cz - z) - (cy - y) * (bz - z)) / determinant
    dz = ((bx - x) * (cy - y) - (cx - x) * (by - y)) / determinant
    return lambda px, pz: y + dx * (px - x) + dz * (pz - z)


def clip_ring(ring, values):
    clipped = []
    for i, point in enumerate(ring):
        previous = ring[i - 1]
        a, b = values[i - 1], values[i]
        if a * b < 0:
            fraction = a / (a - b)
            clipped.append(tuple(u + fraction * (v - u) for u, v in zip(previous, point)))
        if b >= 0:
            clipped.append(point)
    return clipped


def native_floor_triangles(zone, terrain, origin, triangulate):
    """Split the piecewise-linear native floor at the surveyed base-height clamp."""
    east, north, base = origin
    result = []
    for patch in terrain.floor_parts(zone, origin):
        for triangle in triangulate(patch):
            elevations = [terrain.height(east + x, north + z) - base for x, z in triangle]
            if min(elevations) >= 0 or max(elevations) <= 0:
                result.append(triangle)
                continue
            for side in (-1, 1):
                piece = clip_ring(triangle, [side * height for height in elevations])
                if len(piece) >= 3:
                    result.extend(triangulate(Polygon(piece)))
    return result


class SurveyedRoof:
    def __init__(self, surfaces):
        triangles = []
        self.planes = []
        for mesh in surfaces:
            if mesh.get("kind") != "roof":
                continue
            for indices in mesh["faces"]:
                (x, z, y), (bx, bz, by), (cx, cz, cy) = (mesh["vertices"][i] for i in indices)
                determinant = (bx - x) * (cz - z) - (bz - z) * (cx - x)
                if abs(determinant) <= PLANAR_AREA_TOLERANCE:
                    continue
                self.planes.append(affine_height(((x, z), (bx, bz), (cx, cz)), (y, by, cy)))
                triangles.append(Polygon(((x, z), (bx, bz), (cx, cz))))
        self.index = shapely.STRtree(triangles)

    def minimum_height(self, zone):
        height = math.inf
        covered = []
        for index in self.index.query(zone, predicate="intersects"):
            area = self.index.geometries[index].intersection(zone)
            if area.area <= PLANAR_AREA_TOLERANCE:
                continue
            points = shapely.get_coordinates(area)
            height = min(height, min(self.planes[index](px, pz) for px, pz in points))
            covered.append(area)
        if not covered or zone.difference(shapely.union_all(covered)).area > PLANAR_AREA_TOLERANCE:
            return None
        return height

    def clear_regions(self, triangles, elevation, spacing):
        """Clip away insufficient headroom against every overlapping surveyed roof plane."""
        usable = []
        for triangle in triangles:
            patch = Polygon(triangle)
            floor = affine_height(triangle, [elevation(*point) for point in triangle])
            covered, obstructed = [], []
            for index in self.index.query(patch, predicate="intersects"):
                overlap = self.index.geometries[index].intersection(patch)
                if overlap.area <= PLANAR_AREA_TOLERANCE:
                    continue
                covered.append(overlap)
                ring = list(box(*overlap.bounds).exterior.coords)[:-1]
                roof = self.planes[index]
                below = clip_ring(ring, [floor(*point) + spacing - roof(*point) for point in ring])
                if len(below) >= 3:
                    obstructed.append(overlap.intersection(Polygon(below)))
            if covered:
                usable.append(shapely.union_all(covered).difference(shapely.union_all(obstructed)))
        return shapely.union_all(usable)


def supported_ceiling(triangles, elevation, roof):
    """Use overlapping ceiling prisms, with full headroom under every roof patch."""
    patches = [Polygon(triangle) for triangle in triangles]
    levels = [math.ceil((max(elevation(*point) for point in triangle)
                         + CEILING_CLEARANCE + MODEL_MARGIN) * 10000) / 10000 for triangle in triangles]
    if not levels:
        return None
    flat = max(levels)
    roof_limits = []
    for level, patch in zip(levels, patches, strict=True):
        roof_height = roof.minimum_height(patch)
        if roof_height is None or level + CEILING_THICKNESS + MODEL_MARGIN > roof_height:
            return None
        roof_limits.append(roof_height)
    if flat + CEILING_THICKNESS + MODEL_MARGIN <= min(roof_limits):
        return [flat] * len(triangles), []

    index = shapely.STRtree(patches)
    joints = []
    for i, patch in enumerate(patches):
        for j in index.query(patch, predicate="intersects"):
            if j <= i or levels[i] == levels[j]:
                continue
            joint = patch.boundary.intersection(patches[j].boundary)
            if joint.length <= PLANAR_AREA_TOLERANCE:
                continue
            if abs(levels[i] - levels[j]) + MODEL_MARGIN > CEILING_THICKNESS:
                return None
            joints.append((joint, min(levels[i], levels[j]), max(levels[i], levels[j])))
    return levels, joints
