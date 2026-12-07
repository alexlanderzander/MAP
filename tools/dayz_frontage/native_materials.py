"""Convert self-generated textures to DayZ-native PAA and static house config.

This creates SOURCE addons, not a game-ready ODOL release. Bohemia Binarize,
animated doors, and a real DayZServer test still require their own gates.
"""
from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import struct
import sys
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_pipeline"))
from normal_map import facade_rvmat

from dayz_arch_model import NATIVE_FINISH, ID

# The RV engine's Super shader Stage5 expects SMDI: R=1,
# G=specular strength, B=glossiness (inverse roughness).
# These are original, inferred game-art settings, not measured reflectance.
SPECULAR_STRENGTH = {
    "brick": .14, "plaster": .10, "stone": .17, "trim": .16,
    "wood": .30, "glass": .64, "metal": .55, "roof": .18, "floor": .13,
}


def stage_specular(model_dir, key, family, native_model_path):
    roughness = np.array(Image.open(model_dir/"materials"/(key+"_roughness.png")).convert("L"), dtype=np.float32)/255
    smdi = np.empty((*roughness.shape,3), dtype=np.uint8)
    smdi[:,:,0] = 255
    smdi[:,:,1] = np.uint8(np.rint(SPECULAR_STRENGTH[key]*(1-.30*roughness)*255))
    smdi[:,:,2] = np.uint8(np.rint((1-roughness)*255))
    png = model_dir/"materials"/(key+"_smdi.png")
    Image.fromarray(smdi).save(png)
    paa = family.with_name(family.name+"_smdi.paa")
    write_paa(png,paa)
    rvmat = family.with_name(family.name+"_facade.rvmat")
    content = rvmat.read_text(encoding="ascii")
    old = '#(argb,8,8,3)color(1,0.12,0.02,1,SMDI)'
    if content.count(old)!=1:
        raise ValueError(f"{key}: expected one procedural Stage5 SMDI")
    texture = native_model_path.removesuffix(".p3d")+"_smdi.paa"
    rvmat.write_text(content.replace(old,texture),encoding="ascii")
    return paa.name


