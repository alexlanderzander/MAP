"""Auditable Wikimedia Commons photo discovery for a surveyed Berlin DayZ house.

A location or street address NEVER constitutes positive facade registration.
Images are for a human review sheet, not for packing into the DayZ PBO.
"""
from __future__ import annotations

import argparse
import html
from html.parser import HTMLParser
import json
import math
from io import BytesIO
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

from PIL import Image, ImageDraw, ImageFont
from pyproj import Transformer

API = "https://commons.wikimedia.org/w/api.php"
UA = "BerlinDayZFacadePilot/0.1 (https://github.com/alexlanderzander/MAP; public photo review)"
SEED = ["File:Berlin-Mitte,Sophienstraße 5.JPG",
        "File:Sophienstrasse No 3 and 5 Berlin Mitte.jpg",
        "File:Facade brick building i Sophienstrasse Berlin-Mitte.jpg",
        "File:Sohienstrasse Berlin 001.JPG"]


class HtmlText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def plain(value):
    if isinstance(value, dict):
        value = value.get("value", "")
    parser = HtmlText()
    parser.feed(str(value or ""))
    return " ".join(html.unescape(" ".join(parser.parts)).split())[:650]


def fetch(url, max_bytes=3000000):
    request = Request(url, headers={"User-Agent": UA, "Accept": "application/json,image/*"})
    with urlopen(request, timeout=22) as response:
        data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("Oversized network response")
    return data


def query(params):
    url = API + "?" + urlencode({"action": "query", "format": "json", "formatversion": "2", **params})
    data = json.loads(fetch(url))
    if data.get("error"):
        raise ValueError(data["error"].get("info", "Commons API error"))
    return data.get("query", {})


def center(building):
    if building.get("crs") != "EPSG:25833":
        raise ValueError("Expected EPSG:25833")
    east, north, _ = building["origin_utm"]
    lon, lat = Transformer.from_crs("EPSG:25833", "EPSG:4326",
                                    always_xy=True).transform(east, north)
    if not (52.3 < lat < 52.7 and 13 < lon < 13.8):
        raise ValueError("Surveyed building is outside Berlin")
    return lat, lon


def find_titles(lat, lon):
    reply = query({"list": "geosearch", "gscoord": f"{lat:.7f}|{lon:.7f}",
                   "gsradius": 180, "gsnamespace": 6, "gsprimary": "all", "gslimit": 80})
    return [p["title"] for p in reply.get("geosearch", [])
            if p.get("title", "").startswith("File:")]


def normalized(value):
    return str(value).lower().replace("ß", "ss").replace("ä", "a").replace("ö", "o").replace("ü", "u")


def house_numbers(text):
    value = normalized(text)
    # Restrict house numbers to 1–3 digits: "Sophienstraße 2026" is an image
    # timestamp, not address 2026. A digit beyond 3 positions invalidates it.
    after = re.search(r"sophienstrasse\s*(?:no[.]?\s*)?(\d{1,3})(?!\d)(?:\s+and\s+(\d{1,3})(?!\d))?",
                      value)
    # Many Commons captions put the number before the street ("No. 8 in
    # Sophienstrasse"), so resolve both word orders.
    before = re.search(r"\b(?:no[.]?|nr[.]?|number)\s*(\d{1,3})(?!\d)\s+(?:in|at)\s+(?:der\s+)?sophienstrasse\b",
                       value)
    numbers = {int(n) for n in after.groups() if n} if after else set()
    if before:
        numbers.add(int(before.group(1)))
    return numbers


