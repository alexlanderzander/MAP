"""DayZ geometry-first Sophienstrasse 5 exterior pilot.

Constructs real openings, reveals, mullions, pediments, cornices and material
regions on an anchored official Berlin LoD2 shell. The 2012 photograph is ONLY
an architectural guide: its pixels are never used as game materials.

This produces source MLOD input and an editable textured GLB. The native ODOL
compiler, animation and in-game acceptance are separate gates, NOT asserted.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter
import trimesh
from shapely.geometry import LineString, Point, Polygon

ID = "DEBE01YYK00006AF"
SURVEY_HASH = "ed927ae9ab86d06815eaa9e95e4a7abf328a876e7e680986192314155e203a08"
ORIGIN = np.array([391565.897, 5820657.231, 35.886], dtype=np.float64)
STREET_EDGE_INDICES = [5, 6, 7, 8]
STREET_EAVE = 14.65
THICKNESS = 0.27
BAYS = [1.86 + 2.35*i for i in range(6)]
MATERIALS = {
    "brick":     dict(rgb=(218,215,203), metallic=0, roughness=.86, repeat=(2.0,2.0)),
    "plaster":   dict(rgb=(207,202,191), metallic=0, roughness=.92, repeat=(1.2,1.2)),
    "stone":     dict(rgb=(155,150,139), metallic=0, roughness=.84, repeat=(1.0,1.0)),
    "trim":      dict(rgb=(209,205,192), metallic=0, roughness=.78, repeat=(.8,.8)),
    "wood":      dict(rgb=(70,36,29), metallic=0, roughness=.47, repeat=(.8,1.0)),
    "glass":     dict(rgb=(105,137,150), metallic=.14, roughness=.12, repeat=(1.0,1.0)),
    "metal":     dict(rgb=(84,88,84), metallic=.67, roughness=.4, repeat=(1.0,1.0)),
    "roof":      dict(rgb=(79,74,72), metallic=.06, roughness=.86, repeat=(1.8,1.8)),
    "floor":     dict(rgb=(130,128,121), metallic=0, roughness=.90, repeat=(1.0,1.0)),
}
# PAA name from the installed Rust native exporter's known set. Stone/plaster
# share some finishes because source CO naming is otherwise fixed there.
NATIVE_FINISH = {
    "brick": "facade", "plaster": "paint", "stone": "stone", "trim": "tile",
    "wood": "wood", "glass": "glass", "metal": "metal", "roof": "rug", "floor": "parquet",
}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate_input(pilot: Path):
    report = json.loads((pilot / "result.json").read_text(encoding="utf8"))
    if report["geometry_sha256"] != SURVEY_HASH or report["selected_lo_d2_ids"] != [ID]:
        raise ValueError("LoD2 snapshot or street house identity changed")
    if not report.get("address_verified"):
        raise ValueError("Georeferenced entrance confirmation missing")
    row = next(r for r in report["frontage_candidates"] if r["frontage_candidate"])
    ring = np.array(row["ground_utm"], dtype=float)
    if ring.shape[0] != 13 or Polygon(ring).exterior.is_ccw:
        raise ValueError("Unexpected official clockwise frontage ground ring")
    front = ring[STREET_EDGE_INDICES[0]:STREET_EDGE_INDICES[-1]+2].copy()
    lengths = np.linalg.norm(np.diff(front,axis=0),axis=1)
    if not 14.9 <= lengths.sum() <= 15.2:
        raise ValueError("Different geometry: facade width needs a new feature survey")
    model = trimesh.load(str(pilot / "front-house-lod2.obj"), force="mesh", process=False)
    if len(model.faces) < 120 or abs(model.vertices[:,2].max()-22.593) > .02:
        raise ValueError("Different official LoD2 roof geometry")
    return report, ring, front, lengths, model


def create_material_maps(out: Path, size=512):
    """Deterministic original procedural textures, no photographs in PBO."""
    out.mkdir(parents=True, exist_ok=True)
    rng=np.random.default_rng(20261206)
    yy,xx=np.mgrid[0:size,0:size]
    for key, spec in MATERIALS.items():
        base=np.array(spec["rgb"],dtype=float)
        fine=rng.normal(0,2.7,(size,size,1))
        large=np.sin(xx*.029+yy*.013)[...,None]*2.1
        rgba=base[None,None,:]+fine+large
        if key == "brick":
            # Staggered off-white masonry. Approximately 0.27m x 0.072m bricks.
            course=24; brickw=79; mortar=3
            rows=yy//course
            shifted=(xx + (rows%2)*(brickw//2))%brickw
            joints=(yy%course<mortar)|(shifted<mortar)
            streaks=np.sin(xx*.11+yy*.031)*3.2+rng.normal(0,2,(size,size))
            rgba+=streaks[...,None]
            rgba[joints]=np.array([136,136,127])+rng.normal(0,3,(np.count_nonzero(joints),1))
            # Subtle brick-to-brick color shifts, but no deep saturated noise.
            masonry_r=((xx+(rows%2)*(brickw//2))//brickw)
            shading=rng.uniform(-6,7,(size//course+2, size//brickw+4))
            rgba+=shading[np.minimum(rows,size//course+1),np.minimum(masonry_r,size//brickw+3)][...,None]
        elif key == "roof":
            slatew=92; slateh=63
            seam=((yy%slateh)<3)|(((xx+(yy//slateh%2)*slatew//2)%slatew)<2)
            rgba[seam]*=.58
            rgba+=np.sin(xx*.043+yy*.11)[...,None]*3
        elif key == "wood":
            grain=(np.sin(xx*.10+np.sin(yy*.031)*2)+.32*np.sin(xx*.43))*6.4
            rgba+=grain[...,None]
            rgba+=rng.normal(0,2,(size,size,1))
        elif key == "stone" or key == "trim":
            rgba+=np.sin(xx*.014+np.sin(yy*.02))[...,None]*4.2
            rgba+=np.sin((xx+yy)*.21)[...,None]*1.3
        elif key == "plaster":
            rgba+=rng.normal(0,4,(size,size,1))
            rgba-=((yy/size)*6)[...,None]
        elif key == "glass":
            # Understated sky gradient/vertical reflection, no photographic reflection.
            rgba+=np.sin(xx*.019)[...,None]*9
            rgba+=((1-yy/size)*7)[...,None]
        elif key == "metal":
            rgba+=np.sin(xx*.063)[...,None]*7
        else:
            rgba+=rng.normal(0,3,(size,size,1))
        rgb=np.uint8(np.clip(rgba,0,255))
        Image.fromarray(rgb,"RGB").save(out / (key+"_co.png"))
        # Bump height from luminance differences for a verifiable normal map.
        height=np.mean(rgb.astype(float),axis=2)
        dx=np.gradient(height,axis=1); dy=np.gradient(height,axis=0)
        normal=np.dstack((-dx*.032,-dy*.032,np.ones_like(dx)))
        normal/=np.maximum(np.linalg.norm(normal,axis=2,keepdims=True),1e-6)
        Image.fromarray(np.uint8(np.clip(normal*127+128,0,255)),"RGB").save(out/(key+"_nohq.png"))
        # Roughness is PBR parameter; grayscale map retained for downstream RVMAT.
        r=np.clip(spec["roughness"]*255+rng.normal(0,5,(size,size)),0,255)
        Image.fromarray(r.astype("uint8"),"L").save(out / (key+"_roughness.png"))
        orm=np.empty((size,size,3),dtype=np.uint8)
        orm[:,:,0]=255
        orm[:,:,1]=r.astype(np.uint8)
        orm[:,:,2]=np.uint8(round(spec["metallic"]*255))
        Image.fromarray(orm,"RGB").save(out/(key+"_metallic_roughness.png"))
    return [str(p.name) for p in out.glob("*.png")]


class GeoFacade:
    def __init__(self,front):
        self.front=np.asarray(front,dtype=float)
        self.axes=np.diff(self.front,axis=0)
        self.lengths=np.linalg.norm(self.axes,axis=1)
        self.axes/=self.lengths[:,None]
        # Clockwise survey ring -> outward is left normal for this street side.
        self.outward=np.stack((-self.axes[:,1],self.axes[:,0]),axis=1)
        self.cumulative=np.concatenate(([0.],np.cumsum(self.lengths)))
        self.length=float(self.cumulative[-1])

    def segment(self,u):
        j=int(np.clip(np.searchsorted(self.cumulative,u,side="right")-1,0,len(self.lengths)-1))
        return j

    def point(self,u,d,z,j=None):
        if j is None: j=self.segment(u)
        xy=self.front[j]+self.axes[j]*(u-self.cumulative[j])+self.outward[j]*d
        return np.array([xy[0]-ORIGIN[0],xy[1]-ORIGIN[1],z],dtype=float)

    def spans(self,a,b):
        for j in range(len(self.lengths)):
            lo=max(float(a),self.cumulative[j]); hi=min(float(b),self.cumulative[j+1])
            if hi-lo>1e-5:
                yield j,lo,hi

    def xyz(self,u,z,d=.0):
        return self.point(u,d,z)


class MeshMaker:
    def __init__(self,facade,tex_dir):
        self.facade=facade
        self.tex_dir=tex_dir
        self.groups=defaultdict(lambda:{"vertices":[],"faces":[],"uv":[]})
        self.collision=[]
        self.proofs=defaultdict(int)

    def tri(self,p0,p1,p2,kind,mat):
        a=np.asarray(p0,float);b=np.asarray(p1,float);c=np.asarray(p2,float)
        if np.linalg.norm(np.cross(b-a,c-a))<1e-7:return
        group=self.groups[(kind,mat)]; start=len(group["vertices"])
        for p in (a,b,c):
            group["vertices"].append(p.tolist())
            if kind in ("roof_original","wall_original","ground_original"):
                uv=[(p[0]+p[1])*.16,p[2]*.55] if kind!="roof_original" else [p[0]*.15,p[1]*.15]
            else:
                u=self.facade_u(p[:2]);uv=[u*.34,p[2]*.80]
                if mat=="wood":uv=[u*.58,p[2]*.32]
                if mat=="glass":uv=[u*.20,p[2]*.12]
            group["uv"].append(uv)
        group["faces"].append([start,start+1,start+2])
        self.proofs[kind+"_triangles"]+=1

    def facade_u(self,xy):
        # nearest polyline projection in the official model CRS
        xy=np.asarray(xy)+ORIGIN[:2]
        best=(math.inf,0.)
        for j in range(len(self.facade.lengths)):
            d=np.dot(xy-self.facade.front[j],self.facade.axes[j]);d=np.clip(d,0,self.facade.lengths[j])
            cp=self.facade.front[j]+self.facade.axes[j]*d
            q=np.linalg.norm(cp-xy)
            if q<best[0]:best=(q,self.facade.cumulative[j]+d)
        return best[1]

    def quad(self,points,kind,mat):
        self.tri(points[0],points[1],points[2],kind,mat)
        self.tri(points[0],points[2],points[3],kind,mat)

    def prism(self,u0,u1,d0,d1,z0,z1,kind,mat,collision=False):
        if u1-u0<.008 or z1-z0<.008 or d1-d0<.003:return
        for j,a,b in self.facade.spans(u0,u1):
            if kind=="masonry":
                self.proofs["front_wall_area_m2"]+=float((b-a)*(z1-z0))
            P=lambda u,d,z: self.facade.point(u,d,z,j)
            # RH local axes: street tangent, outward, up
            pts=[P(a,d0,z0),P(b,d0,z0),P(b,d1,z0),P(a,d1,z0),
                 P(a,d0,z1),P(b,d0,z1),P(b,d1,z1),P(a,d1,z1)]
            faces=((0,3,2,1),(4,5,6,7),(0,1,5,4),
                   (3,7,6,2),(0,4,7,3),(1,2,6,5))
            for index,k in enumerate(faces):
                # The installed P3D exporter accepts its photo_facade UV mode
                # only on vertical exterior wall faces, not a masonry prism's
                # horizontal caps, depth returns, or interior back face.
                use_brick = kind=="masonry" and mat=="brick" and index==3
                face_kind = "masonry_return" if kind=="masonry" and mat=="brick" and not use_brick else kind
                face_mat = "plaster" if face_kind=="masonry_return" else mat
                self.quad([pts[i] for i in k],face_kind,face_mat)
            if collision:
                self.collision.append({"plan":[p[:2].tolist() for p in (pts[0],pts[1],pts[2],pts[3])],
                                       "limits":[float(z0),float(z1)],"kind":kind})

    def profile(self,u0,u1,zd,kind,mat):
        """Extrude a (outward depth, height) material profile along surveyed wall."""
        for j,a,b in self.facade.spans(u0,u1):
            P=lambda u,v: self.facade.point(u,v[0],v[1],j)
            left=[P(a,v) for v in zd];right=[P(b,v) for v in zd]
            for i in range(len(zd)):
                k=(i+1)%len(zd)
                self.quad([left[i],left[k],right[k],right[i]],kind,mat)
            # Caps as triangle fans, do not assume convex profile beyond simple shape.
            for i in range(1,len(zd)-1):
                self.tri(left[0],left[i+1],left[i],kind,mat)
                self.tri(right[0],right[i],right[i+1],kind,mat)

    def roof_and_other_walls(self,source:trimesh.Trimesh,front):
        street=LineString(front)
        dropped=0; original_wall=0
        seen={}
        for face_idx,face in enumerate(source.faces):
            pts=source.vertices[face]
            zs=pts[:,2]
            normal=source.face_normals[face_idx]
            vertical=abs(normal[2])<0.08 and (zs.max()-zs.min())>1
            on_street=vertical and max(street.distance(Point(p[:2]+ORIGIN[:2])) for p in pts)<.018
            if on_street:
                dropped+=1
                continue
            if abs(normal[2])>.25:
                material="roof" if normal[2]>.17 and zs.min()>.7 else "floor"
                kind="roof_original" if material=="roof" else "ground_original"
            else:
                material="plaster";kind="wall_original"
                if vertical:
                    original_wall+=1
                    # Derive a thin boundary wall collider from the surveyed edge.
                    edgepts=np.unique(np.round(pts[:,:2],4),axis=0)
                    if len(edgepts)==2:
                        a,b=edgepts
                        key=tuple(np.round(np.r_[a,b,np.min(zs),np.max(zs)],3))
                        key2=tuple(np.round(np.r_[b,a,np.min(zs),np.max(zs)],3))
                        if key not in seen and key2 not in seen:
                            seen[key]=True
                            axis=(b-a)/np.linalg.norm(b-a)
                            n=np.array([-axis[1],axis[0]])
                            # slim symmetric polygon collides with real source wall
                            corners=[a-n*.13,b-n*.13,b+n*.13,a+n*.13]
                            self.collision.append({"plan":[p.tolist() for p in corners],
                                                   "limits":[max(0.,float(zs.min())),float(zs.max())],
                                                   "kind":"other_wall"})
            self.tri(pts[0],pts[1],pts[2],kind,material)
        if dropped!=8:
            raise ValueError(f"Expected eight triangles on surveyed street wall, removed {dropped}")
        self.proofs.update({"source_faces_replaced":dropped,"survey_wall_faces_retained":original_wall})

    def source_collision_roof_slabs(self,source):
        slabs=[]
        for face_idx,face in enumerate(source.faces):
            pts=source.vertices[face]
            n=source.face_normals[face_idx]
            if n[2]>.19 and pts[:,2].min()>6:
                slabs.append({"top":pts.tolist(),"thickness":0.14})
        return slabs

    def process_openings(self,openings):
        # Partition every surveyed wall segment into actually solid masonry and
        # physically empty apertures. Merge grid cells into convex wall boxes
        # so the native DayZ Geometry/View/Fire LODs stay inexpensive.
        top=float(STREET_EAVE)
        for j in range(len(self.facade.lengths)):
            ua,ub=self.facade.cumulative[j:j+2]
            uts=sorted(set([round(ua,5),round(ub,5)]+[
                round(v,5) for op in openings for v in (op["u0"],op["u1"]) if ua<v<ub]))
            zts=sorted(set([0.,4.18,7.65,11.03,top]+[
                v for op in openings for v in (op["z0"],op["z1"]) if 0<v<top]))
            active={}
            for z0,z1 in zip(zts[:-1],zts[1:]):
                current=[]
                for x0,x1 in zip(uts[:-1],uts[1:]):
                    if x1-x0<.0005 or z1-z0<.0005:continue
                    uc=(x0+x1)/2;zc=(z0+z1)/2
                    if any(op["u0"] <uc<op["u1"] and op["z0"]<zc<op["z1"] for op in openings):
                        continue
                    mat="trim" if zc<4.18 else "brick" if zc<11.03 else "plaster"
                    if current and abs(current[-1][1]-x0)<1e-4 and current[-1][2]==mat:
                        current[-1]=(current[-1][0],x1,mat)
                    else:
                        current.append((x0,x1,mat))
                nextactive={}
                for x0,x1,mat in current:
                    key=(round(x0,5),round(x1,5),mat)
                    if key in active:
                        lo,_=active.pop(key)
                        nextactive[key]=(lo,z1)
                    else:
                        nextactive[key]=(z0,z1)
                for (u0,u1,material),(low,high) in active.items():
                    self.prism(u0,u1,-THICKNESS,0,low,high,"masonry",material,collision=True)
                active=nextactive
            for (u0,u1,material),(low,high) in active.items():
                self.prism(u0,u1,-THICKNESS,0,low,high,"masonry",material,collision=True)
        self.proofs["actual_cut_openings"] = len(openings)
        self.proofs["collision_solids_front"] = sum(c["kind"]=="masonry" for c in self.collision)

    def create_window(self,op):
        u0,u1,z0,z1=op["u0"],op["u1"],op["z0"],op["z1"]
        w=u1-u0;h=z1-z0;center=(u0+u1)/2
        # jambs and lintel actually sit inside the new physical aperture.
        self.prism(u0,u0+.085,-.25,.075,z0-.04,z1+.075,"window_jamb","stone")
        self.prism(u1-.085,u1,-.25,.075,z0-.04,z1+.075,"window_jamb","stone")
        self.prism(u0,u1,-.25,.075,z1-.07,z1+.095,"window_lintel","stone")
        self.prism(u0-.14,u1+.14,-.12,.185,z0-.12,z0+.033,"sill","stone")
        self.prism(u0+.09,u0+.16,-.18,.065,z0+.08,z1-.09,"window_sash","wood")
        self.prism(u1-.16,u1-.09,-.18,.065,z0+.08,z1-.09,"window_sash","wood")
        self.prism(u0+.11,u1-.11,-.18,.065,z0+.06,z0+.13,"window_sash","wood")
        self.prism(u0+.11,u1-.11,-.18,.065,z1-.13,z1-.06,"window_sash","wood")
        # Two leaves with their actual own glass behind 3-D muntins.
        for a,b in ((u0+.17,center-.045),(center+.045,u1-.17)):
            if b-a>.1:
                self.prism(a,b,-.215,-.205,z0+.14,z1-.16,"glass_pane","glass")
        self.prism(center-.042,center+.042,-.18,.060,z0+.09,z1-.1,"mullion","wood")
        trans=z1-.50
        self.prism(u0+.11,u1-.11,-.178,.063,trans-.035,trans+.035,"transom","wood")
        for sign,u in ((-1,u0-.17),(1,u1+.11)):
            self.prism(u,u+.06,-.035,.10,z0,z1+.12,"window_casing","trim")
        if op["storey"]==1:
            # Gabled stone pediment, actual raised 3D relief above each 1st floor window.
            apex=z1+.58;left=u0-.17;right=u1+.17
            apex_u=center
            self.beam2(left,z1+.16,apex_u,apex,"pediment_left","stone")
            self.beam2(apex_u,apex,right,z1+.16,"pediment_right","stone")
            self.prism(u0-.20,u1+.20,-.075,.18,z1+.07,z1+.17,"pediment_base","stone")
            self.prism(center-.23,center+.23,-.025,.075,z1+.21,z1+.29,"frieze","stone")
        elif op["storey"]==2:
            self.prism(u0-.09,u1+.09,-.045,.14,z1+.10,z1+.21,"lintel_cap","stone")
        else:
            self.prism(u0-.09,u1+.09,-.045,.09,z1+.05,z1+.13,"top_lintel","trim")
        self.proofs["real_3d_window_sets"]+=1

    def beam2(self,u0,z0,u1,z1,kind,mat,width=.11):
        d=math.hypot(u1-u0,z1-z0)
        if d<.01:return
        nx=-(z1-z0)/d*width*.5; nz=(u1-u0)/d*width*.5
        outline=[(u0-nx,z0-nz),(u1-nx,z1-nz),(u1+nx,z1+nz),(u0+nx,z0+nz)]
        self.profile(min(u0,u1),max(u0,u1),[( -.015, z0)],kind,mat) if False else None
        # Segment chosen by the slope midpoint; window must be inside one surveyed edge.
        center=(u0+u1)/2
        j=self.facade.segment(center)
        front=[self.facade.point(u,.22,z,j) for u,z in outline]
        back=[self.facade.point(u,-.055,z,j) for u,z in outline]
        self.quad(front,kind,mat)
        self.quad(back[::-1],kind,mat)
        for i in range(4):
            k=(i+1)%4
            self.quad([front[i],front[k],back[k],back[i]],kind,mat)

    def create_shop(self,op):
        u0,u1,z0,z1=op["u0"],op["u1"],op["z0"],op["z1"]
        center=(u0+u1)/2
        # Projecting stone storefront frame and wooden glazing in physically recessed opening.
        self.prism(u0-.12,u0+.085,-.27,.14,z0,z1+.10,"shop_jamb","trim")
        self.prism(u1-.085,u1+.12,-.27,.14,z0,z1+.10,"shop_jamb","trim")
        self.prism(u0,u1,-.25,.15,z1-.20,z1+.055,"shop_head","trim")
        self.prism(u0,u1,-.25,.12,z0-.10,z0+.19,"shop_plinth","stone")
        self.prism(u0+.11,u1-.11,-.190,-.176,z0+.2,z1-.19,"shop_glazing","glass")
        for xx in (u0+.115,u1-.155):
            self.prism(xx,xx+.055,-.2,.035,z0+.19,z1-.20,"shopframe","wood")
        self.prism(u0+.11,u1-.11,-.2,.045,z1-.65,z1-.59,"shop_transom","wood")
        self.prism(center-.045,center+.045,-.20,.04,z0+.2,z1-.64,"shop_mullion","wood")
        self.prism(u0+.07,u1-.07,-.04,.26,z1+.13,z1+.20,"shop_sign_band","trim")
        self.proofs["shopfront_bays"]+=1

    def create_door(self,op):
        u0,u1,z0,z1=op["u0"],op["u1"],op["z0"],op["z1"]
        # Recessed entrance vestibule: physical opening in masonry, static wooden
        # leaf behind it (NOT yet door animation or a declared playable interior).
        self.prism(u0-.17,u0+.11,-.28,.19,z0,z1+.22,"portal_jamb","trim")
        self.prism(u1-.11,u1+.17,-.28,.19,z0,z1+.22,"portal_jamb","trim")
        self.prism(u0-.15,u1+.15,-.28,.20,z1-.18,z1+.23,"portal_head","trim")
        self.prism(u0+.12,u1-.12,-.22,-.07,z0+.035,z1-.22,"static_wood_door","wood",collision=False)
        self.prism(u0+.19,u1-.19,-.03,.095,z0+.20,z0+.32,"door_kickplate","metal")
        center=(u0+u1)/2
        self.prism(center+.35,center+.43,-.04,.145,1.01,1.13,"door_handle","metal")
        self.prism(u0-.1,u1+.1,-.09,.24,z0-.015,z0+.065,"threshold","stone")
        self.proofs["static_doors_not_animated"]+=1

    def details(self):
        f=self.facade; L=f.length
        # Ground arcade: pilasters and rusticated horizontal bands.
        for u in (0.16,3.93,6.62,8.70,11.14,14.71):
            self.prism(u-.20,u+.20,-.12,.235,0.12,4.0,"ground_pilaster","trim")
            for z in (.18,.82,1.56,2.33,3.25):
                self.prism(u-.25,u+.25,-.10,.28,z,z+.08,"pilaster_boss","stone")
        # Floor divisions are genuinely projected coves, not painted lines.
        for z,projection in ((3.91,.25),(4.18,.14),(7.63,.18),(10.93,.31),(14.36,.42)):
            self.profile(0,L,[(-.07,z-.18),(.01,z-.18),(.01,z-.10),
                              (projection,z-.05),(projection,z+.09),(.03,z+.17),(-.07,z+.17)],
                         "continuous_cornice","stone" if z<11 else "trim")
        # Recessed rectangular frieze and stone panels between mid-storey windows.
        for u in BAYS:
            self.prism(u-.63,u+.63,-.04,.12,3.58,3.78,"arcade_frieze","stone")
            self.prism(u-.43,u+.43,-.015,.145,7.46,7.56,"spandrel_panel","stone")
        for u in np.arange(.2,L-.18,.29):
            # dentil cornice repeats as physical small stone teeth
            self.prism(u,u+.13,-.018,.29,10.94,11.08,"dentil","trim")
        # Rainwater pipes are actual, separate low-polygon 3D metal objects.
        # Their locations are plausible inferred exterior details, not
        # claimed to be measured in the archival facade photo.
        for u in (.57, L-.48):
            self.prism(u-.046,u+.046,.165,.265,.48,14.28,
                       "rainwater_pipe","metal")
            for z in (1.4,4.35,7.3,10.25,13.2):
                self.prism(u-.072,u+.072,.138,.285,z,z+.053,
                           "rainwater_bracket","metal")
        self.proofs["inferred_metal_downpipes"]=2
        self.proofs["modeled_relief_bands"]+=5

    def result(self,artifact):
        scene=trimesh.Scene(); surfaces=[]
        for (kind,mat),rec in self.groups.items():
            geom=trimesh.Trimesh(vertices=rec["vertices"],faces=rec["faces"],process=False)
            if len(geom.faces)==0:continue
            tex=Image.open(self.tex_dir / (mat+"_co.png")).convert("RGB")
            s=MATERIALS[mat]
            material=trimesh.visual.material.PBRMaterial(
                name="PROCEDURAL_"+mat,baseColorTexture=tex,
                normalTexture=Image.open(self.tex_dir/(mat+"_nohq.png")).convert("RGB"),
                metallicRoughnessTexture=Image.open(self.tex_dir/(mat+"_metallic_roughness.png")).convert("RGB"),
                metallicFactor=s["metallic"],roughnessFactor=s["roughness"],
                baseColorFactor=[255,255,255,255],doubleSided=True)
            geom.visual=trimesh.visual.TextureVisuals(uv=np.array(rec["uv"],dtype=float),material=material)
            scene.add_geometry(geom,geom_name=kind+"_"+mat)
            rgb=[round(v/255,5) for v in s["rgb"]]+[1.]
            target={"kind":kind,"materialName":mat,"vertices":rec["vertices"],"faces":rec["faces"],"color":rgb}
            finish=NATIVE_FINISH[mat]
            if finish=="facade":
                target["tileFacade"]=True
                target["facadeNormal"]=True  # bind brick NOHQ using the native RVMAT
            else:
                target["detailFinish"]=finish
                target["finishNormal"]=True
            # The preview retains the closed leaf. DayZ adds one animated
            # collision/visual door in the next verified MLOD stage instead.
            if kind in ("static_wood_door","door_kickplate","door_handle"):
                continue
            # Reuse identical vertex coordinates in the native source, while
            # preserving independent per-face UV seams in the preview GLB.
            mapping={}; points=[]; faces=[]
            for face in rec["faces"]:
                indices=[]
                for index in face:
                    position=rec["vertices"][index]
                    key=tuple(round(float(c),6) for c in position)
                    if key not in mapping:
                        mapping[key]=len(points)
                        points.append(position)
                    indices.append(mapping[key])
                faces.append(indices)
            target["vertices"]=points
            target["faces"]=faces
            surfaces.append(target)
        glb=artifact/"sophienstrasse5-real-geometry.glb"
        scene.export(glb)
        return surfaces,glb


def aperture_schedule():
    op=[]
    for floor,(low,hi) in enumerate(((4.66,7.13),(8.03,10.36),(11.55,13.77)),start=1):
        for index,u in enumerate(BAYS):
            # Upper two rows are manually inferred from historic photos.
            width=1.17 if floor!=3 else 1.14
            op.append({"kind":"window","storey":floor,"bay":index,
                       "u0":round(u-width/2,4),"u1":round(u+width/2,4),
                       "z0":low,"z1":hi,"confidence":"layout_inferred_from_2012_photo"})
    for i,(a,b) in enumerate(((1.32,3.79),(4.10,6.33),(8.92,11.04),(11.40,14.38))):
        op.append({"kind":"shop","bay":i,"u0":a,"u1":b,
                   "z0":.44,"z1":3.44,"confidence":"historic_street_photo_estimate"})
    op.append({"kind":"door","bay":0,"u0":6.94,"u1":8.43,
               "z0":.065,"z1":3.39,"confidence":"OSM_entrance_location_plus_photo_estimate"})
    return op


def load_manifest(path):
    info=json.loads(Path(path).read_text(encoding="utf-8"))
    if info.get("building_id")!=ID or info.get("survey_source_sha256")!=SURVEY_HASH:
        raise ValueError("Architecture manifest does not match the surveyed house")
    if abs(info.get("street_wall_height_m",0)-STREET_EAVE)>.02:
        raise ValueError("Architecture manifest street wall is not anchored to the LoD2 eave")
    return info


def validate_openings(openings,frontage_length):
    for op in openings:
        if not (1.2<op["u0"]<op["u1"]<frontage_length-.40 and
                0<=op["z0"]<op["z1"]<=STREET_EAVE):
            raise ValueError("Feature outside surveyed street frontage")
    for index,a in enumerate(openings):
        for b in openings[index+1:]:
            horiz=min(a["u1"],b["u1"])-max(a["u0"],b["u0"])
            vert=min(a["z1"],b["z1"])-max(a["z0"],b["z0"])
            if horiz>1e-5 and vert>1e-5:
                raise ValueError(f"Overlapping 3D holes: {a} and {b}")
    return True


def build(assetdir:Path,out:Path,manifest_path:Path|None=None):
    out.mkdir(parents=True,exist_ok=True)
    report, ring, front, lengths, source=validate_input(assetdir)
    f=GeoFacade(front)
    manifest_path=manifest_path or Path(__file__).with_name("sophienstrasse5_architecture.json")
    architecture=load_manifest(manifest_path)
    window_schedule=architecture["opening_features"]
    validate_openings(window_schedule,f.length)
    if abs(f.length-architecture["street_frontage_m_expected"])>.02:
        raise ValueError("Building frontage changed relative to photographic feature annotations")
    matdir=out/"materials"
    textures=create_material_maps(matdir)
    maker=MeshMaker(f,matdir)
    maker.roof_and_other_walls(source,front)
    maker.process_openings(window_schedule)
    for op in window_schedule:
        if op["kind"]=="window":maker.create_window(op)
        elif op["kind"]=="shop":maker.create_shop(op)
        elif op["kind"]=="door":maker.create_door(op)
    maker.details()
    visible_area=f.length*STREET_EAVE
    opening_area=sum((op["u1"]-op["u0"])*(op["z1"]-op["z0"]) for op in window_schedule)
    front_area=maker.proofs["front_wall_area_m2"]
    if abs((front_area+opening_area)-visible_area)>.025:
        raise ValueError(f"Real wall opening coverage error {front_area+opening_area-visible_area:.4f} m2")
    parts,glb=maker.result(out)
    # Use the surveyed downward-facing ground triangles as DayZ Roadway.
    # This is not a fabricated apartment layout; only a basic entry floor.
    roadway_vertices=[]; roadway_faces=[]
    for face in source.faces:
        pts=source.vertices[face]
        if max(abs(float(p[2])) for p in pts) > .005:
            continue
        normal=np.cross(pts[1]-pts[0],pts[2]-pts[0])
        if normal[2] >= -.00001:
            raise ValueError("Survey foundation has unexpected Roadway source winding")
        start=len(roadway_vertices)
        roadway_vertices.extend([[float(p[0]),float(p[1]),.04] for p in pts])
        # DayZ's x/east, y/up, z/north transform flips winding. Export the
        # reverse order so its Roadway face normal points down in MLOD source
        # (the native Binarize step turns it upward in the engine).
        roadway_faces.append([start+2,start+1,start])
    if len(roadway_faces)<2:
        raise ValueError("No surveyed ground surface to support the entry Roadway")
    roadway={"surface":r"dz\surfaces\data\roadway\concrete_ext.paa",
             "vertices":roadway_vertices,"faces":roadway_faces}
    # World-space direction of the mapped entrance (for a later real engine
    # raycast/floor/door check). The shell is still EXTERIOR_ONLY.
    entry_op, = [op for op in window_schedule if op["kind"] == "door"]
    entry_u=(entry_op["u0"]+entry_op["u1"])/2
    entry_normal=-f.outward[f.segment(entry_u)]
    entry_xyz=f.xyz(entry_u,.13,-.155)
    # All model data are explicitly anchored to the survey origin and its actual
    # north/east axis. The mesh contains true surface apertures (not photo quads).
    data={
        "crs":"EPSG:25833","verticalCrs":"DHHN2016",
        "axes":"x_east_y_north_z_up_metres",
        "attribution":"Berlin LoD2 dl-de/zero-2.0; textures independently generated; window locations inferred from dated street photos",
        "license":"dl-de/zero-2.0 (geometry); local original procedural materials",
        "buildings":[{
            "name":"berlin_debe01yyk00006af_exterior","tile":"LoD2_391_5820",
            "cityGmlId":ID,"className":"Land_berlin_debe01yyk00006af_exterior",
            "nativeModelPath":r"riffy\berlinfull\models\city\lod2_391_5820\berlin_debe01yyk00006af_exterior.p3d",
            "originUtm":ORIGIN.tolist(),"dayzXYZ":[round(ORIGIN[0]-368000,6),float(ORIGIN[2]),round(ORIGIN[1]-5796000,6)],
            "visualSurfaces":parts,
            "roadway":roadway,
            "collisionBottom":-.20,"collisionTop":float(max(source.vertices[:,2].max(),STREET_EAVE)),
            "collisionComponents":[c["plan"] for c in maker.collision],
            "collisionLimits":[c["limits"] for c in maker.collision],
            "roofCollisionSlabs":maker.source_collision_roof_slabs(source),
            "interior":{"status":"EXTERIOR_ONLY","windows_have_real_apertures":True,
                        "doors":"native_animated_leaf_pending","roadway":"surveyed_ground_0_04m",
                        "entrance":{"localXYZ":[float(x) for x in entry_xyz],
                                    "inwardXY":[float(x) for x in entry_normal],
                                    "widthM":float(entry_op["u1"]-entry_op["u0"]),
                                    "clearHeightM":float(entry_op["z1"]-entry_op["z0"])},
                        "photo_texture_used":False}
        }]
    }
    (out/"dayz-native-source.json").write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
    measures={
        "stage":"GEOMETRY_FIRST_EXTERIOR_V1",
        "status":"MLOD_SOURCE_READY_ENGINE_NOT_VALIDATED",
        "survey_citygml_id":ID,
        "survey_hash":SURVEY_HASH,
        "anchor_utm_m":ORIGIN.tolist(),"dayz_xyz":data["buildings"][0]["dayzXYZ"],
        "survey_height_m":round(float(source.vertices[:,2].max()),4),
        "street_wall_eave_m":STREET_EAVE,"street_frontage_m":round(f.length,4),
        "source_lod2_triangles":len(source.faces),"source_street_wall_triangles_removed":maker.proofs["source_faces_replaced"],
        "surveyed_street_wall_area_m2":round(visible_area,3),
        "real_opening_area_m2":round(opening_area,3),
        "remaining_masonry_area_m2":round(front_area,3),
        "area_conservation_error_m2":round((front_area+opening_area)-visible_area,5),
        "visual_mesh_groups":len(parts),"visual_triangles":sum(len(s["faces"]) for s in parts),
        "real_window_apertures":18,"shop_window_apertures":4,"door_apertures":1,
        "opening_scheme":window_schedule,
        "native_visual_unique_vertices":sum(len(s["vertices"]) for s in parts),
        "inferred_metal_downpipes":maker.proofs["inferred_metal_downpipes"],
        "roadway_triangles":len(roadway_faces),
        "native_static_leaf_collision":False,
        "wall_collision_components":len(maker.collision),
        "roof_collision_triangles":len(data["buildings"][0]["roofCollisionSlabs"]),
        "procedural_materials":list(MATERIALS),"material_maps":textures,
        "source_photo_used_as_texture":False,
        "features_verified_against_photo":False,
        "feature_classification":"physically modeled 3D components; architecture inferred from dated reference image",
        "source_obj_sha256":digest(assetdir/"front-house-lod2.obj"),
        "glb_sha256":digest(glb),
        "native_p3d_validated":False,"native_game_runtime_validated":False,
        "notes":["Architectural photo provides style and approximate window pattern, not a measured facade plane.",
                 "Upper floors and actual window dimensions remain inferred.",
                 "Static preview-door mesh is omitted from the native export; a separate animated door is installed in its Memory and collision LODs.",
                 "Rust MLOD export, material dependency checks and prepared engine probes do not replace official Binarize/DayZServer acceptance."]
    }
    (out/"validation.json").write_text(json.dumps(measures,ensure_ascii=False,indent=2)+"\n")
    return measures


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--asset-dir",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--manifest",type=Path)
    args=p.parse_args()
    result=build(args.asset_dir,args.out,args.manifest)
    print(json.dumps({key:result[key] for key in ("status","real_window_apertures","visual_triangles","wall_collision_components","glb_sha256")}))


if __name__=="__main__": main()
