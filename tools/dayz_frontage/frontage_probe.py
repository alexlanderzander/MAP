"""Sophienstraße 5: measured street-front identification and photo registration probe.

Never equate a house number with one CityGML Building ID. Cross-check the
street-side entrance and OSM outline against individual surveyed LoD2 parts.
All photos and full tiles remain in short-lived GitHub Actions artifacts.
"""
from __future__ import annotations

import argparse
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageFont
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union
from pyproj import Transformer

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/dayz_terrain/dayz_assets"))
from citygml import buildings, ground_polygons, rings, GML, BLDG

PILOT_DIR = ROOT / "tools/dayz_pipeline/fixtures"
PILOT_ID = "DEBE01YYK00005P3"
TILE = "LoD2_391_5820"
TILE_URL = f"https://gdi.berlin.de/data/a_lod2/atom/{TILE}.zip"
ARCHIVE_HASH = "ed927ae9ab86d06815eaa9e95e4a7abf328a876e7e680986192314155e203a08"
OSM_WAY = "way/23816446"
OSM_NODE = 1552075065
PHOTO_TITLES = ["File:Berlin-Mitte,Sophienstraße 5.JPG",
                "File:Sophienstrasse No 3 and 5 Berlin Mitte.jpg"]
UA = "BerlinDayZFrontageTest/0.1 (+https://github.com/alexlanderzander/MAP)"
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def get(url, maximum=100_000_000):
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=45) as response:
        payload = response.read(maximum + 1)
    if len(payload) > maximum:
        raise ValueError(f"Oversize response for {urllib.parse.urlparse(url).hostname}")
    return payload


def osm_context():
    meta = json.loads((PILOT_DIR / (PILOT_ID + "-osm.json")).read_text(encoding="utf-8"))
    way = next((part for part in meta["candidates"] if part["id"] == OSM_WAY), None)
    if not way:
        raise ValueError("Pinned OSM house-group polygon was not found")
    ring = way["geometry"]["coordinates"][0]
    building = Polygon(ring)
    if not building.is_valid or building.area < 30:
        raise ValueError("Invalid pinned OSM outline")
    doors = way["entrances"]
    if len(doors) != 1:
        raise ValueError("Ambiguous street entrance: refuse to guess")
    door = Point(doors[0]["utm"])
    boundary = list(building.exterior.coords)
    street = [LineString([a, b]) for a, b in zip(boundary, boundary[1:])
              if LineString([a, b]).distance(door) < 0.10]
    if not street:
        raise ValueError("The mapped street entrance does not touch the building outline")
    return way, building, door, unary_union(street), meta


def osm_address():
    """Read address-node tags for confirmation; not a substitute for land registry."""
    try:
        data = json.loads(get(f"https://api.openstreetmap.org/api/0.6/node/{OSM_NODE}.json", 1_000_000))
        el = data.get("elements", [])
        if len(el) != 1 or el[0].get("id") != OSM_NODE:
            raise ValueError("OSM address response did not contain the expected node")
        entry = el[0]
        tags = entry.get("tags", {})
        valid = (tags.get("addr:street", "").casefold().replace("ß", "ss") == "sophienstrasse"
                 and tags.get("addr:housenumber") == "5")
        transformer = Transformer.from_crs("EPSG:4326", "EPSG:25833", always_xy=True)
        e, n = transformer.transform(entry["lon"], entry["lat"])
        return {"source": f"https://www.openstreetmap.org/node/{OSM_NODE}",
                "utm": [round(e, 3), round(n, 3)], "tags": tags,
                "address_5_verified_in_osm": valid, "timestamp": entry.get("timestamp")}
    except Exception as exc:
        return {"source": f"https://www.openstreetmap.org/node/{OSM_NODE}",
                "address_5_verified_in_osm": False,
                "error": f"{type(exc).__name__}: {exc}"}


def download_official_tile():
    """Retry transient tile transport failures only; never retry invalid geometry."""
    for attempt in range(3):
        try:
            return get(TILE_URL, 90_000_000)
        except urllib.error.HTTPError as exc:
            if exc.code not in (408, 500, 502, 503, 504) or attempt == 2:
                raise
            error = exc
        except (TimeoutError, urllib.error.URLError) as exc:
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            if not isinstance(reason, TimeoutError) or attempt == 2:
                raise
            error = exc
        delay = 2 ** (attempt + 1)
        print(f"Official LoD2 tile transport failed (attempt {attempt + 1}/3, "
              f"{type(error).__name__}); retrying in {delay}s", file=sys.stderr)
        time.sleep(delay)


