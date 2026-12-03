"""Measure terrain against the actual Charlottenburg road underpass and bridge slab."""

from collections import defaultdict
from hashlib import file_digest
from itertools import islice
import json
from math import floor, isfinite
from pathlib import Path
import sys
from statistics import median
from zipfile import ZipFile

import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, shape

from audit_measured_wall_placement import exact_terrain_area, fraction_below, triangle_breaks
from native_ground import NativeGround


FRAME = (368000, 5796000, 417152, 5845152)
ROUTE = ("c_strassenabschnitte.9547", "c_strassenabschnitte.7713", "c_strassenabschnitte.9548")
LANES = ("cm_fahrbahn.17137", "cm_fahrbahn.19933")
WALLS = ("DEBEATKB100008S5", "DEBEATKB100008SM")
BOUNDS = (384782, 5818424, 384927, 5818643)


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def raster_window(path, bounds, ascending):
    """Stream complete 2,000-sample rows only up to the requested 1 m window."""
    xmin,ymin,xmax,ymax = bounds
    result,read_rows = {},0
    with ZipFile(path) as archive:
        entry, = archive.infolist()
        assert entry.filename.endswith('.xyz')
        with archive.open(entry) as stream:
            for k in range(2000):
                row=list(islice(stream,2000)); read_rows+=1
                if len(row)!=2000:
                    raise ValueError(f'Truncated raster row {k}')
                east,north,_=map(float,row[0].split())
                expected_y=5818000.5+k if ascending else 5819999.5-k
                if east!=384000.5 or north!=expected_y:
                    raise ValueError(f'Unexpected official row lattice {east}/{north}; row {k}')
                if (ascending and north>ymax) or (not ascending and north<ymin):
                    break
                if ymin<=north<=ymax:
                    for raw in row[max(0,floor(xmin-384000)):min(2000,floor(xmax-384000)+1)]:
                        x,y,z=map(float,raw.split())
                        if y!=north or x%1!=.5 or not isfinite(z) or (x,y) in result:
                            raise ValueError('Invalid or repeated official lattice point')
                        if xmin<=x<=xmax:
                            result[(x,y)]=z
    return result,{'member':entry.filename,'zipMemberCrc32':f'{entry.CRC:08x}','sourceZipSha256':digest(path),
                   'sourceArchiveBytes':path.stat().st_size,'readRows':read_rows,'boundedCellCount':len(result),
                   'northDirection':'ascending' if ascending else 'descending'}



def feature_map(path):
    document = load(path)
    assert document["totalFeatures"] == len(document["features"])
    return {entry["id"]: entry for entry in document["features"]}


def span(values):
    values = list(values)
    return [min(values), max(values)]


def lines(geometry):
    for part in shapely.get_parts(geometry):
        if part.geom_type == "LineString":
            yield part
        elif part.geom_type == "GeometryCollection":
            yield from lines(part)


def height_extrema(ground, geometry):
    values = []
    for line in lines(geometry):
        for start, end in zip(line.coords, list(line.coords)[1:]):
            if start == end:
                continue
            segment = LineString((start, end))
            for fraction in triangle_breaks(ground, segment):
                values.append(ground.height(*segment.interpolate(fraction, normalized=True).coords[0]))
    assert values
    return span(values)


def polygon_terrain_extrema(ground, polygon):
    local = affinity.translate(polygon, xoff=-FRAME[0], yoff=-FRAME[1])
    coordinates = [
        tuple(coord) for patch in ground.floor_parts(local, [FRAME[0], FRAME[1], 0])
        for coord in shapely.get_coordinates(patch)
    ]
    assert coordinates
    return span(ground.height(x + FRAME[0], y + FRAME[1]) for x, y in coordinates)


def length_at_or_above(ground, route, level):
    lengths = []
    for line in lines(route):
        for start, end in zip(line.coords, list(line.coords)[1:]):
            if start == end:
                continue
            segment = LineString((start, end))
            fractions = sorted(triangle_breaks(ground, segment))
            elevations = [ground.height(*segment.interpolate(t, normalized=True).coords[0]) for t in fractions]
            for i, t in enumerate(fractions[:-1]):
                length = (fractions[i + 1] - t) * segment.length
                lengths.append(length * (1 - fraction_below(elevations[i], elevations[i + 1], level)))
    return sum(lengths)


def terrain_area_above(ground, polygon, level):
    # The shared wall test applies body offsets 0.05 and 1.05 m to a plane.
    cut = exact_terrain_area(ground, polygon, (FRAME[0], FRAME[1], 0), level, level + 0.05)
    return max(0.0, polygon.area - cut["exposedAreaM2"])


