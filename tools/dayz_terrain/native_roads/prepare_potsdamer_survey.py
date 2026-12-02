#!/usr/bin/env python3
"""Reproduce the surveyed planform and deck surface for the Potsdamer Brücke."""

import argparse
import hashlib
import io
import json
import math
import statistics
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from shapely import constrained_delaunay_triangles, union_all
from shapely.geometry import LineString, Point, Polygon, shape
from shapely.geometry.polygon import orient
from shapely.ops import split


WORLD_EAST, WORLD_NORTH = 368000, 5796000
BRIDGE_ID = "DEBE01YYK0002PDv"
AXIS_IDS = ("3446063A1", "3446063A2")
NAME = "berlin_potsdamer_survey"
BBOX = "389190,5818470,389355,5818650,EPSG:25833"
DOM_URL = "https://gdi.berlin.de/data/bdom/atom/388_5818.zip"
BRIDGE_LIST = ("https://www.berlin.de/sen/uvk/_assets/verkehr/infrastruktur/"
               "brueckenbau/masterplan-bruecken-berlin/mpb_anhang_1_brueckenliste_bestand.pdf"
               "?ts=1779280609#page=15")
TRUE_DOP = "https://gdi.berlin.de/services/wms/truedop_2025_sommer"
LICENSE = "https://www.govdata.de/dl-de/zero-2-0"


def read_public(url, limit):
    with urllib.request.urlopen(url, timeout=30) as response:
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError(f"Unexpected size from {url}")
    return body


def fetch_features(service, layer):
    query = urllib.parse.urlencode({
        "service": "WFS", "version": "2.0.0", "request": "GetFeature",
        "typeNames": f"{service}:{layer}", "srsName": "EPSG:25833",
        "outputFormat": "application/json", "bbox": BBOX,
    })
    url = f"https://gdi.berlin.de/services/wfs/{service}?{query}"
    raw = read_public(url, 6_000_000)
    return json.loads(raw)["features"], {"url": url, "sha256": hashlib.sha256(raw).hexdigest()}


def dom_samples(raw, footprint):
    xmin, ymin, xmax, ymax = footprint.bounds
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        members = [name for name in archive.namelist() if name.endswith(".xyz")]
        if len(members) != 1:
            raise ValueError("Expected one official metre-grid XYZ file")
        samples = []
        with archive.open(members[0]) as xyz:
            for row in xyz:
                parts = row.split()
                if len(parts) != 3 or not parts[0][:1].isdigit():
                    continue
                x = float(parts[0])
                if xmin <= x <= xmax:
                    z = float(parts[1])
                    if ymin <= z <= ymax and footprint.covers(Point(x, z)):
                        samples.append([x, z, float(parts[2])])
    return members[0], sorted(samples)


def capture():
    surfaces, surface_source = fetch_features("alkis", "bauwerkeflaechen")
    named = [entry for entry in surfaces if entry["properties"]["uuid"] == BRIDGE_ID]
    if len(named) != 1 or named[0]["properties"]["bwf"] != "1800":
        raise ValueError("Official Potsdamer footprint identity differs")
    outline = shape(named[0]["geometry"])
    if not outline.is_valid or outline.geom_type != "MultiPolygon" or len(outline.geoms) != 1:
        raise ValueError("Expected one valid contiguous Potsdamer bridge footprint")
    polygon = orient(outline.geoms[0], sign=1)
    lines, line_source = fetch_features("alkis", "bauwerkelinien")
    abutments = []
    boundary_zone = polygon.boundary.buffer(0.002)
    for entry in lines:
        if entry["properties"]["bwf"] == "1845" and boundary_zone.covers(shape(entry["geometry"])):
            abutments.append({"uuid": entry["properties"]["uuid"], "geometry": entry["geometry"]})
    corridors, corridor_source = fetch_features("detailnetz", "b_bauwerke")
    axes = {}
    for entry in corridors:
        key = entry["properties"]["sib_bauwerksnummer"]
        if key in AXIS_IDS:
            if key in axes:
                raise ValueError(f"Duplicate official route axis {key}")
            axes[key] = entry["geometry"]
    raw_dom = read_public(DOM_URL, 24_000_000)
    member, samples = dom_samples(raw_dom, polygon)
    return {
        "schema": 1, "crs": "EPSG:25833", "verticalDatum": "DHHN2016 metres NHN",
        "license": LICENSE, "officialBridgeId": BRIDGE_ID, "footprint": list(polygon.exterior.coords),
        "abutments": sorted(abutments, key=lambda a: a["uuid"]), "axes": axes,
        "domSamples": samples,
        "sources": {
            "footprint": surface_source, "abutmentLines": line_source, "corridors": corridor_source,
            "deckElevation": {"url": DOM_URL, "sha256": hashlib.sha256(raw_dom).hexdigest(), "member": member},
            "inventory": BRIDGE_LIST, "orthophoto": TRUE_DOP,
        },
        "inventory": {"bridgeId": "3446063", "year": 1967, "superstructures": 2,
                      "eachLengthMetres": 30.2, "eachWidthMetres": 18.0},
    }


