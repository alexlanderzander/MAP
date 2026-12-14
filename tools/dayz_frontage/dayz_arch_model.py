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
from shapely import constrained_delaunay_triangles
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient
import weathered_materials
import courtyard_geometry
import interior_ground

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
    return weathered_materials.generate(out,MATERIALS,size)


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
        n=np.cross(b-a,c-a)
        magnitude=np.linalg.norm(n)
        if magnitude<1e-7:return
        nx,ny,nz=n/magnitude
        # A face shares one orthonormal finish frame across all three corners.
        if not (mat=="brick" and kind=="masonry") and not (kind=="roof_original" and mat=="roof"):
            # Match native finish mapping in source coordinates, with
            # GLTF's opposite V sign. Project the dominant-axis basis
            # onto the plane instead of dropping a spatial coordinate.
            normal=np.array([nx,ny,nz])
            # Stable priority for near-tied normal components: adjacent
            # survey triangles must not mirror UVs due to float noise.
            axis_tie=1e-5
            if abs(nz)+axis_tie>=max(abs(nx),abs(ny)):
                u_axis,v_axis=np.array([1.,0.,0.]),np.array([0.,1.,0.])
            elif abs(nx)+axis_tie>=abs(ny):
                u_axis,v_axis=np.array([0.,1.,0.]),np.array([0.,0.,1.])
            else:
                u_axis,v_axis=np.array([1.,0.,0.]),np.array([0.,0.,1.])
            u=u_axis-np.dot(u_axis,normal)*normal
            u/=np.linalg.norm(u)
            v=np.cross(normal,u)
            if np.dot(v,v_axis)<0:v=-v
            # Longitudinal wood grain follows V. Horizontal rails/transoms
            # are separate from vertical stiles in both preview and native source.
            # Leave horizontal caps and all other surfaces unchanged.
            if mat=="wood" and kind in ("transom","shop_transom","window_sash_rail","courtyard_sash_rail") and abs(nz)<.5:
                u,v=-v,u
        group=self.groups[(kind,mat)]; start=len(group["vertices"])
        for p in (a,b,c):
            group["vertices"].append(p.tolist())
            # Match the native Rust writer's physical 2-metre UV repeat.
            # GLTF uses upward V here, the native writer negates V.
            e,no,z=p
            if mat=="brick" and kind=="masonry":
                h=math.hypot(nx,ny)
                if h<.5:raise ValueError("Masonry UV must be vertical")
                uv=[(-e*ny+no*nx)/h/2.,z/2.]
            elif kind=="roof_original" and mat=="roof":
                # Match native roof mapping: U follows the contour, V follows
                # the uphill tangent (GLTF V is opposite to DayZ V).
                if nz<0:
                    rx,ry,rz=-nx,-ny,-nz
                else:
                    rx,ry,rz=nx,ny,nz
                if rz<=.17:raise ValueError("Roof UV expects a roof-facing plane")
                h=math.hypot(rx,ry)
                if h<=1e-6:
                    uv=[e/2.,no/2.]
                else:
                    ge,gn=-rx/h,-ry/h
                    uv=[(gn*e-ge*no)/2.,(rz*(ge*e+gn*no)+h*z)/2.]
            else:
                uv=[np.dot(p,u)/2.,np.dot(p,v)/2.]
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

    def prism(self,u0,u1,d0,d1,z0,z1,kind,mat,collision=False,face_sink=None,edge_sink=None):
        if u1-u0<.008 or z1-z0<.008 or d1-d0<.003:return
        # Continuous storefront and window trim can cross a survey vertex.
        # Separate prisms leave overlapping internal caps or a narrow wedge
        # at a real bend. Use the same joined section as the cornices, but
        # only for visual geometry, never collision solids.
        if (kind in ("shop_plinth", "shop_transom", "shop_mullion",
                     "sill", "window_casing", "pediment_base",
                     "portal_head", "threshold", "shop_head", "shop_sign_band", "shop_glazing")
                and not collision and face_sink is None and edge_sink is None
                and len(list(self.facade.spans(u0,u1)))>1):
            self.profile(u0,u1,[(d0,z0),(d1,z0),(d1,z1),(d0,z1)],kind,mat)
            return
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
                quad=[pts[i] for i in k]
                if edge_sink is not None and index in (0,1,4,5):
                    # Axis-aligned cross-section edges in the exact local
                    # survey segment. No rounded world-plane matching.
                    if index in (0,1):
                        plane=(j,"z",z0 if index==0 else z1,d0,d1)
                        interval=(a,b)
                    else:
                        plane=(j,"u",a if index==4 else b,d0,d1)
                        interval=(z0,z1)
                    sign=-1 if index in (0,4) else 1
                    edge_sink.append((plane,sign,*interval,face_kind,face_mat))
                elif face_sink is None:
                    self.quad(quad,face_kind,face_mat)
                else:
                    face_sink.append((quad,face_kind,face_mat))
            if collision:
                self.collision.append({"plan":[p[:2].tolist() for p in (pts[0],pts[1],pts[2],pts[3])],
                                       "limits":[float(z0),float(z1)],"kind":kind})

    def profile(self,u0,u1,zd,kind,mat):
        """Extrude a simple (outward depth, height) profile along surveyed wall."""
        polygon=Polygon(zd)
        if not polygon.is_valid or polygon.area<=1e-8:
            raise ValueError("Invalid cornice cross section")
        polygon=orient(polygon,sign=1)
        zd=list(polygon.exterior.coords)[:-1]
        # Concave moldings cannot be capped with a fan from one corner:
        # that creates overlapping triangles outside the actual profile.
        caps=[list(orient(t,sign=1).exterior.coords)[:3]
              for t in constrained_delaunay_triangles(polygon).geoms]
        if len(caps)!=len(zd)-2:
            raise ValueError("Unexpected cornice cap triangulation")
        spans=list(self.facade.spans(u0,u1))
        if not spans:
            return
        # Intersect the two offset wall lines at each surveyed bend. Simply
        # extruding each segment independently opens a wedge at the join.
        # Both adjacent spans must use the exact same cross-section points.
        joints={}
        for (j,_,b),(k,a,_) in zip(spans,spans[1:]):
            if k!=j+1 or abs(a-b)>1e-8:
                raise ValueError("Non-contiguous cornice spans")
            n0,n1=self.facade.outward[j],self.facade.outward[k]
            denom=1.+float(np.dot(n0,n1))
            if denom<.1:
                raise ValueError("Cornice bend too sharp for a bounded mitre")
            offset=(n0+n1)/denom
            base=self.facade.front[k]-ORIGIN[:2]
            joints[k]=[np.array([*(base+offset*d),z],dtype=float) for d,z in zd]
        for index,(j,a,b) in enumerate(spans):
            P=lambda u,v: self.facade.point(u,v[0],v[1],j)
            left=joints[j] if j in joints else [P(a,v) for v in zd]
            right=joints[j+1] if j+1 in joints else [P(b,v) for v in zd]
            for i in range(len(zd)):
                k=(i+1)%len(zd)
                self.quad([left[i],left[k],right[k],right[i]],kind,mat)
            # Cap only the actual ends; the shared mitres are not exposed.
            for triangle in caps:
                if index==0:
                    self.tri(*(P(a,v) for v in triangle[::-1]),kind,mat)
                if index==len(spans)-1:
                    self.tri(*(P(b,v) for v in triangle),kind,mat)

    def roof_and_other_walls(self,source:trimesh.Trimesh,front,replace_courtyard=()):
        street=LineString(front)
        dropped=0; original_wall=0
        seen={}
        for face_idx,face in enumerate(source.faces):
            if face_idx in replace_courtyard:
                continue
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

    def emit_masonry_boundary(self,faces):
        """Remove only exact, oppositely wound shared quads of adjacent wall boxes.

        This is a visual-only optimization within one straight surveyed segment.
        Keep partial matches and ambiguous groups; never round coordinates or
        remove exposed faces across angled survey edges. Collision remains intact.
        """
        buckets=defaultdict(list)
        for i,(quad,kind,mat) in enumerate(faces):
            loop=tuple(tuple(float(c) for c in point) for point in quad)
            buckets[tuple(sorted(loop))].append((i,loop))
        omitted=set()
        for matches in buckets.values():
            if len(matches)!=2:
                continue
            (i,a),(j,b)=matches
            reversed_b=b[::-1]
            if any(a==reversed_b[k:]+reversed_b[:k] for k in range(4)):
                omitted.update((i,j))
        for i,(quad,kind,mat) in enumerate(faces):
            if i not in omitted:
                self.quad(quad,kind,mat)
        self.proofs["internal_masonry_triangles_removed"]+=2*len(omitted)

    def emit_exposed_masonry_edges(self, edges, faces):
        """Trim hidden parts of wall-box edge quads in their survey segment.

        Front/back faces and collision boxes are unchanged. Where edge
        subtraction would increase the quad count, retain the previous exact
        seam policy. Do not compare across survey segments or wall depths.
        """
        planes=defaultdict(list)
        for plane,sign,lo,hi,kind,mat in edges:
            planes[plane].append((sign,lo,hi,kind,mat))
        for (j,axis,fixed,d0,d1), records in planes.items():
            same_interval=defaultdict(list)
            for i,(sign,lo,hi,kind,mat) in enumerate(records):
                same_interval[(lo,hi)].append(i)
            exact=set()
            for ids in same_interval.values():
                if len(ids)==2 and records[ids[0]][0]!=records[ids[1]][0]:
                    exact.update(ids)
            baseline=[r for i,r in enumerate(records) if i not in exact]
            sides={sign:sorted((lo,hi) for s,lo,hi,_,_ in records if s==sign)
                   for sign in (-1,1)}
            # Same-facing overlap is ambiguous; retain the exact seam policy.
            valid=all(all(b<=c for (_,b),(c,_) in zip(row,row[1:]))
                      for row in sides.values())
            candidate=[]
            if valid:
                for sign,lo,hi,kind,mat in records:
                    cursor=lo
                    for a,b in sides[-sign]:
                        if b<=cursor:
                            continue
                        if a>=hi:
                            break
                        if a>cursor:
                            candidate.append((sign,cursor,min(a,hi),kind,mat))
                        cursor=max(cursor,b)
                        if cursor>=hi:
                            break
                    if cursor<hi:
                        candidate.append((sign,cursor,hi,kind,mat))
            chosen=candidate if valid and len(candidate)<=len(baseline) else baseline
            self.proofs["internal_masonry_triangles_removed"]+=2*(len(records)-len(chosen))
            self.proofs["partial_masonry_triangles_removed"]+=2*(len(baseline)-len(chosen))
            P=lambda u,d,z: self.facade.point(u,d,z,j)
            for sign,lo,hi,kind,mat in chosen:
                if axis=="z":
                    quad=[P(lo,d0,fixed),P(hi,d0,fixed),P(hi,d1,fixed),P(lo,d1,fixed)]
                else:
                    quad=[P(fixed,d0,lo),P(fixed,d1,lo),P(fixed,d1,hi),P(fixed,d0,hi)]
                if sign<0:
                    quad=quad[::-1]
                faces.append((quad,kind,mat))

    def process_openings(self,openings):
        # Partition every surveyed wall segment into actually solid masonry and
        # physically empty apertures. Merge grid cells into convex wall boxes
        # so the native DayZ Geometry/View/Fire LODs stay inexpensive.
        top=float(STREET_EAVE)
        for j in range(len(self.facade.lengths)):
            ua,ub=self.facade.cumulative[j:j+2]
            # Keep the actual survey segment endpoints. Rounding the cuts
            # before prism() re-clips them can spill a micrometre-wide box
            # into an adjacent angled segment or leave a gap at the end.
            uts=sorted({float(ua),float(ub)} | {
                float(v) for op in openings for v in (op["u0"],op["u1"]) if ua<v<ub})
            zts=sorted(set([0.,4.18,7.65,11.03,top]+[
                v for op in openings for v in (op["z0"],op["z1"]) if 0<v<top]))
            active={}
            wall_faces=[]
            wall_edges=[]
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
                    # Each row uses the same canonical cut coordinates.
                    key=(x0,x1,mat)
                    if key in active:
                        lo,_=active.pop(key)
                        nextactive[key]=(lo,z1)
                    else:
                        nextactive[key]=(z0,z1)
                for (u0,u1,material),(low,high) in active.items():
                    self.prism(u0,u1,-THICKNESS,0,low,high,"masonry",material,collision=True,face_sink=wall_faces,edge_sink=wall_edges)
                active=nextactive
            for (u0,u1,material),(low,high) in active.items():
                self.prism(u0,u1,-THICKNESS,0,low,high,"masonry",material,collision=True,face_sink=wall_faces,edge_sink=wall_edges)
            self.emit_exposed_masonry_edges(wall_edges,wall_faces)
            self.emit_masonry_boundary(wall_faces)
        self.proofs["actual_cut_openings"] = len(openings)
        self.proofs["collision_solids_front"] = sum(c["kind"]=="masonry" for c in self.collision)

    def window_sill(self,u0,u1,z0):
        """Inferred sloping stone sill with an underside drip groove."""
        # Preserve the 20 mm fall, sash seating and 185 mm projection.
        # A 16 mm wide, 10 mm deep underside groove interrupts runoff
        # outside the wall plane; it is real concave visual geometry.
        self.profile(u0-.14,u1+.14,[(-.12,z0-.12),(.135,z0-.12),
                     (.135,z0-.11),(.151,z0-.11),(.151,z0-.12),
                     (.185,z0-.12),(.185,z0+.023),(-.12,z0+.043)],
                     "sill","stone")

    def create_window(self,op):
        u0,u1,z0,z1=op["u0"],op["u1"],op["z0"],op["z1"]
        w=u1-u0;h=z1-z0;center=(u0+u1)/2
        # jambs and lintel actually sit inside the new physical aperture.
        # Stop the jambs at the lintel underside. The former 145 mm
        # overlap produced coincident exposed stone faces (z-fighting).
        # The lintel already spans their entire depth and width.
        self.prism(u0,u0+.085,-.25,.075,z0-.04,z1-.07,"window_jamb","stone")
        self.prism(u1-.085,u1,-.25,.075,z0-.04,z1-.07,"window_jamb","stone")
        self.prism(u0,u1,-.25,.075,z1-.07,z1+.095,"window_lintel","stone")
        self.window_sill(u0,u1,z0)
        # Seat sash sides into the stone jambs by 5 mm and the bottom
        # rail into the sill by 8 mm. Avoid visible gaps around the frame.
        self.prism(u0+.08,u0+.16,-.18,.065,z0+.08,z1-.09,"window_sash","wood")
        self.prism(u1-.16,u1-.08,-.18,.065,z0+.08,z1-.09,"window_sash","wood")
        # Recess the rails 3 mm on the street face and extend their rear
        # seating by 3 mm. The joined timber pieces still overlap, but
        # no longer share coplanar exposed surfaces with the vertical stiles.
        self.prism(u0+.11,u1-.11,-.183,.062,z0+.025,z0+.13,"window_sash_rail","wood")
        self.prism(u0+.11,u1-.11,-.183,.062,z1-.13,z1-.06,"window_sash_rail","wood")
        # Recessed glazing must seat inside the sash, not float behind it.
        # Overlap the wood on all four edges (hidden inside the frame).
        # Preserve two separate panes and the original face budget.
        for a,b in ((u0+.15,center-.038),(center+.038,u1-.15)):
            if b-a>.1:
                self.prism(a,b,-.190,-.170,z0+.12,z1-.12,"glass_pane","glass")
        self.prism(center-.042,center+.042,-.18,.060,z0+.09,z1-.1,"mullion","wood")
        trans=z1-.50
        # Taper the projecting wooden crossbar at both front edges.
        # Full-depth rear seating against the panes and stiles is retained.
        self.profile(u0+.11,u1-.11,window_transom_profile(trans),"transom","wood")
        for sign,u in ((-1,u0-.17),(1,u1+.11)):
            self.prism(u,u+.06,-.035,.10,z0,z1+.12,"window_casing","trim")
        if op["storey"]==1:
            # Gabled stone pediment, actual raised 3D relief above each 1st floor window.
            apex=z1+.58;left=u0-.17;right=u1+.17
            apex_u=center
            # Vertical mitre at the apex: perpendicular square ends leave a
            # visible V-notch above and overlapping stone below the joint.
            self.beam2(left,z1+.16,apex_u,apex,"pediment_left","stone",mitre_end=True)
            self.beam2(apex_u,apex,right,z1+.16,"pediment_right","stone",mitre_start=True)
            self.prism(u0-.20,u1+.20,-.075,.18,z1+.07,z1+.17,"pediment_base","stone")
            self.prism(center-.23,center+.23,-.025,.075,z1+.21,z1+.29,"frieze","stone")
        elif op["storey"]==2:
            # Inferred molded stone hood: a recessed lower shoulder and
            # projecting drip lip instead of a featureless rectangular bar.
            # Keep the original height and wall embedment; visual-only.
            self.profile(u0-.09,u1+.09,[
                (-.045,z1+.10),(.045,z1+.10),(.045,z1+.125),
                (.14,z1+.15),(.18,z1+.15),(.18,z1+.185),
                (.12,z1+.21),(-.045,z1+.21)],"lintel_cap","stone")
        else:
            self.prism(u0-.09,u1+.09,-.045,.09,z1+.05,z1+.13,"top_lintel","trim")
        self.proofs["real_3d_window_sets"]+=1

    def beam2(self,u0,z0,u1,z1,kind,mat,width=.11,*,mitre_start=False,mitre_end=False):
        d=math.hypot(u1-u0,z1-z0)
        if d<.01:return
        nx=-(z1-z0)/d*width*.5; nz=(u1-u0)/d*width*.5
        start_x,start_z=end_x,end_z=nx,nz
        if mitre_start or mitre_end:
            if abs(u1-u0)<.01:
                raise ValueError("Vertical beam cannot have a vertical mitre")
            # Intersection of the parallel offset edges with u=endpoint.
            # Keep the perpendicular beam width and signed winding.
            mitre_z=width*.5*d/(u1-u0)
            if mitre_start:
                start_x,start_z=0.,mitre_z
            if mitre_end:
                end_x,end_z=0.,mitre_z
        outline=[(u0-start_x,z0-start_z),(u1-end_x,z1-end_z),
                 (u1+end_x,z1+end_z),(u0+start_x,z0+start_z)]
        # Segment chosen by the slope midpoint; window must be inside one surveyed edge.
        center=(u0+u1)/2
        j=self.facade.segment(center)
        front=[self.facade.point(u,.22,z,j) for u,z in outline]
        back=[self.facade.point(u,-.055,z,j) for u,z in outline]
        # The outline is CCW in (street distance, height). Since the
        # facade's outward direction is left of the street tangent, this
        # ordering points INWARD in 3D. Reverse the exposed cap, not the
        # side quads. This matters for single-sided Resolution 3 and NOHQ.
        self.quad(front[::-1],kind,mat)
        self.quad(back,kind,mat)
        for i in range(4):
            k=(i+1)%4
            self.quad([front[i],front[k],back[k],back[i]],kind,mat)

    def create_shop(self,op):
        u0,u1,z0,z1=op["u0"],op["u1"],op["z0"],op["z1"]
        center=(u0+u1)/2
        # Projecting stone storefront frame and wooden glazing in physically recessed opening.
        # Keep the street projection and stone/wood seating unchanged, but
        # recess the rear face 5 mm into the masonry: a jamb ending at
        # -THICKNESS shares its inward face with the solid wall behind it.
        rear=-THICKNESS+.005
        self.prism(u0-.12,u0+.085,rear,.14,z0,z1+.10,"shop_jamb","trim")
        self.prism(u1-.085,u1+.12,rear,.14,z0,z1+.10,"shop_jamb","trim")
        self.prism(u0,u1,-.25,.15,z1-.20,z1+.055,"shop_head","trim")
        self.prism(u0,u1,-.25,.12,z0-.10,z0+.19,"shop_plinth","stone")
        # Seat the glazing and wooden jambs into the stone surround rather
        # than leaving daylight gaps at the plinth and behind the side frames.
        # Bury pane edges 5 mm farther inside the surrounding timber/stone.
        # Equal-facing glass caps formerly coincided with stile/mullion caps
        # and transom end faces. Keep the exposed pane depth unchanged.
        self.prism(u0+.105,u1-.105,-.190,-.176,z0+.175,z1-.175,"shop_glazing","glass")
        for a,b in ((u0+.075,u0+.17),(u1-.17,u1-.075)):
            self.prism(a,b,-.2,.035,z0+.18,z1-.18,"shopframe","wood")
        # Seat the transom 5 mm deeper than both stiles and the mullion.
        # Avoid equal-facing coplanar rear faces while keeping visible projection.
        self.prism(u0+.11,u1-.11,-.205,.045,z1-.65,z1-.59,"shop_transom","wood")
        self.prism(center-.045,center+.045,-.20,.04,z0+.18,z1-.64,"shop_mullion","wood")
        # The arcade frieze starts at depth -.04 as well. Embed the rear
        # sign-band face 5 mm deeper to avoid coincident inward faces while
        # preserving its visible projection and overlap with the frieze.
        self.prism(u0+.07,u1-.07,-.045,.26,z1+.13,z1+.20,"shop_sign_band","trim")
        self.proofs["shopfront_bays"]+=1

    def create_door(self,op):
        u0,u1,z0,z1=op["u0"],op["u1"],op["z0"],op["z1"]
        # Recessed entrance vestibule: physical opening in masonry, static wooden
        # leaf behind it (NOT yet door animation or a declared playable interior).
        self.prism(u0-.17,u0+.11,-.28,.19,z0,z1+.22,"portal_jamb","trim")
        self.prism(u1-.11,u1+.17,-.28,.19,z0,z1+.22,"portal_jamb","trim")
        # Embed the head rear face 5 mm beyond the jamb rear plane to
        # eliminate coplanar inward faces without changing visible trim.
        self.prism(u0-.15,u1+.15,-.285,.20,z1-.18,z1+.23,"portal_head","trim")
        # The native animated leaf ends at 2.21 m (native_door_plan.TOP).
        # Close the otherwise open metre above it with a fixed timber panel.
        # Leave 15 mm of swing clearance and seat the panel into both jambs
        # and the head. This inferred architectural part is not animated.
        self.prism(u0+.10,u1-.10,-.22,-.08,2.225,z1-.17,
                   "portal_upper_panel","wood",collision=True)
        self.prism(u0+.12,u1-.12,-.22,-.07,z0+.035,z1-.22,"static_wood_door","wood",collision=False)
        self.prism(u0+.19,u1-.19,-.03,.095,z0+.20,z0+.32,"door_kickplate","metal")
        center=(u0+u1)/2
        self.prism(center+.35,center+.43,-.04,.145,1.01,1.13,"door_handle","metal")
        self.prism(u0-.1,u1+.1,-.09,.24,z0-.015,z0+.065,"threshold","stone")
        self.proofs["static_doors_not_animated"]+=1

    def downpipe(self,u,depth,z0,z1,radius=.046,sides=12):
        """Closed low-poly round pipe in one surveyed facade frame (visual only)."""
        j=self.facade.segment(u)
        lo,hi=self.facade.cumulative[j:j+2]
        if sides<3 or radius<=0 or z1<=z0 or not lo<=u-radius<u+radius<=hi:
            raise ValueError("Invalid downpipe dimensions or survey segment")
        ring=[(u+radius*math.cos(2*math.pi*i/sides),
               depth+radius*math.sin(2*math.pi*i/sides)) for i in range(sides)]
        bottom=[self.facade.point(a,b,z0,j) for a,b in ring]
        top=[self.facade.point(a,b,z1,j) for a,b in ring]
        kind,mat="rainwater_pipe","metal"
        for i in range(sides):
            k=(i+1)%sides
            self.quad([bottom[i],bottom[k],top[k],top[i]],kind,mat)
        for i in range(1,sides-1):
            self.tri(bottom[0],bottom[i+1],bottom[i],kind,mat)
            self.tri(top[0],top[i],top[i+1],kind,mat)

    def pilaster_boss(self,u,z):
        """Inferred beveled stone band; the wall and collision are untouched."""
        # Inset the clipped street-end cap relative to masonry (u=0)
        # and the pilaster shaft (u=.005), preserving its projection.
        self.profile(max(.010,u-.25),u+.25,[(-.10,z),(.235,z),
                     (.28,z+.02),(.28,z+.06),(.235,z+.08),
                     (-.10,z+.08)],"pilaster_boss","stone")

    def details(self):
        f=self.facade; L=f.length
        # Ground arcade: pilasters and rusticated horizontal bands.
        for u in (0.16,3.93,6.62,8.70,11.14,14.71):
            self.prism(max(.005,u-.20),u+.20,-.12,.235,0.12,4.0,"ground_pilaster","trim")
            for z in (.18,.82,1.56,2.33,3.25):
                # Chamfer the exposed upper/lower edges of the rustication.
                # Preserve the wall overlap and the old maximum projection.
                self.pilaster_boss(u,z)
        # Floor divisions are genuinely projected coves, not painted lines.
        def cornice_section(z,projection):
            return [(-.07,z-.18),(.01,z-.18),(.01,z-.10),
                    (projection,z-.05),(projection,z+.09),(.03,z+.17),(-.07,z+.17)]
        # The two lower moldings intersect. Extrude their exact planar union
        # rather than two overlapping closed solids (duplicate backs and caps).
        lower=Polygon(cornice_section(3.91,.25)).union(Polygon(cornice_section(4.18,.14)))
        lower=lower.simplify(1e-10,preserve_topology=True)
        if lower.geom_type!="Polygon" or lower.interiors:
            raise ValueError("Unexpected lower cornice union")
        self.profile(0,L,list(lower.exterior.coords)[:-1],"continuous_cornice","stone")
        for z,projection in ((7.63,.18),(10.93,.31),(14.36,.42)):
            self.profile(0,L,cornice_section(z,projection),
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
            self.downpipe(u,.215,.48,14.28)
            for z in (1.4,4.35,7.3,10.25,13.2):
                # The clamp surrounds the pipe, but needs a wall-facing
                # stand-off as well; otherwise it floats 138 mm from masonry.
                self.prism(u-.072,u+.072,.138,.285,z,z+.053,
                           "rainwater_bracket","metal")
                # Keep the 12 mm depth overlap for a connected clamp, but
                # inset both anchor caps to avoid coplanar metal faces.
                self.prism(u-.020,u+.020,-.020,.150,z+.002,z+.051,
                           "rainwater_wall_anchor","metal")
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
                metallicFactor=1.0,roughnessFactor=1.0,
                baseColorFactor=[255,255,255,255],doubleSided=True)
            geom.visual=trimesh.visual.TextureVisuals(uv=np.array(rec["uv"],dtype=float),material=material)
            scene.add_geometry(geom,geom_name=kind+"_"+mat)
            rgb=[round(v/255,5) for v in s["rgb"]]+[1.]
            target={"kind":kind,"materialName":mat,"vertices":rec["vertices"],"faces":rec["faces"],"color":rgb}
            # Interior furnishing details are omitted only from Resolution 3;
            # exterior openings, masonry, floor/ceiling and room walls remain.
            target["omitInFarLod"]=kind in {
                "interior_baseboard","shop_counter_trim",
                "interior_shelf_side","interior_shelf_back","interior_shelf_board",
                "interior_bench_seat","interior_bench_support"
            }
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