def write_paa(source: Path, target: Path):
    image = Image.open(source).convert("RGB")
    if any(n < 4 or n > 1024 or n & (n-1) for n in image.size):
        raise ValueError("PAA requires power-of-two 4..1024 inputs")
    mips = []
    while min(image.size) >= 4:
        buff = io.BytesIO()
        image.save(buff, format="DDS", pixel_format="DXT1")
        raw = buff.getvalue()
        if raw[84:88] != b"DXT1" or len(raw[128:]) != image.width*image.height//2:
            raise ValueError("DDS/BC1 encode failed")
        pixels = raw[128:]
        mips.append(struct.pack("<HH",*image.size)+len(pixels).to_bytes(3,"little")+pixels)
        image = image.resize((image.width//2,image.height//2),Image.Resampling.BOX)
    pointer = 2+12+64+2
    offsets=[]
    for mip in mips:
        offsets.append(pointer)
        pointer+=len(mip)
    tag = b"GGATSFFO"+struct.pack("<I16I",64,*(offsets+[0]*(16-len(offsets))))
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_bytes(b"\x01\xff"+tag+b"\0\0"+b"".join(mips)+bytes(6))


def bundle(model_dir: Path):
    report=json.loads((model_dir/"validation.json").read_text(encoding="utf-8"))
    if report["survey_citygml_id"]!=ID or report["source_photo_used_as_texture"]:
        raise ValueError("Refuse unmatched geometry/photo textures")
    src=json.loads((model_dir/"dayz-native-source.json").read_text(encoding="utf-8"))
    building=src["buildings"][0]
    path=building["nativeModelPath"].replace("\\","/")
    relpath=Path(path)
    if not str(relpath).startswith("riffy/berlinfull/models/city/lod2_391_5820/"):
        raise ValueError("Unsafe P3D model reference")
    target=model_dir/"dayz-addons"
    target.mkdir(exist_ok=True,parents=True)
    (target/"$PBOPREFIX$").write_text("riffy\\berlinfull\\models\\city",encoding="ascii")
    directory=target/"lod2_391_5820"
    directory.mkdir(exist_ok=True)
    stem=directory/relpath.stem
    files={}
    for key,finish in NATIVE_FINISH.items():
        suffix="_co.paa" if key=="brick" else "_finish_"+finish+"_co.paa"
        dst=stem.with_name(stem.name+suffix)
        write_paa(model_dir/"materials"/(key+"_co.png"),dst)
        files[key]=dst.name
    # Native DayZ Super shader: add a genuine BC3/DXT5 NOHQ tangent-space
    # normal map, swizzle metadata and its staged .rvmat material.
    facade_rvmat(model_dir/"materials"/"brick_nohq.png",stem,building["nativeModelPath"])
    rvmat=stem.with_name(stem.name+"_facade.rvmat")
    nohq=stem.with_name(stem.name+"_nohq.paa")
    if not rvmat.is_file() or not nohq.is_file():
        raise ValueError("Missing game-native facade material and normal maps")
    files["brick_nohq"]=nohq.name
    files["brick_rvmat"]=rvmat.name
    files["brick_smdi"]=stage_specular(model_dir,"brick",stem,building["nativeModelPath"])
    # All DayZ native material finishes now receive a real NOHQ Stage1
    # (BC3 + SWIZ) and separate Super RVMAT, not merely a flat albedo PAA.
    for key, finish in NATIVE_FINISH.items():
        if key == "brick":
            continue
        family = stem.with_name(stem.name+"_finish_"+finish)
        facade_rvmat(model_dir/"materials"/(key+"_nohq.png"),family,
                     building["nativeModelPath"].removesuffix(".p3d")+"_finish_"+finish+".p3d")
        files[key+"_nohq"]=family.name+"_nohq.paa"
        files[key+"_rvmat"]=family.name+"_facade.rvmat"
        files[key+"_smdi"]=stage_specular(model_dir,key,family,
                       building["nativeModelPath"].removesuffix(".p3d")+"_finish_"+finish+".p3d")
        if not family.with_name(family.name+"_nohq.paa").is_file() or not family.with_name(family.name+"_facade.rvmat").is_file():
            raise ValueError(f"Incomplete DayZ native normal map for {key}")
    config=(
        "class CfgPatches {\n"
        "  class BerlinFull_Sophienstrasse5_Exterior {\n"
        "    units[] = {\""+building["className"]+"\"};\n"
        "    weapons[] = {};\n"
        "    requiredVersion = 0.1;\n"
        "    requiredAddons[] = {\"DZ_Data\"};\n"
        "  };\n"
        "};\n"
        "class CfgVehicles {\n"
        "  class HouseNoDestruct;\n"
        "  class "+building["className"]+": HouseNoDestruct {\n"
        "    scope = 1;\n"
        "    model = \""+building["nativeModelPath"]+"\";\n"
        "    displayName = \"Sophienstrasse 5 Exterior Prototype\";\n"
        "    // Static placeholder; no animated door action yet.\n"
        "  };\n"
        "};\n"
    )
    (target/"config.cpp").write_text(config,encoding="utf-8")
    manifest={"citygml_id":ID,"game_native_compilation":"NOT_PROVEN",
              "textures":files,"photo_pixels_included":False,
              "source_p3d_virtual_path":path,
              "required_lods":["Resolution","Geometry","View Geometry","Fire Geometry","Roadway","Memory"],
              "missing":["native ODOL Binarize","DayZ engine acceptance"],
              "native_facade_shader":"Super / NOHQ Stage1 + SMDI Stage5 for all 9 materials (ODOL validation pending)"}
    (target/"material_manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
    return manifest


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir",type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(bundle(args.model_dir),ensure_ascii=False))


if __name__=="__main__":
    main()
