#!/usr/bin/env python3
"""Find a connected Berlin route using shared original OpenStreetMap nodes."""

import argparse
from collections import defaultdict
from dataclasses import dataclass
import heapq
import json
import math
from pathlib import Path

import osmium
from pyproj import Transformer

from build_routes import WORLD, digest, read, route


MOTOR_ROADS = {
    "motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
    "living_street", "service", "track", "road", "motorway_link", "trunk_link", "primary_link",
    "secondary_link", "tertiary_link",
}
FOOT_PATHS = (MOTOR_ROADS - {"motorway", "trunk", "motorway_link", "trunk_link"}) | {
    "pedestrian", "footway", "path", "steps", "cycleway", "bridleway", "corridor",
}
NO_FOOT = {
    "motorway", "trunk", "motorway_link", "trunk_link", "construction", "proposed", "raceway",
    "busway", "platform",
}
RESTRICTED = {"no", "private", "customers", "permit", "agricultural", "forestry", "delivery"}
NEGATIVE = {"", "no", "0", "false"}
SEPARATIONS = ("bridge", "tunnel", "ford", "covered")
STRUCTURE_COST = {"bridge": 2.0, "tunnel": 7.0, "ford": 8.0, "covered": 3.0, "other_level": 5.0}
MITTE = (23629.0, 24432.0)
MAX_SNAP = 100


def allowed(tags, mode):
    highway = tags.get("highway")
    if not highway or tags.get("area") == "yes":
        return False
    if mode == "drive":
        if highway not in MOTOR_ROADS:
            return False
        access = next((tags.get(key) for key in ("motorcar", "motor_vehicle", "vehicle", "access")
                       if tags.get(key)), "")
    else:
        if highway in NO_FOOT or highway not in FOOT_PATHS:
            return False
        access = tags.get("foot", tags.get("access", ""))
    return access not in RESTRICTED


def direction(tags, mode):
    if mode == "walk":
        return 0
    value = tags.get("oneway")
    if value == "-1":
        return -1
    if value in ("yes", "1", "true") or value is None and (
        tags.get("junction") == "roundabout" or tags.get("highway") == "motorway"
    ):
        return 1
    return 0


def structure_kind(tags):
    for reason in SEPARATIONS:
        if tags.get(reason, "") not in NEGATIVE:
            return reason
    return "surface" if tags.get("layer", "0") in ("0", "+0", "-0") else "other_level"


@dataclass(frozen=True)
class Way:
    id: str
    name: str
    highway: str
    surface: str
    kind: str


class Network(osmium.SimpleHandler):
    def __init__(self, coverage, start, end, mode, margin=4000):
        super().__init__()
        self.mode = mode
        self.west, self.south = coverage["bbox"][:2]
        self.bounds = (
            min(start[0], end[0]) - margin, min(start[1], end[1]) - margin,
            max(start[0], end[0]) + margin, max(start[1], end[1]) + margin,
        )
        self.project = Transformer.from_crs("EPSG:4326", coverage["crs"], always_xy=True).transform
        reverse = Transformer.from_crs(coverage["crs"], "EPSG:4326", always_xy=True).transform
        west, south, east, north = self.bounds
        corners = [reverse(x + self.west, z + self.south) for x in (west, east) for z in (south, north)]
        lon, lat = zip(*corners)
        self.geographic = (min(lon), min(lat), max(lon), max(lat))
        self.nodes = {}
        self.edges = defaultdict(list)

    def coordinates(self, node):
        if node.ref in self.nodes:
            return self.nodes[node.ref]
        if not node.location.valid():
            return None
        left, bottom, right, top = self.geographic
        if not (left <= node.lon <= right and bottom <= node.lat <= top):
            return None
        east, north = self.project(node.lon, node.lat)
        x, z = east - self.west, north - self.south
        left, bottom, right, top = self.bounds
        if not (left <= x <= right and bottom <= z <= top):
            return None
        point = (round(x, 3), round(z, 3))
        self.nodes[node.ref] = point
        return point

    def way(self, way):
        if not allowed(way.tags, self.mode) or len(way.nodes) < 2:
            return
        transit = direction(way.tags, self.mode)
        metadata = Way(str(way.id), way.tags.get("name", ""), way.tags["highway"],
                       way.tags.get("surface", ""), structure_kind(way.tags))
        previous = None
        for node in way.nodes:
            point = self.coordinates(node)
            if previous is not None and point is not None:
                node_id, position = previous
                distance = math.dist(position, point)
                if distance > 0:
                    cost = distance * STRUCTURE_COST.get(metadata.kind, 1.0)
                    if transit >= 0:
                        self.edges[node_id].append((node.ref, cost, metadata))
                    if transit <= 0:
                        self.edges[node.ref].append((node_id, cost, metadata))
            previous = (node.ref, point) if point is not None else None