def test_pilaster_boss_profile():
    # Straight and bent survey segments, including a band clipped at an end.
    origin=ORIGIN[:2]
    for points in ([origin,origin+[5.,0.]],
                   [origin,origin+[2.,0.],origin+[5.,.3]]):
        f=GeoFacade(np.array(points))
        for u in (.16,2.0):
            maker=MeshMaker(f,None)
            maker.pilaster_boss(u,1.56)
            raw=maker.groups[("pilaster_boss","stone")]
            mesh=trimesh.Trimesh(vertices=raw["vertices"],faces=raw["faces"],process=True)
            assert mesh.is_volume
            assert not maker.collision
            np.testing.assert_allclose(mesh.bounds[:,2],[1.56,1.64],atol=1e-8)
            assert any(abs(p[1]-.28)<1e-7 for p in mesh.vertices)
            assert any(abs(p[1]-.235)<1e-7 for p in mesh.vertices)
            assert len(mesh.faces) == (32 if len(list(f.spans(u-.25,u+.25)))>1 else 20)
    print("Pilaster stone bands: beveled closed profiles, clipped ends and survey mitres passed")


def test_sloping_window_sill():
    origin=ORIGIN[:2]
    z0=4.66
    for points in ([origin,origin+[5.,0.]],
                   [origin,origin+[2.,0.],origin+[5.,.3]]):
        f=GeoFacade(np.array(points))
        maker=MeshMaker(f,None)
        maker.window_sill(1.4,2.57,z0)
        raw=maker.groups[("sill","stone")]
        mesh=trimesh.Trimesh(vertices=raw["vertices"],faces=raw["faces"],process=True)
        assert mesh.is_volume and not maker.collision
        expected_spans=len(list(f.spans(1.26,2.71)))
        assert len(mesh.faces)==16*expected_spans+12
        np.testing.assert_allclose(mesh.bounds[:,2],[z0-.12,z0+.043],atol=1e-8)
        # Inspect the actual exposed top at the straight left end, not just
        # the nominal profile. Slope must lead away from the window.
        start=f.point(1.26,0.,0.,0)
        local=np.column_stack(((mesh.vertices[:,:2]-start[:2])@f.axes[0],
                               (mesh.vertices[:,:2]-start[:2])@f.outward[0],
                               mesh.vertices[:,2]))
        end=local[np.abs(local[:,0])<1e-7]
        rear=end[np.abs(end[:,1]+.12)<1e-7,2].max()
        nose=end[np.abs(end[:,1]-.185)<1e-7,2].max()
        np.testing.assert_allclose(rear-nose,.020,atol=1e-8)
        sash_top=rear+(nose-rear)*(.065+.12)/.305
        assert sash_top-(z0+.025)>.005
        # Both lips of the groove must exist at the exposed end, with
        # no solid stone in the recessed channel below its ceiling.
        for d in (.135,.151):
            heights=end[np.abs(end[:,1]-d)<1e-7,2]
            np.testing.assert_allclose(np.sort(heights),[z0-.12,z0-.11],atol=1e-8)
        section=Polygon([(-.12,z0-.12),(.185,z0-.12),
                         (.185,z0+.023),(-.12,z0+.043)])
        # Exact end-cap area excludes the groove, not merely its vertices.
        cap=mesh.triangles[np.all(np.abs((mesh.triangles[:,:,:2]-start[:2])@f.axes[0])<1e-7,axis=1)]
        assert len(cap)==6
        area=trimesh.triangles.area(cap).sum()
        np.testing.assert_allclose(area,section.area-.016*.010,atol=1e-8)
    print("Window sills: outward fall, sash seating, closed mitres and real drip groove passed")


