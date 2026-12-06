"""Portable, textured GLB, native BC1 texture and two software-rendered views."""

from collections import defaultdict
import io
import json
import struct

import numpy as np
from PIL import Image, ImageDraw, ImageFont


def write_paa(source, target):
    image = Image.open(source).convert("RGB")
    if any(s < 4 or s > 1024 or s & (s-1) for s in image.size):
        raise ValueError("PAA requires a power-of-two source between 4 and 1024 px")
    # Pillow's DDS encoder emits tested BC1/DXT1 blocks, also used by DayZ PAA.
    mips = []
    while min(image.size) >= 4:
        encoded = io.BytesIO()
        image.save(encoded, format="DDS", pixel_format="DXT1")
        data = encoded.getvalue()
        if data[84:88] != b"DXT1" or len(data[128:]) != image.width*image.height//2:
            raise ValueError("Unexpected BC1 encoder output")
        mips.append(struct.pack("<HH", *image.size) + len(data[128:]).to_bytes(3, "little") + data[128:])
        image = image.resize((image.width//2, image.height//2), Image.Resampling.BOX)
    start = 2 + 12 + 64 + 2
    offsets = []
    for mip in mips:
        offsets.append(start)
        start += len(mip)
    tag = b"GGATSFFO"+struct.pack("<I16I",64,*(offsets+[0]*(16-len(offsets))))
    target.write_bytes(b"\x01\xff"+tag+b"\0\0"+b"".join(mips)+bytes(6))


def triangles(model, door):
    all_meshes = list(model["visualSurfaces"])
    lo, hi = door["bounds"]
    corners = [[x,y,z] for z in (lo,hi) for x,y in door["slabCornersHorizontal"]]
    quads = ((0,1,2,3),(4,7,6,5),(0,4,5,1),(1,5,6,2),(2,6,7,3),(3,7,4,0))
    all_meshes.append({"kind":"door","color":[.30,.17,.09,1], "vertices":corners,
                       "faces":[[q[0],q[i],q[i+1]] for q in quads for i in (1,2)]})
    for surf in all_meshes:
        points = np.asarray(surf["vertices"], dtype=np.float64)
        kind = surf.get("kind", "floor" if points[:,2].max()<.1 else "ceiling")
        texture = surf.get("detailFinish") or ("wall" if surf.get("tileFacade") else "roof" if "roofBoundsLocal" in surf else None)
        material = (kind, tuple(surf["color"]), texture, bool(surf.get("interiorDetail")))
        for face in surf["faces"]:
            xyz = points[list(face)]
            normal = np.cross(xyz[1]-xyz[0],xyz[2]-xyz[0])
            norm = np.linalg.norm(normal)
            if norm < 1e-9:
                continue
            normal /= norm
            uv = np.zeros((3,2))
            if surf.get("detailFinish"):
                dominant = int(np.argmax(np.abs(normal)))
                uv = xyz[:, (1, 2) if dominant == 0 else (0, 2) if dominant == 1 else (0, 1)].copy()
                uv *= [.5, -.5]
            elif surf.get("tileFacade"):
                horizontal = np.linalg.norm(normal[:2])
                # The native source exchanges north and height; its face normal reverses.
                uv[:,0] = (-normal[1]*xyz[:,0] + normal[0]*xyz[:,1]) / (2*horizontal)
                uv[:,1] = -xyz[:,2]/2
            elif "roofBoundsLocal" in surf:
                w,s,e,n = surf["roofBoundsLocal"]
                uv[:,0] = (xyz[:,0]-w)/(e-w)
                uv[:,1] = (n-xyz[:,1])/(n-s)
            yield material, xyz, normal, uv


def glb(path, surfaces, textures):
    binary = bytearray()
    data = {"asset":{"version":"2.0","generator":"Berlin DayZ pilot"},
            "scene":0, "scenes":[{"nodes":[0]}], "nodes":[{"mesh":0}],
            "meshes":[{"primitives":[]}], "materials":[], "images":[], "textures":[],
            "accessors":[], "bufferViews":[]}
    def view(raw, target=None):
        binary.extend(b"\0"*(-len(binary)%4))
        item = {"buffer":0,"byteOffset":len(binary),"byteLength":len(raw)}
        if target:
            item["target"] = target
        binary.extend(raw)
        data["bufferViews"].append(item)
        return len(data["bufferViews"])-1
    def attr(array, typename):
        a = np.asarray(array, dtype="<f4")
        idx = view(a.tobytes(),34962)
        data["accessors"].append({"bufferView":idx,"componentType":5126,"count":len(a),
                                  "type":typename,"min":a.min(axis=0).tolist(),"max":a.max(axis=0).tolist()})
        return len(data["accessors"])-1
    for src in textures.values():
        data["images"].append({"bufferView":view(src.read_bytes()), "mimeType":"image/png"})
        data["textures"].append({"source":len(data["images"])-1})
    groups = defaultdict(list)
    for key,xyz,normal,uv in surfaces:
        groups[key].append((xyz,normal,uv))
    for (kind,color,texture,_inside), rows in groups.items():
        xyz = np.concatenate([r[0] for r in rows])
        normals = np.repeat(np.stack([r[1] for r in rows]), 3, axis=0)
        uv = np.concatenate([r[2] for r in rows])
        pbr = {"baseColorFactor":list(color), "metallicFactor":0., "roughnessFactor":.9}
        if texture in textures:
            pbr.update(baseColorTexture={"index":list(textures).index(texture)}, baseColorFactor=[1,1,1,1])
        if texture == "glass" or kind == "pane":
            pbr.update(roughnessFactor=.19, metallicFactor=.18)
        elif texture == "metal":
            pbr.update(roughnessFactor=.46, metallicFactor=.55)
        data["materials"].append({"name":kind, "pbrMetallicRoughness":pbr, "doubleSided":True})
        # Index only identical position/normal/UV triples; edges and UV seams stay sharp.
        vertices, indices = np.unique(np.concatenate((xyz, normals, uv), axis=1).astype("<f4"),
                                      return_inverse=True, axis=0)
        small = len(vertices) <= 65535
        index_view = view(indices.astype("<u2" if small else "<u4").tobytes(),34963)
        index_accessor = len(data["accessors"])
        data["accessors"].append({"bufferView":index_view,"componentType":5123 if small else 5125,
                                  "count":int(indices.size),"type":"SCALAR"})
        mat = data["materials"][-1]
        if texture == "wall" and "wall_normal" in textures:
            mat["normalTexture"] = {"index": list(textures).index("wall_normal")}
        data["meshes"][0]["primitives"].append({
            "attributes":{"POSITION":attr(vertices[:,[0,2,1]]*[1,1,-1],"VEC3"),
                          "NORMAL":attr(vertices[:,[3,5,4]]*[1,1,-1],"VEC3"),
                          "TEXCOORD_0":attr(vertices[:,6:8],"VEC2")},
            "indices":index_accessor, "material":len(data["materials"])-1})
    binary.extend(bytes(-len(binary)%4))
    data["buffers"] = [{"byteLength":len(binary)}]
    metadata = json.dumps(data,separators=(",",":")).encode()
    metadata += b" " * (-len(metadata)%4)
    path.write_bytes(struct.pack("<4sIII4s",b"glTF",2,len(metadata)+len(binary)+28,len(metadata),b"JSON")+
                     metadata+struct.pack("<I4s",len(binary),b"BIN\0")+binary)


def render(rows, textures, eye, width=680, height=660):
    forward = np.array(eye, dtype=float)
    forward /= np.linalg.norm(forward)
    side = np.cross([0,0,1], forward)
    side /= np.linalg.norm(side)
    up = np.cross(forward, side)
    transform = np.column_stack((side, -up, forward))
    pos = np.concatenate([r[1] for r in rows]) @ transform
    low, high = pos[:,:2].min(axis=0), pos[:,:2].max(axis=0)
    scale = min((width-42)/(high[0]-low[0]), (height-42)/(high[1]-low[1]))
    center = (width/2,height/2) - (low+high)/2*scale
    canvas = np.full((height,width,3),[234,233,225], dtype=np.uint8)
    depth = np.full((height,width),-np.inf)
    light = np.array([-.28,-.43,.86])
    for (kind,color,texture,_inside), xyz, normal, uv in rows:
        projected = xyz @ transform
        px = projected[:,:2]*scale + center
        x0,y0 = np.maximum(np.floor(px.min(axis=0)),[0,0]).astype(int)
        x1,y1 = np.minimum(np.ceil(px.max(axis=0)),[width-1,height-1]).astype(int)
        if x1<x0 or y1<y0:
            continue
        (ax,ay), (bx,by), (cx,cy) = px
        den = (by-cy)*(ax-cx)+(cx-bx)*(ay-cy)
        if abs(den)<1e-7:
            continue
        yy,xx = np.mgrid[y0:y1+1,x0:x1+1] + .5
        a = ((by-cy)*(xx-cx)+(cx-bx)*(yy-cy))/den
        b = ((cy-ay)*(xx-cx)+(ax-cx)*(yy-cy))/den
        c = 1-a-b
        z = a*projected[0,2] + b*projected[1,2] + c*projected[2,2]
        block = depth[y0:y1+1,x0:x1+1]
        visible = (a>=0)&(b>=0)&(c>=0)&(z>block)
        if not visible.any():
            continue
        block[visible] = z[visible]
        if texture in textures:
            coords = a[visible,None]*uv[0]+b[visible,None]*uv[1]+c[visible,None]*uv[2]
            tex = textures[texture]
            tx,ty = (coords*[tex.shape[1],tex.shape[0]]).astype(int).T
            colors = tex[ty%tex.shape[0],tx%tex.shape[1]]
        else:
            colors = np.array(color[:3])*255
        shade = .63 + .37*abs(normal @ light)
        canvas[y0:y1+1,x0:x1+1][visible] = np.clip(colors*shade,0,255).astype(np.uint8)
    return Image.fromarray(canvas)


def previews(out, model, door, facade, roof, finishes=None):
    rows = list(triangles(model, door))
    files = {"wall":facade, **(finishes or {})}
    if (out / "facade_normal.png").is_file():
        files["wall_normal"] = out / "facade_normal.png"
    if roof:
        files["roof"] = roof
    glb(out/"preview.glb", rows, files)
    textures = {kind:np.array(Image.open(path).convert("RGB")) for kind,path in files.items()}
    nx,ny = model["interior"]["entrance"]["inwardXY"]
    eyes = [[-nx+side*ny, -ny-side*nx, .52] for side in (.62, -.62)]
    # View the door and the most exposed side. Shared party walls retain their blank face.
    def exposed_bays(direction):
        score = 0.
        for (kind,_,_,_), xyz, normal, _ in rows:
            if kind == "pane":
                outward = normal[:2] * np.sign(normal[:2] @ xyz[:,:2].mean(axis=0))
                score += max(0., outward @ direction[:2])
        return score
    eye = max(eyes, key=exposed_bays)
    exterior = render(rows, textures, eye)
    ground = [r for r in rows if (r[0][3] and r[0][0] != "ceiling") or r[0][0].startswith("door_") or r[0][0] in {"floor","partition","table","bench","door"}]
    interior = render(ground,textures,[eye[0],eye[1],1.8])
    page = Image.new("RGB",(1360,720),(234,233,225))
    page.paste(exterior,(0,50))
    page.paste(interior,(680,50))
    draw = ImageDraw.Draw(page)
    font = ImageFont.load_default(size=19)
    draw.text((24,18),"Berlin / "+model["cityGmlId"]+"   |   Exterior",font=font,fill="#25302f")
    draw.text((704,18),"Generated ground floor   |   Open cutaway",font=font,fill="#25302f")
    page.resize((1088,576),Image.Resampling.LANCZOS).save(out/"preview.png")
