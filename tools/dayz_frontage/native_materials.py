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
from normal_map import facade_rvmat, _normal_mips

from dayz_arch_model import NATIVE_FINISH, ID

# The RV engine's Super shader Stage5 expects SMDI: R=1,
# G=specular strength, B=glossiness (inverse roughness).
# These are original, inferred game-art settings, not measured reflectance.
SPECULAR_STRENGTH = {
    "brick": .14, "plaster": .10, "stone": .17, "trim": .16,
    "wood": .30, "glass": .64, "metal": .55, "roof": .18, "floor": .13,
}


# Opaque dielectric window proxy: use the stock DayZ land environment
# from Bohemia's DayZ-Samples Super material rather than a black Stage7.
# The Fresnel index is an inferred soda-lime glass value, not a survey.
# No alpha/transmission or actual engine appearance is claimed.
GLASS_FRESNEL = "#(ai,64,64,1)fresnel(1.5,0)"
GLASS_ENV = r"dz\data\data\env_land_co.paa"


def glass_reflection_profile(content: str) -> str:
    replacements = (
        ('#(ai,64,64,1)fresnel(0.9,0.13)', GLASS_FRESNEL),
        ('#(argb,8,8,3)color(0,0,0,1,CO)', GLASS_ENV),
        ('specular[]={0.07,0.07,0.07,1};', 'specular[]={0.25,0.25,0.25,1};'),
        ('specularPower=10;', 'specularPower=100;'),
    )
    for old, new in replacements:
        if content.count(old) != 1:
            raise ValueError(f"Glass: expected exactly one original setting {old}")
        content = content.replace(old, new)
    return content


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
    content = content.replace(old, texture)
    if key == "glass":
        content = glass_reflection_profile(content)
    rvmat.write_text(content, encoding="ascii")
    return paa.name