def classify(title, description):
    subject = normalized(title + " " + description)
    if "stolperstein" in subject:
        return "non_facade_subject", "Memorial pavement stone, not an architectural facade", -10
    if "handwerkervereinshaus" in subject or "sophiensaele" in subject:
        return "different_building", "Handwerkervereinshaus / Sophiensaele is at Sophienstrasse 18", -5
    nums = house_numbers(title) | house_numbers(description)
    if nums and 5 not in nums:
        return "other_address", "The photo describes a different street number", 0
    if 5 in nums:
        return "same_address_unmatched", "Street frontage is not the selected courtyard LoD2 piece", 20
    if "sophienstrasse" in normalized(title + " " + description):
        return "nearby_street_unmatched", "Nearby street is not a wall match", 5
    # Arbitrary photos geotagged within 180m may portray an interior, artwork,
    # restaurant or person. Keep them in audit JSON, not in the facade review.
    return "no_building_identity", "GPS vicinity alone does not establish an architectural subject", -10


def classify_pages(pages, max_candidates=12):
    result = []
    for page in pages:
        title = page.get("title", "")
        if page.get("missing") or not title.startswith("File:"):
            continue
        ii = (page.get("imageinfo") or [{}])[0]
        if not ii.get("mime", "").startswith("image/"):
            continue
        meta = ii.get("extmetadata", {})
        description = plain(meta.get("ImageDescription"))
        status, reason, score = classify(title, description)
        license_name = plain(meta.get("LicenseShortName")) or "unknown"
        license_url = plain(meta.get("LicenseUrl"))
        artist = plain(meta.get("Artist")) or "Unknown"
        rights = bool(re.search(r"\bcc\s*0\b|\bcc\s*by\b|public domain", license_name, re.I))
        if not rights:
            reason += "; open image license was not established"
        thumbnail = ii.get("thumburl", "")
        if urlparse(thumbnail).scheme != "https" or urlparse(thumbnail).hostname != "upload.wikimedia.org":
            # Commons sometimes supplies no thumbnail URL in imageinfo. The
            # canonical Special:FilePath endpoint can request a reduced image.
            # This URL is a public Wikimedia URL, not a third-party image host.
            filename = quote(title.removeprefix("File:").replace(" ", "_"), safe="")
            thumbnail = "https://commons.wikimedia.org/wiki/Special:FilePath/" + filename + "?width=420"
        result.append({
            "title": title,
            "page_url": "https://commons.wikimedia.org/wiki/" + quote(title.replace(" ", "_"), safe=":"),
            "thumbnail_url": thumbnail, "image_sha1": ii.get("sha1"),
            "description": description, "artist": artist,
            "license": {"name": license_name, "url": license_url,
                        "image_rights_metadata": rights, "approved_for_game": False},
            "status": status, "reason": reason, "score": score,
            "matched_facade_id": None, "reprojection_error_px": None,
        })
    return sorted(result, key=lambda x: (-x["score"], x["title"]))[:max_candidates]


def font(size):
    for name in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"):
        if Path(name).exists():
            return ImageFont.truetype(name, size)
    return ImageFont.load_default()


