#!/usr/bin/env python3
"""Berlin street furniture kit: recognisable, reusable, parametric DayZ models built from code.

  asset_kit.py --out DIR [--only NAME ...] [--preview]

Writes editable MLOD p3ds to DIR/riffy/berlinfull/models/kit/ and PNG textures to .../kit/data/ (convert to PAA with
ImageToPAA before binarizing), plus kit-bounds.json (model -> bbox, origin at the foot = ground contact) and, with
--preview, PNG previews.

Model frame while building: right handed, x right, y = front (faces the road after placement), z up, metres.
Written like Arma 3 Object Builder does: vertex (x, z, y), normals negated, v = 1 - v (Arma3ObjectBuilder/io/data_p3d.py).
LODs: 1.0 full, 3.0 reduced, shadow volume 10000, geometry 1e13, view geometry 6e15, fire geometry 7e15.
All shapes, colours and texts are drawn here (no third party assets); street sign layouts follow the StVO.
"""

import argparse
import json
import math
import struct
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

KIT = "riffy\\berlinfull\\models\\kit"
FONT = "C:/Windows/Fonts/arialbd.ttf"
FONT_REG = "C:/Windows/Fonts/arial.ttf"
# Berlin street name plates are set in an Erbar Grotesk variant since 1920; Osterbar (Peter Wiegel, SIL OFL 1.1) is a
# free digital revival of it. https://www.peter-wiegel.de/Fonts/Osterbar.zip
STREET_FONT = "E:/riffy-assets/incoming/fonts/osterbar/Osterbar.ttf"


def col(r, g, b):
    return f"#(argb,8,8,3)color({r:.3f},{g:.3f},{b:.3f},1,co)"


# Berlin colours
GAS_GREEN = col(0.12, 0.19, 0.15)        # cast iron gas lantern green (DB 6012-ish)
GALV = col(0.56, 0.58, 0.59)             # galvanised steel
ANTHRA = col(0.20, 0.21, 0.22)           # signal masts, bollards
BLACK = col(0.05, 0.05, 0.05)
BSR_ORANGE = col(0.95, 0.38, 0.03)
ALU_BACK = col(0.66, 0.67, 0.68)
LIT_GREEN = col(0.10, 0.24, 0.18)
WHITE = col(0.92, 0.92, 0.90)
CONCRETE = col(0.58, 0.57, 0.54)


# ---------------------------------------------------------------- mesh
class Mesh:
    def __init__(self):
        self.pts = []
        self.faces = []      # (idx tuple, uv tuple, normals tuple, texture, flat)

    def add(self, p):
        self.pts.append(tuple(float(c) for c in p))
        return len(self.pts) - 1

    def face(self, idx, uvs, normals, tex, flat=False):
        self.faces.append((tuple(idx), tuple(uvs), tuple(normals), tex, flat))

    def flat_face(self, idx, uvs, tex, inside=None):
        """flat polygon; orientation fixed so the normal points away from `inside` (a point inside the solid)"""
        p = [self.pts[i] for i in idx]
        n = norm(cross(sub(p[1], p[0]), sub(p[2], p[0])))
        if inside is not None:
            c = [sum(q[k] for q in p) / len(p) for k in range(3)]
            if dot(n, sub(c, inside)) < 0:
                idx, uvs, n = idx[::-1], uvs[::-1], tuple(-x for x in n)
        self.face(idx, uvs, [n] * len(idx), tex, True)

    def merge(self, other):
        off = len(self.pts)
        self.pts += other.pts
        for idx, uvs, ns, tex, flat in other.faces:
            self.faces.append((tuple(i + off for i in idx), uvs, ns, tex, flat))
        return self

    def transformed(self, f, fn=None):
        m = Mesh()
        m.pts = [f(p) for p in self.pts]
        fn = fn or (lambda n: n)
        m.faces = [(i, u, tuple(norm(fn(n)) for n in ns), t, fl) for i, u, ns, t, fl in self.faces]
        return m

    def bbox(self):
        return [min(p[k] for p in self.pts) for k in range(3)] + [max(p[k] for p in self.pts) for k in range(3)]


def sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def norm(a):
    l = math.sqrt(dot(a, a)) or 1.0
    return (a[0] / l, a[1] / l, a[2] / l)


def move(m, dx=0.0, dy=0.0, dz=0.0):
    return m.transformed(lambda p: (p[0] + dx, p[1] + dy, p[2] + dz))


def rot_z(m, a):
    c, s = math.cos(a), math.sin(a)
    r = lambda p: (c * p[0] - s * p[1], s * p[0] + c * p[1], p[2])
    return m.transformed(r, r)


def rot_x(m, a):
    c, s = math.cos(a), math.sin(a)
    r = lambda p: (p[0], c * p[1] - s * p[2], s * p[1] + c * p[2])
    return m.transformed(r, r)


def lathe(profile, segs, tex, cap_bottom=True, cap_top=True, urep=1.0, vscale=1.0, sides=None):
    """surface of revolution around z. profile: [(r, z)] bottom to top. sides: polygon count (4 = square lantern)."""
    m = Mesh()
    n = sides or segs
    off = math.pi / n if sides else 0.0
    ang = [2 * math.pi * k / n + off for k in range(n + 1)]
    rings = [[m.add((r * math.cos(a), r * math.sin(a), z)) for a in ang] for r, z in profile]
    vlen = [0.0]
    for (r0, z0), (r1, z1) in zip(profile, profile[1:]):
        vlen.append(vlen[-1] + math.hypot(r1 - r0, z1 - z0))
    for k, ((r0, z0), (r1, z1)) in enumerate(zip(profile, profile[1:])):
        dr, dz = r1 - r0, z1 - z0
        if abs(dr) < 1e-9 and abs(dz) < 1e-9:
            continue
        nr, nz = dz, -dr                                    # outward profile normal
        l = math.hypot(nr, nz)
        nr, nz = nr / l, nz / l
        for i in range(n):
            a0, a1 = ang[i], ang[i + 1]
            if sides:                                        # flat sides: one normal per side
                am = (a0 + a1) / 2
                na = nb = (nr * math.cos(am), nr * math.sin(am), nz)
            else:
                na = (nr * math.cos(a0), nr * math.sin(a0), nz)
                nb = (nr * math.cos(a1), nr * math.sin(a1), nz)
            u0, u1 = urep * i / n, urep * (i + 1) / n
            v0, v1 = vlen[k] / vscale, vlen[k + 1] / vscale
            idx = [rings[k][i], rings[k][i + 1], rings[k + 1][i + 1], rings[k + 1][i]]
            uvs = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
            nrm = [na, nb, nb, na]
            if r0 < 1e-6:
                idx, uvs, nrm = idx[1:], uvs[1:], nrm[1:]
            elif r1 < 1e-6:
                idx, uvs, nrm = idx[:3], uvs[:3], nrm[:3]
            m.face(idx, uvs, nrm, tex, bool(sides))
    for cap, (r, z), up in ((cap_bottom, profile[0], False), (cap_top, profile[-1], True)):
        if cap and r > 1e-6:
            c = m.add((0, 0, z))
            ring = rings[0] if not up else rings[-1]
            for i in range(n):
                idx = [c, ring[i], ring[i + 1]] if up else [c, ring[i + 1], ring[i]]
                uv = [(0.5, 0.5)] + [(0.5 + 0.5 * math.cos(ang[j]), 0.5 + 0.5 * math.sin(ang[j]))
                                     for j in ((i, i + 1) if up else (i + 1, i))]
                m.face(idx, uv, [(0, 0, 1 if up else -1)] * 3, tex, True)
    return m