def triangles(polygon):
    for tri in constrained_delaunay_triangles(polygon).geoms:
        yield list(orient(tri, sign=1).exterior.coords)[:3]


def polygons(geometry):
    if geometry.geom_type == "Polygon":
        return [geometry] if not geometry.is_empty else []
    return [part for part in getattr(geometry, "geoms", ()) if part.geom_type == "Polygon"]


def triangle_height(points, heights, x, z):
    (ax, az), (bx, bz), (cx, cz) = points
    cross = (bx - ax) * (cz - az) - (bz - az) * (cx - ax)
    b = ((x - ax) * (cz - az) - (z - az) * (cx - ax)) / cross
    c = ((bx - ax) * (z - az) - (bz - az) * (x - ax)) / cross
    return heights[0] * (1 - b - c) + heights[1] * b + heights[2] * c


def solid(xz, top, bottom):
    points = [[x, z, top(x, z)] for x, z in xz]
    points += [[x, z, bottom(x, z)] for x, z in xz]
    faces = [[0, 1, 2], [5, 4, 3], [3, 4, 1, 0], [4, 5, 2, 1], [5, 3, 0, 2]]
    return {"vertices": points, "faces": faces}


def add_mesh(mesh, points, faces, material=None):
    offset = len(mesh["vertices"])
    mesh["vertices"].extend(points)
    mesh["faces"].extend([[i + offset for i in face] for face in faces])
    if material:
        mesh["material"].extend([material] * len(faces))


def partition(footprint, axes):
    # Keep both official carriageway corridors distinct. Their exact structural joint is unknown.
    first, second = [list(axis.coords) for axis in axes]
    starts = [(a + b) / 2 for a, b in zip(first[0], second[0])]
    ends = [(a + b) / 2 for a, b in zip(first[-1], second[-1])]
    axis = [b - a for a, b in zip(starts, ends)]
    length = math.hypot(*axis)
    unit = [v / length for v in axis]
    mid = [(a + b) / 2 for a, b in zip(starts, ends)]
    divider = LineString([[c - 100 * v for c, v in zip(mid, unit)],
                          [c + 100 * v for c, v in zip(mid, unit)]])
    halves = list(split(footprint, divider).geoms)
    if len(halves) != 2 or any(half.area < 100 for half in halves):
        raise ValueError("Both original carriageways must cross distinct deck zones")
    strips = halves
    for axis_line in axes:
        # A continuous measured roadway center needs shared vertices at each station.
        strips = [piece for strip in strips for piece in split(strip, axis_line).geoms]
    for station in range(-18, 19, 6):
        x, z = (p + station * d for p, d in zip(mid, unit))
        ux, uz = unit
        cutting_line = LineString([(x + 100 * uz, z - 100 * ux), (x - 100 * uz, z + 100 * ux)])
        strips = [piece for strip in strips for piece in split(strip, cutting_line).geoms]
    return halves, strips