def _color_mips(image: Image.Image, *, srgb: bool):
    """Keep unquantized area means; encode only the emitted mip level."""
    yield image
    # RGB source channels are uint8, so decode the 256 possible sRGB
    # values once instead of evaluating a power for every source pixel.
    if srgb:
        codes = np.arange(256, dtype=np.float64) / 255.
        linear = np.where(codes <= .04045, codes / 12.92,
                          ((codes + .055) / 1.055) ** 2.4)
        mean = linear[np.asarray(image, dtype=np.uint8)]
    else:
        mean = np.asarray(image, dtype=np.float64)
    while min(mean.shape[:2]) > 4:
        height, width = mean.shape[:2]
        mean = mean.reshape(height//2, 2, width//2, 2, 3).mean(axis=(1, 3))
        if srgb:
            encoded = np.where(mean <= .0031308, mean * 12.92,
                               1.055 * mean ** (1/2.4) - .055)
            pixels = np.rint(encoded * 255)
        else:
            pixels = np.floor(mean + .5)
        yield Image.fromarray(np.uint8(np.clip(pixels, 0, 255)))


def write_paa(source: Path, target: Path, *, srgb: bool = False):
    image = Image.open(source).convert("RGB")
    if any(n < 4 or n > 1024 or n & (n-1) for n in image.size):
        raise ValueError("PAA requires power-of-two 4..1024 inputs")
    mips = []
    for image in _color_mips(image, srgb=srgb):
        buff = io.BytesIO()
        image.save(buff, format="DDS", pixel_format="DXT1")
        raw = buff.getvalue()
        if raw[84:88] != b"DXT1" or len(raw[128:]) != image.width*image.height//2:
            raise ValueError("DDS/BC1 encode failed")
        pixels = raw[128:]
        mips.append(struct.pack("<HH",*image.size)+len(pixels).to_bytes(3,"little")+pixels)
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


def audit_paa_pixels(data: bytes, source: Image.Image, *, normal: bool, srgb: bool = False) -> dict:
    """Independently decode every emitted BC mip and compare with its filtered source.

    The error budgets are pilot-specific, not official engine conformance.
    """
    cursor = 2
    while data[cursor:cursor+4] == b"GGAT":
        cursor += 12 + struct.unpack_from("<I", data, cursor+8)[0]
    cursor += 2
    rgb = source.convert("RGB")
    if normal:
        if np.any(np.linalg.norm(np.asarray(rgb, dtype=np.float32)/127.5-1., axis=-1) <= 1e-6):
            raise ValueError("Invalid source normal")
        levels = _normal_mips(rgb)
    else:
        levels = _color_mips(rgb, srgb=srgb)
    fourcc = int.from_bytes(b"DXT5" if normal else b"DXT1", "little")
    results = []
    for i, level in enumerate(levels):
        if normal:
            r,g,b = np.moveaxis(np.uint8(np.clip(np.rint((level+1.)*127.5),0,255)),2,0)
            expected = np.stack([np.zeros_like(r),255-g,b,255-r],axis=-1)
        else:
            pixels = np.asarray(level, dtype=np.uint8)
            expected = np.concatenate((pixels,np.full((*pixels.shape[:2],1),255,dtype=np.uint8)),axis=-1)
        height, width = expected.shape[:2]
        if cursor+7 > len(data) or struct.unpack_from("<HH",data,cursor) != (width,height):
            raise ValueError(f"PAA mip {i} does not match source resolution")
        length = int.from_bytes(data[cursor+4:cursor+7], "little")
        header = b"DDS " + struct.pack(
            "<31I", 124, 0x81007, height, width, length, 0, 0,
            *([0]*11), 32, 4, fourcc, 0, 0, 0, 0, 0, 0x1000, 0, 0, 0, 0)
        actual = np.asarray(Image.open(io.BytesIO(
            header + data[cursor+7:cursor+7+length])).convert("RGBA"))
        if normal and np.any(actual[:,:,0] != 0):
            raise ValueError(f"NOHQ mip {i} decoded red channel is not zero")
        if not normal and np.any(actual[:,:,3] != 255):
            raise ValueError(f"Opaque CO/SMDI mip {i} contains transparent pixels")
        delta = np.abs(actual.astype(np.int16)-expected.astype(np.int16))
        mae = delta.mean(axis=(0,1))
        p99 = np.quantile(delta,.99,axis=(0,1))
        if np.any(mae > 8) or np.any(p99 > 64):
            raise ValueError(f"PAA decoded mip {i} differs from source: MAE={mae}, p99={p99}")
        results.append({"dimensions":[width,height], "mae_rgba":mae.round(3).tolist(),
                        "p99_abs_error_rgba":p99.round(3).tolist()})
        cursor += 7+length
    if data[cursor:] != bytes(6):
        raise ValueError("PAA/source mip count mismatch")
    return {"base_mip_mae_rgba":results[0]["mae_rgba"],
            "base_mip_p99_abs_error_rgba":results[0]["p99_abs_error_rgba"],
            "decoded_mips":results}


def test_mip_filter_and_audit():
    """Small deterministic regression checks run before every material build."""
    tile = Image.fromarray(np.tile(np.array([[[0]*3,[255]*3],[[255]*3,[0]*3]], dtype=np.uint8),(4,4,1)))
    if list(_color_mips(tile, srgb=True))[-1].getpixel((0,0)) != (188,188,188):
        raise AssertionError("CO mip filtering must average in linear light")
    if list(_color_mips(tile, srgb=False))[-1].getpixel((0,0)) != (128,128,128):
        raise AssertionError("SMDI mip filtering must preserve linear channel data")
    # Two 2x2 subblocks have means of 0.5. Rounding them early would
    # produce a false value of 1 in the 4x4 average (true mean 0.25).
    pixels = np.zeros((16,16,3), dtype=np.uint8)
    pixels[0,0] = 2
    pixels[0,2] = 2
    if list(_color_mips(Image.fromarray(pixels), srgb=False))[-1].getpixel((0,0)) != (0,0,0):
        raise AssertionError("SMDI mip levels must not accumulate rounding errors")
    # Exercise every possible source code in a deterministic 16x16 image.
    # This compares the LUT-based implementation with the original per-pixel
    # transfer function, not another lookup table.
    ramp = np.arange(256,dtype=np.uint8).reshape(16,16)
    rgb = np.stack((ramp,255-ramp,np.roll(ramp,13)),axis=-1)
    original = rgb.astype(np.float64) / 255.
    original = np.where(original <= .04045, original / 12.92,
                        ((original + .055) / 1.055) ** 2.4)
    for i, mip in enumerate(list(_color_mips(Image.fromarray(rgb),srgb=True))[1:],1):
        factor = 2**i
        avg = original.reshape(16//factor,factor,16//factor,factor,3).mean(axis=(1,3))
        expected = np.rint(np.where(avg <= .0031308,avg * 12.92,
                                    1.055 * avg ** (1/2.4) - .055) * 255)
        np.testing.assert_array_equal(np.asarray(mip),expected.astype(np.uint8))
    # Check every emitted rectangular mip against a direct average of the
    # full-resolution source instead of a previously quantized level.
    pixels = np.random.default_rng(42).integers(0,256,(16,32,3),dtype=np.uint8)
    for srgb in (False,True):
        levels = list(_color_mips(Image.fromarray(pixels), srgb=srgb))
        if [m.size for m in levels] != [(32,16),(16,8),(8,4)]:
            raise AssertionError("Unexpected rectangular mip dimensions")
        original = pixels.astype(np.float64)
        if srgb:
            original /= 255.
            original = np.where(original <= .04045, original / 12.92,
                                ((original + .055) / 1.055) ** 2.4)
        for i,mip in enumerate(levels[1:],1):
            factor = 2**i
            h,w = pixels.shape[:2]
            avg = original.reshape(h//factor,factor,w//factor,factor,3).mean(axis=(1,3))
            if srgb:
                expected = np.rint(np.where(avg <= .0031308, avg * 12.92,
                                           1.055 * avg ** (1/2.4) - .055) * 255)
            else:
                expected = np.floor(avg + .5)
            np.testing.assert_array_equal(np.asarray(mip),expected.astype(np.uint8))
    # 4x4 BC1 block with a valid offset; deliberately corrupt its pointer,
    # payload length and terminator to ensure the audit fails closed.
    offset = 2+12+64+2
    valid = (b"\x01\xffGGATSFFO" + struct.pack("<I16I", 64, offset, *([0]*15))
             + b"\0\0" + struct.pack("<HH",4,4) + (8).to_bytes(3,"little")
             + bytes(8) + bytes(6))
    if audit_paa(valid, normal=False)["mip_count"] != 1:
        raise AssertionError("Valid minimal generated PAA rejected")
    # A structurally valid all-black BC1 payload must not be accepted as
    # a white source image: the original container audit alone cannot tell.
    audit_paa_pixels(valid, Image.new("RGB",(4,4),(0,0,0)), normal=False)
    try:
        audit_paa_pixels(valid, Image.new("RGB",(4,4),(255,255,255)), normal=False)
    except ValueError:
        pass
    else:
        raise AssertionError("Substituted BC1 payload accepted")
    # A distant mip can be corrupted while every offset and the base remain valid.
    # Build an independent two-level opaque white BC1 fixture.
    white_block = struct.pack("<HHI", 65535, 0, 0)
    base = struct.pack("<HH",8,8) + (32).to_bytes(3,"little") + white_block*4
    tail = struct.pack("<HH",4,4) + (8).to_bytes(3,"little") + white_block
    last = offset + len(base)
    chain = (b"\x01\xffGGATSFFO" + struct.pack("<I16I",64,offset,last,*([0]*14))
             + b"\0\0" + base + tail + bytes(6))
    white = Image.new("RGB",(8,8),(255,255,255))
    assert len(audit_paa_pixels(chain,white,normal=False,srgb=True)["decoded_mips"]) == 2
    damaged = chain[:last+7] + bytes(8) + chain[last+15:]
    assert audit_paa(damaged,normal=False)["mip_count"] == 2
    try:
        audit_paa_pixels(damaged,white,normal=False,srgb=True)
    except ValueError as exc:
        assert "mip 1" in str(exc)
    else:
        raise AssertionError("Corrupt distant BC1 mip accepted")
    for pos in (14, offset+4, len(valid)-1):
        damaged = bytearray(valid)
        damaged[pos] ^= 1
        try:
            audit_paa(bytes(damaged), normal=False)
        except ValueError:
            pass
        else:
            raise AssertionError("Corrupt PAA accepted")


def audit_super_rvmat(rvmat: str, virtual: str, *, glass: bool = False):
    """Check the generated Super shader contract before packaging source."""
    for shader in ("PixelShaderID", "VertexShaderID"):
        if re.findall(r'\b'+shader+r'\s*=\s*"([^"]+)"\s*;', rvmat) != ["Super"]:
            raise ValueError(f"{shader}: expected exactly one Super shader")
    declared = re.findall(r'\bclass\s+Stage(\d+)\b', rvmat)
    stages = re.findall(
        r'\bclass\s+Stage(\d+)\s*\{\s*texture\s*=\s*"([^"]+)"\s*;'
        r'\s*uvSource\s*=\s*"([^"]+)"\s*;', rvmat)
    if sorted(declared) != list("1234567") or len(stages) != 7:
        raise ValueError("Expected exactly Super stages 1 through 7")
    expected = (
        virtual+"_nohq.paa", "#(argb,8,8,3)color(0.5,0.5,0.5,1,DT)",
        "#(argb,8,8,3)color(0,0,0,0,MC)", "#(argb,8,8,3)color(1,1,1,1,AS)",
        virtual+"_smdi.paa", "#(ai,64,64,1)fresnel(0.9,0.13)",
        "#(argb,8,8,3)color(0,0,0,1,CO)")
    compact = re.sub(r"\s+", "", rvmat)
    if glass:
        expected = (*expected[:5], GLASS_FRESNEL, GLASS_ENV)
        if re.findall(r'\bspecular\[\]=([^;]+);', compact) != ["{0.25,0.25,0.25,1}"]:
            raise ValueError("Glass: unexpected or duplicate specular setting")
        if re.findall(r'\bspecularPower=([^;]+);', compact) != ["100"]:
            raise ValueError("Glass: unexpected or duplicate specular power")
    for number, texture, uv in stages:
        i = int(number)
        if texture != expected[i-1] or uv != ("none" if i == 6 else "tex"):
            raise ValueError(f"Super Stage{i}: unexpected texture or UV source")
        # Inspect the complete generated stage, including the nested transform.
        # A missing, duplicated or shifted transform can pass a header-only audit.
        matrix = ("classuvTransform{aside[]={1,0,0};up[]={0,1,0};"
                  "dir[]={0,0,0};pos[]={0,0,0};};") if uv == "tex" else ""
        canonical = f'classStage{i}{{texture="{texture}";uvSource="{uv}";{matrix}}};'
        if compact.count(canonical) != 1:
            raise ValueError(f"Super Stage{i}: invalid generated UV transform or stage body")


def test_super_rvmat_audit():
    # Minimal source fixture, independent of the material generator.
    virtual = "pilot/model"
    textures = (
        virtual+"_nohq.paa", "#(argb,8,8,3)color(0.5,0.5,0.5,1,DT)",
        "#(argb,8,8,3)color(0,0,0,0,MC)", "#(argb,8,8,3)color(1,1,1,1,AS)",
        virtual+"_smdi.paa", "#(ai,64,64,1)fresnel(0.9,0.13)",
        "#(argb,8,8,3)color(0,0,0,1,CO)")
    valid = 'PixelShaderID="Super"; VertexShaderID="Super";\n'
    for i, texture in enumerate(textures, 1):
        uv = "none" if i == 6 else "tex"
        matrix = ("class uvTransform { aside[]={1,0,0}; up[]={0,1,0}; "
                  "dir[]={0,0,0}; pos[]={0,0,0}; };") if uv == "tex" else ""
        valid += f'class Stage{i} {{ texture="{texture}"; uvSource="{uv}"; {matrix} }};\n'
    audit_super_rvmat(valid, virtual)
    glass = glass_reflection_profile(
        'specular[]={0.07,0.07,0.07,1}; specularPower=10;\n' + valid)
    audit_super_rvmat(glass, virtual, glass=True)
    for damaged_glass in (
        valid,
        glass.replace(r"dz\data\data\env_land_co.paa", textures[6]),
        glass.replace("fresnel(1.5,0)", "fresnel(0.9,0.13)"),
        glass.replace("specularPower=100;", "specularPower=10;"),
        glass + "specularPower=10;",
        glass.replace("0.25,0.25,0.25", "0,0,0"),
        glass + "specular[]={0,0,0,1};",
    ):
        try:
            audit_super_rvmat(damaged_glass, virtual, glass=True)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid glass reflection profile accepted")
    for damaged in (
        valid.replace("Stage7", "Stage8"),
        valid.replace("Stage7", "Stage6"),
        valid.replace('PixelShaderID="Super"', 'PixelShaderID="Normal"'),
        valid.replace('uvSource="none"', 'uvSource="tex"'),
        valid.replace(textures[3], textures[2]),
        valid.replace(textures[0], "other/nohq.paa"),
        valid+'class Stage8 {};',
        valid.replace("aside[]={1,0,0}", "aside[]={2,0,0}", 1),
        valid.replace("pos[]={0,0,0}", "pos[]={0.1,0,0}", 1),
        valid.replace("class uvTransform { aside[]={1,0,0}; up[]={0,1,0}; "
                      "dir[]={0,0,0}; pos[]={0,0,0}; };", "", 1),
        valid.replace('uvSource="none";', 'uvSource="none"; class uvTransform {};'),
        valid.replace('uvSource="tex";', 'uvSource="tex"; uvSource="none";', 1),
    ):
        try:
            audit_super_rvmat(damaged, virtual)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid Super material accepted")


def audit_materials(directory: Path, files: dict, model_path: str, source_dir: Path) -> dict:
    audit = {}
    for key, finish in NATIVE_FINISH.items():
        virtual = model_path.removesuffix(".p3d")
        if key != "brick":
            virtual += "_finish_" + finish
        rvmat = (directory/files[key+"_rvmat"]).read_text(encoding="ascii")
        try:
            audit_super_rvmat(rvmat, virtual, glass=key == "glass")
        except ValueError as exc:
            raise ValueError(f"{key}: {exc}") from exc
        for map_key, normal in ((key,False),(key+"_nohq",True),(key+"_smdi",False)):
            file = directory/files[map_key]
            data = file.read_bytes()
            audit[file.name] = audit_paa(data, normal=normal)
            source_name = key+"_co" if map_key == key else map_key
            with Image.open(source_dir/(source_name+".png")) as source:
                try:
                    audit[file.name].update(audit_paa_pixels(data, source, normal=normal, srgb=map_key == key))
                except ValueError as exc:
                    raise ValueError(f"{file.name}: {exc}") from exc
        if len({tuple(audit[files[k]]["dimensions"]) for k in (key,key+"_nohq",key+"_smdi")}) != 1:
            raise ValueError(f"{key}: inconsistent CO/NOHQ/SMDI resolutions")
    if len(audit) != 27:
        raise ValueError("Expected 27 unique and structurally valid PAA files")
    return audit


def bundle(model_dir: Path):
    test_mip_filter_and_audit()
    test_super_rvmat_audit()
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
    paa_audit = audit_materials(directory, files, building["nativeModelPath"], model_dir/"materials")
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
              "native_glass_profile": {"opaque": True, "environment": GLASS_ENV, "fresnel": GLASS_FRESNEL,
                                       "engine_verified": False},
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
