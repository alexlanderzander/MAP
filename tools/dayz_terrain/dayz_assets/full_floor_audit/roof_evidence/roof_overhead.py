"""Build authored ceiling collision only where projected survey planes prove support."""

import math

import shapely
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient

from city_interiors import triangulated
from exact_collision_probe import as_f32, exact_merge, native_winding
from native_room_fit import CEILING_THICKNESS, MODEL_MARGIN, affine_height


MAX_SEAM_DISTANCE_M = .001
MAX_SEAM_AREA_M2 = .05
PROJECTED_MIN_AREA_M2 = 1e-11


class RoofOverhead:
    def __init__(self, source, room, ceiling_y):
        self.room = room
        self.ceiling_y = ceiling_y
        self.measured = None
        self.available = None
        self.wall_overspan = 0.0
        self.roof_gap_area = 0.0
        self.method = None
        self.minimum = math.inf
        measured_roof = []
        walls = []
        for part in source:
            kind = part.get('kind')
            if kind not in ('roof', 'wall'):
                continue
            for indices in part['faces']:
                original = [part['vertices'][i] for i in indices]
                vertices = [(as_f32(x), as_f32(z), as_f32(y)) for x,z,y in original]
                projected = tuple((x,z) for x,z,_ in vertices)
                patch = Polygon(projected)
                if patch.area <= PROJECTED_MIN_AREA_M2:
                    continue
                if kind == 'roof':
                    overlap = patch.intersection(room)
                    if overlap.area > PROJECTED_MIN_AREA_M2:
                        h = affine_height(projected, [y for _,_,y in vertices])
                        low = min(h(x,z) for x,z in shapely.get_coordinates(overlap))
                        self.minimum = min(self.minimum, low)
                        measured_roof.append(overlap)
                else:
                    walls.append((patch, projected, [y for _,_,y in vertices]))
        roof_union = shapely.union_all(measured_roof)
        gap = room.difference(roof_union)
        self.roof_gap_area = gap.area
        self.measured = roof_union
        if self.minimum < ceiling_y + CEILING_THICKNESS + MODEL_MARGIN:
            self.reason = 'measured_roof_below_ceiling'
            return
        bridging_wall_faces = []
        wall_low = math.inf
        for patch, coords, heights in walls:
            overlap = patch.intersection(gap)
            if overlap.area > PROJECTED_MIN_AREA_M2:
                h = affine_height(coords, heights)
                low = min(h(x,z) for x,z in shapely.get_coordinates(overlap))
                if low >= ceiling_y + CEILING_THICKNESS + MODEL_MARGIN:
                    wall_low = min(wall_low, low)
                    bridging_wall_faces.append(overlap)
        confirmed_walls = shapely.union_all(bridging_wall_faces)
        self.wall_overspan = confirmed_walls.area
        self.minimum = min(self.minimum, wall_low)
        self.measured = roof_union.union(confirmed_walls)
        self.reason = 'surveyed_overhead_gap_too_wide'
        if self.measured.covers(room):
            self.available = room
            self.method = 'surveyed_roof_and_upper_wall_planes'
        elif self.measured.buffer(MAX_SEAM_DISTANCE_M).covers(room):
            # Keep microseams open. Erosion is greater than f32 XY rounding, and
            # all written ceiling triangles are checked again against the survey.
            self.available = self.measured.buffer(-.000025, join_style=2).intersection(room)
            self.method = 'preserved_survey_seam'

    def collision(self):
        if self.available is None:
            return None
        rings = []
        for triangle in triangulated(self.available):
            ring = [(as_f32(x), as_f32(y)) for x,y in triangle]
            patch = Polygon(ring)
            if patch.area > PROJECTED_MIN_AREA_M2 and native_winding(ring):
                if self.measured.covers(patch):
                    rings.append(ring)
                elif self.method == 'surveyed_roof_and_upper_wall_planes' and patch.difference(self.measured).area <= 1e-9:
                    rings.append(ring)
        merged = exact_merge(rings)
        if not merged or not self.validate_collision(merged):
            self.reason = 'projected_ceiling_cannot_represent_surveyed_seams'
            return None
        return merged

    def validate_collision(self, rings):
        surface = shapely.union_all([Polygon(ring) for ring in rings])
        uncovered = self.room.difference(surface)
        out = surface.difference(self.measured)
        self.open_collision_area = uncovered.area
        self.outside_survey_area = out.area
        return (out.area <= 1e-9 and self.open_collision_area <= MAX_SEAM_AREA_M2
                and surface.buffer(MAX_SEAM_DISTANCE_M).covers(self.room))

    def visual_ceiling(self, rings, elevation):
        vertices, faces = [], []
        for ring in rings:
            for triangle in triangulated(orient(Polygon(ring), sign=1)):
                start = len(vertices)
                vertices.extend((x, z, as_f32(elevation)) for x,z in triangle)
                faces.append((start, start + 1, start + 2))
        return {'color': [.42, .40, .36, 1], 'vertices': vertices, 'faces': faces}