def build(survey):
    if survey["schema"] != 1 or survey["officialBridgeId"] != BRIDGE_ID or set(survey["axes"]) != set(AXIS_IDS):
        raise ValueError("This generator requires the two official Potsdamer carriageways")
    footprint = orient(Polygon(survey["footprint"]), sign=1)
    if len(footprint.exterior.coords) != 33 or not footprint.is_valid or abs(footprint.area - 1150.860) > 0.02:
        raise ValueError("Official outline changed; review its source dimensions before building")
    x0, z0 = footprint.centroid.coords[0]
    samples = [(x, z, y) for x, z, y in survey["domSamples"]
               if 36.95 <= y <= 37.60 and footprint.boundary.distance(Point(x, z)) > 1.1]
    if len(samples) < 800:
        raise ValueError("Insufficient plausible measured surface points")
    y0 = round(statistics.median(y for x, z, y in samples), 3)

    def relative_y(x, z):
        nearest = sorted(samples, key=lambda p: (p[0] - x)**2 + (p[1] - z)**2)[:9]
        return round(statistics.median(y for _, _, y in nearest) - y0, 4)

    def local(points):
        return [[round(x - x0, 5), round(z - z0, 5), y] for x, z, y in points]

    def payload(body):
        return {"vertices": local(body["vertices"]), "faces": body["faces"]}

    axes = []
    for key in AXIS_IDS:
        axis = shape(survey["axes"][key]).geoms[0]
        axes.append(LineString(sorted(axis.coords, key=lambda point: point[1])))
    halves, strips = partition(footprint, axes)
    deck_triangles = [tri for strip in strips for tri in triangles(strip)]
    facets = [(Polygon(t), t, [relative_y(x, z) for x, z in t]) for t in deck_triangles]
    covered = union_all([polygon for polygon, _, _ in facets])
    if covered.symmetric_difference(footprint).area > 0.0001:
        raise ValueError("Triangulated roadway changes the measured footprint")
    abutments = union_all([shape(record["geometry"]) for record in survey["abutments"]])
    if len(survey["abutments"]) < 20 or abutments.length < 60:
        raise ValueError("Incomplete official abutment linework")

    visual = {"vertices": [], "faces": [], "material": []}
    roadway = {"vertices": [], "faces": []}
    colliders = []

    def add_solid(part, top, bottom, kind, collision_clearance=0):
        body = payload(solid(part, top, bottom))
        add_mesh(visual, body["vertices"], body["faces"], material=kind)
        colliders.append(payload(solid(part, lambda x, z: top(x, z) - collision_clearance, bottom)))

    for triangle in deck_triangles:
        add_solid(triangle, relative_y, lambda x, z: relative_y(x, z) - 0.80, "deck", 0.07)
        points = local([(x, z, relative_y(x, z)) for x, z in triangle])
        add_mesh(roadway, points, [[0, 1, 2]])

    # The visible width and curve of each abutment follows the survey. Depth is a model assumption.
    support = footprint.intersection(abutments.buffer(1.25, cap_style="flat"))
    for part in polygons(support):
        for triangle in triangles(part.simplify(0.015, preserve_topology=True)):
            if Polygon(triangle).area >= 0.001:
                add_solid(triangle, lambda x, z: relative_y(x, z) - 0.78,
                          lambda x, z: relative_y(x, z) - 3.20, "stone")

    # The outside deck edges determine rail alignment. The exact railing section needs drawings.
    side_edges = []
    ring = list(footprint.exterior.coords)
    for a, b in zip(ring, ring[1:]):
        edge = LineString([a, b])
        if not abutments.buffer(0.003).covers(edge):
            side_edges.append(edge.buffer(0.17, cap_style="flat", single_sided=True))
    guard = union_all(side_edges).intersection(footprint)
    for polygon, vertices, heights in facets:
        # Clip each panel to its deck facet before giving it the same measured slope.
        # This leaves the Roadway face clear even where the grade changes.
        for part in polygons(guard.intersection(polygon)):
            for triangle in triangles(part):
                if Polygon(triangle).area >= 0.001:
                    add_solid(triangle, lambda x, z: triangle_height(vertices, heights, x, z) + 1.10,
                              lambda x, z: triangle_height(vertices, heights, x, z) + 0.03, "rail")
    origin = [x0, z0, y0]
    geometry = {"name": NAME, "originUtm": origin, "visual": visual,
                "roadway": roadway, "colliders": colliders}

    def deck_point(x, z):
        point = Point(x, z)
        for polygon, vertices, heights in facets:
            if polygon.distance(point) <= 0.00001:
                return [round(x - WORLD_EAST, 3),
                        round(y0 + triangle_height(vertices, heights, x, z), 3),
                        round(z - WORLD_NORTH, 3)]
        raise ValueError(f"No deck facet at survey check {x}, {z}")

    points = {}
    for key, axis in zip(AXIS_IDS, axes):
        deck_line = footprint.intersection(axis)
        if deck_line.geom_type != "LineString" or not 27 < deck_line.length < 32:
            raise ValueError(f"{key} does not cross the measured deck")
        control = []
        for fraction in (0.10, 0.25, 0.50, 0.75, 0.90):
            x, z = deck_line.interpolate(fraction, normalized=True).coords[0]
            point = deck_point(x, z)
            if abs(point[1] - (y0 + relative_y(x, z))) > 0.08:
                raise ValueError(f"{key} deck grade departs from its measured surface")
            control.append(point)
        points[key] = {"spanMetres": round(deck_line.length, 3), "dayzProbes": control}
    east, north = axes[0].centroid.coords[0]
    (ax, az), (bx, bz) = axes[0].coords
    length = axes[0].length
    ux, uz = (bx - ax) / length, (bz - az) / length
    crossing_probes = []
    for station in (-8, 0, 8):
        x, z = east + station * ux, north + station * uz
        across = LineString([(x - 60 * uz, z + 60 * ux), (x + 60 * uz, z - 60 * ux)])
        section = footprint.intersection(across)
        if section.geom_type == "LineString" and section.length >= 30:
            west = section.interpolate(1).coords[0]
            east_edge = section.interpolate(section.length - 1).coords[0]
            crossing_probes.append({"stationMetres": station, "widthMetres": round(section.length, 3),
                                    "west": deck_point(*west), "east": deck_point(*east_edge)})
    if len(crossing_probes) != 3:
        raise ValueError("Measured deck lacks full-width traversal controls")
    profile = {
        "world": "berlinfull", "bridge": NAME, "footprintUuid": BRIDGE_ID,
        "dayzOrigin": [x0 - WORLD_EAST, y0, z0 - WORLD_NORTH],
        "footprintAreaM2": round(footprint.area, 3), "footprintVertices": len(ring) - 1,
        "footprintErrorM2": round(covered.symmetric_difference(footprint).area, 8),
        "abutmentLineM": round(abutments.length, 3), "usefulElevationSamples": len(samples),
        "deckTriangles": len(deck_triangles), "collisionComponents": len(colliders),
        "deckZoneAreasM2": sorted(round(part.area, 3) for part in halves), "carriageways": points,
        "fullWidthProbes": crossing_probes,
        "estimatedGeometry": ["deck soffit", "abutment depth", "railing section",
                              "structural joint between the two official carriageways"],
    }
    return geometry, profile


def write_json(path, data):
    with Path(path).open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        file.write("\n")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("capture").add_argument("survey", type=Path)
    run = commands.add_parser("build")
    run.add_argument("survey", type=Path)
    run.add_argument("output", type=Path)
    args = cli.parse_args()
    if args.command == "capture":
        write_json(args.survey, capture())
        return
    geometry, profile = build(json.loads(args.survey.read_text()))
    profile["surveySha256"] = hashlib.sha256(args.survey.read_bytes()).hexdigest()
    args.output.mkdir()
    write_json(args.output / "bridge-geometry.json", geometry)
    write_json(args.output / "survey-profile.json", profile)
    write_json(args.output / "bridge-runtime-placements.json", {"Objects": [
        {"name": rf"riffy\berlinfull\models\bridge\{NAME}.p3d",
         "pos": profile["dayzOrigin"], "ypr": [0, 0, 0], "scale": 1},
    ]})
    print(f"{profile['deckTriangles']} roadway faces, {profile['collisionComponents']} solids; "
          f"plan error {profile['footprintErrorM2']} square metres")


if __name__ == "__main__":
    main()
