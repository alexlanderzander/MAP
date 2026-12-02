#!/usr/bin/env python3
"""Fit the surveyed Monbijou bridge decks to the game terrain."""

import argparse
import bisect
import json
import math
from pathlib import Path
from statistics import median
import sys
import tempfile

from osgeo import gdal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
from check_placements import Terrain


NAMES = {"south": "berlin_monbijou_sued", "north": "berlin_monbijou_nord"}
ROAD_GAP = 0.08
RAMP_END_LIFT = 0.08
# Artist profile for the unsurveyed intrados. It does not specify navigation clearance.
ARCH_SPRING_NHN = 31.15
ARCH_CROWN_NHN = 34.55
ARCH_FOOT_NHN = 29.45


def interpolate(a, b, amount):
    return tuple(left + amount * (right - left) for left, right in zip(a, b))


class Axis:
    def __init__(self, surveyed, terrain, water, span="south"):
        deck = surveyed["deckProfile"]
        self.length = deck[-1]["fromSouthEndpointM"]
        self.width = surveyed["officialDimensionsM"][1]
        self.half_arch = surveyed["osmWaterIntersection"][0]["lengthAlongDeckM"] / 2
        self.span = span
        self.terrain = terrain
        self.water = water
        south = [
            (-row["outsideDeckM"], (*row["utmEN"], row["dgm12"]))
            for row in reversed(surveyed["approachSouth"])
        ]
        north = [
            (self.length + row["outsideDeckM"], (*row["utmEN"], row["dgm12"]))
            for row in surveyed["approachNorth"]
        ]
        body = [(row["fromSouthEndpointM"], (*row["utmEN"], self.deck_observation(row)))
                for row in deck]
        series = south + body + north
        self.stations = [distance for distance, _ in series]
        self.centerline = [values for _, values in series]
        dx, dy = (b - a for a, b in zip(body[0][1][:2], body[-1][1][:2]))
        length = math.hypot(dx, dy)
        self.across = (-dy / length, dx / length)
        self.approach_south = -8 if span == "north" else south[0][0]
        self.approach_north = self.length + 12
        self.origin = tuple(round(v, 3) for v in self.profile(self.length / 2))
        self.start_y, self.end_y = body[0][1][2], body[-1][1][2]

    def deck_observation(self, row):
        samples = [row["bdom1"], row["alsDom1"]]
        if self.span == "north":
            # Some centerline DSM cells include above-deck objects. Compare
            # both surveys at the center and at 2 m on both sides.
            samples.extend(row["offsetHeights"][offset][source]
                           for offset in ("-2", "2") for source in ("bdom1", "alsDom1"))
        return median(samples)

    def profile(self, station):
        i = min(max(bisect.bisect_right(self.stations, station) - 1, 0), len(self.stations) - 2)
        t = (station - self.stations[i]) / (self.stations[i + 1] - self.stations[i])
        return interpolate(self.centerline[i], self.centerline[i + 1], t)

    def xy(self, station, offset):
        east, north, _ = self.profile(station)
        return east + offset * self.across[0], north + offset * self.across[1]

    def point(self, station, offset, height):
        return tuple(round(p - origin, 5) for p, origin in zip((*self.xy(station, offset), height), self.origin))

    def width_at(self, station):
        if station < 0:
            fraction = (station - self.approach_south) / -self.approach_south
        elif station > self.length:
            fraction = (self.approach_north - station) / (self.approach_north - self.length)
        else:
            fraction = 1
        return 2.0 + (self.width / 2 - 2.0) * fraction

    def deck_height(self, station, offset):
        if 0 <= station <= self.length:
            return self.profile(station)[2]
        south = station < 0
        terminal = self.approach_south if south else self.approach_north
        bank = 0 if south else self.length
        # A small lift accounts for curvature between the terrain samples at the
        # ends of the static connectors while keeping the seam below a step.
        land_y = self.terrain.height(*self.xy(terminal, offset)) + RAMP_END_LIFT
        k = abs((station - terminal) / (bank - terminal))
        return land_y + k * ((self.start_y if south else self.end_y) - land_y)

    def intrados(self, station):
        if self.span == "north":
            # Approximate the girder and facing below the surveyed deck. The
            # two end segments meet the modeled stone abutments near the banks.
            if min(station, self.length - station) <= 0.75:
                return ARCH_FOOT_NHN
            curve = abs(2 * station / self.length - 1)
            return self.profile(station)[2] - 0.86 - 0.38 * curve * curve
        # The nominal arch opening is tied to the measured shoreline intersection.
        t = abs((station - self.length / 2) / self.half_arch)
        if t <= 1:
            return ARCH_SPRING_NHN + (ARCH_CROWN_NHN - ARCH_SPRING_NHN) * math.sqrt(1 - t * t)
        return ARCH_FOOT_NHN


