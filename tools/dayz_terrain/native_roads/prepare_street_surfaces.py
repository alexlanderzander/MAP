#!/usr/bin/env python3
"""Fit surveyed Berlin surface polygons to the exact native terrain triangles."""

import argparse
import hashlib
import json
import math
from mmap import ACCESS_READ, mmap
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

import shapely
from shapely.affinity import translate
from shapely.geometry import Polygon, box, shape

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "dayz_assets"))
from city_interiors import triangulated
from native_ground import NativeGround
from prepare_detailnetz import CRS_URN, check_manifest, geometry_parts, pages
from street_index import FRAME, LAYERS, TILE, StreetIndex, block_bounds

OFFSET = 0.045
MIN_FACE_AREA = 0.00006
SYBELSTRASSE_REVIEW_SHA256 = "da76f0a006a15ef4f0e6fded3240b2ddd1ef87390574a60c844ce1e6f7d2279d"
SYBELSTRASSE_REVIEW_BASE = "berlin-5818-sybelstrasse-15"
SYBELSTRASSE_REVIEW_TOLERANCE = 0.000001
CHARLOTTENBURG_HOLD_PROOF_SHA256 = "b42bdbcc7da5ca5a0070d44fb36ceb6285056c6a1ef4ef5c931d6909818cdbd9"
CHARLOTTENBURG_CARRIAGEWAY_RECEIPT_SHA256 = "e3a7ccb28daac79a93496207921ea913b2bcff78ef44866bfa06b6398f564730"
CHARLOTTENBURG_CARRIAGEWAYS = frozenset(("cm_fahrbahn.17137", "cm_fahrbahn.19933"))