def box(cx, cy, cz, sx, sy, sz, tex, uv_scale=None):
    """axis aligned box centred at (cx, cy, cz); uv 0..1 per side unless uv_scale (metres per uv unit)"""
    m = Mesh()
    hx, hy, hz = sx / 2, sy / 2, sz / 2
    v = [m.add((cx + dx * hx, cy + dy * hy, cz + dz * hz)) for dz in (-1, 1) for dy in (-1, 1) for dx in (-1, 1)]
    quads = [(0, 1, 3, 2), (4, 5, 7, 6), (0, 1, 5, 4), (2, 3, 7, 6), (0, 2, 6, 4), (1, 3, 7, 5)]
    for q in quads:
        uvs = [(0, 1), (1, 1), (1, 0), (0, 0)]
        m.flat_face([v[i] for i in q], uvs, tex, inside=(cx, cy, cz))
    return m


def plate(shape, w, h, front_tex, back_tex, thick=0.02, rim_tex=None):
    """sign plate in the x/z plane, front facing +y, centred on the origin. shape: circle, square, rect, triangle,
    triangle_down, octagon, diamond. Front uv maps the w x h box to 0..1."""
    if shape == "circle":
        outline = [(w / 2 * math.cos(2 * math.pi * k / 32), h / 2 * math.sin(2 * math.pi * k / 32)) for k in range(32)]
    elif shape in ("square", "rect"):
        outline = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
    elif shape == "triangle":
        outline = [(-w / 2, -h / 2), (w / 2, -h / 2), (0, h / 2)]
    elif shape == "triangle_down":
        outline = [(-w / 2, h / 2), (0, -h / 2), (w / 2, h / 2)][::-1]
    elif shape == "octagon":
        outline = [(w / 2 * math.cos(math.pi / 8 + k * math.pi / 4), h / 2 * math.sin(math.pi / 8 + k * math.pi / 4))
                   for k in range(8)]
    elif shape == "diamond":
        outline = [(0, -h / 2), (w / 2, 0), (0, h / 2), (-w / 2, 0)]
    else:
        raise ValueError(shape)
    m = Mesh()
    fr = [m.add((x, thick / 2, z)) for x, z in outline]
    bk = [m.add((x, -thick / 2, z)) for x, z in outline]
    uv = [(x / w + 0.5, z / h + 0.5) for x, z in outline]
    inside = (0, 0, 0)
    # fan triangulation (outlines are convex)
    for i in range(1, len(outline) - 1):
        m.flat_face([fr[0], fr[i], fr[i + 1]], [uv[0], uv[i], uv[i + 1]], front_tex, inside)
        m.flat_face([bk[0], bk[i], bk[i + 1]], [uv[0], uv[i], uv[i + 1]], back_tex, inside)
    n = len(outline)
    for i in range(n):
        j = (i + 1) % n
        m.flat_face([fr[i], fr[j], bk[j], bk[i]], [(0, 0), (1, 0), (1, 1), (0, 1)], rim_tex or back_tex, inside)
    return m


def tube(path, radii, segs, tex):
    """tube along a 3D polyline (parallel transported rings), closed at both ends"""
    m = Mesh()
    rings, centres = [], []
    t_prev = None
    ref = (0.0, 0.0, 1.0)
    for k, p in enumerate(path):
        a = path[max(k - 1, 0)]
        b = path[min(k + 1, len(path) - 1)]
        t = norm(sub(b, a))
        if t_prev is None:
            ref = (1.0, 0.0, 0.0) if abs(t[2]) > 0.9 else (0.0, 0.0, 1.0)
        u = norm(cross(t, ref))
        ref = norm(cross(u, t))
        t_prev = t
        w = cross(t, u)
        ring = []
        for i in range(segs + 1):
            ang = 2 * math.pi * i / segs
            d = tuple(math.cos(ang) * u[c] + math.sin(ang) * w[c] for c in range(3))
            ring.append((m.add(tuple(p[c] + radii[k] * d[c] for c in range(3))), d))
        rings.append(ring)
        centres.append(p)
    vacc = 0.0
    for k in range(len(path) - 1):
        seg = math.dist(path[k], path[k + 1])
        for i in range(segs):
            a, b = rings[k][i], rings[k][i + 1]
            c, d = rings[k + 1][i + 1], rings[k + 1][i]
            idx = [a[0], b[0], c[0], d[0]]
            nrm = [a[1], b[1], c[1], d[1]]
            p0, p1, p2 = (m.pts[j] for j in idx[:3])
            fn = cross(sub(p1, p0), sub(p2, p0))
            uv = [(i / segs, vacc), ((i + 1) / segs, vacc), ((i + 1) / segs, vacc + seg), (i / segs, vacc + seg)]
            if dot(fn, a[1]) < 0:
                idx, nrm, uv = idx[::-1], nrm[::-1], uv[::-1]
            m.face(idx[:3], uv[:3], nrm[:3], tex)
            m.face([idx[0], idx[2], idx[3]], [uv[0], uv[2], uv[3]], [nrm[0], nrm[2], nrm[3]], tex)
        vacc += seg
    for end in (0, len(path) - 1):
        c = m.add(centres[end])
        ring = rings[end]
        tdir = norm(sub(path[1], path[0])) if end == 0 else norm(sub(path[-1], path[-2]))
        out = tuple(-x for x in tdir) if end == 0 else tdir
        for i in range(segs):
            idx = [c, ring[i][0], ring[i + 1][0]]
            p0, p1, p2 = (m.pts[j] for j in idx)
            if dot(cross(sub(p1, p0), sub(p2, p0)), out) < 0:
                idx = idx[::-1]
            m.face(idx, [(0.5, 0.5)] * 3, [out] * 3, tex, True)
    return m


def join(*parts):
    m = Mesh()
    for p in parts:
        m.merge(p)
    return m


# ---------------------------------------------------------------- MLOD writer
def tag(name, data):
    return b"\x01" + name.encode() + b"\x00" + struct.pack("<I", len(data)) + data


def prop(key, value):
    return tag("#Property#", key.encode().ljust(64, b"\x00") + value.encode().ljust(64, b"\x00"))