class Mesh:
    def __init__(self):
        self.vertices = []
        self.faces = []
        self.index = {}
        self.material = []

    def add(self, vertices, material=None):
        face = []
        for point in vertices:
            if point not in self.index:
                self.index[point] = len(self.vertices)
                self.vertices.append(point)
            face.append(self.index[point])
        self.faces.append(face)
        if material is not None:
            self.material.append(material)

    def payload(self):
        obj = {"vertices": self.vertices, "faces": self.faces}
        if self.material:
            obj["material"] = self.material
        return obj


def solid(visual, top, bottom, surface, side, collider_offset=0, underside=None):
    """Emit a convex solid bounded by two planes over a triangle or planar quad."""
    def mesh(above, below, target, upper=None, wall=None, lower=None):
        target.add(above, upper)
        target.add(tuple(reversed(below)), wall if lower is None else lower)
        for i in range(len(above)):
            j = (i + 1) % len(above)
            target.add((below[i], below[j], above[j], above[i]), wall)

    mesh(top, bottom, visual, surface, side, underside)
    collider = Mesh()
    adjusted = [(x, y, round(z - collider_offset, 5)) for x, y, z in top]
    mesh(adjusted, bottom, collider)
    return collider.payload()


def slab(axis, stations, visual, road):
    colliders = []
    for a, b in zip(stations, stations[1:]):
        half_a, half_b = axis.width_at(a), axis.width_at(b)
        full = ((a, -half_a), (b, -half_b), (b, half_b), (a, half_a))
        walkway = ((a, -half_a + 0.55), (b, -half_b + 0.55), (b, half_b - 0.55), (a, half_a - 0.55))
        body = 0 <= a and b <= axis.length

        def triangulated(outline):
            return ((outline[0], outline[1], outline[2]), (outline[0], outline[2], outline[3]))

        for piece in triangulated(full):
            top = [axis.point(s, u, axis.deck_height(s, u)) for s, u in piece]
            base = [axis.point(s, u, axis.intrados(s) if body else
                               min(axis.deck_height(s, u) - 0.45, axis.terrain.height(*axis.xy(s, u)) - 0.35))
                    for s, u in piece]
            underside = "metal" if body and axis.span == "north" else None
            colliders.append(solid(visual, top, base, "deck" if body else "grit", "stone", ROAD_GAP, underside))

        # Clip the Roadway edges against the parapet without changing the triangle planes
        # of the ramps. Ramp ends have surveyed terrain heights at the outer edges.
        top = [axis.point(s, u, axis.deck_height(s, u)) for s, u in full]
        for piece in triangulated(walkway):
            near = []
            for s, u in piece:
                left, right = (top[0], top[3]) if s == a else (top[1], top[2])
                half = axis.width_at(s)
                near.append(interpolate(left, right, (u + half) / (2 * half)))
            road.add(near)
    return colliders