def window_transom_profile(z):
    """Inferred timber crossbar: full 70 mm rear, 46 mm exposed face."""
    return [(-.178,z-.035),(.063,z-.023),(.063,z+.023),(-.178,z+.035)]


def test_window_transom_profile():
    # Keep the existing 12-triangle budget, actual glass overlap and
    # closed outward winding even in a rotated surveyed facade frame.
    for direction in ((1.,0.),(.6,.8)):
        facade=GeoFacade(np.array([ORIGIN[:2],ORIGIN[:2]+10*np.array(direction)]))
        maker=MeshMaker(facade,None)
        z=6.0
        maker.profile(1.,2.,window_transom_profile(z),"transom","wood")
        rec=maker.groups[("transom","wood")]
        vertices=np.array(rec["vertices"])
        mesh=trimesh.Trimesh(vertices=vertices,faces=rec["faces"],process=True)
        assert len(mesh.faces)==12 and mesh.is_volume
        np.testing.assert_allclose(mesh.volume,.241*(.070+.046)/2,atol=1e-8)
        depth=vertices[:,:2]@facade.outward[0]
        for d,half in ((-.178,.035),(.063,.023)):
            heights=vertices[np.isclose(depth,d,atol=1e-8),2]
            np.testing.assert_allclose([heights.min(),heights.max()],[z-half,z+half],atol=1e-8)
        # Intersect the original 20 mm glazing slab, which ends at -.170.
        assert -.170-(-.178)>.003
        assert maker.collision==[]
    print("Window crossbar regression: tapered face, rear seating, outward volume and unchanged face budget passed")