def json_file(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def clip_polygons(geometries, scope):
    selected = []
    for geometry in geometries:
        if not geometry.is_empty and scope.intersects(geometry.envelope):
            cropped = shapely.force_2d(shapely.make_valid(geometry)).intersection(scope)
            selected.extend(geometry_parts(cropped, "Polygon"))
    return shapely.union_all(selected)


def read_exclusion_sources(water_path, bridge_paths):
    water = json_file(water_path)
    if water["crs"]["properties"]["name"] != CRS_URN:
        raise ValueError("The water exclusion layer must use EPSG:25833")
    bridge_parts = []
    for path in bridge_paths:
        source = json_file(path)
        east, north, _ = source["originUtm"]
        roadway = source["roadway"]
        vertices = [(east + e, north + n) for e, n, _ in roadway["vertices"]]
        bridge_parts.extend(Polygon([vertices[index] for index in face]) for face in roadway["faces"])
    return [shape(row["geometry"]) for row in water["features"]], bridge_parts


def load_exclusions(water_path, bridge_paths, scope):
    wet, bridge = read_exclusion_sources(water_path, bridge_paths)
    return clip_polygons(wet, scope), clip_polygons(bridge, scope)


def scanned_features(source, source_name, sources_dir, scope):
    ids = set()
    for feature in pages(sources_dir, source):
        key = feature["id"]
        if not key or key in ids:
            raise ValueError(f"{source_name}: missing or duplicate source ID {key}")
        ids.add(key)
        geometry = shape(feature["geometry"])
        if scope.intersects(geometry.envelope):
            yield key, geometry


def reviewed_sidewalk_trims(directory, terrain_sha, index_sha):
    proof_path = directory / "proof.json"
    geometry_path = directory / "verified-trims-epsg25833.geojson"
    proof = json_file(proof_path)
    source = json_file(geometry_path)
    if (proof["format"] != "berlin-city-sidewalk-cohort-review-1"
            or proof["currentEditableWrpSha256"] != terrain_sha or proof["streetIndexReceiptSha256"] != index_sha
            or proof["verifiedTrimGeojsonSha256"] != digest(geometry_path)
            or source["crs"]["properties"]["name"] != CRS_URN):
        raise ValueError("The sidewalk review is bound to another terrain, index or geometry")
    accepted = {row["roadFeature"]: row for row in proof["features"] if row["state"] == "verified_offline_trim"}
    trims = {}
    for feature in source["features"]:
        key = feature["properties"]["roadFeature"]
        proposed = shape(feature["geometry"])
        row = accepted.get(key)
        if (row is None or key in trims or not proposed.is_valid or proposed.is_empty
                or proposed.geom_type not in ("Polygon", "MultiPolygon")
                or feature["properties"]["reviewedBuildingIds"] != row["buildings"]
                or abs(proposed.area - row["retainedAreaM2"]) > .00001):
            raise ValueError(f"Invalid or unreviewed sidewalk shape: {key}")
        trims[key] = (proposed, row["beforeAreaM2"])
    if trims.keys() != accepted.keys() or len(trims) != proof["verifiedFeatureCount"]:
        raise ValueError("The sidewalk changes do not match the complete verified feature set")
    return trims, digest(proof_path)


def reviewed_sybelstrasse_trim(proofs, terrain_path, terrain_sha, index):
    review_path = proofs / f"{SYBELSTRASSE_REVIEW_BASE}-carriageway-review.json"
    if digest(review_path) != SYBELSTRASSE_REVIEW_SHA256:
        raise ValueError("The exact reviewed Sybelstraße 15 evidence is required")
    review = json_file(review_path)
    source_world = review["sourceFilesSha256"]["wrp"]
    held_path = proofs / "berlin-havel-two-signed-city-editable-world.json"
    ready_path = proofs / "berlin-havel-25-additive-compiler-ready.json"
    ready_sha = digest(ready_path)
    if (digest(held_path) != "85602d5de54337585a1ea8ce1390bcde68f6e79ad2b3d962cb32ab90e8ad0cd3"
            or ready_sha != "346cb25564857676ace6716ffc4c2057389406e8a71d4d048af84ec1fbc2ddfa"):
        raise ValueError("The exact Havel terrain-equivalence receipts are required for Sybelstraße 15")
    held = json_file(held_path)["newTerrainBinding"]
    ready = json_file(ready_path)
    prefix_sha = held["terrainAndMaterialPrefixSha256"]
    if (held["editableWrpSha256"] != source_world
            or not held["terrainAndMaterialsByteIdenticalToHavelSource"]
            or ready["authenticatedPreviousEditableWrpSha256"] != source_world
            or ready["editableTerrainAndMaterialPrefixSha256"] != prefix_sha
            or terrain_sha not in {source_world, ready["editableWrpSha256"]}):
        raise ValueError("Sybelstraße 15 requires a verified Havel WRP with the exact same terrain")
    # Use the same parsed prefix as the sealed Havel terrain-equivalence receipts.
    sys.path.insert(0, str(HERE.parent / "native_build"))
    from verify_city_wrp import prefix_end
    with terrain_path.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as wrp:
        with memoryview(wrp)[:prefix_end(wrp)] as prefix:
            if hashlib.sha256(prefix).hexdigest() != prefix_sha:
                raise ValueError("Sybelstraße 15 terrain and material prefix differs")

    feature_id = review["carriagewayFeature"]
    building_id = review["buildingId"]
    cell = review["wholeCellIndependentRoadIndexCoverage"]
    if index.metadata["sources"]["road_carriageways"]["receiptSha256"] != cell["roadSourceReceiptSha256"]:
        raise ValueError("Sybelstraße 15 requires the reviewed carriageway source")
    shapes = []
    for suffix, hash_field in (
        ("occupied-carriageway-mask", "roadExclusionMaskSha256"),
        ("review-carriageway", "clippedCarriagewayCandidateSha256"),
    ):
        path = proofs / f"{SYBELSTRASSE_REVIEW_BASE}-{suffix}.geojson"
        if digest(path) != review[hash_field]:
            raise ValueError(f"Sybelstraße 15 reviewed geometry changed: {path.name}")
        source = json_file(path)
        features = source["features"]
        if (source["crs"]["properties"]["name"] != CRS_URN or len(features) != 1
                or features[0]["id"] != feature_id or features[0]["properties"]["roadFeatureId"] != feature_id
                or features[0]["properties"]["buildingId"] != building_id):
            raise ValueError("Sybelstraße 15 mask must identify exactly one reviewed carriageway and building")
        geometry = shape(features[0]["geometry"])
        if not geometry.is_valid or geometry.is_empty or geometry.geom_type != "Polygon" or geometry.has_z:
            raise ValueError("Invalid reviewed Sybelstraße 15 surface")
        shapes.append(geometry)
    mask, remainder = shapes
    bounds = cell["nativeCellBoundsUtm"]
    tolerance = SYBELSTRASSE_REVIEW_TOLERANCE
    if not box(*bounds).covers(mask) or abs(mask.area - review["exactConfirmedTrimM2"]) > tolerance:
        raise ValueError("Sybelstraße 15 mask differs from its single reviewed native cell")
    carriageways = dict(index.features("road_carriageways", bounds))
    if sorted(carriageways) != cell["allCarriagewayFeatures"]:
        raise ValueError("The Sybelstraße 15 native cell no longer has the reviewed carriageways")
    occupied = [
        (source, key) for _, source in LAYERS for key, polygon in index.features(source, bounds)
        if polygon.intersection(mask).area > tolerance
    ]
    if occupied != [("road_carriageways", feature_id)]:
        raise ValueError("Another surveyed surface occupies the Sybelstraße 15 exclusion")
    original = carriageways[feature_id]
    if (mask.difference(original).area > tolerance
            or original.difference(mask).symmetric_difference(remainder).area > tolerance):
        raise ValueError("The reviewed Sybelstraße 15 replacement differs from the exact indexed feature")
    return feature_id, mask, remainder, {
        "roadFeature": feature_id,
        "buildingId": building_id,
        "reviewSha256": SYBELSTRASSE_REVIEW_SHA256,
        "maskSha256": review["roadExclusionMaskSha256"],
        "replacementSha256": review["clippedCarriagewayCandidateSha256"],
        "terrainAndMaterialPrefixSha256": prefix_sha,
        "sourceReviewTerrainSha256": source_world,
        "approvedSuccessorProofSha256": ready_sha,
        "reviewedCarriagewaySourceReceiptSha256": cell["roadSourceReceiptSha256"],
    }


def reviewed_charlottenburg_hold(proofs, terrain_sha, index):
    proof_path = proofs / "berlin-5818-charlottenburg-havel25-underpass-hold.json"
    if digest(proof_path) != CHARLOTTENBURG_HOLD_PROOF_SHA256:
        raise ValueError("The exact Charlottenburg lower-road hold evidence is required")
    proof = json_file(proof_path)
    if (terrain_sha != proof["sourceProofs"]["havel25EditableWrpSha256"]
            or not proof["sourceHoldOnly"] or proof["lowerRoadMeshGenerated"]):
        raise ValueError("The Charlottenburg lower-road hold requires the exact reviewed Havel-25 WRP")
    receipt = index.metadata["sources"]["road_carriageways"]["receiptSha256"]
    if receipt != CHARLOTTENBURG_CARRIAGEWAY_RECEIPT_SHA256:
        raise ValueError("The Charlottenburg hold requires the reviewed carriageway data")
    mask_path = proofs / "berlin-5818-charlottenburg-lower-road-hold.geojson"
    mask_sha = digest(mask_path)
    if mask_sha != proof["sourceOnlyRoadHoldMaskSha256"]:
        raise ValueError("The Charlottenburg lower-road polygons differ from their proof")
    mask = json_file(mask_path)
    if mask["crs"]["properties"]["name"] != CRS_URN:
        raise ValueError("The Charlottenburg hold must use EPSG:25833")

    holds = {}
    for feature in mask["features"]:
        key, properties = feature["id"], feature["properties"]
        region = shape(feature["geometry"])
        if (key not in CHARLOTTENBURG_CARRIAGEWAYS or key in holds
                or properties["roadFeatureId"] != key
                or properties["tunnelStructureId"] != proof["officialTunnelId"]
                or region.geom_type != "Polygon" or region.has_z or not region.is_valid or region.is_empty
                or abs(region.area - proof["laneHoldAreasM2"][key]) > .000001):
            raise ValueError(f"Invalid Charlottenburg lower-road hold for {key}")
        holds[key] = region
    if holds.keys() != CHARLOTTENBURG_CARRIAGEWAYS:
        raise ValueError("The Charlottenburg hold must name both surveyed lower carriageways exactly once")
    window = shapely.union_all(list(holds.values())).bounds
    originals = dict(index.features("road_carriageways", window))
    for key, region in holds.items():
        if key not in originals or region.difference(originals[key]).area > .000001:
            raise ValueError(f"The Charlottenburg hold leaves its indexed road feature: {key}")
    return holds, {
        "proofSha256": CHARLOTTENBURG_HOLD_PROOF_SHA256,
        "maskSha256": mask_sha,
        "tunnelStructureId": proof["officialTunnelId"],
        "roadCarriagewaySourceReceiptSha256": receipt,
        "terrainAndMaterialPrefixSha256": proof["sourceProofs"]["havel25TerrainPrefixSha256"],
    }


def surface_layers(sources, features_for, scope, wet, bridge, *, carriageway_holds=None):
    claimed = shapely.union(wet, bridge)
    for kind, source_name in LAYERS:
        features = []
        horizontal = []
        mask_by_feature = carriageway_holds if kind == "carriageway" else None
        planned = []
        for key, geometry in features_for(source_name):
            features.append(key)
            horizontal.append(geometry)
            if mask_by_feature:
                mask = mask_by_feature.get(key)
                planned.append(geometry.difference(mask) if mask is not None else geometry)
        footprint = clip_polygons(horizontal, scope)
        usable = shapely.difference(footprint, claimed)
        if mask_by_feature:
            surface = clip_polygons(planned, scope).difference(claimed)
        else:
            surface = usable
        # The source still owns the surveyed carriageway projection, even where
        # its terrain drape is held. A cycleway or sidewalk must not fill it.
        claimed = shapely.union(claimed, usable)
        yield kind, surface, {
            "sourceFeaturesInWindow": len(features),
            "sourceIds": sorted(features),
            "sourceLicense": sources[source_name]["license"],
            "surveyedSurfaceAreaM2": footprint.area,
            "waterIntersectionM2": footprint.intersection(wet).area,
            "bridgeIntersectionM2": footprint.intersection(bridge).area,
            "drySurfacePlannedM2": surface.area,
        }


def tile_mesh(footprint, ground, kind, row, column, left, bottom, omitted_faces=None, *, offset=OFFSET):
    anchor_e, anchor_n = left + TILE / 2, bottom + TILE / 2
    anchor_h = ground.height(anchor_e, anchor_n)
    anchor = [anchor_e, anchor_n, anchor_h]
    triangles = []
    skipped = 0.
    height_errors = []
    for part in ground.floor_parts(footprint, (0, 0, 0)):
        for coordinates in triangulated(part):
            triangle = Polygon(coordinates)
            if triangle.area < MIN_FACE_AREA:
                skipped += triangle.area
                if omitted_faces is not None:
                    omitted_faces.append(triangle)
                continue
            elevations = [ground.height(e, n) + offset for e, n in coordinates]
            e, n = triangle.centroid.coords[0]
            height_errors.append(abs(sum(elevations) / 3 - ground.height(e, n) - offset))
            triangles.append((triangle, coordinates))
    if not triangles:
        return None, footprint.area
    cover = shapely.union_all([triangle for triangle, _ in triangles])
    total = sum(triangle.area for triangle, _ in triangles)
    # Measure omission directly. Evaluate the geometric spill in tile-local metres
    # so a shared surveyed edge is not misclassified at large UTM coordinates.
    conserved = abs(footprint.area - cover.area - skipped)
    spill = translate(cover, -left, -bottom).difference(translate(footprint, -left, -bottom)).area
    overlap = abs(total - cover.area)
    height_error = max(height_errors)
    if max(conserved, spill, overlap) > 0.00001 or height_error > 0.00001:
        raise ValueError(f"{kind} {row}/{column}: surface area or terrain mismatch "
                         f"(conservation {conserved:.8g} m², spill {spill:.8g} m², "
                         f"overlap {overlap:.8g} m², height {height_error:.8g} m)")
    vertex_keys = sorted({point for _, points in triangles for point in points})
    indices = {point: index for index, point in enumerate(vertex_keys)}
    return {
        "name": f"berlin_road_{kind}_{row:04d}_{column:04d}",
        "kind": kind,
        "originUtm": anchor,
        "dayzXYZ": [anchor_e - FRAME[0], anchor_h, anchor_n - FRAME[1]],
        "vertices": [[e - anchor_e, n - anchor_n, ground.height(e, n) + offset - anchor_h]
                     for e, n in vertex_keys],
        "faces": [[indices[point] for point in points] for _, points in triangles],
        "sourceAreaM2": footprint.area,
        "meshedAreaM2": cover.area,
        "maxTerrainOffsetErrorM": height_error,
    }, skipped


def tessellate(geometry, ground, kind, omitted_faces=None, *, offset=OFFSET):
    if geometry.is_empty:
        return [], 0.
    west, south, east, north = geometry.bounds
    tiles = []
    omitted = 0.
    for row in range(math.floor((south - FRAME[1]) / TILE), math.ceil((north - FRAME[1]) / TILE)):
        bottom = FRAME[1] + TILE * row
        for column in range(math.floor((west - FRAME[0]) / TILE), math.ceil((east - FRAME[0]) / TILE)):
            left = FRAME[0] + TILE * column
            piece = geometry.intersection(box(left, bottom, left + TILE, bottom + TILE))
            if piece.area <= 0.:
                continue
            result, skipped = tile_mesh(piece, ground, kind, row, column, left, bottom, omitted_faces, offset=offset)
            omitted += skipped
            if result is not None:
                tiles.append(result)
    return tiles, omitted


def prepare(args):
    if args.index:
        with StreetIndex(args.index) as index:
            return prepare_window(args, index)
    return prepare_window(args)


def prepare_window(args, index=None):
    if index is None:
        manifest = check_manifest(args.survey)
        coverage = manifest["bounds"]
        sources = manifest["sources"]
        provenance = {"surveyManifestSha256": digest(args.survey)}
    else:
        coverage = index.metadata["boundsUtm"]
        sources = index.metadata["sources"]
        provenance = index_provenance(index)
    bounds = args.bounds or coverage
    if args.native_block:
        if index is None or tuple(coverage) != FRAME:
            raise ValueError("An aligned native street block requires the full Berlin street index")
        bounds = block_bounds(*args.native_block)
        provenance["nativeBlock"] = dict(zip(("row", "column"), args.native_block, strict=True))
    west, south, east, north = bounds
    sw, ss, se, sn = coverage
    if not (sw <= west < east <= se and ss <= south < north <= sn):
        raise ValueError("Choose a window covered by the verified road survey manifest")
    if (east - west) * (north - south) > 4_000_000:
        raise ValueError("Process one local survey window (up to 4 km²) at a time")
    scope = box(west, south, east, north)
    wet, bridge = load_exclusions(args.water, args.bridge, scope)
    terrain_sha = digest(args.terrain_wrp)
    trims = {}
    applied = []
    review = getattr(args, "sidewalk_cohort", None)
    if review is not None:
        if index is None:
            raise ValueError("A sidewalk cohort requires the exact indexed street source")
        trims, proof_sha = reviewed_sidewalk_trims(review, terrain_sha, index.receipt_sha256)
        provenance["sidewalkCohort"] = {"proofSha256": proof_sha, "appliedStreetFeatureIds": applied}

    sybelstrasse = None
    if getattr(args, "sybelstrasse_15_mask", False):
        if index is None:
            raise ValueError("The Sybelstraße 15 mask requires the exact indexed street source")
        key, mask, replacement, mask_provenance = reviewed_sybelstrasse_trim(
            HERE.parent / "native_build" / "proofs", args.terrain_wrp, terrain_sha, index
        )
        applied_area = mask.intersection(scope).area
        mask_provenance["appliedAreaInWindowM2"] = applied_area
        provenance["sybelstrasse15CarriagewayMask"] = mask_provenance
        if applied_area > 0.:
            sybelstrasse = key, replacement

    carriageway_holds = None
    if getattr(args, "charlottenburg_lower_road_hold", False):
        if index is None:
            raise ValueError("The Charlottenburg lower-road hold requires the exact indexed street source")
        holds, hold_provenance = reviewed_charlottenburg_hold(
            HERE.parent / "native_build" / "proofs", terrain_sha, index
        )
        carriageway_holds = {key: mask for key, mask in holds.items() if mask.intersection(scope).area > 0.}
        hold_provenance["appliedFeatureAreaM2"] = {
            key: mask.intersection(scope).area for key, mask in carriageway_holds.items()
        }
        provenance["charlottenburgLowerRoadHold"] = hold_provenance

    def features_for(source):
        if index is not None:
            for key, polygon in index.features(source, bounds):
                if source == "road_carriageways" and sybelstrasse is not None and key == sybelstrasse[0]:
                    yield key, sybelstrasse[1]
                elif source == "road_sidewalks" and key in trims:
                    replacement, expected_area = trims[key]
                    if abs(polygon.area - expected_area) > .00001 or replacement.difference(polygon).area > .00001:
                        raise ValueError(f"Reviewed sidewalk grows beyond its original survey: {key}")
                    if polygon.difference(replacement).intersection(scope).area > .00001:
                        applied.append(key)
                    yield key, replacement
                else:
                    yield key, polygon
        else:
            yield from scanned_features(sources[source], source, args.survey.resolve().parent, scope)

    provenance.update(terrainSha256=terrain_sha, waterSourceSha256=digest(args.water),
                      bridgeSourceSha256=[digest(path) for path in args.bridge])
    with NativeGround(args.terrain_wrp, FRAME) as ground:
        result, _ = mesh_window(bounds, scope, sources, features_for, wet, bridge, ground, provenance,
                                allow_empty=bool(args.native_block or carriageway_holds),
                                carriageway_holds=carriageway_holds)
    if args.out.exists():
        raise FileExistsError(args.out)
    with TemporaryDirectory(prefix=".survey-streets-", dir=args.out.parent) as temp:
        staged = Path(temp) / args.out.name
        write_mesh(staged, result)
        staged.rename(args.out)
    print(f"{len(result['tiles'])} tiles, {sum(len(row['faces']) for row in result['tiles'])} native surface triangles")


def index_provenance(index):
    return {"streetIndexReceiptSha256": index.receipt_sha256,
            "surveyLayerReceiptSha256": {name: proof["receiptSha256"]
                                         for name, proof in index.metadata["sources"].items()}}


def write_mesh(path, result):
    with path.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)
        file.write("\n")


