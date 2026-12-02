#!/usr/bin/env python3
"""Extract OSM grade-separated connections that need native Berlin geometry."""

import argparse
from collections import Counter
import json
from pathlib import Path

import osmium
from pyproj import Transformer
from shapely.geometry import LineString, box

from build_coverage import UNWALKABLE, accessible, grade_separated, sha256


class Connections(osmium.SimpleHandler):
    def __init__(self, report):
        super().__init__()
        self.bbox = report["bbox"]
        self.bounds = box(*self.bbox)
        self.project = Transformer.from_crs("EPSG:4326", report["crs"], always_xy=True).transform
        self.wanted = {
            int(row["route"]["osmWayId"]): row["route"]["osmWalkingComponent"] for row in report["neighborhoods"]
        }
        self.starts = {}
        self.parents = {}
        self.structures = []

    def root(self, node):
        parent = self.parents.setdefault(node, node)
        while parent != node:
            self.parents[node] = self.parents[parent]
            node, parent = parent, self.parents[parent]
        return node

    def way(self, way):
        highway = way.tags.get("highway")
        if not highway or highway in UNWALKABLE or len(way.nodes) < 2 or not accessible(way.tags):
            return
        start, end = way.nodes[0].ref, way.nodes[-1].ref
        if not grade_separated(way.tags):
            a = self.root(start)
            for node in way.nodes:
                b = self.root(node.ref)
                if a != b:
                    self.parents[max(a, b)] = min(a, b)
                    a = min(a, b)
            if way.id in self.wanted:
                self.starts[way.id] = start
            return
        if not all(node.location.valid() for node in way.nodes):
            return
        lons, lats = zip(*[(node.lon, node.lat) for node in way.nodes])
        points = list(zip(*self.project(lons, lats)))
        line = LineString(points)
        if line.length < 1 or not self.bounds.covers(line):
            return
        kind = next((name for name in ("bridge", "tunnel", "ford", "covered")
                     if way.tags.get(name) not in (None, "", "no", "0")), "other_level")
        west, south = self.bbox[:2]
        self.structures.append((start, end, {
            "osmWayId": str(way.id), "name": way.tags.get("name", ""), "kind": kind, "highway": highway,
            "lengthMeters": round(line.length, 2),
            "dayzPoints": [[round(x - west, 3), round(z - south, 3)] for x, z in points],
            "status": "source_connection_requires_native_construction_and_verification",
        }))


def build(report, path):
    graph = Connections(report)
    graph.apply_file(path, locations=True, idx="flex_mem")
    if set(graph.starts) != set(graph.wanted):
        raise ValueError(f"OpenStreetMap snapshot lost route candidates {sorted(set(graph.wanted) - graph.starts)}")
    counts = Counter(str(graph.root(node)) for node in graph.starts.values())
    if any(str(graph.root(node)) != graph.wanted[way] for way, node in graph.starts.items()):
        raise ValueError("The route components no longer correspond to the same OSM snapshot and access filters")
    edges = []
    for start, end, details in graph.structures:
        # A structure must have an existing same-grade approach at both endpoints.
        if start not in graph.parents or end not in graph.parents:
            continue
        a, b = str(graph.root(start)), str(graph.root(end))
        if a != b:
            details["sourceWalkingComponents"] = sorted((a, b))
            details["neighborCandidatesAtEndpoints"] = counts[a] + counts[b]
            edges.append(details)
    if not edges:
        raise ValueError("No OpenStreetMap structures connect distinct walking components")
    edges.sort(key=lambda edge: (-edge["neighborCandidatesAtEndpoints"], edge["kind"] != "bridge",
                                 edge["lengthMeters"], int(edge["osmWayId"])))
    return {
        "format": "berlinfull-source-structure-links-1", "world": report["world"], "crs": report["crs"],
        "bbox": report["bbox"], "osmSource": report["osmSource"], "osmSha256": report["osmSha256"],
        "attribution": report["osmAttribution"], "license": report["osmLicense"],
        "structures": edges, "structureCounts": dict(Counter(edge["kind"] for edge in edges)),
        "sourceWalkingComponentsOfCandidateNeighborhoods": dict(counts),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("coverage", "osm", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    report = json.loads(args.coverage.read_text(encoding="utf-8"))
    if sha256(args.osm) != report["osmSha256"]:
        raise ValueError("Connection source must match the exact OpenStreetMap coverage snapshot")
    result = build(report, args.osm)
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(f"Identified {len(result['structures'])} source-only links between walking components")


if __name__ == "__main__":
    main()
