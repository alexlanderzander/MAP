#!/usr/bin/env python3
"""Georeference a photogrammetry scene against the building's official ALKIS footprint.

  align.py DENSE.ply SPARSE_DIR LANDMARK.json OUT.json [--preview OUT.png]

SfM output has arbitrary scale, rotation and origin. This finds, without manual input:
  1. "up": the drone flies roughly level around the building, so the camera centres span a plane whose normal
     (smallest principal axis, oriented toward the cameras) is close to vertical;
  2. the ground plane: RANSAC over the dense points, only planes within 25 degrees of that up vector;
  3. scale, heading and position: the building's points (above ground, near the orbit centre) are rasterised
     and matched to the footprint polygon by maximising intersection over union (coarse grid search, then
     local refinement).
OUT.json holds a 4x4 matrix mapping scene coordinates to a local frame: x east, y north, z up in metres,
origin at the footprint centroid on the ground (UTM of the origin is stored alongside), plus the fit score.
Only numpy, shapely and pillow are needed (runs on Windows, Linux and in containers).
"""

import argparse
import json
import math
import struct
from pathlib import Path

import numpy as np
from shapely.geometry import shape
from shapely import affinity


def read_ply(path):
    data = Path(path).read_bytes()
    end = data.index(b"end_header") + len(b"end_header")
    end = data.index(b"\n", end) + 1
    header = data[:end].decode("ascii", "replace").splitlines()
    count = int(next(l for l in header if l.startswith("element vertex")).split()[2])
    props = [l.split() for l in header if l.startswith("property")]
    sizes = {"float32": 4, "float": 4, "uint8": 1, "uchar": 1, "int32": 4, "uint32": 4, "float64": 8, "double": 8}
    fixed = []
    has_lists = any(p[1] == "list" for p in props)
    for p in props:
        if p[1] != "list":
            fixed.append((p[2], p[1]))
    if not has_lists:
        dtype = np.dtype([(n, {"float32": "<f4", "float": "<f4", "uint8": "u1", "uchar": "u1", "float64": "<f8",
                               "double": "<f8", "int32": "<i4", "uint32": "<u4"}[t]) for n, t in fixed])
        arr = np.frombuffer(data, dtype, count, end)
        xyz = np.stack([arr["x"], arr["y"], arr["z"]], 1).astype(np.float64)
        nrm = np.stack([arr["nx"], arr["ny"], arr["nz"]], 1).astype(np.float64) if "nx" in arr.dtype.names else None
        return xyz, nrm
    # Variable-length lists (OpenMVS view indices): walk the records.
    out = np.empty((count, 3))
    nrm = np.zeros((count, 3)) if any(p[-1] == "nx" for p in props) else None
    cur = end
    for i in range(count):
        for p in props:
            if p[1] == "list":
                n = data[cur]
                cur += 1 + n * sizes[p[3]]
            else:
                if p[2] == "x":
                    out[i] = struct.unpack_from("<3f", data, cur)
                elif p[2] == "nx":
                    nrm[i] = struct.unpack_from("<3f", data, cur)
                cur += sizes[p[1]]
    return out, nrm


def camera_centres(sparse_dir):
    data = (Path(sparse_dir) / "images.bin").read_bytes()
    n = struct.unpack_from("<Q", data, 0)[0]
    cur = 8
    centres, rights, ups, fwds = [], [], [], []
    for _ in range(n):
        _, qw, qx, qy, qz, tx, ty, tz, _ = struct.unpack_from("<I4d3dI", data, cur)
        cur += 4 + 56 + 4
        cur = data.index(b"\0", cur) + 1
        npts = struct.unpack_from("<Q", data, cur)[0]
        cur += 8 + npts * 24
        r = np.array([
            [1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)],
            [2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)],
            [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)]])
        centres.append(-r.T @ np.array([tx, ty, tz]))
        rights.append(r[0])       # camera x axis (image right) in world coordinates
        ups.append(-r[1])         # camera -y axis (image up) in world coordinates
        fwds.append(r[2])
    return np.array(centres), np.array(rights), np.array(ups), np.array(fwds)


def rotation_to_z(n):
    n = n / np.linalg.norm(n)
    z = np.array([0.0, 0.0, 1.0])
    v = np.cross(n, z)
    c = float(n @ z)
    if np.linalg.norm(v) < 1e-9:
        return np.eye(3) if c > 0 else np.diag([1.0, -1.0, -1.0])
    k = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + k + k @ k * (1 / (1 + c))