def mesh_window(bounds, scope, sources, features_for, wet, bridge, ground, provenance, *, allow_empty=False,
                capture_boundaries=False, carriageway_holds=None):
    result = {
        "format": "berlin-terrain-street-meshes-1",
        "world": "berlinfull",
        "horizontalCrs": "EPSG:25833",
        "verticalCrs": "DHHN2016",
        "boundsUtm": list(bounds),
        "surfaceOffsetM": OFFSET,
        "sourceSurvey": "Berlin Straßenbefahrung 2014/2015",
        **provenance,
        "sourceStatus": "native_validation_pending",
        "layers": {},
        "tiles": [],
    }
    boundary_sources = {}
    for kind, geometry, details in surface_layers(sources, features_for, scope, wet, bridge,
                                                   carriageway_holds=carriageway_holds):
        omitted_faces = [] if capture_boundaries else None
        meshes, omitted = tessellate(geometry, ground, kind, omitted_faces)
        coverage = sum(tile["meshedAreaM2"] for tile in meshes)
        if abs(geometry.area - coverage - omitted) > 0.001:
            raise ValueError(f"{kind}: coverage across road tiles is inconsistent")
        details.update(meshedAreaM2=coverage, excludedTinyFragmentsM2=omitted,
                       nativeTileCount=len(meshes))
        result["layers"][kind] = details
        result["tiles"].extend(meshes)
        if capture_boundaries:
            boundary_sources[kind] = geometry, omitted_faces
    if not result["tiles"]:
        if not allow_empty:
            raise ValueError("No dry terrain-following surface lies in this window")
        result["sourceStatus"] = "no_dry_surveyed_surface"
    return result, boundary_sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--survey", type=Path)
    source.add_argument("--index", type=Path)
    for name in ("water", "terrain-wrp", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--bridge", type=Path, action="append", default=[])
    parser.add_argument("--sidewalk-cohort", type=Path, help="Use the reviewed sidewalk trims in this surveyed window")
    parser.add_argument("--sybelstrasse-15-mask", action="store_true",
                        help="Apply the recorded correction to the surveyed Sybelstraße 15 carriageway")
    parser.add_argument("--charlottenburg-lower-road-hold", action="store_true",
                        help="Withhold the two reviewed ground-draped carriageways beneath Charlottenburg station")
    window = parser.add_mutually_exclusive_group()
    window.add_argument("--bounds", type=float, nargs=4)
    window.add_argument("--native-block", type=int, nargs=2, metavar=("ROW", "COLUMN"))
    args = parser.parse_args()
    try:
        prepare(args)
    except (OSError, KeyError, ValueError, sqlite3.Error, shapely.GEOSException) as error:
        parser.exit(1, f"Survey road surfaces: {error}\n")


if __name__ == "__main__":
    main()