def parapets(axis, visual, segments):
    colliders = []
    for sign in (-1, 1):
        inside = sign * (axis.width / 2 - 0.46)
        outside = sign * (axis.width / 2 - 0.04)
        lo, hi = sorted((inside, outside))

        def rail_quad(a, b, lower, upper):
            outline = ((a, lo), (b, lo), (b, hi), (a, hi))
            return [[axis.point(s, u, axis.deck_height(s, u) + level) for s, u in outline]
                    for level in (upper, lower)]

        for a, b in zip(segments, segments[1:]):
            # A continuous barrier collider follows the cap. The stone openings are visual.
            top, bottom = rail_quad(a, b, 0.025, 1.05)
            dummy = Mesh()
            colliders.append(solid(dummy, top, bottom, "rail", "rail"))
            for lo_y, hi_y in ((0.025, 0.23), (0.9, 1.05)):
                solid(visual, *rail_quad(a, b, lo_y, hi_y), "stone", "rail")
            posts = max(1, math.ceil((b - a) / 0.8))
            for i in range(posts):
                midpoint = a + (i + 0.5) * (b - a) / posts
                post_edges = midpoint - 0.095, midpoint + 0.095
                solid(visual, *rail_quad(*post_edges, 0.23, 0.9), "rail", "rail")
    return colliders


def surface_height(mesh, axis, station, offset):
    x, y, _ = axis.point(station, offset, 0)
    for face in mesh.faces:
        a, b, c = (mesh.vertices[index] for index in face)
        bx, by, cx, cy = b[0] - a[0], b[1] - a[1], c[0] - a[0], c[1] - a[1]
        dx, dy = x - a[0], y - a[1]
        determinant = bx * cy - by * cx
        u, v = (dx * cy - dy * cx) / determinant, (bx * dy - by * dx) / determinant
        if u >= -1e-4 and v >= -1e-4 and u + v <= 1.0001:
            return axis.origin[2] + a[2] + u * (b[2] - a[2]) + v * (c[2] - a[2])
    raise ValueError(f"No native Roadway at {station:.2f} m / {offset:.2f} m")


def make_plan(axis, mesh, origin):
    def record(name, kind, station, lateral=0):
        east, north = axis.xy(station, lateral)
        terrain_y = axis.terrain.height(east, north)
        values = {"id": name, "kind": kind, "x": round(east - origin[0], 4), "z": round(north - origin[1], 4)}
        if kind == "deck":
            height = surface_height(mesh, axis, station, lateral)
            clearance = height - terrain_y
            if clearance <= 0.12:
                raise ValueError(f"Expected bridge Roadway above terrain at {name}")
            values.update(y=round(height, 4), tolerance=0.25, minClearance=round(min(0.75, clearance * 0.45), 3))
        elif kind == "water":
            values.update(y=axis.water, tolerance=0.2)
        else:
            values.update(y=round(terrain_y, 4), tolerance=0.5)
        return values

    f = axis.length
    points = [record("south_approach", "approach", axis.approach_south - 1),
              record("north_approach", "approach", axis.approach_north + 2),
              record("south_ramp", "deck", -2.0),
              record("south_deck", "deck", f * 0.16),
              record("center_deck", "deck", f / 2),
              record("center_west", "deck", f / 2, 3.5),
              record("center_east", "deck", f / 2, -3.5),
              record("north_deck", "deck", f * 0.84),
              record("north_ramp", "deck", f + 4),
              record("water_under_arch", "water", f / 2)]
    return {"schema": 1, "world": "berlinfull", "bridge": NAMES[axis.span], "points": points}


def measurements(axis, road):
    gaps = []
    for face in road.faces:
        a, b, c = (road.vertices[index] for index in face)
        for i in range(5):
            for j in range(5 - i):
                u, v = i / 4, j / 4
                point = [axis.origin[k] + a[k] + u * (b[k] - a[k]) + v * (c[k] - a[k]) for k in range(3)]
                gap = point[2] - axis.terrain.height(*point[:2])
                gaps.append(gap)
    if min(gaps) <= 0:
        raise ValueError(f"Roadway intersects the sampled game height raster by {-min(gaps):.3f} m")
    return {"terrainSampleCount": len(gaps), "minimumRoadwayAboveTerrainM": round(min(gaps), 3),
            "maximumRoadwayAboveTerrainM": round(max(gaps), 3)}