def manhattan_score(normals, up):
    d = np.abs(normals @ up)
    return np.count_nonzero(d > 0.97) + np.count_nonzero(d < 0.06)


def refine_up(normals, rights, img_ups):
    """Up from the level-horizon cameras, refined so walls are vertical and roofs/ground horizontal.

    With a straight fly-by at constant heading all image-right axes are nearly parallel, which fixes up only
    to a circle (perpendicular to that axis); the point normals of the building then pick the angle.
    """
    _, sv, vt = np.linalg.svd(rights, full_matrices=False)
    img_up = img_ups.mean(0)
    img_up /= np.linalg.norm(img_up)
    rng = np.random.default_rng(2)
    nrm = normals[np.linalg.norm(normals, axis=1) > 0.5]
    nrm = nrm[rng.choice(len(nrm), min(len(nrm), 40000), replace=False)]
    nrm /= np.linalg.norm(nrm, axis=1)[:, None]
    cands = []
    if sv[1] / sv[0] < 0.2:
        e1 = vt[1]; e2 = vt[2]
        for deg in np.arange(0, 360, 0.5):
            u = math.cos(math.radians(deg)) * e1 + math.sin(math.radians(deg)) * e2
            if u @ img_up > math.cos(math.radians(80)):
                cands.append(u)
    else:
        u0 = vt[2] if vt[2] @ img_up > 0 else -vt[2]
        a = np.cross(u0, [1, 0, 0]) if abs(u0[0]) < 0.9 else np.cross(u0, [0, 1, 0])
        a /= np.linalg.norm(a); b = np.cross(u0, a)
        for r in np.radians(np.arange(0, 15.1, 0.5)):
            for t in np.radians(np.arange(0, 360, 10 if r else 360)):
                cands.append(math.cos(r) * u0 + math.sin(r) * (math.cos(t) * a + math.sin(t) * b))
    scores = [manhattan_score(nrm, u) for u in cands]
    up = cands[int(np.argmax(scores))]
    return up / np.linalg.norm(up), max(scores) / len(nrm)


def ground_plane(pts, up, cell):
    """Lowest well-populated level along up: the street/square around the building."""
    h = pts @ up
    hist, edges = np.histogram(h, bins=max(20, int(np.ptp(h) / cell)))
    strong = np.nonzero(hist > 0.25 * hist.max())[0]
    i = strong[0]
    lo, hi = edges[max(i - 1, 0)], edges[min(i + 2, len(edges) - 1)]
    sel = pts[(h >= lo) & (h <= hi)]
    return float(np.median(sel @ up)), len(sel) / len(pts)


def ransac_ground(pts, up, thresh, iters=3000, seed=1):
    rng = np.random.default_rng(seed)
    sample = pts[rng.choice(len(pts), min(len(pts), 60000), replace=False)]
    best = (0, None)
    for _ in range(iters):
        a, b, c = sample[rng.choice(len(sample), 3, replace=False)]
        n = np.cross(b - a, c - a)
        if np.linalg.norm(n) < 1e-12:
            continue
        n /= np.linalg.norm(n)
        if n @ up < 0:
            n = -n
        if n @ up < math.cos(math.radians(25)):
            continue
        d = sample @ n - a @ n
        inl = int(np.count_nonzero(np.abs(d) < thresh))
        # Prefer the lowest large plane: a big flat roof must not win over the street.
        score = inl - 0.15 * len(sample) * max(0.0, float(np.median(sample @ n) - a @ n) > 0) * 0
        if inl > best[0]:
            best = (inl, (n, float(a @ n)))
    n, off = best[1]
    d = sample @ n - off
    inl = sample[np.abs(d) < thresh]
    # Least-squares refinement on the inliers.
    c = inl.mean(0)
    _, _, vt = np.linalg.svd(inl - c, full_matrices=False)
    n2 = vt[2] if vt[2] @ n > 0 else -vt[2]
    return n2, float(c @ n2), best[0] / len(sample)


