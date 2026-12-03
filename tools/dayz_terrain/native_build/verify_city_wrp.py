#!/usr/bin/env python3
"""Verify an editable Berlin WRP that replaces stock proxies with a LoD2 tile."""

import argparse
from collections import Counter
from hashlib import file_digest, sha256
import json
import math
from mmap import ACCESS_READ, mmap
from pathlib import Path
import struct

OLD_STOCK = {
    "house_1w03.p3d", "houseblock_2f1.p3d", "houseblock_3f1.p3d", "workshop3.p3d",
    "t_betulapendula_2f.p3d", "t_pinussylvestris_2f.p3d",
}
ORIGIN = (368000., 5796000.)
IDENTITY = (1., 0., 0., 0., 1., 0., 0., 0., 1.)
OBJECT = struct.Struct("<12fIII")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def canonical(path):
    value = path.lower().replace("\\", "/")
    require(all(p not in ("", ".", "..") for p in value.split("/")), f"Invalid WRP model path {path}")
    return value


def prefix_end(data):
    head = struct.unpack_from("<4s4If", data)
    require(head == (b"1WZD", 1024, 1024, 4096, 4096, 48.), "Expected editable Berlin 1WZD")
    cursor = 24 + 4 * head[3] * head[4] + 2 * 1024 * 1024
    amount, first = struct.unpack_from("<II", data, cursor)
    require(1 < amount <= 65536 and first == 0, "Invalid 1WZD material table")
    cursor += 8
    for _ in range(amount - 1):
        size = struct.unpack_from("<I", data, cursor)[0]
        require(0 < size < 1024 and struct.unpack_from("<I", data, cursor + 4 + size)[0] == 0,
                "Invalid 1WZD material entry")
        cursor += size + 8
    return cursor


def objects(data, cursor):
    while True:
        length = struct.unpack_from("<I", data, cursor + 52)[0]
        if length == 0:
            require(cursor + 56 == len(data), "Invalid 1WZD terminator extent")
            return data[cursor:]
        require(0 < length < 1024, "Invalid WRP object path length")
        end = cursor + OBJECT.size + length
        record = data[cursor:end]
        model = canonical(record[OBJECT.size:].decode("utf-8"))
        values = OBJECT.unpack_from(record)
        yield values[12], model, values[:12], record
        cursor = end


def odol_bounds(path):
    with path.open("rb") as stream:
        return odol_header_bounds(stream.read(512), path)


def odol_header_bounds(header, source):
    magic, version, lods = struct.unpack_from("<4sII", header)
    require(magic == b"ODOL" and version == 56 and 1 <= lods <= 64, f"Unexpected ODOL header {source}")
    low, high, center = [
        struct.unpack_from("<3f", header, 108 + lods * 4 + delta) for delta in (-24, -12, 0)
    ]
    require(all(map(math.isfinite, (*low, *high, *center))), f"Nonfinite ODOL box {source}")
    return low, high, center


def stock_overlap(model, pose, stock_root, stock_cache, footprints, extent):
    from shapely.geometry import Polygon

    if model not in stock_cache:
        stock_cache[model] = odol_bounds(stock_root / model)
    low, high, _ = stock_cache[model]
    x, _, z = pose[9:]
    corners = [(ORIGIN[0] + x + pose[0] * e + pose[6] * n, ORIGIN[1] + z + pose[2] * e + pose[8] * n)
               for e, n in [(low[0], low[2]), (high[0], low[2]), (high[0], high[2]), (low[0], high[2])]]
    east, north = zip(*corners, strict=True)
    if max(east) < extent[0] or max(north) < extent[1] or min(east) > extent[2] or min(north) > extent[3]:
        return False
    quad = Polygon(corners)
    return any(quad.intersection(footprints.geometries[i]).area > 1e-8
               for i in footprints.query(quad))


def appended_record(record, expected, cursor_id, index, models):
    identifier, model, pose, _ = record
    require(identifier == cursor_id and model in expected, f"Unexpected appended model or ID {identifier}")
    building = expected.pop(model)
    proof = index.pop(model)
    path = models / model
    require(proof["cityGmlId"] == building["id"] and digest(path) == proof["odolSha256"],
            f"Compiled model provenance changed for {model}")
    _, _, local_center = odol_bounds(path)
    require(pose[:9] == IDENTITY, f"Expected an unchanged north-up building transform {identifier}")
    anchor = [b - c for b, c in zip(pose[9:], local_center, strict=True)]
    requested = building["dayzXYZ"]
    stored_center = struct.unpack("<3f", struct.pack("<3f", *(a + c for a, c in zip(requested, local_center, strict=True))))
    require(pose[9:] == stored_center, f"Native centre is not the correctly rounded surveyed anchor {identifier}")
    errors = [abs(a - b) for a, b in zip(anchor, requested, strict=True)]
    require(max(errors) <= 0.002, f"Appended model centre differs from its surveyed anchor {identifier}")
    return {"wrpId": identifier, "cityGmlId": building["id"], "name": model,
            "requestedDayzXYZ": requested, "restoredOriginDayzXYZ": anchor, "axisErrorM": errors}