def write_lod(m, resolution, extra=b"", sharp_all=False, mass=None, components=None):
    normals, nindex = [], {}
    def ni(n):
        key = tuple(round(c, 5) for c in n)
        if key not in nindex:
            nindex[key] = len(normals)
            normals.append(key)
        return nindex[key]
    faces = []
    for idx, uvs, ns, tex, flat in m.faces:
        faces.append((idx, uvs, [ni(n) for n in ns], tex))
    out = bytearray(struct.pack("<4s6I", b"P3DM", 28, 256, len(m.pts), len(normals), len(faces), 0))
    for x, y, z in m.pts:
        out += struct.pack("<3fI", x, z, y, 0)
    for x, y, z in normals:
        out += struct.pack("<3f", -x, -z, -y)
    for idx, uvs, nis, tex in faces:
        out += struct.pack("<I", len(idx))
        for i, (u, v), n in zip(idx, uvs, nis):
            out += struct.pack("<IIff", i, n, u, 1 - v)
        if len(idx) < 4:
            out += bytes(16)
        out += struct.pack("<I", 0)
        out += tex.encode() + b"\x00" + b"\x00"
    out += b"TAGG"
    edges = set()
    for idx, uvs, ns, tex, flat in m.faces:
        if flat or sharp_all:
            for a, b in zip(idx, idx[1:] + idx[:1]):
                edges.add((min(a, b), max(a, b)))
    if edges:
        out += tag("#SharpEdges#", b"".join(struct.pack("<II", a, b) for a, b in sorted(edges)))
    if any(t for *_, t, _f in m.faces):
        uvdata = struct.pack("<I", 0) + b"".join(struct.pack("<ff", u, 1 - v) for _, uvs, *_r in m.faces for u, v in uvs)
        out += tag("#UVSet#", uvdata)
    if components:
        for k, (pts, fcs) in enumerate(components):
            vb = bytearray(len(m.pts)); fb = bytearray(len(m.faces))
            for i in pts: vb[i] = 1
            for i in fcs: fb[i] = 1
            out += tag(f"Component{k + 1:02d}", bytes(vb) + bytes(fb))
    if mass is not None:
        out += tag("#Mass#", struct.pack(f"<{len(m.pts)}f", *([mass / max(len(m.pts), 1)] * len(m.pts))))
    out += extra
    out += tag("#EndOfFile#", b"") + struct.pack("<f", resolution)
    return bytes(out)


def hull_boxes(boxes):
    """collision boxes -> (mesh, components). boxes: [(cx, cy, cz, sx, sy, sz)]"""
    m = Mesh(); comps = []
    for b in boxes:
        p0, f0 = len(m.pts), len(m.faces)
        m.merge(box(*b, ""))
        comps.append((range(p0, len(m.pts)), range(f0, len(m.faces))))
    return m, comps


def mlod(lods, boxes, mass, props=()):
    geo, comps = hull_boxes(boxes)
    ptag = b"".join(prop(k, v) for k, v in (("autocenter", "0"), ("class", "house"), ("map", "hide")) + tuple(props))
    data = b""
    for res, m in lods:
        data += write_lod(m, res)
    data += write_lod(geo, 10000.0, sharp_all=True)                              # shadow volume
    data += write_lod(geo, 1e13, ptag, sharp_all=True, mass=mass, components=comps)  # geometry
    data += write_lod(geo, 6e15, sharp_all=True, components=comps)                  # view geometry
    data += write_lod(geo, 7e15, sharp_all=True, components=comps)                  # fire geometry
    return b"MLOD" + struct.pack("<II", 257, len(lods) + 4) + data


# ---------------------------------------------------------------- textures
class Tex:
    """collects PNG textures; path() gives the in-game paa path"""
    def __init__(self, root):
        self.dir = root / "riffy" / "berlinfull" / "models" / "kit" / "data"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.images = {}

    def put(self, name, img):
        img.save(self.dir / f"{name}_co.png")
        self.images[f"{KIT}\\data\\{name}_co.paa"] = img
        return f"{KIT}\\data\\{name}_co.paa"


def font(size, bold=True):
    return ImageFont.truetype(FONT if bold else FONT_REG, size)


def ctext(d, xy, text, size, fill, bold=True):
    f = font(size, bold)
    l, t, r, b = d.textbbox((0, 0), text, font=f)
    d.text((xy[0] - (r - l) / 2 - l, xy[1] - (b - t) / 2 - t), text, font=f, fill=fill)


RED = (200, 25, 30); BLUE = (20, 75, 160); YEL = (250, 200, 0); WHT = (245, 245, 242); BLK = (20, 20, 20)
GRN_H = (0, 125, 70)