def deck_lanes(axis, sections, mesh):
    # Retain exactly the same top surface while distinguishing the central
    # paving from the two granite footways.
    retained = [(face, label) for face, label in zip(mesh.faces, mesh.material) if label != "deck"]
    mesh.faces = [face for face, _ in retained]
    mesh.material = [label for _, label in retained]
    half = axis.width / 2
    for a, b in zip(sections, sections[1:]):
        for left, right, color in ((-half, -3.4, "granite"), (-3.4, 3.4, "sett"), (3.4, half, "granite")):
            outline = ((a, left), (b, left), (b, right), (a, right))
            mesh.add([axis.point(s, u, axis.deck_height(s, u)) for s, u in outline], color)


def design(survey, terrain, water, span="south"):
    if (survey["crs"] != "EPSG:25833" or survey["terrainOriginEN"] != [368000, 5796000]
            or water["world"] != "berlinfull"):
        raise ValueError("Bridge survey, water and terrain must share the BerlinFull frame")
    station = survey["spans"][span]
    axis = Axis(station, terrain, water["stageReference"]["metresNHN"], span)
    if span == "north":
        bridge_sections = [0, 0.7, 2.0, *(axis.length * i / 11 for i in range(1, 11)),
                           axis.length - 2.0, axis.length - 0.7, axis.length]
    else:
        south_arch, north_arch = axis.length / 2 - axis.half_arch, axis.length / 2 + axis.half_arch
        arch = [south_arch + (north_arch - south_arch) * i / 10 for i in range(11)]
        bridge_sections = [0, south_arch - 0.45, *arch, north_arch + 0.45, axis.length]
    stations = [axis.approach_south, -4, 0, *bridge_sections[1:],
                axis.length + 4, axis.length + 8, axis.approach_north]
    visual, road = Mesh(), Mesh()
    colliders = slab(axis, stations, visual, road)
    colliders += parapets(axis, visual, bridge_sections)
    if span == "north":
        deck_lanes(axis, bridge_sections, visual)
    surfaces = measurements(axis, road)
    plan = make_plan(axis, road, survey["terrainOriginEN"])
    metadata = {
        "world": "berlinfull", "name": NAMES[span], "crs": survey["crs"], "verticalDatum": survey["officialVerticalDatum"],
        "bbox": [368000, 5796000, 417152, 5845152], "terrainBuilderOrigin": [200000, 0],
        "officialSibId": station["officialSibId"], "officialDimensionsM": station["officialDimensionsM"],
        "osmDeckLengthM": axis.length, "approachRampLengthsM": [-axis.approach_south, 12],
        "approachRampEndLiftM": RAMP_END_LIFT,
        "officialStructure": station["officialStructure"],
        "modelUnderside": "Artist interpretation of girder" if span == "north" else "Artist interpretation of arch intrados",
        "modelWaterClearanceIsUnverified": True, "primarySources": survey["primarySources"], **surfaces,
    }
    if span == "south":
        metadata["modeledArchOpeningM"] = axis.half_arch * 2
    geometry = {"name": NAMES[span], "originUtm": list(axis.origin),
                "visual": visual.payload(), "roadway": road.payload(), "colliders": colliders}
    return geometry, metadata, plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("survey", "terrain", "water", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--span", choices=tuple(NAMES), default="south")
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.out.exists():
        parser.error("--out must be a new directory")
    gdal.UseExceptions()
    try:
        survey = json.loads(args.survey.read_text(encoding="utf-8"))
        water = json.loads(args.water.read_text(encoding="utf-8"))
        results = design(survey, Terrain(args.terrain), water, args.span)
        with tempfile.TemporaryDirectory(dir=args.out.parent) as temp:
            path = Path(temp) / "design"
            path.mkdir()
            for name, result in zip(("geometry", "design", "ProbePlan"), results):
                (path / (name + ".json")).write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                                                     encoding="utf-8")
            path.rename(args.out)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Could not fit the Monbijou bridge: {error}\n")
    print(json.dumps(results[1], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
