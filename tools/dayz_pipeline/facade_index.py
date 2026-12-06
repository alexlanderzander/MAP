"""Evidence-first facade index for one surveyed DayZ building.

This module deliberately does not pretend a generated facade is photo-accurate.
A candidate image stays unverified until separately registered, licensed,
matched to a particular wall and validated against its surveyed geometry.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def _same_source(building: dict, record: dict, source_key: str) -> None:
    if record.get("building_id") != building["id"]:
        raise ValueError("Facade evidence belongs to a different building")
    if record.get(source_key) != building["source"]["archive_sha256"]:
        raise ValueError("Facade evidence belongs to a different LoD2 archive")


def generate(building: dict, context: dict, review: dict | None = None) -> dict:
    """Create an auditable per-edge index; do not infer photographic fidelity."""
    _same_source(building, context, "source_sha256")
    if review is not None:
        _same_source(building, review, "geometry_archive_sha256")

    footprint = building["footprint"]
    if len(footprint) < 3 or any(len(p) != 2 or not all(math.isfinite(v) for v in p) for p in footprint):
        raise ValueError("Invalid surveyed local footprint")
    surveyed = context.get("facade_edge_survey", [])
    by_edge = {row["edge_index"]: row for row in surveyed}
    if len(surveyed) != len(footprint) or set(by_edge) != set(range(len(footprint))):
        raise ValueError("Expected one unique survey record for each footprint edge")

    pictures = (review or {}).get("registered_facade_images", [])
    candidates: dict[int, list[dict]] = {i: [] for i in range(len(footprint))}
    for picture in pictures:
        index = picture.get("edge_index")
        if type(index) is not int or index not in candidates:
            raise ValueError("Photo candidate must identify a surveyed facade edge")
        digest = picture.get("sha256", "")
        licensed = bool(picture.get("source_url") and picture.get("license")
                        and isinstance(digest, str) and SHA256.fullmatch(digest))
        candidates[index].append({
            "source_url": picture.get("source_url"),
            "image_sha256": digest if isinstance(digest, str) else None,
            "license": picture.get("license"),
            "status": "needs_spatial_match_and_review" if licensed else "blocked_missing_rights_or_checksum",
        })

    sides: list[dict] = []
    for index, a in enumerate(footprint):
        b = footprint[(index + 1) % len(footprint)]
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        if length < 0.1:
            raise ValueError("Degenerate LoD2 footprint edge")
        survey = by_edge[index]
        sample_count, adjacent = survey["samples"], survey["adjacent_samples"]
        if not isinstance(sample_count, int) or sample_count <= 0 or not 0 <= adjacent <= sample_count:
            raise ValueError("Invalid neighbour occupancy samples")
        exposure = (sample_count - adjacent) / sample_count
        status = "party_wall" if exposure <= 0.1 else "partially_exposed" if exposure < 0.9 else "exposed"
        sides.append({
            "facade_id": f"{building['id']}:edge-{index}",
            "edge_index": index,
            "surveyed_ground_edge_local_m": [a, b],
            "length_m": round(length, 3),
            "bearing_deg": survey["outward_grid_bearing_deg"],
            "exposure_fraction_estimate": round(exposure, 4),
            "adjacent_building_ids": survey["neighbor_ids"],
            "visibility": status,
            "photo_candidates": candidates[index],
            "verified_photo_count": 0,
            "openings": {"state": "unobserved", "source": "not_yet_extracted_from_a_verified_photo"},
            "materials": {"state": "unobserved", "source": "not_yet_extracted_from_a_verified_photo"},
            "render_policy": "no_exterior_detail" if status == "party_wall" else "procedural_preview_only",
        })

    exposed = [s for s in sides if s["visibility"] != "party_wall"]
    return {
        "schema_version": 1,
        "building_id": building["id"],
        "world": building.get("world", "berlinfull"),
        "crs": building["crs"],
        "geometry_archive_sha256": building["source"]["archive_sha256"],
        "photo_authenticity": "unverified",
        "facades": sides,
        "quality_gate": {
            "exposed_facades": len(exposed),
            "party_walls": len(sides) - len(exposed),
            "photo_verified_facades": 0,
            "ready_for_photo_faithful_export": len(exposed) == 0,
            "reason": "No facade photograph has passed licensing, wall matching and projection verification"
                      if exposed else "No exposed facade was found",
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--building", required=True, type=Path, help="Enriched building.json")
    parser.add_argument("--neighbors", required=True, type=Path)
    parser.add_argument("--review", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    building = json.loads(args.building.read_text(encoding="utf-8"))
    context = json.loads(args.neighbors.read_text(encoding="utf-8"))
    review = json.loads(args.review.read_text(encoding="utf-8")) if args.review else None
    data = generate(building, context, review)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(data["quality_gate"]))


if __name__ == "__main__":
    main()