def make_sheet(rows, target, house):
    # Keep irrelevant results in JSON for audit, but don't waste the photo sheet
    # on Stolpersteine, unrelated landmarks or wrong street numbers.
    display = [r for r in rows if r["status"] in
               ("same_address_unmatched", "nearby_street_unmatched")]
    cell_w, cell_h, columns = 340, 335, 4
    nrows = max(1, math.ceil(min(8, len(display)) / columns))
    im = Image.new("RGB", (1400, 122 + nrows * cell_h + 48), "#f2f1ec")
    draw = ImageDraw.Draw(im)
    title, body = font(25), font(15)
    draw.text((22, 16), "Wikimedia Commons: real facade-photo candidates", fill="#202c31", font=title)
    draw.text((22, 55), house + "  |  VERIFIED WALL MATCHES: ZERO", fill="#a3241d", font=body)
    draw.text((22, 80), "Street address and camera location are NOT proof of the selected courtyard wall.",
              fill="#33434a", font=body)
    fetched = 0
    for i, row in enumerate(display[:8]):
        x, y = 16 + (i % columns) * (cell_w + 6), 118 + (i // columns) * cell_h
        draw.rounded_rectangle((x, y, x + cell_w, y + cell_h - 10), radius=9,
                               fill="#fff", outline="#c1c6c4")
        url = row["thumbnail_url"]
        if url:
            try:
                raw = fetch(url, max_bytes=2500000)
                source = Image.open(BytesIO(raw))
                source.verify()
                source = Image.open(BytesIO(raw)).convert("RGB")
                source.thumbnail((cell_w - 12, 208), Image.Resampling.LANCZOS)
                im.paste(source, (x + (cell_w-source.width)//2,
                                  y + 6 + (208-source.height)//2))
                fetched += 1
            except (HTTPError, URLError, OSError, ValueError, TimeoutError) as err:
                row["thumbnail_error"] = f"{type(err).__name__}: {err}"[:150]
        caption = row["title"].removeprefix("File:").replace("_", " ")
        if len(caption) > 40:
            caption = caption[:37] + "..."
        draw.text((x+9, y+216), caption, fill="#223339", font=body)
        draw.text((x+9, y+240), row["status"], fill="#a3241d", font=body)
        draw.text((x+9, y+264), (row["artist"] + " / " + row["license"]["name"])[:40],
                  fill="#344850", font=body)
        draw.text((x+9, y+288), "Source & license: candidates.json", fill="#344850", font=body)
    if not rows:
        draw.text((30, 170), "No candidate metadata returned. Check acquisition_errors.",
                  fill="#a3241d", font=body)
    draw.text((22, im.height - 30),
              "Public preview thumbnails; attribution and original image URLs in candidates.json.",
              fill="#344850", font=body)
    im.save(target)
    return fetched


def run(building, audit, output):
    if audit["building_id"] != building["id"]:
        raise ValueError("Different survey building IDs")
    if audit["geometry_archive_sha256"] != building["source"]["archive_sha256"]:
        raise ValueError("Different LoD2 survey SHA")
    lat, lon = center(building)
    errors = []
    titles = list(SEED)
    try:
        titles += find_titles(lat, lon)
    except (HTTPError, URLError, OSError, ValueError, TimeoutError) as err:
        errors.append(f"geosearch: {type(err).__name__}: {err}")
    titles = list(dict.fromkeys(titles))[:80]
    pages = []
    for index in range(0, len(titles), 20):
        try:
            pages += query({"titles": "|".join(titles[index:index+20]), "prop": "imageinfo",
                            "iiprop": "url|size|sha1|mime|extmetadata", "iiurlwidth": 420}).get("pages", [])
        except (HTTPError, URLError, OSError, ValueError, TimeoutError) as err:
            errors.append(f"imageinfo: {type(err).__name__}: {err}")
    candidates = classify_pages(pages)
    output.mkdir(parents=True, exist_ok=True)
    visible = make_sheet(candidates, output / "candidate-sheet.png", building["id"])
    payload = {
        "schema_version": 1, "building_id": building["id"],
        "center_wgs84": [round(lat, 7), round(lon, 7)],
        "geometry_sha256": building["source"]["archive_sha256"],
        "search": {"provider": "Wikimedia Commons", "radius_m": 180, "seeds": SEED},
        "summary": {"candidates": len(candidates), "thumbnails": visible,
                    "architectural_review_candidates": sum(1 for c in candidates if c["status"] in
                                                          ("same_address_unmatched", "nearby_street_unmatched")),
                    "verified_wall_photos": 0, "wall_geometry_updated": False,
                    "status": "retrieved_unverified" if candidates else "no_results"},
        "acquisition_errors": errors, "candidates": candidates,
        "note": "Every candidate needs a specific LoD2 edge match and license compatibility review before game use",
    }
    (output / "candidates.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                                            encoding="utf-8")
    print(json.dumps({"summary": payload["summary"], "errors": errors}, ensure_ascii=False))
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    building = json.loads((args.evidence / "building.json").read_text(encoding="utf-8"))
    audit = json.loads((args.evidence / "facades.json").read_text(encoding="utf-8"))
    run(building, audit, args.out)


if __name__ == "__main__":
    main()