def test_window_sash_rail_depth():
    # The different grain directions must not compete on coincident
    # front/back faces. Keep the existing positive corner and glass seating.
    for direction in ((1.,0.),(.6,.8)):
        facade=GeoFacade(np.array([ORIGIN[:2],ORIGIN[:2]+10*np.array(direction)]))
        for op in aperture_schedule():
            if op["kind"]!="window" or op["bay"]!=0:
                continue
            maker=MeshMaker(facade,None)
            maker.create_window(op)
            def boxes(kind):
                mat="glass" if kind=="glass_pane" else "wood"
                vertices=np.array(maker.groups[(kind,mat)]["vertices"])
                result=[]
                for box in vertices.reshape(-1,36,3):
                    local=np.column_stack((box[:,:2]@facade.axes[0],
                                           box[:,:2]@facade.outward[0],box[:,2]))
                    result.append((local.min(axis=0),local.max(axis=0)))
                return result
            sides,rails,panes=map(boxes,("window_sash","window_sash_rail","glass_pane"))
            assert len(sides)==len(rails)==len(panes)==2
            for rail in rails:
                for side in sides:
                    np.testing.assert_allclose(
                        [side[0][1]-rail[0][1],side[1][1]-rail[1][1]],
                        [.003,.003],atol=1e-8,rtol=0)
                    assert np.all(np.minimum(side[1],rail[1])-np.maximum(side[0],rail[0])>.003)
                for pane in panes:
                    assert np.all(np.minimum(pane[1],rail[1])-np.maximum(pane[0],rail[0])>.003)
            assert not maker.collision
    print("Window sash rail regression: distinct face depths, four seated corners and glazing passed")


