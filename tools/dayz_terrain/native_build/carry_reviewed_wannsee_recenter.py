#!/usr/bin/env python3
"""Carry the exact engine-tested Wannsee water record into a newer editable Berlin world."""

import argparse
from hashlib import sha256
from mmap import ACCESS_READ, mmap
from pathlib import Path
from tempfile import TemporaryDirectory

from package_catalog import MODEL_LIST, model_paths, read_json, require_new, write_json
from verify_city_wrp import digest, objects, prefix_end, require


COPY_BLOCK = 1024 * 1024


def record_by_id(path, wanted):
    with path.open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as data:
        hits = [(model, raw) for key, model, _, raw in objects(data, prefix_end(data)) if key == wanted]
    require(len(hits) == 1, f"Expected a unique WRP object {wanted} in {path.name}")
    return hits[0]


def replace_world(parent, destination, object_id, original, replacement):
    count = 0
    updated = 0
    with parent.open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as data, destination.open("xb") as out:
        start = prefix_end(data)
        for offset in range(0, start, COPY_BLOCK):
            out.write(data[offset:min(offset + COPY_BLOCK, start)])
        for key, _, _, raw in objects(data, start):
            count += 1
            if key == object_id:
                require(raw == original, "Newer world changed the already tested original water record")
                out.write(replacement)
                updated += 1
            else:
                out.write(raw)
        out.write(data[-56:])
    require(updated == 1, "Expected one water record replacement")
    return count


def verify_retained(parent, successor, object_id, replacement):
    with parent.open("rb") as before, successor.open("rb") as after, \
            mmap(before.fileno(), 0, access=ACCESS_READ) as left, mmap(after.fileno(), 0, access=ACCESS_READ) as right:
        start = prefix_end(left)
        require(start == prefix_end(right) and left[-56:] == right[-56:],
                "Terrain, materials or world terminator changed during the water carry")
        for offset in range(0, start, COPY_BLOCK):
            stop = min(offset + COPY_BLOCK, start)
            require(left[offset:stop] == right[offset:stop], "Terrain or materials changed during the water carry")
        for prior, current in zip(objects(left, start), objects(right, start), strict=True):
            require(current[0] == prior[0] and current[3] == (replacement if prior[0] == object_id else prior[3]),
                    f"Unrelated editable object changed: {prior[0]}")


def carry(args):
    require_new(args.output)
    comparison_path = args.trial / "ab-result.json"
    source_path = args.trial / "editable-world/proof.json"
    compilation_path = args.trial / "b-world-signed/package-proof.json"
    verification_path = args.trial / "b-engine/verification.json"
    target_path = args.parent / "proof.json"
    comparison, tested, signed, verification, target = map(read_json, (comparison_path, source_path, compilation_path,
                                                                      verification_path, target_path))
    require(comparison["originalWouldNotSwim"] is True and comparison["replacementNativeSwimAndReturn"] is True
            and comparison["releaseApproval"] is signed["releaseApproval"] is target["releaseApproval"] is False
            and verification["allReviewedRoutesPassed"] is True
            and comparison["replacementVerificationSha256"] == digest(verification_path)
            and verification["packageProofSha256"] == digest(compilation_path)
            and verification["terrainArchiveSha256"] == signed["archives_sha256"]["berlinfull.pbo"]
            and verification["compiledWrpSha256"] == signed["wrp_sha256"]
            and signed["editableWrpSha256"] == tested["editableWrpSha256"]
            and tested["unchangedOtherRecords"] + 1 == tested["editableObjectCount"],
            "Expected a signed one-object water repair with matched passing native swim evidence")
    original, edited = tested["originalPlacement"], tested["diagnosticReplacement"]
    object_id = original["objectId"]
    require(object_id == edited["mustReplaceOneExistingObjectId"], "Mismatched water placement identity")
    parent_wrp, corrected = args.parent / "berlinfull.wrp", args.trial / "editable-world/berlinfull.wrp"
    require(digest(parent_wrp) == target["editableWrpSha256"] and digest(corrected) == tested["editableWrpSha256"],
            "An editable input differs from its verified receipt")
    old_path, previous_raw = record_by_id(parent_wrp, object_id)
    new_path, replacement_raw = record_by_id(corrected, object_id)
    require(old_path == original["model"] == signed["retiredTerrainModel"]
            and new_path == edited["uniqueModel"] == signed["replacementTerrainModel"], "Wrong old or tested water model")
    proof = tested["verifiedByteExactOutsideSingleRecord"]
    require(proof["onlyChangedRecordId"] == object_id and proof["candidateWrpSha256"] == tested["editableWrpSha256"]
            and sha256(previous_raw).hexdigest() == proof["originalRecordSha256"]
            and sha256(replacement_raw).hexdigest() == proof["replacementRecordSha256"], "Water transforms differ from the A/B pair")

    parent_listing = args.parent / MODEL_LIST
    require(digest(parent_listing) == target["modelListSha256"], "Changed current model inventory")
    models = set(model_paths(parent_listing))
    require(old_path in models and new_path not in models, "Unexpected inherited water model inventory")
    models.remove(old_path)
    models.add(new_path)
    with TemporaryDirectory(prefix="wannsee-recenter-carry-", dir=args.output.parent) as temp:
        output = Path(temp) / "world"
        output.mkdir()
        world = output / "berlinfull.wrp"
        count = replace_world(parent_wrp, world, object_id, previous_raw, replacement_raw)
        verify_retained(parent_wrp, world, object_id, replacement_raw)
        listing = output / MODEL_LIST
        listing.write_text("".join(f"{path}\n" for path in sorted(models)), encoding="utf-8")
        write_json(output / "proof.json", {
            "format": "berlin-verified-wannsee-water-placement-carry-1", "parentEditableWrpSha256": target["editableWrpSha256"],
            "parentPlacementProofSha256": digest(target_path), "replacementEditableProofSha256": digest(source_path),
            "replacementNativePackageProofSha256": digest(compilation_path), "replacementSwimComparisonSha256": digest(comparison_path),
            "onlyChangedObjectId": object_id, "retiredWaterModel": old_path, "replacementWaterModel": new_path,
            "editableWrpSha256": digest(world), "worldModelsSha256": digest(listing), "editableObjectCount": count,
            "retainedObjectRecordsByteExact": count - 1, "terrainAndMaterialsByteExact": True,
            "nativeSuccessorCompilationPending": True, "releaseApproval": False,
        })
        require_new(args.output)
        output.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("trial", "parent", "output"):
        parser.add_argument("--" + argument, type=Path, required=True)
    args = parser.parse_args()
    try:
        carry(args)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f"Cannot carry verified Wannsee model: {error}\n")


if __name__ == "__main__":
    main()