def sign_texture(code, S=256):
    img = Image.new("RGB", (S, S), (150, 150, 150))
    d = ImageDraw.Draw(img)
    c = S / 2
    def bike(ox, oy, k, ink=WHT):
        r = S * .09 * k; w = max(2, int(S * .025 * k))
        d.ellipse([ox - S * .15 * k - r, oy - r, ox - S * .15 * k + r, oy + r], outline=ink, width=w)
        d.ellipse([ox + S * .15 * k - r, oy - r, ox + S * .15 * k + r, oy + r], outline=ink, width=w)
        d.line([ox - S * .15 * k, oy, ox - S * .02 * k, oy - S * .12 * k, ox + S * .1 * k, oy - S * .12 * k,
                ox + S * .15 * k, oy, ox, oy, ox - S * .02 * k, oy - S * .12 * k], fill=ink, width=w)
    def walker(ox, oy, k, ink=WHT):
        w = max(2, int(S * .03 * k))
        d.ellipse([ox - S * .035 * k, oy - S * .2 * k, ox + S * .035 * k, oy - S * .13 * k], fill=ink)
        d.line([ox, oy - S * .12 * k, ox, oy + S * .02 * k], fill=ink, width=w)
        d.line([ox, oy + S * .02 * k, ox - S * .06 * k, oy + S * .15 * k], fill=ink, width=w)
        d.line([ox, oy + S * .02 * k, ox + S * .06 * k, oy + S * .15 * k], fill=ink, width=w)
        d.line([ox - S * .07 * k, oy - S * .04 * k, ox + S * .07 * k, oy - S * .07 * k], fill=ink, width=w)

    def ring(fill_ring, fill_in, wr=0.12):
        d.ellipse([2, 2, S - 3, S - 3], fill=WHT)
        d.ellipse([S * 0.04, S * 0.04, S * 0.96, S * 0.96], fill=fill_ring)
        d.ellipse([S * (0.04 + wr), S * (0.04 + wr), S * (0.96 - wr), S * (0.96 - wr)], fill=fill_in)
    if code.startswith("274-"):                               # speed limit
        ring(RED, WHT); ctext(d, (c, c), code[4:], int(S * 0.42), BLK)
    elif code == "250":                                       # no vehicles
        ring(RED, WHT)
    elif code == "267":                                       # no entry
        d.ellipse([2, 2, S - 3, S - 3], fill=WHT); d.ellipse([S * .04, S * .04, S * .96, S * .96], fill=RED)
        d.rectangle([S * 0.18, S * 0.42, S * 0.82, S * 0.58], fill=WHT)
    elif code in ("283", "286"):                              # no stopping / restricted stopping
        d.ellipse([2, 2, S - 3, S - 3], fill=WHT); d.ellipse([S * .04, S * .04, S * .96, S * .96], fill=RED)
        d.ellipse([S * .16, S * .16, S * .84, S * .84], fill=BLUE)
        w = int(S * 0.09)
        d.line([S * .24, S * .24, S * .76, S * .76], fill=RED, width=w)
        if code == "283":
            d.line([S * .76, S * .24, S * .24, S * .76], fill=RED, width=w)
    elif code in ("222", "209"):                              # keep right / turn right (blue disc, white arrow)
        d.ellipse([2, 2, S - 3, S - 3], fill=WHT); d.ellipse([S * .04, S * .04, S * .96, S * .96], fill=BLUE)
        w = int(S * 0.1)
        if code == "222":
            d.line([S * .40, S * .28, S * .62, S * .62], fill=WHT, width=w)
            d.polygon([(S * .70, S * .76), (S * .48, S * .70), (S * .70, S * .52)], fill=WHT)
        else:
            d.line([S * .38, S * .78, S * .38, S * .50, S * .62, S * .50], fill=WHT, width=w, joint="curve")
            d.polygon([(S * .80, S * .50), (S * .60, S * .34), (S * .60, S * .66)], fill=WHT)
    elif code == "224":                                       # bus stop: green ring, yellow disc, green H
        d.ellipse([2, 2, S - 3, S - 3], fill=WHT); d.ellipse([S * .04, S * .04, S * .96, S * .96], fill=GRN_H)
        d.ellipse([S * .12, S * .12, S * .88, S * .88], fill=YEL)
        ctext(d, (c, c), "H", int(S * 0.55), GRN_H)
    elif code == "206":                                       # stop octagon
        pts = [(c + c * math.cos(math.pi / 8 + k * math.pi / 4), c + c * math.sin(math.pi / 8 + k * math.pi / 4)) for k in range(8)]
        d.polygon(pts, fill=WHT)
        pts = [(c + c * .9 * math.cos(math.pi / 8 + k * math.pi / 4), c + c * .9 * math.sin(math.pi / 8 + k * math.pi / 4)) for k in range(8)]
        d.polygon(pts, fill=RED); ctext(d, (c, c), "STOP", int(S * 0.27), WHT)
    elif code == "205":                                       # give way (triangle point down)
        d.polygon([(2, 2), (S - 3, 2), (c, S - 3)], fill=RED)
        d.polygon([(S * .2, S * .1), (S * .8, S * .1), (c, S * .72)], fill=WHT)
    elif code == "101":                                       # danger
        d.polygon([(c, 2), (S - 3, S - 3), (2, S - 3)], fill=RED)
        d.polygon([(c, S * .2), (S * .82, S * .9), (S * .18, S * .9)], fill=WHT)
        ctext(d, (c, S * .62), "!", int(S * 0.38), BLK)
    elif code == "306":                                       # priority road (diamond)
        d.polygon([(c, 2), (S - 3, c), (c, S - 3), (2, c)], fill=WHT)
        d.polygon([(c, S * .22), (S * .78, c), (c, S * .78), (S * .22, c)], fill=YEL)
    elif code == "314":                                       # parking
        d.rectangle([0, 0, S - 1, S - 1], fill=WHT); d.rectangle([S * .04, S * .04, S * .96, S * .96], fill=BLUE)
        ctext(d, (c, c), "P", int(S * 0.7), WHT)
    elif code == "350":                                       # pedestrian crossing
        d.rectangle([0, 0, S - 1, S - 1], fill=WHT); d.rectangle([S * .04, S * .04, S * .96, S * .96], fill=BLUE)
        d.polygon([(c, S * .14), (S * .86, S * .82), (S * .14, S * .82)], fill=WHT)
        for k in range(4):
            d.rectangle([S * (.27 + k * .13), S * .7, S * (.33 + k * .13), S * .78], fill=BLK)
        d.ellipse([S * .46, S * .34, S * .54, S * .42], fill=BLK)
        d.line([c, S * .42, c - S * .04, S * .58, c - S * .1, S * .68], fill=BLK, width=int(S * .035))
        d.line([c - S * .04, S * .58, c + S * .06, S * .68], fill=BLK, width=int(S * .035))
    elif code == "220":                                       # one way (arrow plate, landscape)
        img = Image.new("RGB", (S, S // 4), WHT); d = ImageDraw.Draw(img)
        d.rectangle([3, 3, S - 4, S // 4 - 4], fill=BLUE)
        h = S // 4
        d.rectangle([S * .12, h * .38, S * .7, h * .62], fill=WHT)
        d.polygon([(S * .9, h * .5), (S * .7, h * .2), (S * .7, h * .8)], fill=WHT)
        ctext(d, (S * .4, h * .5), "Einbahnstraße", int(h * .3), BLUE)
    elif code in ("237", "240", "241"):                      # cycle path / shared / separated foot+cycle path
        d.ellipse([2, 2, S - 3, S - 3], fill=WHT); d.ellipse([S * .04, S * .04, S * .96, S * .96], fill=BLUE)
        if code == "237":
            bike(c, c + S * .06, 1.3)
        elif code == "240":                                   # walker above, bike below, white line between
            walker(c, c - S * .14, 0.9); d.line([S * .14, c, S * .86, c], fill=WHT, width=int(S * .02)); bike(c, c + S * .2, 0.8)
        else:                                                 # 241: side by side, vertical line
            walker(c - S * .17, c + S * .03, 0.9); d.line([c, S * .14, c, S * .86], fill=WHT, width=int(S * .02))
            bike(c + S * .2, c + S * .1, 0.55)
    elif code == "244.1":                                     # cycle street (rectangle)
        d.rectangle([0, 0, S - 1, S - 1], fill=WHT); d.rectangle([S * .04, S * .04, S * .96, S * .96], fill=BLUE)
        d.ellipse([S * .2, S * .14, S * .8, S * .7], fill=WHT)
        bike(c, S * .47, 0.75, BLUE)
        ctext(d, (c, S * .82), "Fahrradstraße", int(S * .1), WHT)
    elif code == "357":                                       # dead end
        d.rectangle([0, 0, S - 1, S - 1], fill=WHT); d.rectangle([S * .04, S * .04, S * .96, S * .96], fill=BLUE)
        d.rectangle([S * .4, S * .32, S * .6, S * .86], fill=WHT); d.rectangle([S * .22, S * .14, S * .78, S * .32], fill=RED)
    elif code == "229":                                       # taxi stand
        d.rectangle([0, 0, S - 1, S - 1], fill=WHT); d.rectangle([S * .04, S * .04, S * .96, S * .96], fill=BLUE)
        ctext(d, (c, c), "TAXI", int(S * .3), WHT)
    elif code in ("274.1-20", "274.1-30", "314.1"):           # zone signs (white rectangle with a sign and ZONE)
        d.rectangle([0, 0, S - 1, S - 1], fill=WHT); d.rectangle([S * .03, S * .03, S * .97, S * .97], outline=BLK, width=4)
        if code == "314.1":
            d.rectangle([S * .3, S * .1, S * .7, S * .5], fill=BLUE); ctext(d, (c, S * .3), "P", int(S * .32), WHT)
        else:
            d.ellipse([S * .26, S * .08, S * .74, S * .56], fill=RED); d.ellipse([S * .31, S * .13, S * .69, S * .51], fill=WHT)
            ctext(d, (c, S * .32), code[-2:], int(S * .22), BLK)
        ctext(d, (c, S * .76), "ZONE", int(S * .2), BLK)
    return img


def street_name_texture(name, district=""):
    """old Berlin street name plate: white enamel, thin black frame inset from the edge, black Erbar-style lettering,
    district name small above the street name"""
    W, H = 1024, 256
    img = Image.new("RGB", (W, H), (246, 246, 240)); d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W - 1, H - 1], outline=(60, 60, 60), width=4)            # plate edge
    d.rectangle([18, 18, W - 19, H - 19], outline=BLK, width=7)                 # inset frame line
    f = lambda sz: ImageFont.truetype(STREET_FONT, sz)
    size = 150
    while size > 40 and d.textbbox((0, 0), name, font=f(size))[2] > W - 110:
        size -= 4
    l, t, r, b = d.textbbox((0, 0), name, font=f(size))
    yc = H / 2 + (16 if district else 0)
    d.text((W / 2 - (r - l) / 2 - l, yc - (b - t) / 2 - t), name, font=f(size), fill=BLK)
    if district:
        l, t, r, b = d.textbbox((0, 0), district, font=f(34))
        d.text((W / 2 - (r - l) / 2 - l, 30 - t), district, font=f(34), fill=BLK)
    return img


def glass_texture():
    img = Image.new("RGB", (64, 128), (250, 235, 190)); d = ImageDraw.Draw(img)
    for y in range(128):
        d.line([0, y, 63, y], fill=(250, 238 - y // 6, 190 - y // 3))
    d.rectangle([0, 0, 63, 6], fill=(40, 50, 45)); d.rectangle([0, 121, 63, 127], fill=(40, 50, 45))
    return img


def bin_texture():
    """BSR-style orange litter bin wrap: orange with throw-in opening and a darker band (no logo)"""
    W, H = 512, 256
    img = Image.new("RGB", (W, H), (242, 97, 8)); d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 22], fill=(200, 75, 5))               # top rim
    d.rounded_rectangle([W * 0.19, 40, W * 0.31, 112], 14, fill=(25, 22, 20))   # front opening (~15 cm)
    d.rectangle([0, H - 30, W, H], fill=(205, 80, 5))           # bottom band
    for x in range(0, W, 64):
        d.line([x, 130, x, H - 34], fill=(225, 88, 6), width=3)
    return img


def poster_texture():
    """Litfaß column wrap: a ring of generic poster sheets"""
    import random
    rnd = random.Random(7)
    W, H = 1024, 512
    img = Image.new("RGB", (W, H), (230, 226, 214)); d = ImageDraw.Draw(img)
    x = 0
    words = ["KONZERT", "THEATER", "AUSSTELLUNG", "KINO", "FESTIVAL", "LESUNG", "OPER", "MARKT", "TANZ", "ZIRKUS"]
    while x < W:
        w = rnd.choice((150, 170, 200, 230))
        base = rnd.choice([(200, 30, 40), (20, 60, 140), (240, 200, 20), (30, 30, 30), (240, 240, 235), (20, 140, 90),
                           (230, 100, 20), (120, 40, 140)])
        d.rectangle([x + 4, 10, x + w - 4, H - 10], fill=base)
        ink = (255, 255, 255) if sum(base) < 380 else (20, 20, 20)
        for k in range(rnd.randint(2, 4)):
            r = rnd.randint(20, 70)
            cx, cy = x + rnd.randint(20, w - 20), rnd.randint(130, 360)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=tuple(min(255, c + rnd.randint(-80, 80)) for c in base))
        word = rnd.choice(words)
        s = 44
        while s > 14 and d.textbbox((0, 0), word, font=font(s))[2] > w - 24:
            s -= 2
        d.text((x + 12, 26), word, font=font(s), fill=ink)
        d.text((x + 12, H - 70), rnd.choice(["Fr 20 Uhr", "Sa + So", "ab Mai", "täglich", "Eintritt frei"]), font=font(24, False), fill=ink)
        x += w
    return img


def signal_textures():
    """red/yellow/green signal lenses and pedestrian lenses (own hat figure drawing)"""
    out = {}
    for name, rgb in (("lens_red", (230, 30, 20)), ("lens_yellow", (255, 170, 0)), ("lens_green", (20, 210, 120))):
        img = Image.new("RGB", (64, 64), (20, 20, 20)); d = ImageDraw.Draw(img)
        d.ellipse([3, 3, 60, 60], fill=rgb); d.ellipse([12, 10, 30, 24], fill=tuple(min(255, c + 60) for c in rgb))
        out[name] = img
    for name, rgb, walking in (("ped_red", (230, 30, 20), False), ("ped_green", (20, 210, 120), True)):
        img = Image.new("RGB", (128, 128), (15, 15, 15)); d = ImageDraw.Draw(img)
        d.ellipse([46, 14, 82, 44], fill=rgb)                                  # head
        d.rectangle([40, 14, 88, 20], fill=rgb); d.rectangle([52, 4, 76, 16], fill=rgb)   # hat brim + crown
        if walking:
            d.polygon([(56, 46), (76, 46), (86, 84), (66, 84)], fill=rgb)     # body leaning
            d.line([(66, 84), (50, 118)], fill=rgb, width=12); d.line([(78, 84), (96, 116)], fill=rgb, width=12)
            d.line([(60, 54), (40, 76)], fill=rgb, width=10); d.line([(78, 54), (98, 70)], fill=rgb, width=10)
        else:
            d.rectangle([52, 46, 76, 88], fill=rgb)                            # body
            d.line([(54, 50), (28, 78)], fill=rgb, width=12); d.line([(74, 50), (100, 78)], fill=rgb, width=12)  # arms out
            d.rectangle([54, 88, 62, 120], fill=rgb); d.rectangle([66, 88, 74, 120], fill=rgb)
        out[name] = img
    img = Image.new("RGB", (128, 128), (250, 205, 0)); d = ImageDraw.Draw(img)
    ctext(d, (64, 30), "Signal", 22, BLK); ctext(d, (64, 54), "kommt", 22, BLK)
    d.rounded_rectangle([34, 74, 94, 116], 8, fill=(30, 30, 30)); ctext(d, (64, 95), "▼", 22, (250, 205, 0), False)
    out["push_button"] = img
    return out


# ---------------------------------------------------------------- assets
def gas_lantern(tx, lod=1):
    """Berlin gas lantern ("Aufsatzleuchte", 4-sided): green cast mast with ladder bar, tapered glass lantern"""
    s = 16 if lod == 1 else 8
    glass = tx.put("lantern_glass", glass_texture())
    mast = lathe([(0.17, 0), (0.17, 0.08), (0.13, 0.12), (0.12, 0.55), (0.15, 0.6), (0.085, 0.68), (0.075, 2.9),
                  (0.065, 3.05), (0.09, 3.1), (0.09, 3.16), (0.05, 3.2), (0.05, 3.62)], s, GAS_GREEN)
    flutes = Mesh()
    if lod == 1:
        for k in range(8):                                                # fluted plinth ribs
            a = k * math.pi / 4
            flutes.merge(rot_z(box(0.125, 0, 0.34, 0.03, 0.03, 0.42, GAS_GREEN), a))
    ladder = box(0, 0, 3.0, 0.62, 0.035, 0.035, GAS_GREEN)               # ladder rest bar (lamplighter)
    ball = join(lathe([(0, 0.0), (0.03, 0.01), (0.03, 0.05), (0, 0.06)], 8, GAS_GREEN))
    ladder = join(ladder, move(ball, 0.31, 0, 2.97), move(ball, -0.31, 0, 2.97))
    lantern = join(
        lathe([(0.11, 3.62), (0.14, 3.66)], 4, GAS_GREEN, sides=4, cap_top=False),           # foot tray
        lathe([(0.14, 3.66), (0.24, 4.18)], 4, glass, cap_bottom=False, cap_top=False, sides=4),  # glass, wider on top
        lathe([(0.24, 4.18), (0.29, 4.22), (0.29, 4.25), (0.1, 4.45), (0.04, 4.47)], 4, GAS_GREEN, cap_bottom=True,
              sides=4),                                                                  # hood
        lathe([(0.04, 4.47), (0.025, 4.55), (0.04, 4.6), (0, 4.68)], s // 2, GAS_GREEN, cap_bottom=False),  # finial
    )
    posts = Mesh()
    for k in range(4):                                                    # corner frames of the lantern
        a = math.pi / 4 + k * math.pi / 2
        p0 = (0.14 * math.cos(a) * 1.414, 0.14 * math.sin(a) * 1.414, 3.66)
        p1 = (0.24 * math.cos(a) * 1.414, 0.24 * math.sin(a) * 1.414, 4.18)
        posts.merge(tube([p0, p1], [0.012, 0.012], 4, GAS_GREEN))
    return join(mast, flutes, ladder, lantern, posts if lod == 1 else Mesh())


def gas_lantern_model(tx):
    return [(1.0, gas_lantern(tx, 1)), (3.0, gas_lantern(tx, 2))], \
        [(0, 0, 0.3, 0.32, 0.32, 0.6), (0, 0, 2.1, 0.16, 0.16, 3.0), (0, 0, 4.1, 0.5, 0.5, 1.0)], 180.0


def whip_mast(tx, lod=1):
    """Berlin whip mast (Peitschenmast): conical galvanised pole, curved arm over the road (+y), flat luminaire"""
    s = 12 if lod == 1 else 6
    n = 14 if lod == 1 else 7
    path, radii = [(0, 0, 0)], [0.105]
    path.append((0, 0, 6.8)); radii.append(0.075)
    R = 1.9
    for k in range(1, n + 1):                                             # quarter arc then slight droop
        a = (math.pi / 2) * k / n
        path.append((0, R * (1 - math.cos(a)), 6.8 + R * math.sin(a) * 0.82))
        radii.append(0.075 - 0.025 * k / n)
    path.append((0, R + 0.35, 6.8 + R * 0.82 - 0.05)); radii.append(0.05)
    pole = tube(path, radii, s, GALV)
    foot = lathe([(0.16, 0), (0.16, 0.5), (0.11, 0.56)], s, GALV)
    end = path[-1]
    head = join(
        lathe([(0.0, -0.06), (0.24, -0.05), (0.28, 0.0), (0.24, 0.06), (0.0, 0.08)], s, col(0.45, 0.47, 0.48)),
        lathe([(0.0, -0.065), (0.2, -0.062)], s, col(0.97, 0.95, 0.85), cap_bottom=False, cap_top=False))
    head = move(head.transformed(lambda p: (p[0] * 0.75, p[1] * 1.25, p[2])), end[0], end[1] + 0.25, end[2] - 0.08)
    return join(pole, foot, head)


def whip_mast_model(tx):
    return [(1.0, whip_mast(tx, 1)), (3.0, whip_mast(tx, 2))], \
        [(0, 0, 3.4, 0.22, 0.22, 6.8), (0, 1.2, 8.0, 0.2, 2.6, 0.5)], 260.0


def litter_bin(tx, lod=1):
    """orange Berlin litter bin on a grey post"""
    s = 20 if lod == 1 else 10
    wrap = tx.put("bin_orange", bin_texture())
    post = lathe([(0.035, 0), (0.035, 1.02)], 8, GALV)
    body = lathe([(0.0, 0.32), (0.2, 0.32), (0.225, 0.36), (0.235, 0.98)], s, wrap, cap_bottom=False, cap_top=False,
                 urep=1.0, vscale=0.66)
    body = rot_z(body, 0.0)                                              # opening (u 0.19..0.31, centre 0.25 = +y) to the front
    lid = lathe([(0.235, 0.98), (0.245, 0.985), (0.245, 1.0), (0.2, 1.04), (0.0, 1.06)], s, BSR_ORANGE,
                cap_bottom=False)
    inner = lathe([(0.21, 0.97), (0.21, 0.55)], s, col(0.08, 0.07, 0.06), cap_bottom=False, cap_top=True)
    clamp = box(0, -0.25, 0.75, 0.1, 0.06, 0.1, GALV)
    post = move(post, 0, -0.29, 0)
    return join(post, body, lid, inner, clamp)


def litter_bin_model(tx):
    return [(1.0, litter_bin(tx, 1)), (3.0, litter_bin(tx, 2))], \
        [(0, 0, 0.69, 0.48, 0.48, 0.74), (0, -0.29, 0.5, 0.07, 0.07, 1.0)], 30.0


def signal_head(tx, n=3):
    """vehicle signal head: black housing, lenses with visors, front +y"""
    t = signal_textures()
    lens = [tx.put(k, t[k]) for k in ("lens_red", "lens_yellow", "lens_green")]
    h = 0.34 * n
    m = box(0, 0, 0, 0.32, 0.24, h, BLACK)
    for k in range(n):
        z = h / 2 - 0.17 - 0.34 * k
        disc = rot_x(lathe([(0.0, 0.0), (0.105, 0.0)], 16, lens[k], cap_bottom=False, cap_top=False), -math.pi / 2)
        m.merge(move(disc, 0, 0.122, z))
        # visor (Schute): half tube over the lens
        arc = Mesh()
        segs = 8
        for i in range(segs):
            a0, a1 = math.pi * i / segs, math.pi * (i + 1) / segs
            pts = [(0.12 * math.cos(a0), 0.125, z + 0.12 * math.sin(a0)), (0.12 * math.cos(a1), 0.125, z + 0.12 * math.sin(a1)),
                   (0.12 * math.cos(a1), 0.32, z + 0.12 * math.sin(a1)), (0.12 * math.cos(a0), 0.32, z + 0.12 * math.sin(a0))]
            idx = [arc.add(p) for p in pts]
            arc.flat_face(idx, [(0, 0), (1, 0), (1, 1), (0, 1)], BLACK, inside=(0, 0.2, z))
            idx2 = [arc.add(p) for p in pts]
            arc.flat_face(idx2, [(0, 0), (1, 0), (1, 1), (0, 1)], BLACK, inside=(0, 0.2, z + 1.0))
        m.merge(arc)
    return m


def ped_head(tx):
    t = signal_textures()
    red, green = tx.put("ped_red", t["ped_red"]), tx.put("ped_green", t["ped_green"])
    m = box(0, 0, 0, 0.3, 0.2, 0.62, BLACK)
    for z, tex in ((0.15, red), (-0.15, green)):
        m.merge(move(plate("square", 0.24, 0.24, tex, BLACK, 0.01), 0, 0.105, z))
    return m


def traffic_light(tx, lod=1):
    """German signal mast: anthracite pole, vehicle head facing oncoming traffic (-x), pedestrian head and yellow
    push button facing the crossing (+y)"""
    t = signal_textures()
    btn = tx.put("push_button", t["push_button"])
    pole = lathe([(0.1, 0), (0.1, 0.25), (0.06, 0.3), (0.057, 3.6), (0.0, 3.62)], 12 if lod == 1 else 6, ANTHRA)
    veh = rot_z(signal_head(tx), math.pi / 2)                              # front +y -> -x: faces oncoming traffic
    veh = move(veh, -0.2, 0, 3.0)
    ped = move(ped_head(tx), 0, 0.16, 2.25)
    button = join(box(0, 0.1, 1.05, 0.13, 0.08, 0.24, YEL_C), move(plate("square", 0.11, 0.11, btn, YEL_C, 0.005), 0, 0.142, 1.07))
    brackets = join(box(-0.1, 0, 3.0, 0.14, 0.05, 0.05, ANTHRA), box(0, 0.06, 2.25, 0.05, 0.08, 0.05, ANTHRA))
    return join(pole, veh, ped, button, brackets)


YEL_C = col(0.98, 0.78, 0.0)


def traffic_light_model(tx):
    return [(1.0, traffic_light(tx, 1)), (3.0, traffic_light(tx, 2))], \
        [(0, 0, 1.8, 0.14, 0.14, 3.6), (-0.2, 0, 3.0, 0.24, 0.34, 1.02), (0, 0.16, 2.25, 0.3, 0.2, 0.62)], 120.0


SIGN_SHAPES = {"206": ("octagon", 0.6, 0.6), "205": ("triangle_down", 0.9, 0.78), "101": ("triangle", 0.9, 0.78),
               "306": ("diamond", 0.6, 0.6), "314": ("square", 0.6, 0.6), "350": ("square", 0.6, 0.6),
               "220": ("rect", 1.0, 0.25), "244.1": ("square", 0.6, 0.6), "357": ("square", 0.6, 0.6),
               "229": ("square", 0.6, 0.6), "274.1-20": ("square", 0.6, 0.6), "314.1": ("square", 0.6, 0.6)}


def sign_post(tx, code, lod=1):
    shape, w, h = SIGN_SHAPES.get(code, ("circle", 0.6, 0.6))
    tex = tx.put(f"sign_{code.replace('-', '_').replace('.', '_')}", sign_texture(code))
    pole = lathe([(0.03, 0), (0.03, 2.65), (0.0, 2.67)], 8 if lod == 1 else 5, GALV)
    zc = 2.2 + h / 2
    pl = move(plate(shape, w, h, tex, ALU_BACK, 0.02), 0, 0.045, zc)
    clamps = join(box(0, 0.025, zc - h * 0.3, 0.08, 0.04, 0.04, GALV), box(0, 0.025, zc + h * 0.3, 0.08, 0.04, 0.04, GALV))
    return join(pole, pl, clamps)


def sign_model(code):
    shape, w, h = SIGN_SHAPES.get(code, ("circle", 0.6, 0.6))
    def build(tx):
        return [(1.0, sign_post(tx, code, 1)), (3.0, sign_post(tx, code, 2))], \
            [(0, 0, 1.33, 0.07, 0.07, 2.66), (0, 0.045, 2.2 + h / 2, w, 0.04, h)], 15.0
    return build


def slug(name):
    t = name.lower().replace("ß", "ss").replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return "".join(c if c.isascii() and c.isalnum() else "_" for c in t)


def street_name_sign(name, district=""):
    slug_ = slug(name)
    def build(tx):
        tex = tx.put(f"street_{slug_}", street_name_texture(name, district))
        def one(lod):
            pole = lathe([(0.035, 0), (0.035, 3.0), (0.0, 3.02)], 8 if lod == 1 else 5, GALV)
            pl = move(plate("rect", 0.8, 0.2, tex, ALU_BACK, 0.025), 0, 0.05, 2.75)
            pl2 = move(rot_z(plate("rect", 0.8, 0.2, tex, ALU_BACK, 0.025), math.pi), 0, -0.05, 2.75)  # readable both sides
            return join(pole, pl, pl2, box(0, 0, 2.75, 0.08, 0.08, 0.24, GALV))
        return [(1.0, one(1)), (3.0, one(2))], [(0, 0, 1.5, 0.08, 0.08, 3.0), (0, 0, 2.75, 0.8, 0.14, 0.2)], 20.0
    return build


def litfass(tx, lod=1):
    """Litfaß column: dark green, poster ring, cornice and small dome with finial"""
    s = 32 if lod == 1 else 14
    posters = tx.put("litfass_posters", poster_texture())
    base = lathe([(0.68, 0), (0.68, 0.18), (0.62, 0.26)], s, LIT_GREEN, cap_top=False)
    body = lathe([(0.6, 0.26), (0.6, 2.75)], s, posters, cap_bottom=False, cap_top=False, urep=2.0, vscale=2.49)
    top = lathe([(0.6, 2.75), (0.66, 2.8), (0.7, 2.84), (0.7, 2.94), (0.62, 2.98), (0.6, 3.05), (0.5, 3.25),
                 (0.3, 3.42), (0.1, 3.5), (0.06, 3.52)], s, LIT_GREEN, cap_bottom=False)
    fin = lathe([(0.06, 3.52), (0.04, 3.6), (0.07, 3.66), (0.0, 3.76)], s // 2, LIT_GREEN, cap_bottom=False)
    return join(base, body, top, fin)


def litfass_model(tx):
    return [(1.0, litfass(tx, 1)), (3.0, litfass(tx, 2))], [(0, 0, 1.75, 1.3, 1.3, 3.5)], 2000.0


def bollard(tx, lod=1):
    """Berlin bollard: anthracite cast post with collar ring and dome"""
    s = 12 if lod == 1 else 6
    return lathe([(0.075, 0), (0.075, 0.62), (0.085, 0.64), (0.085, 0.68), (0.07, 0.7), (0.07, 0.86), (0.05, 0.9),
                  (0.0, 0.92)], s, ANTHRA)


def bollard_model(tx):
    return [(1.0, bollard(tx, 1)), (3.0, bollard(tx, 2))], [(0, 0, 0.46, 0.17, 0.17, 0.92)], 40.0


def bus_stop_sign(tx, lod=1):
    """bus/tram stop pole: sign 224 (green H on yellow) and a timetable case (generic, no operator logo)"""
    tex = tx.put("sign_224", sign_texture("224"))
    tt = Image.new("RGB", (128, 256), (240, 240, 236)); d = ImageDraw.Draw(tt)
    d.rectangle([0, 0, 127, 30], fill=(250, 200, 0)); ctext(d, (64, 15), "Fahrplan", 18, BLK)
    for y in range(44, 250, 12):
        d.line([10, y, 118, y], fill=(150, 150, 150), width=2)
    ttex = tx.put("timetable", tt)
    pole = lathe([(0.04, 0), (0.04, 2.95), (0.0, 2.97)], 10 if lod == 1 else 5, GALV)
    sign = move(plate("circle", 0.45, 0.45, tex, ALU_BACK, 0.02), 0, 0.05, 2.65)
    sign2 = move(rot_z(plate("circle", 0.45, 0.45, tex, ALU_BACK, 0.02), math.pi), 0, -0.05, 2.65)
    case = join(box(0, 0.08, 1.55, 0.36, 0.06, 0.7, col(0.75, 0.76, 0.76)),
                move(plate("rect", 0.32, 0.64, ttex, col(0.75, 0.76, 0.76), 0.005), 0, 0.112, 1.55))
    return join(pole, sign, sign2, case)


def bus_stop_model(tx):
    return [(1.0, bus_stop_sign(tx, 1)), (3.0, bus_stop_sign(tx, 2))], \
        [(0, 0, 1.48, 0.08, 0.08, 2.96), (0, 0.08, 1.55, 0.36, 0.08, 0.7)], 25.0


ASSETS = {
    "berlin_gaslaterne": gas_lantern_model,
    "berlin_peitschenmast": whip_mast_model,
    "berlin_papierkorb": litter_bin_model,
    "berlin_ampel": traffic_light_model,
    "berlin_litfass": litfass_model,
    "berlin_poller": bollard_model,
    "berlin_haltestelle": bus_stop_model,
}
for _c in ("206", "205", "101", "306", "274-30", "274-50", "250", "267", "283", "286", "314", "350", "220", "222",
           "209", "224", "237", "240", "241", "244.1", "357", "229", "274.1-20", "314.1"):
    ASSETS[f"berlin_vz_{_c.replace('-', '_').replace('.', '_')}"] = sign_model(_c)
for _n in ("Unter den Linden", "Ebertstraße", "Wilhelmstraße", "Behrenstraße", "Dorotheenstraße",
           "Straße des 17. Juni", "Pariser Platz", "Friedrichstraße", "Glinkastraße", "Französische Straße"):
    ASSETS["berlin_strassenschild_" + slug(_n)] = \
        street_name_sign(_n, "Mitte" if _n not in ("Straße des 17. Juni",) else "Tiergarten")


# ---------------------------------------------------------------- preview (painter's algorithm, flat shading)
def tex_colour(tex, images, uvs):
    if tex.startswith("#("):
        v = tex[tex.index("color(") + 6:].split(",")
        return tuple(int(float(x) * 255) for x in v[:3])
    img = images.get(tex)
    if img is None:
        return (255, 0, 255)
    u = sum(a for a, _ in uvs) / len(uvs); v = sum(b for _, b in uvs) / len(uvs)
    x = min(max(int((u % 1.0) * (img.width - 1)), 0), img.width - 1)
    y = min(max(int((1 - (v % 1.0 if v != 1 else 1)) * (img.height - 1)), 0), img.height - 1)
    return img.getpixel((x, y))[:3]


def preview(m, images, path, size=520):
    views = [(-0.6, 0.35), (2.2, 0.25)]
    canvas = Image.new("RGB", (size * len(views), size), (205, 215, 225))
    bb = m.bbox()
    span = max(bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]) * 1.15
    cx, cy, cz = (bb[0] + bb[3]) / 2, (bb[1] + bb[4]) / 2, (bb[2] + bb[5]) / 2
    light = norm((0.4, 0.7, 0.8))
    for vi, (yaw, pitch) in enumerate(views):
        d = ImageDraw.Draw(canvas)
        cyw, syw, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
        def proj(p):
            x, y, z = p[0] - cx, p[1] - cy, p[2] - cz
            x1, y1 = cyw * x - syw * y, syw * x + cyw * y            # yaw around z
            y2, z2 = cp * y1 + sp * z, -sp * y1 + cp * z             # pitch
            return (vi * size + size / 2 + x1 / span * size, size / 2 - z2 / span * size, y2)
        cam = (syw * cp, -cyw * cp * -1, 0)
        polys = []
        for idx, uvs, ns, tex, flat in m.faces:
            pp = [proj(m.pts[i]) for i in idx]
            p3 = [m.pts[i] for i in idx]
            n = norm(cross(sub(p3[1], p3[0]), sub(p3[2], p3[0])))
            # view direction in model space: rotate camera back
            vx, vy = -syw * cp, cyw * cp
            view = (-(cyw * 0 - syw * 1) * 0, 0, 0)
            depth = sum(q[2] for q in pp) / len(pp)
            shade = 0.45 + 0.55 * max(0.0, dot(n, light))
            c = tex_colour(tex, images, uvs) if tex else (120, 120, 120)
            polys.append((depth, [(q[0], q[1]) for q in pp], tuple(int(min(255, k * shade)) for k in c)))
        for depth, pts, c in sorted(polys, key=lambda t: -t[0]):
            d.polygon(pts, fill=c)
    canvas.save(path)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True); ap.add_argument("--only", nargs="*"); ap.add_argument("--preview", action="store_true")
    a = ap.parse_args()
    root = Path(a.out)
    mdir = root / "riffy" / "berlinfull" / "models" / "kit"
    mdir.mkdir(parents=True, exist_ok=True)
    tx = Tex(root)
    bounds = {}
    for name, build in ASSETS.items():
        if a.only and name not in a.only:
            continue
        lods, boxes, mass = build(tx)
        (mdir / f"{name}.p3d").write_bytes(mlod(lods, boxes, mass))
        bb = lods[0][1].bbox()
        # bounds in game model space (x, y up, z front) like asset-bounds.json
        bounds[f"{KIT}\\{name}.p3d"] = [bb[0], bb[2], bb[1], bb[3], bb[5], bb[4]]
        if a.preview:
            (root / "preview").mkdir(exist_ok=True)
            preview(lods[0][1], tx.images, root / "preview" / f"{name}.png")
        print(f"{name}: {len(lods[0][1].faces)} faces (LOD1), {len(lods[1][1].faces)} (LOD3), "
              f"h={bb[5]:.2f} m")
    (root / "kit-bounds.json").write_text(json.dumps(bounds, indent=1))


if __name__ == "__main__":
    main()