def acquire_tile(out):
    path = out / (TILE + ".zip")
    archive = download_official_tile()
    if not archive[:2] == b"PK":
        raise ValueError("Official source is not ZIP")
    hash_value = sha256(archive)
    with ZipFile(BytesIO(archive)) as z:
        if z.testzip() is not None:
            raise ValueError("CityGML archive CRC mismatch")
        names = z.namelist()
        # Berlin currently has ZIP tiles with either XML or GML suffixes.
        if not any(n.lower().endswith((".gml", ".xml")) for n in names):
            nested = [n for n in names if n.lower().endswith(".zip")]
            if len(nested) == 1:
                archive = z.read(nested[0])
                with ZipFile(BytesIO(archive)) as inside:
                    if not any(n.lower().endswith((".gml", ".xml")) for n in inside.namelist()):
                        raise ValueError(f"Nested ZIP has no CityGML: {inside.namelist()[:10]}")
                hash_value = sha256(archive)
            else:
                raise ValueError(f"No CityGML XML/GML inside source ZIP: {names[:12]}")
    path.write_bytes(archive)
    return path, hash_value


def candidates(archive, osm_shape, entrance, street, pilot):
    """Match full official LoD2 ground surfaces, not just point-in-OSM-centre."""
    result = []
    for feature in buildings(archive):
        ident = feature.get(GML + "id")
        for index, ground in enumerate(ground_polygons(feature)):
            loop = list(rings(ground))
            if not loop:
                continue
            polygon = Polygon([(x, y) for x, y, _ in loop[0]],
                              [[(x, y) for x, y, _ in hole] for hole in loop[1:]])
            if not polygon.is_valid or polygon.area < 4:
                continue
            if polygon.distance(entrance) > 60:
                continue
            overlap = polygon.intersection(osm_shape).area / polygon.area
            touch = polygon.boundary.intersection(street.buffer(.65)).length
            distance_to_door = polygon.boundary.distance(entrance)
            distance_to_street = polygon.distance(street)
            row = {
                "citygml_id": ident, "ground_polygon_index": index,
                "ground_utm": [[round(x,3), round(y,3)] for x, y in polygon.exterior.coords[:-1]],
                "area_m2": round(polygon.area, 2),
                "overlap_osm_fraction": round(overlap,4),
                "street_edge_proximity_m": round(distance_to_street,3),
                "street_edge_overlap_m": round(touch,3),
                "address_entrance_distance_m": round(distance_to_door,3),
                "rear_pilot": ident == pilot,
            }
            row["frontage_candidate"] = bool(
                ident != pilot and overlap >= .55 and touch >= 1.8
                and distance_to_street <= 1.2 and distance_to_door <= 18
            )
            result.append(row)
    result.sort(key=lambda r: (not r["frontage_candidate"], -r["street_edge_overlap_m"],
                               r["address_entrance_distance_m"], r["citygml_id"]))
    return result


