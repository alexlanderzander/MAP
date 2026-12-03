#!/usr/bin/env python3
"""Reconcile unresolved city-model source cases against sealed LoD2 and ALKIS evidence."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit

from shapely.geometry import shape

terrain_tools = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(terrain_tools / name) for name in ("dayz_assets", "native_roads")]
from alkis_index import IDENTITY, FootprintIndex, _features, _source
from city_batch import sha256, write_json
from citygml import BLDG, GML, buildings, rings
from extract_city import alkis_plan_input, tile_record
from prepare_detailnetz import check_manifest, pages

from prepare_lod2_wall_solids import BRIDGE, CLASSIFICATION_SOURCE, WALL, wall_shape


FIELDS = ("class", "function", "usage", "measuredHeight", "storeysAboveGround", "storeysBelowGround")
SURFACES = ("GroundSurface", "WallSurface", "RoofSurface", "ClosureSurface")
FEATURE_FIELDS = ("bezeich", "gfk", "bezgfk", "aog", "aug", "des", "bezdes")


def read(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def city_cases(batch, archive_cache, plan, manifest):
    declared = plan["tiles"]
    tiles = manifest["tiles"]
    if (not declared or len({tile["id"] for tile in declared}) != len(declared)
            or len(tiles) != len(declared)
            or manifest["completedTiles"] != manifest["expectedTiles"]
            or manifest["expectedTiles"] != len(declared) or manifest["errors"]
            or manifest["requestedBounds"] != plan["requestedBounds"]
            or manifest["terrainWrpSha256"] != plan["terrainWrpSha256"]):
        raise ValueError("An issue ledger requires a completely processed geometry batch")
    sealed, cases = [], []
    for wanted, tile in zip(declared, tiles, strict=True):
        name, url, bounds = tile_record(wanted["id"])
        if (wanted["url"], tuple(wanted["bounds"])) != (url, bounds):
            raise ValueError(f"{name}: the plan does not name the surveyed Berlin tile")
        base = batch / name
        checkpoint = base / "tile-state.json"
        path = base / "coverage.json"
        state = read(checkpoint)
        coverage = read(path)
        coverage_hash = sha256(path)
        issues = coverage.pop("issues")
        if (base.is_symlink() or path.is_symlink() or checkpoint.is_symlink()
                or (tile["tile"], tile["sourceUrl"], tuple(tile["bounds"])) != (name, url, bounds)
                or state["sha256"]["coverage.json"] != coverage_hash or state["tile"] != tile
                or coverage != {key: value for key, value in tile.items() if key not in {"geometry", "placements"}}
                or len(issues) != coverage["counts"]["sourceIssues"]):
            raise ValueError(f"{name}: the coverage and geometry batch seals disagree")
        sealed.append({"tile": name, "tileStateSha256": sha256(checkpoint), "coverageSha256": coverage_hash,
                       "archiveSha256": coverage["sourceSha256"], "caseCount": len(issues)})
        if not issues:
            continue
        ids = {issue["id"] for issue in issues}
        if len(ids) != len(issues) or not all(isinstance(identifier, str) for identifier in ids):
            raise ValueError(f"{name}: invalid or repeated ID in the issue ledger")
        archive = archive_cache / f"{name}.zip"
        if archive.is_symlink() or sha256(archive) != coverage["sourceSha256"]:
            raise ValueError(f"{name}: the source ZIP differs from the original extraction")
        evidence = {}
        for building in buildings(archive):
            identifier = building.get(GML + "id", "")
            if identifier in ids:
                if identifier in evidence:
                    raise ValueError(f"{name}: repeated official CityGML ID {identifier}")
                evidence[identifier] = lod2_evidence(building)
        if evidence.keys() != ids:
            raise ValueError(f"{name}: a reported source case is missing from the original ZIP")
        cases.extend(dict(issue, tile=name, lod2=evidence[issue["id"]]) for issue in issues)
    if len(cases) != manifest["counts"]["sourceIssues"]:
        raise ValueError("The tile issue counts do not reconcile with the batch total")
    return sealed, cases


def lod2_evidence(building):
    fields = {name: [node.text for node in building.findall(BLDG + name) if node.text] for name in FIELDS}
    fields = {key: values for key, values in fields.items() if values}
    surfaces = {}
    for role in SURFACES:
        polygons, valid = 0, 0
        for surface in building.iter(BLDG + role):
            for polygon in surface.iter(GML + "Polygon"):
                polygons += 1
                try:
                    sides = list(rings(polygon))
                except ValueError:
                    continue
                valid += bool(sides and all(len(side) >= 3 for side in sides))
        surfaces[role] = {"polygons": polygons, "polygonsWithUsableCoordinateRings": valid}
    observed_codes = {value for field in ("class", "function", "usage") for value in fields.get(field, ())}
    known = observed_codes & {WALL, BRIDGE}
    infrastructure = {}
    if known == {WALL}:
        infrastructure["class"] = "wall"
        try:
            measured = wall_shape(building)
        except ValueError:
            measured = None
        infrastructure["closedSolid"] = measured is not None
        if measured is not None:
            footprint, (bottom, top), faces = measured
            infrastructure.update(footprintAreaM2=round(footprint.area, 4), boundsUtm=list(footprint.bounds),
                                  bottomMNHN=bottom, topMNHN=top, sourceFaces=faces)
    elif known == {BRIDGE}:
        infrastructure["class"] = "bridge"
    return {"names": [node.text for node in building.findall(GML + "name") if node.text],
            "fields": fields, "surfaces": surfaces, "infrastructure": infrastructure}


def join_alkis(index, plan, manifest, source_manifest, cases):
    source_plan, pages = _source(source_manifest)
    expected = alkis_plan_input(index, plan["requestedBounds"])
    if (plan["alkisIndex"] != expected or manifest["alkisIndex"] != expected
            or source_plan["sourceManifestSha256"] != expected["sourceManifestSha256"]):
        raise ValueError("The exact ALKIS index and source manifest must match the geometry batch")
    page_keys = defaultdict(set)
    for case in cases:
        rows = list(index.records(case["id"]))
        try:
            footprint = index.get(case["id"])
        except ValueError:
            footprint, status = None, "conflicting_exact_uuid_footprints"
        else:
            if footprint is not None:
                status = "valid_exact_uuid_footprint"
            elif rows:
                status = "unusable_exact_uuid_records"
            elif IDENTITY.fullmatch(case["id"]):
                status = "exact_uuid_absent"
            else:
                status = "invalid_uuid_key"
        records = []
        for row in rows:
            page_keys[row.source_page].add((row.feature_id, row.uuid))
            records.append({"featureId": row.feature_id, "sourcePage": row.source_page,
                            "footprintStatus": row.status})
        case["alkis"] = {"match": status, "records": records}
        if footprint is not None:
            case["alkis"].update(boundsUtm=list(footprint.bounds), areaM2=round(footprint.area, 4))

    fields = {}
    page_map = {page.relative: page for page in pages}
    for relative, wanted in page_keys.items():
        for feature in _features(page_map[relative]):
            props = feature["properties"]
            key = (feature["id"], props.get("uuid"))
            if key in wanted:
                fields[(relative, *key)] = {name: props[name] for name in FEATURE_FIELDS
                                             if name in props and props[name] not in ("", None)}
        if any((relative, *key) not in fields for key in wanted):
            raise ValueError(f"{relative}: the exact SQLite ALKIS record is missing from its original WFS page")
    for case in cases:
        for row in case["alkis"]["records"]:
            row["sourceFields"] = fields[(row["sourcePage"], row["featureId"], case["id"])]
    return expected


def join_structure_areas(path, cases):
    source = check_manifest(path)["sources"]["bridge_areas"]
    endpoint = urlsplit(source["url"])
    if ((endpoint.scheme, endpoint.netloc, endpoint.path) != ("https", "gdi.berlin.de", "/services/wfs/alkis")
            or parse_qs(endpoint.query).get("typeNames") != ["alkis:bauwerkeflaechen"]):
        raise ValueError("Expected the official Berlin ALKIS structure-area layer")
    wanted = {case["id"] for case in cases if case["id"]}
    matched, feature_ids = defaultdict(list), set()
    for feature in pages(path.resolve().parent, source):
        props = feature["properties"]
        identifier = props.get("uuid")
        if identifier not in wanted:
            continue
        if feature["id"] in feature_ids:
            raise ValueError(f"{feature['id']}: repeated exact structure-area match")
        feature_ids.add(feature["id"])
        row = {"featureId": feature["id"], "sourceFields": {name: props[name]
               for name in ("bwf", "bezbwf", "nam", "bezeich", "art", "bezart", "des", "bezdes")
               if props.get(name) not in ("", None)}}
        geometry = shape(feature["geometry"]) if feature["geometry"] is not None else None
        if geometry is not None and geometry.is_valid and not geometry.is_empty:
            row.update(boundsUtm=list(geometry.bounds), areaM2=round(geometry.area, 4))
        matched[identifier].append(row)
    for case in cases:
        case["alkisStructureAreas"] = sorted(matched.get(case["id"], ()), key=lambda row: row["featureId"])
    return {"sourceManifestSha256": sha256(path), "layer": "alkis:bauwerkeflaechen", "url": source["url"],
            "verifiedFeatureCount": source["expected_features"], "matchedCaseCount": sum(
                bool(case["alkisStructureAreas"]) for case in cases)}


def required_evidence(case):
    shape = case["lod2"]["infrastructure"]
    reason = case["reason"]
    match = case["alkis"]["match"]
    if shape.get("class") == "bridge":
        return "bridge_deck_and_roadway_evidence"
    if shape.get("class") == "wall":
        return "measured_wall_candidate_pending_placement_check" if shape["closedSolid"] else "wall_solid_source_required"
    if match == "conflicting_exact_uuid_footprints":
        return "conflicting_official_footprints_require_review"
    if reason in {"missing_surveyed_ground_polygon", "invalid_surveyed_ground_polygon"}:
        return "surveyed_footprint_or_verified_structure_class_required"
    if reason == "missing_usable_dayz_visual_geometry":
        return "validated_exterior_mesh_required"
    return "official_record_or_geometry_review_required"


def audit(args):
    plan_path = args.batch / "batch-plan.json"
    manifest_path = args.batch / "manifest.json"
    plan, manifest = read(plan_path), read(manifest_path)
    if (plan["format"], plan["version"], plan["mode"], manifest["format"], manifest["mode"], manifest["crs"]) != (
            "berlin-city-building-batch", 1, "geometry", "berlin-absolute-city-buildings-1", "geometry", "EPSG:25833"):
        raise ValueError("Expected the Berlin geometry batch and projected source ledger")
    sealed, cases = city_cases(args.batch, args.archive_cache, plan, manifest)
    with FootprintIndex(args.alkis_index) as index:
        inputs = join_alkis(index, plan, manifest, args.alkis_manifest, cases)
    structures = join_structure_areas(args.structures_manifest, cases) if args.structures_manifest else None
    for case in cases:
        case["requiredEvidence"] = required_evidence(case)
    return {
        "format": "riffy-berlin-city-source-case-ledger-1", "world": manifest["world"], "crs": manifest["crs"],
        "requestedBounds": manifest["requestedBounds"], "terrainWrpSha256": manifest["terrainWrpSha256"],
        "batchPlanSha256": sha256(plan_path), "cityManifestSha256": sha256(manifest_path),
        "alkisIndex": inputs, "structureAreas": structures, "classificationCatalog": CLASSIFICATION_SOURCE,
        "counts": {"tiles": len(sealed), "cases": len(cases), "byReason": dict(Counter(x["reason"] for x in cases)),
                   "byAlkisMatch": dict(Counter(x["alkis"]["match"] for x in cases)),
                   "byRequiredEvidence": dict(Counter(x["requiredEvidence"] for x in cases))},
        "tiles": sealed, "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("batch", "archive-cache", "alkis-index", "alkis-manifest", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--structures-manifest", type=Path,
                        help="Also join the checksummed official ALKIS structure-area layer by exact UUID")
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink() or args.output.resolve().is_relative_to(args.batch.resolve()):
        parser.error("Use a new report file outside the sealed geometry batch")
    try:
        report = audit(args)
        write_json(args.output, report)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(1, f"Source-case ledger: {error}\n")
    print(f"Recorded {report['counts']['cases']} source issues across {report['counts']['tiles']} tiles: {args.output}")


if __name__ == "__main__":
    main()