def test_window_stone_head_seam():
    # The exterior head and jambs form a butt joint rather than overlapping
    # coplanar stone surfaces; preserve the union of the old three boxes.
    for direction in ((1.,0.),(.6,.8)):
        facade=GeoFacade(np.array([ORIGIN[:2],ORIGIN[:2]+10*np.array(direction)]))
        for op in aperture_schedule():
            if op["kind"]!="window" or op["bay"]!=0:
                continue
            maker=MeshMaker(facade,None)
            maker.create_window(op)
            def local_boxes(kind):
                rec=maker.groups[(kind,"stone")]
                vertices=np.array(rec["vertices"])
                assert len(vertices)%36==0
                result=[]
                for box in vertices.reshape(-1,36,3):
                    local=np.column_stack((box[:,:2]@facade.axes[0],
                                           box[:,:2]@facade.outward[0],box[:,2]))
                    result.append((local.min(axis=0),local.max(axis=0)))
                return result
            jambs=local_boxes("window_jamb")
            head,=local_boxes("window_lintel")
            assert len(jambs)==2
            z0,z1=op["z0"],op["z1"]
            for lo,hi in jambs:
                np.testing.assert_allclose(hi[2],head[0][2],atol=1e-8)
                np.testing.assert_allclose([lo[2],hi[2]],[z0-.04,z1-.07],atol=1e-8)
                np.testing.assert_allclose([lo[1],hi[1]],[head[0][1],head[1][1]],atol=1e-8)
                assert lo[0]>=head[0][0]-1e-8 and hi[0]<=head[1][0]+1e-8
                np.testing.assert_allclose(hi[0]-lo[0],.085,atol=1e-8)
            np.testing.assert_allclose([head[0][2],head[1][2]],[z1-.07,z1+.095],atol=1e-8)
            assert maker.collision==[]
    print("Window stone head regression: non-overlapping jambs, unchanged outer coverage and seating passed")


