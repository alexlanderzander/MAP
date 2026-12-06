"""Convert a GL tangent normal to DayZ NOHQ and bind it with a matte Super material."""

import io
import struct

import numpy as np
from PIL import Image


def facade_rvmat(source, stem, native_model_path):
    image = Image.open(source).convert("RGB")
    if any(s < 4 or s > 2048 or s & (s-1) for s in image.size):
        raise ValueError("NOHQ texture must be power-of-two, 4–2048 pixels")
    mips = []
    while min(image.size) >= 4:
        rgb = np.asarray(image).astype(np.float32) / 127.5 - 1.
        rgb /= np.maximum(np.linalg.norm(rgb,axis=2,keepdims=True),.0001)
        r,g,b = np.moveaxis(np.rint((rgb+1.)*127.5).astype(np.uint8),2,0)
        # GL +Y -> DirectX -Y. NOHQ stores inverted X in BC3 alpha and Y/Z in green/blue.
        rgba = np.stack([np.zeros_like(r),255-g,b,255-r],axis=-1)
        encoded = io.BytesIO()
        Image.fromarray(rgba).save(encoded,format="DDS",pixel_format="DXT5")
        data = encoded.getvalue()
        if data[84:88] != b"DXT5" or len(data[128:]) != image.width*image.height:
            raise ValueError("Unexpected DDS BC3 normal-map output")
        mips.append(struct.pack("<HH",*image.size)+len(data[128:]).to_bytes(3,"little")+data[128:])
        image = image.resize((image.width//2,image.height//2),Image.Resampling.BOX)
    swizzle = b"GGATZIWS"+struct.pack("<I",4)+bytes([5,4,2,3])
    offset = 2+len(swizzle)+12+64+2
    offsets = []
    for mip in mips:
        offsets.append(offset)
        offset += len(mip)
    table = b"GGATSFFO"+struct.pack("<I16I",64,*(offsets+[0]*(16-len(offsets))))
    stem.with_name(stem.name+"_nohq.paa").write_bytes(b"\x05\xff"+swizzle+table+b"\0\0"+b"".join(mips)+bytes(6))
    prefix = native_model_path.removesuffix(".p3d")
    stages = (prefix+"_nohq.paa","#(argb,8,8,3)color(0.5,0.5,0.5,1,DT)",
              "#(argb,8,8,3)color(0,0,0,0,MC)","#(argb,8,8,3)color(1,1,1,1,AS)",
              "#(argb,8,8,3)color(1,0.12,0.02,1,SMDI)","#(ai,64,64,1)fresnel(0.9,0.13)",
              "#(argb,8,8,3)color(0,0,0,1,CO)")
    settings = ['ambient[]={1,1,1,1};','diffuse[]={1,1,1,1};','forcedDiffuse[]={0,0,0,0};',
                'emmisive[]={0,0,0,1};','specular[]={0.07,0.07,0.07,1};','specularPower=10;',
                'PixelShaderID="Super";','VertexShaderID="Super";']
    for i,texture in enumerate(stages,1):
        uv = "none" if i == 6 else "tex"
        matrix = "" if uv == "none" else (
            " class uvTransform { aside[]={1,0,0}; up[]={0,1,0}; dir[]={0,0,0}; pos[]={0,0,0}; };")
        settings.append(f'class Stage{i} {{ texture="{texture}"; uvSource="{uv}";{matrix} }};')
    stem.with_name(stem.name+"_facade.rvmat").write_text("\n".join(settings)+"\n",encoding="ascii")
