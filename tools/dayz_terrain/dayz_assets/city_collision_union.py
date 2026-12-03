"""Exact shared-edge convex unions for surveyed exterior collision prisms."""

from collections import defaultdict
from decimal import Decimal
import heapq
import struct

from shapely.geometry import Polygon
from shapely.ops import unary_union


def check(condition, message):
    if not condition:
        raise ValueError(message)


def f32(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


def lattice(point, native=False):
    if native:
        values = [f32(value).as_integer_ratio() for value in point]
        check(all((1 << 40) % denominator == 0 for _, denominator in values),
              "A coordinate is outside the native dyadic precision bound")
        return tuple(numerator * ((1 << 40) // denominator) for numerator, denominator in values)
    values = [Decimal(str(value)) * 10000 for value in point]
    check(all(value == int(value) for value in values), "Expected four-place surveyed coordinates")
    return tuple(map(int, values))


def turn(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def cyclic(ring):
    return zip(ring, ring[1:] + ring[:1])


def convex_ring(ring, coordinates):
    return all(turn(coordinates[a], coordinates[b], coordinates[c]) >= 0
               for a, b in cyclic(ring) for c in ring)


def join(left, right, decimal, native):
    a, b = set(cyclic(left)), set(cyclic(right))
    seam = a.intersection((q, p) for p, q in b)
    if not seam:
        return None
    boundary = (a - seam) | (b - {(q, p) for p, q in seam})
    successor = dict(boundary)
    if len(successor) != len(boundary) or len(set(successor.values())) != len(boundary):
        return None
    start = min(successor)
    ring = [start]
    for _ in range(len(successor) - 1):
        next_point = successor[ring[-1]]
        if next_point == start:
            return None
        ring.append(next_point)
    if successor[ring[-1]] != start:
        return None
    strict = []
    for a, b, c in zip(ring[-1:] + ring[:-1], ring, ring[1:] + ring[:1], strict=True):
        d, n = turn(decimal[a], decimal[b], decimal[c]), turn(native[a], native[b], native[c])
        if min(d, n) < 0 or (d == 0) != (n == 0):
            return None
        if d > 0:
            strict.append(b)
    if (3 <= len(strict) <= 64 and len(set(strict)) == len(strict)
            and convex_ring(strict, decimal) and convex_ring(strict, native)):
        return tuple(ring), tuple(strict)
    return None


def coalesce(outlines):
    """Merge shared-edge convex neighbors exactly in both source and encoded coordinates."""
    points = sorted({tuple(vertex) for ring in outlines for vertex in ring})
    ids = {point: index for index, point in enumerate(points)}
    decimal = [lattice(point) for point in points]
    native = [lattice(point, native=True) for point in points]
    owners = defaultdict(set)
    shapes = {}
    for i, original in enumerate(outlines):
        ring = tuple(ids[tuple(point)] for point in original)
        check(len(ring) == 3, "This recovery starts with surveyed triangular prisms")
        if turn(*(decimal[j] for j in ring)) < 0:
            ring = ring[0], ring[2], ring[1]
        check(turn(*(decimal[j] for j in ring)) > 0 and turn(*(native[j] for j in ring)) > 0,
              "Collapsed or ambiguous collision prism needs a different recovery")
        shapes[i] = ring, ring, 1
        for edge in cyclic(ring):
            owners[tuple(sorted(edge))].add(i)
    check(all(len(group) <= 2 for group in owners.values()), "Collision has a non-manifold shared edge")
    queue = []

    def consider(i, j):
        left, right = shapes[i], shapes[j]
        merged = join(left[0], right[0], decimal, native)
        if merged:
            ring, strict = merged
            heapq.heappush(queue, (-(left[2] + right[2]), len(strict), i, j, ring, strict))

    for group in owners.values():
        if len(group) == 2:
            consider(*sorted(group))
    next_id = len(shapes)
    while queue:
        _, _, i, j, ring, strict = heapq.heappop(queue)
        if i not in shapes or j not in shapes:
            continue
        left, right = shapes.pop(i), shapes.pop(j)
        for key, shape in ((i, left), (j, right)):
            for edge in cyclic(shape[0]):
                owners[tuple(sorted(edge))].remove(key)
        shapes[next_id] = ring, strict, left[2] + right[2]
        neighbors = set()
        for edge in cyclic(ring):
            group = owners[tuple(sorted(edge))]
            neighbors.update(group)
            group.add(next_id)
        for neighbor in sorted(neighbors):
            consider(neighbor, next_id)
        next_id += 1
    return [[list(points[i]) for i in strict] for _, strict, _ in shapes.values()]


def collision_area(outlines, native=False):
    return unary_union([Polygon([tuple(map(f32, p)) for p in ring] if native else ring)
                        for ring in outlines])


def weights(outlines):
    return sum(6 * len(outline) - 4 for outline in outlines)


def selection_bytes(outlines):
    return len(outlines) * weights(outlines)
