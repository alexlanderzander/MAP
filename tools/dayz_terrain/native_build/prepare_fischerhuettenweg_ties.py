#!/usr/bin/env python3
"""Stage short, supported connections to the prior surveyed Fischerhüttenweg roads."""

import argparse
from pathlib import Path
import sys

from shapely import union_all
from shapely.affinity import translate
from shapely.geometry import box

from package_catalog import file_sha256, read_json, write_json
from verify_city_wrp import require

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_roads"))
from prepare_fischerhuettenweg_crossing import AVUS_PLATE, LOWER_AXIS, UPPER_AXES, axis, get_features, local_frame
from prepare_huettenweg_crossing import RoadModel, sections
from prepare_street_batch import read_checkpoint
from prepare_street_surfaces import FRAME, OFFSET, NativeGround
from stage_street_mask_patch import bridge_mask, checked_header, footprint


BLOCK = (17, 11)
BRIDGE_FILES = ("highway", "lower", "railway")


def smooth(value):
    t = min(1., max(0., value))
    return t * t * (3. - 2. * t)


def ramp_geometry(frame, regular, mask, limits, original, ground):
    edge, join, inner, outer = limits
    begin, end = sorted((edge, join))
    clip = frame.projected(box(begin, -outer, end, outer))
    area = regular.intersection(clip).difference(mask)
    require(area.area > 1., "No surveyed ordinary pavement is available for the proposed connection")

    def grade(point):
        s, t = frame.point(*point)
        along = smooth((s - edge) / (join - edge))
        lateral = smooth((outer - abs(t)) / (outer - inner))
        old, new = original.height(*point), ground.height(*point)
        return new + OFFSET + along * lateral * (old - new)

    return area, grade


def build(args):
    source = read_json(args.crossing_proof)
    crossings = [args.bridge_source / f"{name}-geometry.json" for name in BRIDGE_FILES]
    known_geometry = {row["sourceGeometrySha256"] for row in source["independentModelAudit"]["models"]}
    require({file_sha256(path) for path in crossings} == known_geometry
            and source["terrainPatch"]["baseWrpSha256"] == file_sha256(args.base), "Unrecognized Fischerhüttenweg inputs")
    mask = union_all([bridge_mask(path) for path in crossings])
    _, receipt = checked_header(args.avus / "batch")
    checkpoint = read_checkpoint(args.avus / "batch", BLOCK, receipt, set())
    require(checkpoint is not None, "Missing verified original AVUS block")
    mesh = read_json(args.avus / "batch/r0017-c0011/mesh.json")
    regular = {kind: union_all([translate(footprint(r), *r["originUtm"][:2]) for r in mesh["tiles"] if r["kind"] == kind])
               for kind in ("carriageway", "sidewalk", "cycleway")}
    axes = get_features(args.avus / "detailnetz-region.json")
    deck = get_features(args.avus / "alkis-structures.json")[AVUS_PLATE]
    anchor = deck.centroid
    upper = local_frame(anchor, axis(axes, UPPER_AXES[0]))
    lower = local_frame(anchor, axis(axes, LOWER_AXIS))
    extents = (("a115-south", upper, (-72., -56., 17., 21.)),
               ("forest-west", lower, (-52., -44., 8., 12.)),
               ("forest-east", lower, (122., 112., 3., 6.)))
    model = RoadModel("berlin_fischerhuettenweg_grade_ties", [anchor.x, anchor.y, 52.])
    used = union_all([])
    observations = []
    with NativeGround(args.base, FRAME) as original, NativeGround(args.patched_ground, FRAME) as ground:
        for place, frame, limits in extents:
            edge, join, _, outer = limits
            extent = frame.projected(box(min(edge, join), -outer, max(edge, join), outer))
            available = union_all(list(regular.values())).intersection(extent).difference(used)
            support, grade = ramp_geometry(frame, available, mask, limits, original, ground)
            ordered = (("carriageway", "deck"), ("sidewalk", "stone"), ("cycleway", "deck"))
            occupied = union_all([])
            for kind, tint in ordered:
                area = regular[kind].intersection(support).difference(occupied)
                begin, end = sorted((edge, join))
                # Sample the original WRP breaklines in these narrow ribbons.
                # Closed slabs fill the height lost to the terrain cut.
                faces = list(sections(frame, area, (begin, begin, end, end), ground, repair=True))
                if faces:
                    gap = max(grade(p) - ground.height(*p) for face in faces for p in face)
                    depth = max(.17, gap + .08)
                    for face in faces:
                        model.add_slab(face, grade, depth, tint, collision=True)
                    observations.append({"connection": place, "streetKind": kind, "surveyedAreaM2": area.area,
                                         "roadwayFaces": len(faces), "supportDepthM": depth,
                                         "maximumGapAbovePatchedGroundM": gap})
                occupied = occupied.union(area)
            used = used.union(support)
    require(model.roadway["faces"] and {row["connection"] for row in observations} == {x[0] for x in extents},
            "One or more surveyed junction caps are missing")
    return model.data(), {"format": "berlin-fischerhuettenweg-road-ties-1", "nativeBlock": list(BLOCK),
                          "terrainSha256": file_sha256(args.patched_ground), "priorMeshSha256": checkpoint["meshSha256"],
                          "crossingGeometrySha256": [file_sha256(path) for path in crossings], "connections": observations,
                          "bands": [{"name": name, "outerStationM": limits[0], "innerStationM": limits[1]}
                                    for name, _, limits in extents]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "patched-ground", "bridge-source", "crossing-proof", "avus", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    require(not args.out.exists(), "Use a new junction source directory")
    geometry, proof = build(args)
    args.out.mkdir()
    file = args.out / "ties-geometry.json"
    write_json(file, geometry)
    proof["tiesGeometrySha256"] = file_sha256(file)
    write_json(args.out / "ties-proof.json", proof)
    print(f"Staged {len(geometry['roadway']['faces'])} surveyed connection faces")


if __name__ == "__main__":
    main()
