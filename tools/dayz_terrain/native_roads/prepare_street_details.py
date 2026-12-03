#!/usr/bin/env python3
"""Drape surveyed curb lines and tram bodies onto exact 1WZD terrain triangles."""

import argparse
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import shapely
from shapely.geometry import box

from prepare_street_surfaces import (
    NativeGround, clip_polygons, digest, index_provenance, load_exclusions, tessellate, write_mesh,
)
from street_index import DETAIL_LAYERS, FRAME, StreetIndex, block_bounds

DETAIL_OFFSET_M = 0.075
CURB_HALF_WIDTH_M = 0.06


def ribbons(scope, source, kind, bounds, index):
    west, south, east, north = bounds
    margin = CURB_HALF_WIDTH_M if kind == "curb" else 0
    envelope = (west - margin, south - margin, east + margin, north + margin)
    included = []
    geometry = []
    for identity, feature in index.features(source, envelope):
        if kind == "curb":
            feature = shapely.force_2d(feature).buffer(
                CURB_HALF_WIDTH_M, cap_style="flat", join_style="bevel"
            )
        if feature.intersects(scope):
            included.append(identity)
            geometry.append(feature)
    return clip_polygons(geometry, scope), sorted(included)


def detail_meshes(index, bounds, ground, wet, bridge):
    scope = box(*bounds)
    excluded = wet.union(bridge)
    claimed = excluded
    overlays = []
    layers = {}
    for kind, source in DETAIL_LAYERS:
        footprint, ids = ribbons(scope, source, kind, bounds, index)
        usable = footprint.difference(claimed)
        tiles, omitted = tessellate(usable, ground, kind, offset=DETAIL_OFFSET_M)
        coverage = sum(tile["meshedAreaM2"] for tile in tiles)
        outside_exclusions = footprint.difference(excluded).area
        if abs(usable.area - coverage - omitted) > .001:
            raise ValueError(f"{kind}: coverage across the native tile grid is inconsistent")
        layers[kind] = {
            "officialSourceFamily": source,
            "officialFeatureIds": ids,
            "sourceLicense": index.metadata["sources"][source]["license"],
            "footprintAreaM2": footprint.area,
            "waterOrBridgeExcludedAreaM2": max(0., footprint.area - outside_exclusions),
            "otherOverlayExcludedAreaM2": max(0., outside_exclusions - usable.area),
            "meshedAreaM2": coverage,
            "excludedTinyFragmentsM2": omitted,
            "nativeTileCount": len(tiles),
        }
        overlays.extend(tiles)
        claimed = claimed.union(usable)
    return overlays, layers


def build(args):
    with StreetIndex(args.index, details_only=True) as index:
        coverage = index.metadata["boundsUtm"]
        provenance = index_provenance(index)
        bounds = args.bounds or coverage
        if args.native_block:
            if tuple(coverage) != FRAME:
                raise ValueError("An aligned native street block requires the full Berlin detail index")
            bounds = block_bounds(*args.native_block)
            provenance["nativeBlock"] = dict(zip(("row", "column"), args.native_block, strict=True))
        west, south, east, north = bounds
        sw, ss, se, sn = coverage
        if not (sw <= west < east <= se and ss <= south < north <= sn):
            raise ValueError("Choose a window covered by the verified street details")
        if (east - west) * (north - south) > 4_000_000:
            raise ValueError("Process one survey window of at most 4 km² at a time")
        # A buffered curb crossing the window edge may have a centerline just outside.
        if not (sw <= max(FRAME[0], west - CURB_HALF_WIDTH_M)
                and ss <= max(FRAME[1], south - CURB_HALF_WIDTH_M)
                and min(FRAME[2], east + CURB_HALF_WIDTH_M) <= se
                and min(FRAME[3], north + CURB_HALF_WIDTH_M) <= sn):
            raise ValueError("The street detail index needs a surveyed halo around this window")
        wet, bridge = load_exclusions(args.water, args.bridge, box(*bounds))
        terrain_sha = digest(args.terrain_wrp)
        with NativeGround(args.terrain_wrp, FRAME) as ground:
            tiles, layers = detail_meshes(index, bounds, ground, wet, bridge)
        result = {
            "format": "berlin-terrain-street-details-1",
            "world": "berlinfull",
            "horizontalCrs": "EPSG:25833",
            "verticalCrs": "DHHN2016",
            "boundsUtm": list(bounds),
            "surfaceOffsetM": DETAIL_OFFSET_M,
            "terrainSha256": terrain_sha,
            "waterSourceSha256": digest(args.water),
            "bridgeSourceSha256": [digest(path) for path in args.bridge],
            "curbStrokeWidthM": 2 * CURB_HALF_WIDTH_M,
            "curbWidthBasis": "modeled display stroke centered on the measured curb line",
            "tramSurfaceBasis": "surveyed tram-track body polygon",
            "physics": "visual_only",
            **provenance,
            "layers": layers,
            "tiles": tiles,
        }
    if args.out.exists():
        raise FileExistsError(args.out)
    with TemporaryDirectory(prefix=".street-details-", dir=args.out.parent) as temp:
        staged = Path(temp) / args.out.name
        write_mesh(staged, result)
        staged.rename(args.out)
    print(f"{len(tiles)} editable street-detail tile meshes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("index", "water", "terrain-wrp", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--bridge", type=Path, action="append", default=[])
    window = parser.add_mutually_exclusive_group()
    window.add_argument("--bounds", type=float, nargs=4)
    window.add_argument("--native-block", type=int, nargs=2, metavar=("ROW", "COLUMN"))
    args = parser.parse_args()
    try:
        build(args)
    except (OSError, KeyError, ValueError, sqlite3.Error, shapely.GEOSException) as error:
        parser.exit(1, f"Surveyed street details: {error}\n")


if __name__ == "__main__":
    main()