def decorate_map(identified, shape, entrance, street, out):
    w, h = 1550, 900
    im = Image.new("RGB", (w, h), "#eef0ef")
    d = ImageDraw.Draw(im)
    try:
        f_title = ImageFont.truetype(FONT_PATH, 27)
        f_body = ImageFont.truetype(FONT_PATH, 19)
        f_small = ImageFont.truetype(FONT_PATH, 15)
    except OSError:
        f_title = f_body = f_small = ImageFont.load_default()
    xmin, ymin, xmax, ymax = shape.buffer(45).bounds
    s = min(780/(xmax-xmin), 770/(ymax-ymin))
    def coord(point):
        return (int(40+(point[0]-xmin)*s), int(850-(point[1]-ymin)*s))
    d.text((40, 17), "SOPHIENSTRASSE 5  /  CITYGML street-house probe",
           font=f_title, fill="#192d3c")
    d.text((40, 57), "OSM geometry (blue)  |  official Berlin LoD2 ground rings (outlined)",
           font=f_small, fill="#3c545d")
    d.polygon([coord(p) for p in shape.exterior.coords], fill="#e1e9ed", outline="#2483a7", width=4)
    for row in identified:
        pts = [coord(p) for p in row["ground_utm"]]
        fill = "#f4d276" if row["frontage_candidate"] else "#ddd6cf"
        stroke = "#b26f1c" if row["frontage_candidate"] else "#8a8886"
        if row["rear_pilot"]:
            fill, stroke = "#b9d1c1", "#246c4d"
        d.polygon(pts, fill=fill, outline=stroke, width=3)
        centroid = Polygon(row["ground_utm"]).representative_point()
        d.text(coord((centroid.x,centroid.y)), row["citygml_id"][-5:], font=f_small, fill="#202c31")
    if street.geom_type == "MultiLineString":
        segments = list(street.geoms)
    else:
        segments = [street]
    for seg in segments:
        d.line([coord(p) for p in seg.coords], fill="#d6352c", width=9)
    x,y=coord((entrance.x,entrance.y))
    d.ellipse((x-8,y-8,x+8,y+8), fill="#1b4e93", outline="#fff", width=2)
    dx = 840
    d.text((dx, 120), "Candidates ranked by street contact", font=f_body, fill="#1d3340")
    for i, row in enumerate(identified[:12]):
        yy=174+i*55
        d.text((dx, yy), f"{i+1:02d} {row['citygml_id']}",
               font=f_body, fill="#8b571f" if row["frontage_candidate"] else "#3d4d55")
        d.text((dx+26, yy+23),
               f"street {row['street_edge_overlap_m']} m   entrance {row['address_entrance_distance_m']} m   OSM {round(row['overlap_osm_fraction']*100)}%",
               font=f_small, fill="#445660")
    d.text((dx, 855), "A street-facing polygon is NOT automatically a verified photograph.", font=f_small, fill="#ad3535")
    im.save(out)


def write_obj(archive, selected, path):
    """Editable LoD2 street-front geometry, not a fully textured DayZ mod."""
    IDs = {row["citygml_id"] for row in selected}
    lines = ["# Official Berlin LoD2 geometry, EPSG:25833, exported locally, no photo UVs"]
    faces = 0
    origin = [0, 0, 0]
    any_selected = False
    for feature in buildings(archive):
        ident = feature.get(GML+"id")
        if ident not in IDs:
            continue
        any_selected = True
        lines.append("o " + ident)
        for tag in ("GroundSurface", "WallSurface", "RoofSurface"):
            for surface in feature.iter(BLDG + tag):
                for poly in surface.iter(GML + "Polygon"):
                    loops = list(rings(poly))
                    if len(loops) != 1: continue
                    outer = loops[0]
                    if not origin[0]:
                        origin = list(outer[0])
                    start = sum(1 for line in lines if line.startswith("v ")) + 1
                    for x, y, z in outer:
                        lines.append(f"v {x-origin[0]:.4f} {y-origin[1]:.4f} {z-origin[2]:.4f}")
                    for j in range(1,len(outer)-1):
                        lines.append(f"f {start} {start+j} {start+j+1}")
                        faces += 1
    if not any_selected:
        return 0
    path.write_text("\n".join(lines)+"\n")
    return faces