def test_shop_jamb_rear_seating():
    # The wall's inward plane is -THICKNESS. Keep the jamb embedded in
    # the wall without an exposed coincident rear face or an aperture gap.
    for direction in ((1.,0.),(.6,.8)):
        facade=GeoFacade(np.array([ORIGIN[:2],ORIGIN[:2]+16*np.array(direction)]))
        for op in aperture_schedule():
            if op["kind"]!="shop":
                continue
            maker=MeshMaker(facade,None)
            maker.create_shop(op)
            vertices=np.array(maker.groups[("shop_jamb","trim")]["vertices"])
            assert vertices.shape==(72,3)
            for box,expected_u in zip(vertices.reshape(2,36,3),
                                      ((op["u0"]-.12,op["u0"]+.085),
                                       (op["u1"]-.085,op["u1"]+.12))):
                u=box[:,:2]@facade.axes[0]
                depth=box[:,:2]@facade.outward[0]
                np.testing.assert_allclose([u.min(),u.max()],expected_u,atol=1e-8)
                np.testing.assert_allclose([depth.min(),depth.max()],
                                           [-THICKNESS+.005,.14],atol=1e-8)
                np.testing.assert_allclose([box[:,2].min(),box[:,2].max()],
                                           [op["z0"],op["z1"]+.10],atol=1e-8)
                assert depth.min()>-THICKNESS+.0049 and depth.min()<-.25
                assert depth.max()>.035  # unchanged wood frame seating
            assert maker.collision==[]
    print("Shop jamb regression: non-coincident rear plane, street projection and wood seating passed")


