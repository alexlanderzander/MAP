"""Convert a GL tangent normal to DayZ NOHQ and bind it with a matte Super material."""

from functools import cache
import io
import struct

import numpy as np
from PIL import Image


def _unit_normals(vectors):
    """Normalize vectors; fully cancelling samples use the neutral +Z normal."""
    length = np.linalg.norm(vectors, axis=-1, keepdims=True)
    valid = length > 1e-6
    result = np.divide(vectors, length, out=np.zeros_like(vectors), where=valid)
    result[..., 2] = np.where(valid[..., 0], result[..., 2], 1.)
    return result


def _normal_mips(pixels):
    """Retain float area means until encoding, not repeatedly rounded RGB mips."""
    mean = _unit_normals(np.asarray(pixels, dtype=np.float32) / 127.5 - 1.)
    while min(mean.shape[:2]) >= 4:
        yield _unit_normals(mean)
        height, width = mean.shape[:2]
        if min(height, width) == 4:
            break
        mean = mean.reshape(height//2, 2, width//2, 2, 3).mean(axis=(1, 3))


@cache
def _test_normal_mips():
    """Deterministic regression checks, run once per material-build process."""
    cancel = np.array([[[1., 0., 0.], [-1., 0., 0.]]], dtype=np.float32)
    np.testing.assert_array_equal(_unit_normals(cancel.mean(axis=1)), [[0., 0., 1.]])
    pixels = np.tile(np.array([255, 128, 128], dtype=np.uint8), (16, 16, 1))
    pixels[::2, ::2] = [0, 127, 127]
    pixels[1::2, ::2] = [0, 127, 127]
    pixels[8:, 8:] = [128, 128, 255]
    levels = list(_normal_mips(pixels))
    np.testing.assert_array_equal([level.shape[:2] for level in levels], [(16,16),(8,8),(4,4)])
    expected = _unit_normals(levels[0].reshape(4,4,4,4,3).mean(axis=(1,3)))
    np.testing.assert_allclose(levels[-1], expected, atol=1e-6)
    for level in levels:
        np.testing.assert_allclose(np.linalg.norm(level, axis=-1), 1., atol=1e-6)


def _refine_bc3_color(rgba, dds):
    """Try green-extreme RGB565 endpoints; keep only independently decoded improvements."""
    h,w=rgba.shape[:2]
    def blocks(pixels):
        return pixels.reshape(h//4,4,w//4,4,-1).transpose(0,2,1,3,4).reshape(-1,16,pixels.shape[-1])
    source=blocks(rgba[...,1:3]).astype(np.int32)
    original=np.frombuffer(dds[128:],dtype=np.uint8).reshape(-1,16)
    ids=np.arange(len(source))
    low=source[ids,source[:,:,0].argmin(axis=1)]
    high=source[ids,source[:,:,0].argmax(axis=1)]
    def pack(gb):
        return ((gb[:,0]*63+127)//255 << 5) | ((gb[:,1]*31+127)//255)
    e0,e1=pack(high),pack(low)
    def unpack(e):
        g,b=(e>>5)&63,e&31
        return np.stack([(g<<2)|(g>>4),(b<<3)|(b>>2)],axis=1)
    a,b=unpack(e0),unpack(e1)
    # BC3 always uses the four-color RGB565 palette, regardless of endpoint order.
    palette=np.stack([a,b,(2*a+b)//3,(a+2*b)//3],axis=1)
    error=((source[:,:,None,:]-palette[:,None,:,:])**2).sum(axis=-1)
    index=error.argmin(axis=-1).astype(np.uint32)
    bits=np.sum(index << (2*np.arange(16,dtype=np.uint32)),axis=1,dtype=np.uint32)
    candidate=original.copy()
    candidate[:,8:10]=e0.astype('<u2').view(np.uint8).reshape(-1,2)
    candidate[:,10:12]=e1.astype('<u2').view(np.uint8).reshape(-1,2)
    candidate[:,12:16]=bits.astype('<u4').view(np.uint8).reshape(-1,4)
    def score(payload):
        with Image.open(io.BytesIO(dds[:128]+payload.tobytes())) as im:
            actual=blocks(np.asarray(im.convert('RGBA'))[...,1:3]).astype(np.int32)
        return ((source-actual)**2).sum(axis=(1,2))
    better=score(candidate)<score(original)
    # Preserve the original alpha (normal X), size and all non-improving blocks.
    return dds[:128]+np.where(better[:,None],candidate,original).tobytes()


@cache
def _test_bc3_color_refinement():
    rng=np.random.default_rng(42)
    rgba=np.zeros((16,16,4),dtype=np.uint8)
    rgba[...,1]=rng.integers(30,220,(16,16))
    rgba[...,2]=rng.integers(160,256,(16,16))
    rgba[...,3]=rng.integers(30,220,(16,16))
    encoded=io.BytesIO()
    Image.fromarray(rgba).save(encoded,format="DDS",pixel_format="DXT5")
    old=encoded.getvalue()
    new=_refine_bc3_color(rgba,old)
    assert len(old)==len(new)
    np.testing.assert_array_equal(
        np.frombuffer(old[128:],np.uint8).reshape(-1,16)[:,:8],
        np.frombuffer(new[128:],np.uint8).reshape(-1,16)[:,:8])
    def error(raw):
        with Image.open(io.BytesIO(raw)) as im:
            decoded=np.asarray(im.convert("RGBA")).astype(np.int32)
        np.testing.assert_array_equal(decoded[...,0],0)
        return ((decoded-rgba)**2).reshape(4,4,4,4,4).sum(axis=(1,3,4))
    before,after=error(old),error(new)
    assert np.all(after<=before) and after.sum()<before.sum()


def facade_rvmat(source, stem, native_model_path):
    _test_normal_mips()
    _test_bc3_color_refinement()
    image = Image.open(source).convert("RGB")
    if any(s < 4 or s > 2048 or s & (s-1) for s in image.size):
        raise ValueError("NOHQ texture must be power-of-two, 4–2048 pixels")
    mips = []
    for rgb in _normal_mips(image):
        height, width = rgb.shape[:2]
        r,g,b = np.moveaxis(np.uint8(np.clip(np.rint((rgb+1.)*127.5), 0, 255)),2,0)
        # GL +Y -> DirectX -Y. NOHQ stores inverted X in BC3 alpha and Y/Z in green/blue.
        rgba = np.stack([np.zeros_like(r),255-g,b,255-r],axis=-1)
        encoded = io.BytesIO()
        Image.fromarray(rgba).save(encoded,format="DDS",pixel_format="DXT5")
        data = encoded.getvalue()
        if data[84:88] != b"DXT5" or len(data[128:]) != width*height:
            raise ValueError("Unexpected DDS BC3 normal-map output")
        data = _refine_bc3_color(rgba, data)
        mips.append(struct.pack("<HH",width,height)+len(data[128:]).to_bytes(3,"little")+data[128:])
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