def photo_review(out):
    data = {"images": [], "status": "unregistered"}
    endpoint = "https://commons.wikimedia.org/w/api.php"
    params = urllib.parse.urlencode({"action":"query","format":"json","formatversion":2,
                                     "titles":"|".join(PHOTO_TITLES),"prop":"imageinfo",
                                     "iiprop":"url|sha1|mime|extmetadata","iiurlwidth":1200})
    try:
        pages = json.loads(get(endpoint + "?" + params, 4_000_000))["query"]["pages"]
        for page in pages:
            infos = page.get("imageinfo", [])
            if not infos: continue
            item = infos[0]
            meta = item.get("extmetadata", {})
            rights = str(meta.get("LicenseShortName",{}).get("value",""))
            credits = str(meta.get("Artist",{}).get("value",""))
            url = item.get("thumburl") or item.get("url")
            if urllib.parse.urlparse(url).hostname not in ("thumb.wikimedia.org", "upload.wikimedia.org"):
                url = None
            rec = {"title":page.get("title"),"license":rights,"author_html":credits,
                   "sha1":item.get("sha1"),"file_page":"https://commons.wikimedia.org/wiki/" +
                   urllib.parse.quote(page["title"].replace(" ","_"),safe=":"),
                   "preview_url":url,"staged_only":True,"matched_citygml_id":None}
            data["images"].append(rec)
            if "Berlin-Mitte,Sophienstraße 5.JPG" in page.get("title","") and url:
                try:
                    photo = Image.open(BytesIO(get(url, 8_000_000))).convert("RGB")
                    photo.thumbnail((1050, 1650), Image.Resampling.LANCZOS)
                    photo.save(out/"street-photo-source.jpg",quality=88)
                    # Add 100px image-coordinate grid for reproducible manual
                    # corner annotations, without modifying original photo bytes.
                    grid=photo.copy()
                    draw=ImageDraw.Draw(grid)
                    for x in range(0,grid.width,100):
                        draw.line([(x,0),(x,grid.height)], fill="#fbce3a",width=1)
                        draw.text((x+3,4),str(x),fill="#ed1c24")
                    for y in range(0,grid.height,100):
                        draw.line([(0,y),(grid.width,y)], fill="#fbce3a",width=1)
                        draw.text((4,y+3),str(y),fill="#ed1c24")
                    grid.save(out/"street-photo-grid.png")
                except Exception as exc:
                    rec["download_error"]=f"{type(exc).__name__}: {exc}"
            if "Sophienstrasse No 3 and 5 Berlin Mitte" in page.get("title","") and url:
                try:
                    photo = Image.open(BytesIO(get(url, 8_000_000))).convert("RGB")
                    photo.thumbnail((1440, 1440), Image.Resampling.LANCZOS)
                    photo.save(out/"street-photo-context.jpg", quality=91)
                except Exception as exc:
                    rec["download_error"]=f"{type(exc).__name__}: {exc}"
    except Exception as exc:
        data["error"]=f"{type(exc).__name__}: {exc}"
    (out/"photo-metadata.json").write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--offline-tile",type=Path,help="Use local official LoD2 ZIP")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    way, osm_shape, entrance, street, osm = osm_context()
    identity = osm_address()
    result = {
        "stage":"street_front_identification",
        "target_address":"Sophienstraße 5, Berlin-Mitte",
        "rear_pilot_id":PILOT_ID,
        "osm_way":OSM_WAY,
        "osm_street_entrance_id":way["entrances"][0]["id"],
        "osm_street_entrance_utm":list(entrance.coords[0]),
        "osm_node":identity,
        "address_verified": identity.get("address_5_verified_in_osm", False),
        "source_url":TILE_URL,
        "source_crs":"EPSG:25833",
        "geometry_sha256":None,
        "expected_previous_tile_sha256":ARCHIVE_HASH,
        "frontage_candidates":[],
        "selected_lo_d2_ids":[],
        "status":"pending",
        "photo_to_wall_registration":False,
        "native_dayz_compatibility":"not_tested",
        "license":{"official_lod2":"dl-de/zero-2.0","photo":"per Wikimedia Commons file; not merged into PBO"},
    }
    try:
        path, digest = acquire_tile(out) if not args.offline_tile else (args.offline_tile, sha256(args.offline_tile.read_bytes()))
        result["geometry_sha256"] = digest
        result["same_snapshot_as_rear_pilot"] = digest == ARCHIVE_HASH
        pilot = PILOT_ID
        rows = candidates(path, osm_shape, entrance, street, pilot)
        result["frontage_candidates"] = rows[:20]
        # The human shortlist is truncated. The model generator needs all
        # nearby polygons, including other parts of the SAME CityGML ID,
        # to conservatively exclude party walls from facade openings.
        result["neighbor_ground_context"] = rows
        result["ground_context_search_radius_m"] = 60
        selected = [r for r in rows if r["frontage_candidate"]]
        ids = sorted({r["citygml_id"] for r in selected})
        result["selected_lo_d2_ids"] = ids
        result["status"] = "street_front_candidates_found" if ids else "no_confident_street_front"
        result["address_verified"] = identity.get("address_5_verified_in_osm",False)
        result["whole_house_identity_verified"] = False  # OSM group can contain several official parts
        decorate_map(rows[:20],osm_shape,entrance,street,out/"front-house-groundplan.png")
        result["obj_triangles"] = write_obj(path,selected,out/"front-house-lod2.obj")
        # avoid redistributing entire official tile in the public artifact
        if not args.offline_tile:
            path.unlink()
    except Exception as exc:
        result["status"]="geometry_acquisition_or_match_failed"
        result["error"]=f"{type(exc).__name__}: {exc}"
    photos=photo_review(out)
    result["photo_files_found"]=len(photos.get("images",[]))
    result["photo_to_wall_registration"]=False
    (out/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n", encoding="utf-8")
    print(json.dumps({key:result.get(key) for key in ["status","selected_lo_d2_ids","address_verified","geometry_sha256","photo_files_found","error"]},ensure_ascii=False))


if __name__=="__main__":
    main()