def raster(poly_or_pts, res, bounds, is_points=False):
    x0, y0, x1, y1 = bounds
    w, h = int(math.ceil((x1 - x0) / res)), int(math.ceil((y1 - y0) / res))
    img = np.zeros((h, w), bool)
    if is_points:
        ix = ((poly_or_pts[:, 0] - x0) / res).astype(int)
        iy = ((poly_or_pts[:, 1] - y0) / res).astype(int)
        ok = (ix >= 0) & (ix < w) & (iy >= 0) & (iy < h)
        img[iy[ok], ix[ok]] = True
        return img
    from PIL import Image, ImageDraw
    im = Image.new("1", (w, h), 0)
    dr = ImageDraw.Draw(im)
    geoms = getattr(poly_or_pts, "geoms", [poly_or_pts])
    for g in geoms:
        dr.polygon([((x - x0) / res, (y - y0) / res) for x, y in g.exterior.coords], fill=1)
        for hole in g.interiors:
            dr.polygon([((x - x0) / res, (y - y0) / res) for x, y in hole.coords], fill=0)
    return np.array(im, bool)


def close(img, r=1):
    """Binary closing with a (2r+1)^2 box, numpy only (fills the gaps between sparse points)."""
    def dilate(a):
        out = a.copy()
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                out |= np.roll(np.roll(a, dy, 0), dx, 1)
        return out
    return ~dilate(~dilate(img))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ply"); ap.add_argument("sparse"); ap.add_argument("landmark"); ap.add_argument("out")
    ap.add_argument("--preview")
    a = ap.parse_args()

    pts, normals = read_ply(a.ply)
    cams, rights, img_ups, fwds = camera_centres(a.sparse)
    lm = json.loads(Path(a.landmark).read_text())
    fp_utm = shape(lm["footprint_utm"])
    origin = np.array([fp_utm.centroid.x, fp_utm.centroid.y])
    fp = affinity.translate(fp_utm, -origin[0], -origin[1])
    fp_size = math.sqrt(fp.area)

    # 1. up (level horizon + vertical walls)
    up, manhattan = refine_up(normals, rights, img_ups)
    extent = float(np.percentile(np.linalg.norm(pts - np.median(pts, 0), axis=1), 90))

    # 2. ground plane: lowest strong height level
    off, frac = ground_plane(pts, up, cell=0.01 * extent)
    n = up
    rot = rotation_to_z(n)
    p = (pts - n * off) @ rot.T          # ground at z = 0, up = +z
    c2 = ((cams - n * off) @ rot.T)
    h = p[:, 2]

    # 3. building points around the look-at point (least-squares intersection of the optical axes)
    f2 = fwds @ rot.T
    acc_a, acc_b = np.zeros((3, 3)), np.zeros(3)
    for o, d in zip(c2, f2):
        pr = np.eye(3) - np.outer(d, d)
        acc_a += pr; acc_b += pr @ o
    look = np.linalg.lstsq(acc_a, acc_b, rcond=None)[0]
    centre = look[:2]
    reach = float(np.median(np.linalg.norm(c2[:, :2] - centre, axis=1)))
    top = float(np.percentile(h[h > 0], 98))
    near = np.linalg.norm(p[:, :2] - centre, axis=1) < max(reach * 0.8, 1e-6)
    keep = near & (h > 0.12 * top) & (h < 1.2 * top)
    bld = p[keep]
    print(f"up manhattan {manhattan:.2f}, ground frac {frac:.2f}, top {top:.2f}, reach {reach:.2f}, near {near.sum()}")
    if len(bld) < 500:
        raise SystemExit(f"too few building points ({len(bld)})")
    bmean = bld[:, :2].mean(0)
    bxy = bld[:, :2] - bmean
    nz = np.abs((normals[keep] @ rot.T)[:, 2]) if normals is not None else np.zeros(len(bld))
    wxy = bxy[nz < 0.25]                       # wall points: should sit on the footprint outline

    res_m = max(fp_size / 70, 0.4)
    pad = fp_size * 0.8
    bounds = (fp.bounds[0] - pad, fp.bounds[1] - pad, fp.bounds[2] + pad, fp.bounds[3] + pad)
    fp_img = raster(fp, res_m, bounds)
    band = raster(fp.boundary.buffer(max(1.5, res_m * 1.5)), res_m, bounds)
    fp_area = fp_img.sum()
    hgt, wid = fp_img.shape

    def place(xy, theta, s, tx, ty):
        ct, st = math.cos(theta), math.sin(theta)
        q = np.empty_like(xy)
        q[:, 0] = s * (ct * xy[:, 0] - st * xy[:, 1]) + tx
        q[:, 1] = s * (st * xy[:, 0] + ct * xy[:, 1]) + ty
        return q

    def score(theta, s, tx, ty):
        occ = close(raster(place(bxy, theta, s, tx, ty), res_m, bounds, True), 1)
        inter = np.count_nonzero(occ & fp_img)
        iou = inter / (np.count_nonzero(occ) + fp_area - inter + 1e-9)
        if len(wxy) > 50:
            q = place(wxy, theta, s, tx, ty)
            ix = ((q[:, 0] - bounds[0]) / res_m).astype(int); iy = ((q[:, 1] - bounds[1]) / res_m).astype(int)
            ok = (ix >= 0) & (ix < wid) & (iy >= 0) & (iy < hgt)
            wall = np.count_nonzero(band[iy[ok], ix[ok]]) / len(q)
        else:
            wall = 0.0
        recall = inter / (fp_area + 1e-9)
        return 0.45 * wall + 0.35 * recall + 0.2 * iou, iou, wall

    spread = float(np.sqrt(np.mean(np.sum(bxy ** 2, 1))))
    fc = np.array([fp.centroid.x, fp.centroid.y])
    ring = np.array(fp.exterior.coords if fp.geom_type == "Polygon" else max(fp.geoms, key=lambda g: g.area).exterior.coords)
    fp_rms = math.sqrt(np.mean(np.sum((ring - fc) ** 2, 1)))
    s0 = fp_rms / spread * 0.8
    # known real height (landmark json "height_m"): fixes the scale to +-20 %, the most robust cue we have
    expected_h = lm.get("height_m")
    top_near = float(np.percentile(h[near & (h > 0)], 99.5)) if np.any(near & (h > 0)) else top
    if expected_h:
        s_h = expected_h / top_near
        scales = s_h * np.geomspace(0.8, 1.25, 7)
        s_lo, s_hi = s_h * 0.78, s_h * 1.28
    else:
        scales = s0 * np.geomspace(0.45, 2.2, 16)
        s_lo, s_hi = 0.0, float("inf")
    # heading candidates from the dominant wall direction of the scan vs. the footprint edges (mod 90 deg)
    def dominant(angles, weights):
        a4 = np.exp(4j * np.asarray(angles))
        return float(np.angle((a4 * weights).sum()) / 4)
    if normals is not None and len(wxy) > 200:
        wn = (normals[keep] @ rot.T)[nz < 0.25][:, :2]
        phi_w = dominant(np.arctan2(wn[:, 1], wn[:, 0]) + math.pi / 2, np.ones(len(wn)))
    else:
        phi_w = None
    edges = []
    for g in getattr(fp, "geoms", [fp]):
        cs = np.array(g.exterior.coords)
        d = np.diff(cs, axis=0)
        edges.append((np.arctan2(d[:, 1], d[:, 0]), np.hypot(d[:, 0], d[:, 1])))
    phi_f = dominant(np.concatenate([e[0] for e in edges]), np.concatenate([e[1] for e in edges]))
    if phi_w is not None:
        base = phi_f - phi_w
        headings = [base + k * math.pi / 2 + math.radians(dd) for k in range(4) for dd in (-6, -3, 0, 3, 6)]
    else:
        headings = [math.radians(d) for d in range(0, 360, 3)]
    coarse = []
    span = fp_size * 0.35
    for th in headings:
        for s in scales:
            for dx in np.linspace(-span, span, 3):
                for dy in np.linspace(-span, span, 3):
                    coarse.append((score(th, s, fc[0] + dx, fc[1] + dy)[0], [th, s, fc[0] + dx, fc[1] + dy]))
    coarse.sort(key=lambda t: -t[0])
    # translation search around the best few (the scene may extend beyond the building on one side)
    best = coarse[0]
    span = fp_size * 0.3
    for _, (th, sc, _, _) in coarse[:12]:
        for dx in np.linspace(-span, span, 9):
            for dy in np.linspace(-span, span, 9):
                v = score(th, sc, fc[0] + dx, fc[1] + dy)[0]
                if v > best[0]:
                    best = (v, [th, sc, fc[0] + dx, fc[1] + dy])
    x = best[1]
    steps = [math.radians(1.5), 0.03, res_m * 2, res_m * 2]
    val = best[0]
    for _ in range(6):
        improved = True
        while improved:
            improved = False
            for i in range(4):
                for sgn in (1, -1):
                    y = list(x)
                    y[i] = x[i] + sgn * (steps[i] * (x[1] if i == 1 else 1))
                    if not s_lo <= y[1] <= s_hi:
                        continue
                    v = score(*y)[0]
                    if v > val + 1e-4:
                        x, val, improved = y, v, True
        steps = [st_ / 2 for st_ in steps]
    # ICP refinement: wall points onto the footprint outline (2D similarity, Umeyama), shrinking match radius
    if len(wxy) > 200:
        rng = np.random.default_rng(3)
        wsub = wxy[rng.choice(len(wxy), min(len(wxy), 4000), replace=False)]
        outline = []
        for g in getattr(fp, "geoms", [fp]):
            for ring in [g.exterior, *g.interiors]:
                L = ring.length
                outline += [ring.interpolate(d).coords[0] for d in np.arange(0, L, 0.5)]
        outline = np.array(outline)
        cand = list(x)
        best_icp = score(*cand)[0]
        for radius in (6.0, 4.0, 3.0, 2.0, 1.5, 1.5, 1.0, 1.0):
            q = place(wsub, *cand)
            d2 = ((q[:, None, :] - outline[None, :, :]) ** 2).sum(-1)
            j = d2.argmin(1)
            dist = np.sqrt(d2[np.arange(len(q)), j])
            m_ = dist < radius
            if m_.sum() < 50:
                break
            src, dst = wsub[m_], outline[j[m_]]
            ms, md = src.mean(0), dst.mean(0)
            cs, cd = src - ms, dst - md
            u, sv, vt = np.linalg.svd(cd.T @ cs)
            r = u @ vt
            if np.linalg.det(r) < 0:
                u[:, -1] *= -1
                r = u @ vt
            sc = sv.sum() / (cs ** 2).sum()
            th = math.atan2(r[1, 0], r[0, 0])
            t = md - sc * (r @ ms)
            trial = [th, sc, t[0], t[1]]
            if not s_lo <= sc <= s_hi:
                break
            v = score(*trial)[0]
            if v >= best_icp - 0.01:
                cand, best_icp = trial, max(v, best_icp)
        if best_icp >= val - 0.01:
            x, val = cand, best_icp
    _, iou_v, wall_v = score(*x)
    theta, s, tx, ty = x

    # compose: scene -> ground frame -> centred building -> rotated/scaled -> footprint-local metres
    m_ground = np.eye(4)
    m_ground[:3, :3] = rot
    m_ground[:3, 3] = -rot @ (n * off)
    m_centre = np.eye(4)
    m_centre[:2, 3] = -bmean
    ct, st = math.cos(theta), math.sin(theta)
    m_sim = np.diag([s, s, s, 1.0])
    m_sim[:2, :2] = s * np.array([[ct, -st], [st, ct]])
    m_sim[:2, 3] = [tx, ty]
    m = m_sim @ m_centre @ m_ground
    height = top_near * s
    result = {"matrix": m.tolist(), "origin_utm": origin.tolist(), "score": round(val, 3), "iou": round(iou_v, 3), "wall_fit": round(wall_v, 3), "scale": s,
              "heading_deg": math.degrees(theta) % 360, "expected_height_m": expected_h, "height_m": round(height, 1), "ground_inliers": round(frac, 3),
              "footprint_area_m2": round(fp.area, 1), "points": int(len(pts)), "building_points": int(len(bld))}
    Path(a.out).write_text(json.dumps(result, indent=1))
    print(json.dumps({k: v for k, v in result.items() if k != "matrix"}))

    if a.preview:
        from PIL import Image
        q = (np.c_[pts, np.ones(len(pts))] @ m.T)[:, :3]
        occ = raster(q[(q[:, 2] > 1.5) & (q[:, 2] < height * 1.2)], res_m / 2, bounds, True)
        fpi = raster(fp, res_m / 2, bounds)
        rgb = np.zeros(occ.shape + (3,), np.uint8)
        rgb[fpi] = (60, 60, 160)
        rgb[occ] = (230, 200, 60)
        rgb[occ & fpi] = (60, 220, 90)
        Image.fromarray(rgb[::-1]).resize((occ.shape[1] * 2, occ.shape[0] * 2), Image.NEAREST).save(a.preview)


if __name__ == "__main__":
    main()
