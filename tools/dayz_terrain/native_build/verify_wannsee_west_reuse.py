#!/usr/bin/env python3
"""Bind the eastern two-tile handoff to the already signed western batch."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path


WEST = {f"lod2_{column}_5809" for column in range(374, 379)}
EAST = {"lod2_379_5809", "lod2_380_5809"}
OVERLAP = WEST - {"lod2_374_5809"}


def require(condition, note):
    if not condition:
        raise ValueError(note)


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def identity(path, model):
    return path, model["cityGmlId"], model["className"]


def frozen_tile(root, tile):
    path = root / "source/mlods" / ("LoD2" + tile[4:]) / "manifest.json"
    return {identity(row["nativeModelPath"].lower().replace("\\", "/"), row): row["sha256"]
            for row in load(path)["buildings"]}


def verify(east, fallback, west):
    east_receipt = east / "subset-proof.json"
    six_receipt = fallback / "compiler-input-proof.json"
    east_proof = load(east_receipt)
    require(digest(six_receipt) == east_proof["sixFallbackProofSha256"], "The six-tile fallback proof changed")
    western_source = west / "compiler-input-proof.json"
    require(digest(western_source) == east_proof["westInputProofSha256"], "The western input proof changed")

    signed = west / "native-signed-shards"
    proof_path = signed / "proof.json"
    index_path = signed / "shard/city-model-index.json"
    proof, index = load(proof_path), load(index_path)
    require(proof["cityModelIndexSha256"] == digest(index_path) and proof["verifiedNativeModelCount"] == 3794 and
            proof["exactPboMembersVerified"] == 3799 and proof["signatureVerifiedWithFixtureKey"] is True,
            "Western signing proof does not cover the expected five exact tiles")
    tiles = {tile["tile"]: tile for tile in index["tiles"]}
    archives = {f"berlin_city_{tile}.pbo" for tile in WEST}
    require(index["format"] == "berlin-city-model-index-1" and tiles.keys() == WEST and len(index["tiles"]) == len(WEST) and
            proof["archivesSha256"].keys() == archives and proof["physicsReadbackSha256"].keys() == WEST,
            "Western index, exact archive list, or native collision receipts changed")
    all_eastern_models = {key for tile in EAST for key in frozen_tile(east, tile)}
    eastern_paths = {path for path, _, _ in all_eastern_models}
    eastern_classes = {cls for _, _, cls in all_eastern_models}
    eastern_ids = {uid for _, uid, _ in all_eastern_models}
    require(len(eastern_paths) == len(eastern_classes) == len(eastern_ids) == 1872, "Duplicate eastern models")

    checked = {}
    for tile, data in sorted(tiles.items()):
        models = {identity(row["path"], row): row["mlodSha256"] for row in data["models"]}
        require(len(models) == len(data["models"]), f"Repeated western model identity: {tile}")
        path = signed / "verified" / f"berlin_city_{tile}.pbo"
        signatures = sorted(path.parent.glob(path.name + ".*.bisign"))
        require(len(signatures) == 1 and signatures[0].is_file() and
                digest(path) == proof["archivesSha256"][path.name], f"Changed signed western input: {tile}")
        native_receipt = signed / "physics" / f"{tile}.jsonl"
        require(digest(native_receipt) == proof["physicsReadbackSha256"][tile], f"Changed western collision proof: {tile}")
        require(not any(model in eastern_paths or uid in eastern_ids or cls in eastern_classes for model, uid, cls in models),
                f"Western tile overlaps an eastern building identity: {tile}")
        if tile in OVERLAP:
            require(models == frozen_tile(fallback, tile), f"Signed models do not have the same MLOD inputs as the six-tile fallback: {tile}")
        checked[tile] = {"models": len(models), "archive": path.name, "archiveSha256": proof["archivesSha256"][path.name],
                         "signatureSha256": digest(signatures[0]), "physicsReadbackSha256": proof["physicsReadbackSha256"][tile]}
    require(sum(record["models"] for record in checked.values()) == 3794 and sum(checked[tile]["models"] for tile in OVERLAP) == 2577,
            "Western signed inventory or overlapping count differs")
    return {"format": "berlin-wannsee-east-two-west-signed-handoff-1", "eastSubsetProofSha256": digest(east_receipt),
            "sixTileFallbackProofSha256": digest(six_receipt), "westernSignedProofSha256": digest(proof_path),
            "westernSignedModelIndexSha256": digest(index_path), "westernRetainedTiles": checked,
            "westernSignedTilesReplacingExactFallbackInputs": sorted(OVERLAP), "westernVerifiedEquivalentMlodInputs": 2577,
            "pendingEastTiles": sorted(EAST), "plannedCombinedUniqueTiles": len(WEST | EAST),
            "plannedCombinedUniqueModels": 3794 + 1872, "eastModelPathClassAndIdentityOverlap": [],
            "eastNativeCompilePending": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("east", "fallback", "west", "output"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    try:
        report = verify(args.east, args.fallback, args.west)
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(report, out, sort_keys=True, indent=2)
            out.write("\n")
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(1, f"Western signed handoff: {exc}\n")
    print("Five western signed tiles verified. Reuse four overlapping groups with 2,577 identical MLOD inputs.")


if __name__ == "__main__":
    main()
