"""Convert self-generated textures to DayZ-native PAA and static house config.

This creates SOURCE addons, not a game-ready ODOL release. Bohemia Binarize,
animated doors, and a real DayZServer test still require their own gates.
"""
from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import re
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


def mip_downsample(image: Image.Image, *, srgb: bool) -> Image.Image:
    """Filter CO in linear light; SMDI channels are linear material data."""
    if not srgb:
        return image.resize((image.width//2, image.height//2), Image.Resampling.BOX)
    pixels = np.asarray(image, dtype=np.float64) / 255.
    linear = np.where(pixels <= .04045, pixels / 12.92,
                      ((pixels + .055) / 1.055) ** 2.4)
    average = linear.reshape(image.height//2, 2, image.width//2, 2, 3).mean(axis=(1, 3))
    encoded = np.where(average <= .0031308, average * 12.92,
                       1.055 * average ** (1/2.4) - .055)
    return Image.fromarray(np.uint8(np.clip(np.rint(encoded * 255), 0, 255)))


def write_paa(source: Path, target: Path, *, srgb: bool = False):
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
        image = mip_downsample(image, srgb=srgb)
    pointer = 2+12+64+2
    offsets=[]
    for mip in mips:
        offsets.append(pointer)
        pointer+=len(mip)
    tag = b"GGATSFFO"+struct.pack("<I16I",64,*(offsets+[0]*(16-len(offsets))))
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_bytes(b"\x01\xff"+tag+b"\0\0"+b"".join(mips)+bytes(6))


def audit_paa(data: bytes, *, normal: bool) -> dict:
    """Validate the complete generated PAA source container, not engine acceptance."""
    expected_magic = b"\x05\xff" if normal else b"\x01\xff"
    if data[:2] != expected_magic:
        raise ValueError("Wrong PAA compression format")
    cursor = 2
    tags = {}
    while data[cursor:cursor+4] == b"GGAT":
        if cursor + 12 > len(data):
            raise ValueError("Truncated PAA tag")
        tag = data[cursor:cursor+8]
        size = struct.unpack_from("<I", data, cursor+8)[0]
        cursor += 12
        if tag in tags or cursor + size > len(data):
            raise ValueError("Duplicate or truncated PAA tag")
        tags[tag] = data[cursor:cursor+size]
        cursor += size
    expected_tags = {b"GGATSFFO", b"GGATZIWS"} if normal else {b"GGATSFFO"}
    if set(tags) != expected_tags or len(tags[b"GGATSFFO"]) != 64:
        raise ValueError("Invalid generated PAA tag set or mip table")
    if normal and tags[b"GGATZIWS"] != bytes([5,4,2,3]):
        raise ValueError("Wrong NOHQ swizzle")
    if data[cursor:cursor+2] != b"\0\0":
        raise ValueError("Expected unpaletted PAA")
    cursor += 2
    offsets = struct.unpack("<16I", tags[b"GGATSFFO"])
    active = [offset for offset in offsets if offset]
    if not active or tuple(active + [0]*(16-len(active))) != offsets:
        raise ValueError("Invalid PAA mip offset ordering")
    dimensions = []
    for offset in active:
        if offset != cursor or cursor + 7 > len(data):
            raise ValueError("PAA mip pointer outside its expected record")
        width, height = struct.unpack_from("<HH", data, cursor)
        if any(n < 4 or n > 2048 or n & (n-1) for n in (width, height)):
            raise ValueError("Invalid PAA mip dimensions")
        if dimensions and (width, height) != tuple(n//2 for n in dimensions[-1]):
            raise ValueError("PAA mip sequence does not halve")
        length = int.from_bytes(data[cursor+4:cursor+7], "little")
        expected = width*height if normal else width*height//2
        if length != expected or cursor+7+length > len(data):
            raise ValueError("Invalid PAA compressed mip length")
        dimensions.append((width,height))
        cursor += 7+length
    if min(dimensions[-1]) != 4 or data[cursor:] != bytes(6):
        raise ValueError("Incomplete generated mip chain or unexpected trailer")
    return {"format": "DXT5/NOHQ" if normal else "DXT1",
            "dimensions": list(dimensions[0]), "mip_count": len(dimensions),
            "bytes": len(data)}


def test_mip_filter_and_audit():
    """Small deterministic regression checks run before every material build."""
    tile = Image.fromarray(np.array([[[0]*3,[255]*3],[[255]*3,[0]*3]], dtype=np.uint8))
    if mip_downsample(tile, srgb=True).getpixel((0,0)) != (188,188,188):
        raise AssertionError("CO mip filtering must average in linear light")
    if mip_downsample(tile, srgb=False).getpixel((0,0)) != (128,128,128):
        raise AssertionError("SMDI mip filtering must preserve linear channel data")
    # 4x4 BC1 block with a valid offset; deliberately corrupt its pointer,
    # payload length and terminator to ensure the audit fails closed.
    offset = 2+12+64+2
    valid = (b"\x01\xffGGATSFFO" + struct.pack("<I16I", 64, offset, *([0]*15))
             + b"\0\0" + struct.pack("<HH",4,4) + (8).to_bytes(3,"little")
             + bytes(8) + bytes(6))
    if audit_paa(valid, normal=False)["mip_count"] != 1:
        raise AssertionError("Valid minimal generated PAA rejected")
    for pos in (14, offset+4, len(valid)-1):
        damaged = bytearray(valid)
        damaged[pos] ^= 1
        try:
            audit_paa(bytes(damaged), normal=False)
        except ValueError:
            pass
        else:
            raise AssertionError("Corrupt PAA accepted")


def audit_materials(directory: Path, files: dict, model_path: str) -> dict:
    audit = {}
    for key, finish in NATIVE_FINISH.items():
        virtual = model_path.removesuffix(".p3d")
        if key != "brick":
            virtual += "_finish_" + finish
        rvmat = (directory/files[key+"_rvmat"]).read_text(encoding="ascii")
        stages = re.findall(r'class Stage(\d+)\s*\{\s*texture="([^"]+)"', rvmat)
        if len(stages) != 7 or len(dict(stages)) != 7:
            raise ValueError(f"{key}: incomplete or duplicate shader stages")
        stages = dict(stages)
        if (stages.get("1") != virtual+"_nohq.paa"
                or stages.get("5") != virtual+"_smdi.paa"):
            raise ValueError(f"{key}: RVMAT references a wrong normal or specular map")
        for map_key, normal in ((key,False),(key+"_nohq",True),(key+"_smdi",False)):
            file = directory/files[map_key]
            audit[file.name] = audit_paa(file.read_bytes(), normal=normal)
        if len({tuple(audit[files[k]]["dimensions"]) for k in (key,key+"_nohq",key+"_smdi")}) != 1:
            raise ValueError(f"{key}: inconsistent CO/NOHQ/SMDI resolutions")
    if len(audit) != 27:
        raise ValueError("Expected 27 unique and structurally valid PAA files")
    return audit


def bundle(model_dir: Path):
    test_mip_filter_and_audit()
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
        write_paa(model_dir/"materials"/(key+"_co.png"),dst,srgb=True)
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
    paa_audit = audit_materials(directory, files, building["nativeModelPath"])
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
              "co_mip_filter":"linear-light sRGB", "smdi_mip_filter":"linear data",
              "paa_source_audit":paa_audit,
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