def summary_stats(rows):
    if not rows:
        return {"cellCount": 0}
    result = {"cellCount": len(rows)}
    for index, key in [(0, "dgmMNHN"), (1, "bdomMNHN"), (2, "nativeMNHN")]:
        values = [row[index] for row in rows]
        result[key] = {"min": min(values), "median": median(values), "max": max(values)}
    above = [row[1] - row[0] for row in rows]
    result["visibleSurfaceMinusBareGroundM"] = {"min": min(above), "median": median(above), "max": max(above)}
    return result


def corresponding_chain(features):
    records = [features[key] for key in ROUTE]
    parts = [shape(record["geometry"]) for record in records]
    assert all(not part.has_z for part in parts)
    assert all(first.coords[-1] == second.coords[0] for first, second in zip(parts, parts[1:]))
    assert all(first["properties"]["endet_bei_vp"] == second["properties"]["beginnt_bei_vp"]
               for first, second in zip(records, records[1:]))
    merged = shapely.line_merge(shapely.union_all(parts), directed=True)
    assert merged.geom_type == "LineString" and merged.coords[0] == parts[0].coords[0]
    return merged


def main():
    if len(sys.argv) != 9:
        raise SystemExit(
            "Usage: audit_charlottenburg_underpass.py WFS_DIR DECK_PROOF_DIR WALL_GEOMETRY "
            "EDITABLE_WRP WORLD_PROOF DGM_ZIP BDOM_ZIP OUT_JSON"
        )
    if not __debug__:
        raise RuntimeError("The grade verification requires Python assertions")
    scratch, inputs, city, world, world_proof, dgm, bdom = map(Path, sys.argv[1:-1])
    surveyed_deck = inputs / "source-deck" / "geometry.json"
    road_path = inputs / "road-carriageways.json"
    routes_path = scratch / "detailnetz-approach-segments.json"
    tunnel_path = scratch / "detailnetz-approach-structures.json"
    clearance_path = scratch / "traffic-clearance.json"
    pins = {
        world: load(world_proof)["editableWrpSha256"],
        surveyed_deck: "d6a3b5d64e4f005d1ca2d754cb9cc7a96aa863e327e1f73b57f281c8a3835836",
        road_path: "77e6524a7e473f383dfa6aa153c985c157ce14551ff264a4e8fed0498f56da04",
        routes_path: "369422c4fb5a57153ec7a6649c4f30498c4d28b9a5be08b2931b029f864affcf",
        tunnel_path: "3f7159c7baea6cac810bbf83ad31a0bec72f02f36115764af800c1e714745e8a",
        clearance_path: "7bed19e042861cdd7c4d2773989c96663c84c10f2a441eb675a1132b7875df80",
        city: "b8aa47b80bd8c3c9f25a3681744825a3be71ba1a9af14b603ae7be24dcce562e",
    }
    assert all(digest(path) == expected for path, expected in pins.items())
    road = feature_map(road_path)
    lanes = {key: shape(road[key]["geometry"]) for key in LANES}
    segments = feature_map(routes_path)
    chain = corresponding_chain(segments)
    tunnel_record, = feature_map(tunnel_path).values()
    tunnel_axis = shapely.line_merge(shape(tunnel_record["geometry"]))
    assert tunnel_record["id"] == "b_bauwerke.18505" and tunnel_record["properties"]["bauwerksart"] == "TU"
    assert not tunnel_axis.has_z

    source = load(surveyed_deck)
    east, north, low = source["originUtm"]
    visual = source["visual"]
    up = max(vertex[2] for vertex in visual["vertices"])
    top = low + up
    slab = shapely.union_all([
        Polygon([(east + visual["vertices"][i][0], north + visual["vertices"][i][1]) for i in row])
        for row in visual["faces"] if all(visual["vertices"][i][2] == up for i in row)
    ])
    assert slab.is_valid and slab.geom_type == "Polygon"
    assert abs(slab.area - 4104.167844515169) < 1e-6
    cap_axis, = lines(slab.intersection(chain))
    portals = [Point(cap_axis.coords[0]), Point(cap_axis.coords[-1])]
    assert chain.project(portals[0]) < chain.project(portals[1])
    n_center, s_center = map(chain.project, portals)
    near_center_distance = 15
    with NativeGround(world, FRAME) as native:
        road_union = shapely.union_all(list(lanes.values()))
        threshold_data = []
        for feature in feature_map(clearance_path).values():
            props = feature["properties"]
            if props["elem_nr"] != "39530028_39530027.01" or props["hoehe"] != 4.6:
                continue
            point = shape(feature["geometry"])
            assert not point.has_z
            attached_lanes = [key for key, lane in lanes.items() if lane.covers(point)]
            native_height = native.height(*point.coords[0])
            over = slab.covers(point)
            conditional = low - props["hoehe"] if over and props["lrp"] == "1" else None
            threshold_data.append({
                "id": feature["id"], "properties": props, "utm": point.coords[0],
                "nativeTerrainMNHN": native_height,
                "insideMeasuredLoD2SlabProjection": over,
                "attachedSurveyedCarriageways": attached_lanes,
                "distanceToMeasuredSlabM": point.distance(slab),
                "conditionalTerrainCeilingMNHN": conditional,
                "nativeTerrainAboveConditionalCeilingM": native_height - conditional if conditional is not None else None,
            })
        assert len(threshold_data) == 6 and sum(row["properties"]["lrp"] == "1" for row in threshold_data) == 5
        joints = {}
        for lane, polygon in lanes.items():
            seam = slab.boundary.intersection(polygon)
            parts = []
            for part in lines(seam):
                projection = span(chain.project(Point(x, y)) for x, y in part.coords)
                heights = height_extrema(native, part)
                if projection[1] <= n_center + near_center_distance:
                    kind = "north"
                elif projection[0] >= s_center - near_center_distance:
                    kind = "south"
                else:
                    kind = "side"
                parts.append({
                    "crossing": kind,
                    "seamLengthM": part.length,
                    "roadChainStationM": projection,
                    "nativeTerrainMNHN": heights,
                    "topAboveNativeTerrainM": [top - heights[1], top - heights[0]],
                    "undersideAboveNativeTerrainM": [low - heights[1], low - heights[0]],
                    "seamCoordinatesEpsg25833": list(part.coords),
                })
            projected = polygon.intersection(slab)
            heights = polygon_terrain_extrema(native, projected)
            joints[lane] = {
                "projectedCarriagewayAreaM2": projected.area,
                "terrainProtrudesAboveSlabUndersideM2": terrain_area_above(native, projected, low),
                "terrainProtrudesAboveSlabTopM2": terrain_area_above(native, projected, top),
                "crossings": parts, "terrainProjectionMinMaxMNHN": heights,
                "minUndersideAboveNativeTerrainM": low - heights[1],
            }

        windows = {}
        for label, point, direction in zip(("north", "south"), portals, (-1, 1)):
            station = chain.project(point)
            samples = []
            for distance in (0, 1, 3, 5, 10, 15, 25, 40):
                target = chain.interpolate(station + direction * distance)
                x, y = target.coords[0]
                z = native.height(x, y)
                samples.append({"metresOutwardFromUpperFootprint": distance, "utm": [x, y],
                                "nativeTerrainMNHN": z, "belowUpperCapM": top - z})
            windows[label] = {
                "chainStationM": station,
                "capEdgeAtCenterlineEpsg25833": point.coords[0],
                "nativeTerrainAtCapEdgeMNHN": samples[0]["nativeTerrainMNHN"],
                "upperCapAboveExistingTerrainM": samples[0]["belowUpperCapM"],
                "outwardTerrainOnlyProfile": samples,
            }

        blocked_centerline = {
            "totalBeneathCapM": cap_axis.length,
            "terrainAboveUndersideM": length_at_or_above(native, cap_axis, low),
            "terrainAboveUpperCapM": length_at_or_above(native, cap_axis, top),
            "terrainLeavesLessThan4_60mToSlabUndersideM": length_at_or_above(native, cap_axis, low - 4.6),
        }
        wall_geo = {
            model["cityGmlId"]: shape(model["footprintUtm"])
            for model in load(city)["buildings"] if model["cityGmlId"] in WALLS
        }
        remaining = {}
        for wall_id in WALLS:
            top_wall = {"DEBEATKB100008S5": 35.914, "DEBEATKB100008SM": 36.716}[wall_id]
            projection = wall_geo[wall_id].intersection(road_union).difference(slab)
            heights = polygon_terrain_extrema(native, projection)
            remaining[wall_id] = {"uncoveredProjectionM2": projection.area,
                                  "nativeTerrainMinMaxMNHN": heights,
                                  "wallTopAboveNativeTerrainM": [top_wall - z for z in reversed(heights)]}

        dg, dg_meta = raster_window(dgm, BOUNDS, True)
        bd, bd_meta = raster_window(bdom, BOUNDS, False)
        assert dg.keys() == bd.keys()
        assert dg_meta["sourceZipSha256"] == "485d80dfd465bd21e5919bece46bd79e1530179abee96f5871be267d2c218d6b"
        assert bd_meta["sourceZipSha256"] == "c8fa75eb544fe6329672a5f0249cfefff5e2ba7759ce412e465bda9079e1b4b5"
        raster_bins = defaultdict(list)
        for (x, y), z in dg.items():
            point = Point(x, y)
            if not road_union.covers(point):
                continue
            s = chain.project(point)
            if slab.covers(point):
                label = "insideUpperSlabProjection"
            elif n_center - 15 <= s < n_center:
                label = "north15mOutsideUpperSlabProjection"
            elif s_center < s <= s_center + 15:
                label = "south15mOutsideUpperSlabProjection"
            elif n_center <= s <= s_center:
                label = "sideOutsideUpperSlabProjection"
            else:
                continue
            raster_bins[label].append((z, bd[x, y], native.height(x, y)))

    tunnel_within_cap = tunnel_axis.intersection(slab)
    result = {
        "format": "riffy-berlin-charlottenburg-underpass-approach-evidence-v1",
        "scope": "Native sealed terrain only; no extents extended, no roadway grade inferred from overhead surfaces.",
        "horizontalCrs": "EPSG:25833",
        "verticalCrs": "DHHN2016, metres above NHN",
        "sourcePins": {
            name: pins[path] for name, path in {
                "editableWorld": world, "surveyedSlab": surveyed_deck, "carriageways": road_path,
                "approachSegments": routes_path, "underpass": tunnel_path,
                "laneClearance": clearance_path, "heldWallGeometry": city,
            }.items()
        },
        "officialWfsRequests": {
            path.name: (path.parent / (path.name + "-url.txt")).read_text().strip()
            for path in (routes_path, tunnel_path)
        },
        "terrainAndMaterialPrefixSha256": load(world_proof)["terrainAndMaterialPrefixSha256"],
        "sourceRaster": {"DGM1": dg_meta, "bDOM1": bd_meta},
        "officialTunnel": {
            "id": tunnel_record["id"],
            "properties": tunnel_record["properties"],
            "lengthM": tunnel_axis.length,
            "projectedLengthInsideSurveyedSlabM": tunnel_within_cap.length,
            "geometryCoordinatesEpsg25833": list(tunnel_axis.coords),
            "absoluteZProvided": False,
        },
        "officialLaneClearance": {
            "schema": "https://gdi.berlin.de/data/strassenbefahrung/docs/Datenformatbeschreibung_Stra%C3%9Fenbefahrung_2014.pdf#page=19",
            "sourceRequest": (scratch / "traffic-clearance-url.txt").read_text().strip(),
            "officialAbsoluteRoadZProvided": False,
            "reasonCode1": "Bridge",
            "reasonCode4": "Signal arm",
            "assumption": "34.195 m NHN is a conditional point constraint only where a bridge clearance observation projects under the same measured soffit. The WFS clearance feature does not carry an object key for the measured LoD2 plate and does not give a surface survey.",
            "matches": threshold_data,
        },
        "officialRouteChain": [
            {"id": key, "properties": segments[key]["properties"], "geometry": segments[key]["geometry"]}
            for key in ROUTE
        ],
        "officialHeritageRecord": "https://denkmaldatenbank.berlin.de/daobj.php?obj_dok_nr=09096451",
        "terrainApproachAtCenterline": windows,
        "blockedCenterlineLength": blocked_centerline,
        "carriagewaysAndUpperSlab": joints,
        "remainingWallChecks": remaining,
        "pairedRasterCellStats": {label: summary_stats(rows) for label, rows in sorted(raster_bins.items())},
        "conclusions": {
            "upperSlab": "Upper measured structure only. The official road is the tunnel under this location, not the top deck.",
            "route": "Both carriageway projections have vertical steps from the current terrain to the upper cap. No top-road approach should be modelled, even if terrain touches a cap elsewhere.",
            "roadElevation": "No surveyed as-built absolute elevation for the lower pavement was supplied by the official vector records. Native ground, DGM and bDOM indicate the separation, but do not validate the tunnel floor, the road clearance or exact wall positions.",
        },
    }
    with Path(sys.argv[-1]).open("x") as output:
        json.dump(result, output, ensure_ascii=False, indent=2, allow_nan=False)
        output.write("\n")


if __name__ == "__main__":
    main()
