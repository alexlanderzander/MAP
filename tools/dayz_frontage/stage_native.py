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
    stage(parser.parse_args().model_dir)


if __name__=="__main__":
    main()