def next_record(records):
    try:
        return next(records)
    except StopIteration:
        raise ValueError("The composed WRP ended early") from None


def compare(original, result, removals, expected, index, models, stock_root):
    from shapely import STRtree
    from shapely.geometry import Point, shape

    src_prefix, dst_prefix = prefix_end(original), prefix_end(result)
    left = sha256(memoryview(original)[:src_prefix]).hexdigest()
    right = sha256(memoryview(result)[:dst_prefix]).hexdigest()
    require(src_prefix == dst_prefix and left == right, "The terrain/material prefix changed")
    rows = objects(result, dst_prefix)
    old = objects(original, src_prefix)
    footprints = STRtree([shape(b["footprintUtm"]) for b in expected.values()])
    require(all(f.is_valid and not f.is_empty for f in footprints.geometries), "Invalid source footprint")
    bounds = list(zip(*(f.bounds for f in footprints.geometries), strict=True))
    extent = (min(bounds[0]), min(bounds[1]), max(bounds[2]), max(bounds[3]))
    preserved, maximum = 0, 0
    actual_removals = []
    stock_cache = {}
    unhandled = []
    seen = set()
    while True:
        try:
            record = next(old)
        except StopIteration as finished:
            terminator = finished.value
            break
        identifier, model, pose, raw = record
        require(identifier not in seen, f"Repeated original WRP ID {identifier}")
        seen.add(identifier)
        maximum = max(maximum, identifier)
        stock = model.startswith("dz/") and model.rsplit("/", 1)[-1] in OLD_STOCK
        reason = "prior_city_instance" if model in expected else None
        if stock and stock_overlap(model, pose, stock_root, stock_cache, footprints, extent):
            reason = "stock_bounds_overlap"
        require((reason is not None) == (identifier in removals), f"Unexplained proxy decision for {identifier}")
        if reason:
            actual_removals.append({"wrpId": identifier, "model": model, "reason": reason})
        else:
            require(next_record(rows)[3] == raw, f"Original WRP object bytes changed for {identifier}")
            preserved += 1
            if not stock:
                x, _, z = pose[9:]
                e, n = ORIGIN[0] + x, ORIGIN[1] + z
                if extent[0] <= e <= extent[2] and extent[1] <= n <= extent[3]:
                    inside = footprints.query(Point(e, n), predicate="within")
                    if len(inside):
                        unhandled.append({"wrpId": identifier, "model": model, "dayzXYZ": pose[9:]})
    require({r["wrpId"] for r in actual_removals} == removals, "A removed ID is absent from the source")
    appended = [appended_record(next_record(rows), expected, maximum + i + 1, index, models)
                for i in range(len(expected))]
    try:
        next(rows)
    except StopIteration as finished:
        require(finished.value == terminator, "The 1WZD terminator changed")
    else:
        raise ValueError("Unexpected additional WRP object")
    return {
        "terrainAndMaterialPrefixBytes": src_prefix, "terrainAndMaterialPrefixSha256": left,
        "originalObjects": len(seen), "preservedObjectsExact": preserved,
        "removedObjects": actual_removals, "appendedBuildings": appended,
        "maxAxisErrorM": [max(r["axisErrorM"][i] for r in appended) for i in range(3)],
        "retainedOtherObjectAnchorsInsideFootprints": unhandled,
        "retainedOtherObjectKinds": Counter(row["model"] for row in unhandled),
        "retainedOldStockBoundsOverlap": 0,
        "scope": "editable_world_exact_preservation_and_placement_only",
    }


def verify(args):
    source = read(args.placements)
    models = read(args.model_index)
    expected = {canonical(b["model"]): b for b in source["buildings"]}
    index = {canonical(m["path"]): m for t in models["tiles"] for m in t["models"]}
    require(source["world"] == "berlinfull" and source["crs"] == "EPSG:25833"
            and models["format"] == "berlin-city-model-index-1" and expected.keys() == index.keys()
            and len(expected) == len(source["buildings"]) > 0
            and sum(len(tile["models"]) for tile in models["tiles"]) == len(index),
            "City placements and verified native ODOL model index disagree")
    plan = read(args.plan)
    removals = set(plan["remove_ids"])
    require(plan["version"] == 1 and len(removals) == len(plan["remove_ids"]),
            "Invalid or repeated planned removal")
    source_sha = digest(args.source)
    require(plan.get("source_wrp_sha256", source_sha) == source_sha, "Plan bound to a different source WRP")
    with args.source.open("rb") as src, args.world.open("rb") as world, \
            mmap(src.fileno(), 0, access=ACCESS_READ) as original, mmap(world.fileno(), 0, access=ACCESS_READ) as result:
        review = compare(original, result, removals, expected, index, args.models, args.stock)
    review.update({"format": "berlin-city-composed-wrp-1", "sourceWrpSha256": source_sha,
                   "editableWrpSha256": digest(args.world), "placementSha256": digest(args.placements),
                   "modelIndexSha256": digest(args.model_index), "planSha256": digest(args.plan)})
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(review, file, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        file.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "world", "plan", "placements", "model-index", "models", "stock", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    verify(parser.parse_args())


if __name__ == "__main__":
    main()
