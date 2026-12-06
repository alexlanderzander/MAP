"""Manual four-corner pilot: project a *real* Commons photo onto surveyed street-front LoD2.

This is an evidence-backed VISUAL DRAFT, not automated photo registration
and not a native DayZ game object. CC BY-SA photo rights remain separate.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps
import trimesh
from shapely.geometry import LineString, Polygon

from frontage_probe import osm_context


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def source_street_polyline(report):
    """Select the actual surveyed street-contact edges, not the rear courtyard."""
    rows = [r for r in report["frontage_candidates"] if r["frontage_candidate"]]
    if len({r["citygml_id"] for r in rows}) != 1 or len(rows) != 1:
        raise ValueError("This manual pilot requires exactly one unambiguous LoD2 street-front ground polygon")
    row, = rows
    if row["citygml_id"] != "DEBE01YYK00006AF":
        raise ValueError("Manual image control points were authored for a different house")
    if report["geometry_sha256"] != report["expected_previous_tile_sha256"]:
        raise ValueError("Street-front geometry changed; recalibrate facade photo before use")
    if not report.get("address_verified"):
        raise ValueError("OSM house-number gate did not pass")
    _, _, _, street, _ = osm_context()
    ring = row["ground_utm"]
    edges = [i for i in range(len(ring))
             if LineString([ring[i], ring[(i+1) % len(ring)]]).interpolate(.5, normalized=True).distance(street) < .41]
    if not edges or edges != list(range(edges[0], edges[-1]+1)) or edges[-1] >= len(ring)-1:
        raise ValueError("Street-contact LoD2 edges are not a single simple polyline")
    line = np.asarray(ring[edges[0]:edges[-1]+2], dtype=np.float64)
    length = float(np.linalg.norm(np.diff(line, axis=0), axis=1).sum())
    if not 12 < length < 20:
        raise ValueError(f"Street facade length {length:.2f}m is inconsistent with calibration")
    return line, edges, length


def _photo_band(image, points, size, target):
    """Rectify four approx. photo pixels onto a 2D facade UV band."""
    corners = np.float32(points)
    width, height = size
    if corners.shape != (4,2) or not np.isfinite(corners).all():
        raise ValueError("Need four finite photo corners, in TL/TR/BR/BL order")
    if (corners[:,0].min() < 0 or corners[:,1].min() < 0
            or corners[:,0].max() >= image.shape[1] or corners[:,1].max() >= image.shape[0]):
        raise ValueError("Manual photo corners fall outside source image")
    target_pts = np.float32([[0,0],[width-1,0],[width-1,height-1],[0,height-1]])
    transform = cv2.getPerspectiveTransform(corners, target_pts)
    if abs(np.linalg.det(transform)) < 1e-8:
        raise ValueError("Degenerate photo-rectification homography")
    band = cv2.warpPerspective(image, transform, (width,height))
    if band.shape != (height,width,3):
        raise ValueError("Image rectification size mismatch")
    cv2.imwrite(str(target), band)
    return transform.tolist()


def _surface(line, origin, lo, hi, image, original_polygon):
    verts, uvs, triangles = [], [], []
    total = np.r_[0,np.cumsum(np.linalg.norm(np.diff(line,axis=0),axis=1))]
    outline = Polygon(original_polygon)
    # Every surveyed facade segment has its own exterior face normal.
    for j in range(len(line)):
        if j == len(line)-1:
            heading = line[j]-line[j-1]
        else:
            heading = line[j+1]-line[j]
        heading /= np.linalg.norm(heading)
        norm = np.array([heading[1],-heading[0]]) if outline.exterior.is_ccw else np.array([-heading[1],heading[0]])
        p = line[j]-origin[:2]+norm*.021
        verts.extend([[p[0],p[1],lo],[p[0],p[1],hi]])
        u = total[j]/total[-1]
        uvs.extend([[u,0],[u,1]])
    for j in range(len(line)-1):
        a,b,c,d=2*j,2*j+1,2*j+2,2*j+3
        triangles.extend([[a,d,c],[a,b,d]])
    mesh = trimesh.Trimesh(vertices=verts, faces=triangles, process=False)
    mesh.visual=trimesh.visual.TextureVisuals(
        uv=uvs,material=trimesh.visual.texture.SimpleMaterial(
            image=Image.open(image).convert("RGB"), diffuse=[255,255,255,255]))
    return mesh


def _showcase(out, photo, upper, ground, report):
    """A plain photographic proof; no generated/invented building imagery."""
    width,height=1590,1050
    sheet=Image.new("RGB",(width,height),"#ecece8")
    draw=ImageDraw.Draw(sheet)
    fonts=["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
           "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"]
    path=next((p for p in fonts if Path(p).exists()),None)
    title=ImageFont.truetype(path,30) if path else ImageFont.load_default()
    body=ImageFont.truetype(path,19) if path else ImageFont.load_default()
    draw.text((34,20),"SOPHIENSTRASSE 5  |  Echte Fotografie auf amtlicher LoD2-Geometrie",font=title,fill="#18333c")
    draw.text((34,66),"Street-front CityGML ID: "+report["selected_lo_d2_ids"][0]+
              "  /  manual calibration: NOT confirmed",font=body,fill="#a1301f")
    original=ImageOps.contain(Image.open(photo).convert("RGB"),(438,842),Image.Resampling.LANCZOS)
    sheet.paste(original,(35+(438-original.width)//2,106+(842-original.height)//2))
    draw.text((35,959),"Originalfoto 2012 (Quelle Commons)",font=body,fill="#283c43")
    top=ImageOps.fit(Image.open(upper).convert("RGB"),(1066,578),Image.Resampling.LANCZOS)
    bottom=ImageOps.fit(Image.open(ground).convert("RGB"),(1066,238),Image.Resampling.LANCZOS)
    sheet.paste(top,(492,106))
    sheet.paste(bottom,(492,714))
    draw.text((494,689),"Fensterebene (manuell entzerrt)",font=body,fill="#283c43")
    draw.text((494,959),"Erdgeschoss (2012; nicht fuer Spieltexturen freigegeben)",font=body,fill="#283c43")
    draw.text((34,1020),"Foto: Kvikk / Wikimedia Commons / CC BY-SA 3.0. Dach und fehlende Stockwerke NICHT fotografisch belegt.",font=body,fill="#a1301f")
    sheet.save(out)


def build(artifact, spec_file):
    artifact=Path(artifact)
    spec=json.loads(Path(spec_file).read_text(encoding="utf-8"))
    report=json.loads((artifact/"result.json").read_text(encoding="utf-8"))
    line, edge_indices, frontage_length=source_street_polyline(report)
    if spec["building_id"] != report["selected_lo_d2_ids"][0]:
        raise ValueError("Photo calibration and surveyed CityGML ID differ")
    photo=artifact / spec["photo_file"]
    img=cv2.imread(str(photo))
    if img is None or list(img.shape[:2][::-1]) != spec["image_dimensions_px"]:
        raise ValueError("Source image resolution changed: manual landmarks invalid")
    meta=json.loads((artifact/"photo-metadata.json").read_text(encoding="utf-8"))
    source_info=next((x for x in meta.get("images", []) if spec["photo_source_title"] in x["title"]),None)
    if not source_info or "BY-SA" not in source_info.get("license",""):
        raise ValueError("Original photo or attribution/license evidence unavailable")
    upper=artifact/"facade-window-band-draft.png"
    ground=artifact/"facade-ground-band-draft.png"
    up_h=_photo_band(img,spec["upper_quad_tl_tr_br_bl"],(1920,1056),upper)
    low_h=_photo_band(img,spec["ground_quad_tl_tr_br_bl"],(1920,676),ground)
    original=artifact/"front-house-lod2.obj"
    if not original.exists():
        raise FileNotFoundError("Measured 3D source missing")
    base=trimesh.load(original,force="mesh",process=False)
    if base.faces.shape[0] < 80:
        raise ValueError("Unreasonably few source LoD2 triangles")
    # Vertex colors avoid trimesh's optional scipy.sparse dependency on slim GitHub CPU runners.
    base.visual.vertex_colors=np.tile(np.array([203,205,202,255],dtype=np.uint8),(len(base.vertices),1))
    origin= np.asarray(report["frontage_candidates"][0]["ground_utm"][0]+
                       [spec["ground_z_m_assumption"]],dtype=np.float64)
    # Native OBJ is relative to the first official selected ground vertex;
    # the full 3D source is left untouched, two photo layers are drawn in front.
    polygon=report["frontage_candidates"][0]["ground_utm"]
    scene=trimesh.Scene()
    scene.add_geometry(base,geom_name="Official Berlin LoD2 complete outer envelope")
    bands=[]
    for name,lo,hi,filename in (("upper",4.0,11.5,upper),("ground",.05,4.0,ground)):
        scene.add_geometry(_surface(line,origin,lo,hi,filename,polygon),
                           geom_name="MANUAL DRAFT "+name+" CC-BY-SA photo skin")
        bands.append({"label":name,"height_from_ground_m":[lo,hi],"texture":filename.name})
    dest=artifact/"front-house-photo-projection-draft.glb"
    scene.export(str(dest))
    proof={
        "status":"VISUAL_DRAFT_NEEDS_MANUAL_REVIEW",
        "citygml_id":spec["building_id"],"official_survey_sha256":report["geometry_sha256"],
        "source_obj_sha256":file_hash(original),"model_sha256":file_hash(dest),
        "photo_sha256":file_hash(photo),"photo_source":source_info["file_page"],
        "author":spec["author"],"license":source_info["license"],
        "street_edges":edge_indices,"street_length_m":round(frontage_length,3),
        "photo_size_px":spec["image_dimensions_px"],"quad_upper_px":spec["upper_quad_tl_tr_br_bl"],
        "quad_ground_px":spec["ground_quad_tl_tr_br_bl"],
        "rectification_homographies": {"upper":up_h,"ground":low_h},
        "bands":bands,"model_origin_utm_xy_ground_m":origin.tolist(),
        "native_dayz_odol_validated":False,"photo_walls_automatically_matched":False,
        "photo_reprojection_error_px":None,
        "reason":"Image quad is visually estimated; no measured 2D/3D control points; historic shop signage, people and occlusions persist",
        "license_clearance_for_mod_distribution":False,
    }
    (artifact/"photo-projection-proof.json").write_text(json.dumps(proof,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    _showcase(artifact/"photo-projection-review.png",photo,upper,ground,report)
    return proof


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asset-dir",type=Path,required=True)
    parser.add_argument("--spec",type=Path,default=Path(__file__).with_name("sophienstrasse5_manual_calibration.json"))
    args=parser.parse_args()
    proof=build(args.asset_dir,args.spec)
    print(json.dumps({key:proof[key] for key in ("status","citygml_id","model_sha256","street_length_m")},ensure_ascii=False))


if __name__=="__main__":
    main()
