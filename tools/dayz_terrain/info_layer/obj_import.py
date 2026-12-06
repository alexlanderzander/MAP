#!/usr/bin/env python3
"""Convert a textured Wavefront OBJ (e.g. a downloaded street prop) into an editable DayZ MLOD with the kit writer.

  obj_import.py --obj MODEL.obj --texture COLOR.png --name berlin_xyz --out KIT_ROOT [--scale 0.01] [--yaw-deg 0]
                [--tex-size 2048]

OBJ is right handed, y up (Cinema 4D/Blender export). Converted to the kit frame (x right, y front, z up), origin at
the lowest point. Visual LOD 1.0 = full mesh; collision/shadow = one box per OBJ object ('o'), small parts dropped.
"""
import argparse
import math
from pathlib import Path

from PIL import Image

import asset_kit as K


def load_obj(path, scale):
    vs, vts, vns, groups = [], [], [], []
    cur = None
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        t = line.split()
        if not t:
            continue
        if t[0] == "v":
            x, y, z = map(float, t[1:4]); vs.append((x * scale, -z * scale, y * scale))
        elif t[0] == "vt":
            vts.append((float(t[1]), float(t[2])))
        elif t[0] == "vn":
            x, y, z = map(float, t[1:4]); vns.append(K.norm((x, -z, y)))
        elif t[0] in ("o", "g"):
            cur = {"name": " ".join(t[1:]), "faces": []}; groups.append(cur)
        elif t[0] == "f":
            if cur is None:
                cur = {"name": "default", "faces": []}; groups.append(cur)
            corners = []
            for c in t[1:]:
                p = c.split("/")
                vi = int(p[0]); ti = int(p[1]) if len(p) > 1 and p[1] else 0; ni = int(p[2]) if len(p) > 2 and p[2] else 0
                corners.append((vi - 1 if vi > 0 else len(vs) + vi, ti - 1 if ti > 0 else len(vts) + ti if ti else None,
                                ni - 1 if ni > 0 else len(vns) + ni if ni else None))
            cur["faces"].append(corners)
    return vs, vts, vns, groups


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--obj", required=True); ap.add_argument("--texture", required=True)
    ap.add_argument("--name", required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--scale", type=float, default=0.01); ap.add_argument("--yaw-deg", type=float, default=0.0)
    ap.add_argument("--tex-size", type=int, default=2048); ap.add_argument("--min-part", type=float, default=0.12)
    ap.add_argument("--mass", type=float, default=60.0)
    a = ap.parse_args()
    root = Path(a.out)
    tx = K.Tex(root)
    img = Image.open(a.texture).convert("RGB")
    if img.width > a.tex_size:
        img = img.resize((a.tex_size, a.tex_size), Image.LANCZOS)
    tex = tx.put(a.name, img)

    vs, vts, vns, groups = load_obj(a.obj, a.scale)
    c, s = math.cos(math.radians(a.yaw_deg)), math.sin(math.radians(a.yaw_deg))
    rot = lambda p: (c * p[0] - s * p[1], s * p[0] + c * p[1], p[2])
    vs = [rot(p) for p in vs]; vns = [rot(n) for n in vns]
    minz = min(p[2] for p in vs)
    cx = (min(p[0] for p in vs) + max(p[0] for p in vs)) / 2
    cy = (min(p[1] for p in vs) + max(p[1] for p in vs)) / 2
    vs = [(p[0] - cx, p[1] - cy, p[2] - minz) for p in vs]

    m = K.Mesh()
    m.pts = list(vs)
    boxes = []
    for g in groups:
        used = set()
        for corners in g["faces"]:
            for k in range(1, len(corners) - 1):                         # fan triangulation
                tri = [corners[0], corners[k], corners[k + 1]]
                idx = [t[0] for t in tri]
                uvs = [vts[t[1]] if t[1] is not None else (0.0, 0.0) for t in tri]
                p0, p1, p2 = (vs[i] for i in idx)
                fn = K.norm(K.cross(K.sub(p1, p0), K.sub(p2, p0)))
                ns = [vns[t[2]] if t[2] is not None else fn for t in tri]
                m.face(idx, uvs, ns, tex)
                used.update(idx)
        if used:
            pts = [vs[i] for i in used]
            lo = [min(p[k] for p in pts) for k in range(3)]; hi = [max(p[k] for p in pts) for k in range(3)]
            size = [max(hi[k] - lo[k], 0.04) for k in range(3)]
            if max(size) >= a.min_part:
                boxes.append(tuple((lo[k] + hi[k]) / 2 for k in range(3)) + tuple(size))
                print(f"  part {g['name']}: {size[0]:.2f} x {size[1]:.2f} x {size[2]:.2f} m")
    # reduced LOD: same mesh (props are light); engine switches to shadow/geometry boxes far away
    lods = [(1.0, m)]
    mdir = root / "riffy" / "berlinfull" / "models" / "kit"
    mdir.mkdir(parents=True, exist_ok=True)
    (mdir / f"{a.name}.p3d").write_bytes(K.mlod(lods, boxes, a.mass))
    bb = m.bbox()
    print(f"{a.name}: {len(m.faces)} triangles, {len(boxes)} collision boxes, "
          f"size {bb[3]-bb[0]:.2f} x {bb[4]-bb[1]:.2f} x {bb[5]-bb[2]:.2f} m")
    K.preview(m, tx.images, root / "preview" / f"{a.name}.png")


if __name__ == "__main__":
    main()