def nearest(nodes, point, allowed_nodes):
    candidates = ((math.dist(nodes[node], point), node) for node in allowed_nodes)
    return {node: distance for distance, node in heapq.nsmallest(10, candidates) if distance <= MAX_SNAP}


def shortest_path(edges, starts, targets):
    distance = {node: offset * 8 for node, offset in starts.items()}
    queue = [(estimate, node) for node, estimate in distance.items()]
    heapq.heapify(queue)
    predecessors = {}
    best_cost, best = math.inf, None
    while queue:
        current_cost, node = heapq.heappop(queue)
        if current_cost > distance[node]:
            continue
        if current_cost >= best_cost:
            break
        if node in targets and current_cost + 8 * targets[node] < best_cost:
            best_cost, best = current_cost + 8 * targets[node], node
        for neighbor, cost, way in edges.get(node, ()):
            estimate = current_cost + cost
            if estimate < distance.get(neighbor, math.inf):
                predecessors[neighbor] = (node, way)
                distance[neighbor] = estimate
                heapq.heappush(queue, (estimate, neighbor))
    if best is None:
        raise ValueError("No accessible connected source route between the two road approaches")
    nodes, ways = [best], []
    while nodes[-1] in predecessors:
        node, way = predecessors[nodes[-1]]
        nodes.append(node)
        ways.append(way)
    return nodes[::-1], ways[::-1]


def spans(ways):
    sections = []
    for index, way in enumerate(ways):
        if sections and sections[-1]["osmWayId"] == way.id:
            sections[-1]["endIndex"] = index + 1
        else:
            sections.append({
                "startIndex": index, "endIndex": index + 1, "reason": way.kind,
                "osmWayId": way.id, "label": way.name, "highway": way.highway, "surface": way.surface,
            })
    return sections


def build(coverage, shore, osm, mode):
    anchor = next(row["position"] for row in shore["probes"] if row["id"] == "grosser_road")
    source = Network(coverage, anchor, MITTE, mode)
    source.apply_file(osm, locations=True, idx="flex_mem")
    incoming = {neighbor for outgoing in source.edges.values() for neighbor, _, _ in outgoing}
    starts = nearest(source.nodes, anchor, source.edges)
    targets = nearest(source.nodes, MITTE, incoming)
    if not starts or not targets:
        raise ValueError("No source road node is within 100 m of the requested Wannsee or Mitte approach")
    nodes, ways = shortest_path(source.edges, starts, targets)
    points = [list(source.nodes[node]) for node in nodes]
    sections = spans(ways)
    result = route(
        f"wannsee_mitte_{mode}", "Großer Wannsee – Hackescher Markt", mode, points, "source_only",
        "osm_nodes_connected_native_roadways_unverified",
        sourceNodeIds=nodes, nativeCityRouteTestRequired=True,
        startAnchorDayz=anchor, endAnchorDayz=list(MITTE),
        startSnapMeters=round(starts[nodes[0]], 2), endSnapMeters=round(targets[nodes[-1]], 2),
        roadSpans=sections, criticalCrossings=[section for section in sections if section["reason"] != "surface"],
        junctionIndices=[i for i, node in enumerate(nodes)
                         if len({neighbor for neighbor, _, _ in source.edges[node]}) >= 3],
    )
    return {"world": WORLD, "osmSha256": coverage["osmSha256"], "route": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("coverage", "shore", "osm", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--mode", choices=("drive", "walk"), default="drive")
    args = parser.parse_args()
    try:
        coverage = read(args.coverage)
        shore = read(args.shore)
        if coverage["world"] != WORLD or shore["world"] != WORLD or digest(args.osm) != coverage["osmSha256"]:
            raise ValueError("Source route inputs contradict the Berlin OpenStreetMap snapshot")
        result = build(coverage, shore, args.osm, args.mode)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as file:
            json.dump(result, file, ensure_ascii=False, indent=2)
            file.write("\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Connected Berlin route failed: {error}\n")
    plan = result["route"]
    print(f"{plan['mode']} source route: {plan['lengthMeters']:.0f} m, "
          f"{len(plan['dayzPoints'])} source nodes, {len(plan['criticalCrossings'])} grade-separated spans.")


if __name__ == "__main__":
    main()