def build(assetdir:Path,out:Path,manifest_path:Path|None=None):
    test_shop_jamb_rear_seating()
    test_window_stone_head_seam()
    test_window_sash_rail_depth()
    test_window_transom_profile()
    test_pilaster_boss_profile()
    test_sloping_window_sill()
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
    court_plans=courtyard_geometry.select(source,report,front,ORIGIN)
    replaced_court={i for plan in court_plans for i in plan["source_faces"]}
    maker.roof_and_other_walls(source,front,replaced_court)
    court_receipts,wall_slabs=courtyard_geometry.build(maker,court_plans,ORIGIN)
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
    entry_op, = [op for op in window_schedule if op["kind"] == "door"]
    entry_u=(entry_op["u0"]+entry_op["u1"])/2
    entry_normal=-f.outward[f.segment(entry_u)]
    entry_xyz=f.xyz(entry_u,.13,-.155)
    exterior_collision_count=len(maker.collision)
    roadway,floor_slabs,fitout=interior_ground.build(maker,source,report,ORIGIN,entry_xyz,entry_normal)
    parts,glb=maker.result(out)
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
            "visualLodPolicy":{"explicitFoundation":True,"mergeNearCoplanar":True},
            "roadway":roadway,
            "collisionBottom":-.20,"collisionTop":float(max(source.vertices[:,2].max(),STREET_EAVE)),
            "collisionComponents":[c["plan"] for c in maker.collision],
            "collisionLimits":[c["limits"] for c in maker.collision],
            "roofCollisionSlabs":maker.source_collision_roof_slabs(source),
            "wallCollisionSlabs":wall_slabs,
            "floorCollisionSlabs":floor_slabs,
            "interior":{"status":"INFERRED_GROUND_FLOOR_FITOUT_SOURCE_ONLY","windows_have_real_apertures":True,
                        "groundFloor":fitout,"walkableProbeXYZ":fitout["walkableProbeXYZ"],
                        "upperFloors":[fitout["upper_storey"]],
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
        "stage":"GEOMETRY_FIRST_V5_STAIR_AND_UPPER_STOREY",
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
        "internal_masonry_triangles_removed":maker.proofs["internal_masonry_triangles_removed"],
        "partial_masonry_triangles_removed":maker.proofs["partial_masonry_triangles_removed"],
        "real_window_apertures":18,"shop_window_apertures":4,"door_apertures":1,
        "courtyard_window_apertures_inferred":sum(c["inferred_windows"] for c in court_receipts),
        "courtyard_facades":court_receipts,
        "weathering_manifest":"materials/weathering.json",
        "opening_scheme":window_schedule,
        "native_visual_unique_vertices":sum(len(s["vertices"]) for s in parts),
        "inferred_metal_downpipes":maker.proofs["inferred_metal_downpipes"],
        "roadway_triangles":len(roadway["faces"]),
        "ground_floor_fitout":fitout,
        "floor_and_ceiling_collision_triangles":len(floor_slabs),
        "exact_upper_wall_collision_triangles":len(wall_slabs),
        "native_static_leaf_collision":False,
        "wall_collision_components":exterior_collision_count,
        "static_prism_collision_components":len(maker.collision),
        "roof_collision_triangles":len(data["buildings"][0]["roofCollisionSlabs"]),
        "procedural_materials":list(MATERIALS),"material_maps":textures,
        "source_photo_used_as_texture":False,
        "features_verified_against_photo":False,
        "feature_classification":"physically modeled 3D components; architecture inferred from dated reference image",
        "source_obj_sha256":digest(assetdir/"front-house-lod2.obj"),
        "glb_sha256":digest(glb),
        "native_p3d_validated":False,"native_game_runtime_validated":False,
        "notes":["Architectural photo provides style and approximate window pattern, not a measured facade plane.",
                 "The front ground-floor corridor and shop fitout are designed for gameplay, not surveyed interiors.",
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
