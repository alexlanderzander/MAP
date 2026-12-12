"""Assemble an auditable, licensed procedural DayZ MLOD addon after animation export.

The source PBO is NOT a game-tested ODOL. No third-party reference-photo pixels
are copied. Keep source materials and the generated model.cfg/config.cpp intact.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_door_receipt(model_dir, door_plan, door_proof):
    """Check the exact animated MLOD and configs verified by the Rust exporter."""
    addon = model_dir/"door/addon"
    tile = addon/"lod2_391_5820"
    files = {
        "source_mlod_sha256": tile/(door_plan["name"]+".p3d"),
        "vehicle_config_sha256": addon/"config.cpp",
        "model_config_sha256": tile/"model.cfg",
        "door_plan_sha256": model_dir/"door-plan.json",
        "base_geometry_sha256": model_dir/"dayz-native-source.json",
        "model_manifest_sha256": model_dir/"native/manifest.json",
        "base_mlod_sha256": model_dir/"native/models"/(door_plan["name"]+".p3d"),
    }
    for key, file in files.items():
        if not file.is_file() or door_proof.get(key) != sha(file):
            raise ValueError(f"Door exporter receipt mismatch: {key}")
    if (door_proof.get("source_only") is not True
            or door_proof.get("roadway_unchanged") is not True
            or door_proof.get("original_geometry_unchanged") is not True
            or door_proof.get("world_anchor") != door_plan["dayzXYZ"]
            or door_proof.get("swept_dimensions") != door_plan["proof"]
            or door_proof.get("base_mlod_sha256") != door_plan["baseMlodSha256"]
            or door_proof.get("model_manifest_sha256") != door_plan["modelManifestSha256"]
            or door_proof.get("base_geometry_sha256") != door_plan["baseGeometrySha256"]):
        raise ValueError("Door exporter receipt does not agree with the source plan")


def test_verify_door_receipt():
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as directory:
        root = Path(directory)
        name = "test_house"
        files = {
            "source_mlod_sha256": "door/addon/lod2_391_5820/test_house.p3d",
            "vehicle_config_sha256": "door/addon/config.cpp",
            "model_config_sha256": "door/addon/lod2_391_5820/model.cfg",
            "door_plan_sha256": "door-plan.json",
            "base_geometry_sha256": "dayz-native-source.json",
            "model_manifest_sha256": "native/manifest.json",
            "base_mlod_sha256": "native/models/test_house.p3d",
        }
        receipt = {"source_only": True, "roadway_unchanged": True,
                   "original_geometry_unchanged": True, "world_anchor": [1, 2, 3],
                   "swept_dimensions": {"nativeAnimationTested": False}}
        for key, relative in files.items():
            file = root/relative
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(key.encode())
            receipt[key] = sha(file)
        plan = {"name": name, "dayzXYZ": [1, 2, 3], "proof": receipt["swept_dimensions"],
                "baseMlodSha256": receipt["base_mlod_sha256"],
                "modelManifestSha256": receipt["model_manifest_sha256"],
                "baseGeometrySha256": receipt["base_geometry_sha256"]}
        verify_door_receipt(root, plan, receipt)
        for key, relative in files.items():
            file = root/relative
            original = file.read_bytes()
            file.write_bytes(original + b"changed")
            try:
                verify_door_receipt(root, plan, receipt)
            except ValueError as error:
                if key not in str(error):
                    raise
            else:
                raise AssertionError(f"Modified {key} accepted")
            finally:
                file.write_bytes(original)
        for key, value in (("source_only", False), ("roadway_unchanged", False),
                           ("original_geometry_unchanged", False),
                           ("world_anchor", [3, 2, 1]), ("swept_dimensions", {}),
                           ("base_mlod_sha256", None)):
            try:
                verify_door_receipt(root, plan, {**receipt, key: value})
            except ValueError:
                pass
            else:
                raise AssertionError(f"Invalid receipt field accepted: {key}")
        verify_door_receipt(root, plan, receipt)
    print("Door exporter receipt regression: 15 cases passed")


def stage(model_dir: Path):
    meta = json.loads((model_dir/"validation.json").read_text(encoding="utf-8"))
    door_plan = json.loads((model_dir/"door-plan.json").read_text(encoding="utf-8"))
    door_proof = json.loads((model_dir/"door/door-source-proof.json").read_text(encoding="utf-8"))
    path = model_dir/"door/addon"
    pref = path/"$PBOPREFIX$"
    source = model_dir/"dayz-addons"
    if meta["survey_citygml_id"] != "DEBE01YYK00006AF" or meta["source_photo_used_as_texture"]:
        raise ValueError("Wrong official building or photo-based game texture")
    if door_plan["proof"]["nativeAnimationTested"] or door_proof["base_geometry_sha256"] != sha(model_dir/"dayz-native-source.json"):
        raise ValueError("Door source cannot be traced to its measured house")
    if door_proof["native_asset"] != door_plan["nativeModelPath"]:
        raise ValueError("Door identity mismatch")
    if not (path/"lod2_391_5820"/(door_plan["name"]+".p3d")).is_file():
        raise ValueError("Animated MLOD is missing")
    verify_door_receipt(model_dir, door_plan, door_proof)
    if pref.exists():
        raise ValueError("Unexpected addon prefix already exists")
    pref.write_text("riffy\\berlinfull\\models\\city", encoding="ascii")

    textures = sorted((source/"lod2_391_5820").glob("*.paa"))
    if len(textures) != 27:
        raise ValueError(f"Expected 9 CO, 9 DXT5/NOHQ and 9 SMDI material textures, got {len(textures)}")
    output = path/"lod2_391_5820"
    for src in textures:
        if not src.name.startswith(door_plan["name"]):
            raise ValueError("Unexpected addon texture filename")
        shutil.copy2(src, output/src.name)
    rvmat_files = sorted((source/"lod2_391_5820").glob("*_facade.rvmat"))
    if len(rvmat_files) != 9:
        raise ValueError(f"Missing native finish shaders: expected 9 RVMATs, got {len(rvmat_files)}")
    for rvmat in rvmat_files:
        shader=rvmat.read_text(encoding="ascii")
        if (not rvmat.name.startswith(door_plan["name"]) or "Stage1" not in shader
                or "Stage5" not in shader or "_smdi.paa" not in shader):
            raise ValueError(f"Unexpected DayZ shader source: {rvmat.name}")
        shutil.copy2(rvmat, output/rvmat.name)
    if not (output/"model.cfg").exists() or not (path/"config.cpp").exists():
        raise ValueError("Native door animation configurations were lost")
    spawner = {"Objects":[{
        "name": door_plan["className"], "pos": door_plan["dayzXYZ"], "ypr":[0,0,0],
        "scale":1.0, "enableCEPersistency":False,
    }]}
    (model_dir/"berlin-building-spawner.json").write_text(json.dumps(spawner,indent=2)+"\n")
    # The existing DayZServer acceptance harness requires geometry.json.
    # Preserve the original byte-for-byte JSON so its SHA-256 matches the
    # source hash recorded in the verified door plan.
    original_geometry = model_dir/"dayz-native-source.json"
    if sha(original_geometry) != door_plan["baseGeometrySha256"]:
        raise ValueError("Mission source JSON does not match the door plan")
    shutil.copyfile(original_geometry, model_dir/"geometry.json")
    files = [f for f in path.rglob("*") if f.is_file()]
    receipt = {
        "stage":"ANIMATED_MLOD_ADDON_READY_NOT_ODOL",
        "model_id":door_plan["id"],
        "animated_model":door_plan["name"],
        "textures":len(textures),
        "rvmat_shader_count":len(rvmat_files),
        "rvmat_shader_sha256":{p.name:sha(p) for p in rvmat_files},
        "roadway_present_in_source":True,
        "door_source_proof_sha256":sha(model_dir/"door/door-source-proof.json"),
        "game_runtime_verified":False,
        "files":{f.relative_to(path).as_posix():sha(f) for f in sorted(files)},
    }
    (model_dir/"source-add-on-report.json").write_text(json.dumps(receipt,indent=2)+"\n")
    print(json.dumps({key:receipt[key] for key in ("stage","model_id","textures")}))
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir",type=Path,required=True)
    test_verify_door_receipt()
    stage(parser.parse_args().model_dir)


if __name__=="__main__":
    main()
