"""Acquire and rectify the image matched to Haus Huth's surveyed rear wall."""
import json
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

if __package__ and "." in __package__:
    from ..dayz_assets.photo_facades import build_haus_huth_preview as preview
else:  # Support the runner's direct script entry point as well as package imports.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from dayz_assets.photo_facades import build_haus_huth_preview as preview


ORIGINAL_URL = (
    "https://upload.wikimedia.org/wikipedia/commons/5/50/"
    "Berlin-Tiergarten_-_Haus_Huth%2C_Linkstra%C3%9Fe.jpg"
)
FILE_PAGE = (
    "https://commons.wikimedia.org/wiki/File:"
    "Berlin-Tiergarten_-_Haus_Huth,_Linkstra%C3%9Fe.jpg"
)
BUNDLE = Path(__file__).resolve().parent / "data"
BUNDLED_CROP_SHA256 = "3939972a82d69c5bd593371ffda967a326e55ce1fefd27ae51fa6c0402af1fef"
SOURCE_BYTES = 702325
SOURCE_SHA1 = "3b6f4404803889b9d63281f7c8fa2f27d3f598ce"


def haus_huth_photo_reference():
    return {
        "cityGmlId": preview.CITY_GML_ID,
        "wikidata": "Q1250918",
        "title": "Berlin-Tiergarten - Haus Huth, Linkstraße.jpg",
        "photographer": "Andreas Steinhoff",
        "captured": "2006-06-07",
        "sourcePage": FILE_PAGE,
        "mediaUrl": ORIGINAL_URL,
        "permission": "Attribution only (Andreas Steinhoff); commercial use and derivatives allowed.",
        "credit": "Photo: Andreas Steinhoff, 7 June 2006, via Wikimedia Commons.",
        "expectedBytes": SOURCE_BYTES,
        "expectedSha256": preview.SOURCE_PHOTO_SHA256,
        "commonsSha1": SOURCE_SHA1,
        "sourceDimensions": list(preview.SOURCE_SIZE),
        "coverage": "Upper rear facade facing Fontaneplatz; other walls and interiors unobserved.",
        "modifications": "Cropped and perspective-rectified using the four surveyed image points.",
    }


def verified_original(path):
    return (path.is_file() and path.stat().st_size == SOURCE_BYTES
            and preview.sha256(path) == preview.SOURCE_PHOTO_SHA256)


def cached_original(cache_dir, source_file=None):
    """Install validated bytes atomically. Incomplete downloads never enter the cache."""
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    cached = cache / f"{preview.SOURCE_PHOTO_SHA256}.jpg"
    supplied = Path(source_file) if source_file is not None else None
    if supplied is not None and not verified_original(supplied):
        raise ValueError(f"Original photo is missing or fails the Haus Huth SHA-256 check: {supplied}")
    if verified_original(cached):
        return cached

    with tempfile.TemporaryDirectory(dir=cache, prefix=".haus-huth-") as scratch:
        candidate = Path(scratch) / "original.jpg"
        if supplied is not None:
            shutil.copyfile(supplied, candidate)
        else:
            request = urllib.request.Request(
                ORIGINAL_URL,
                headers={"User-Agent": "BerlinDayZTerrain/1.0 (Haus Huth facade source; Wikimedia Commons)"},
            )
            try:
                with urllib.request.urlopen(request, timeout=25) as response:
                    data = response.read(SOURCE_BYTES + 1)
            except (OSError, urllib.error.URLError) as exc:
                raise RuntimeError(f"Could not download the verified Haus Huth original: {exc}") from exc
            candidate.write_bytes(data)
        if not verified_original(candidate):
            raise ValueError("Downloaded or copied Haus Huth image differs from its pinned original")
        candidate.replace(cached)
    return cached


def wall_registration():
    """Track every projection input used to make the bundled crop."""
    return {
        "wallStartUtm25833": list(preview.WALL_START_UTM),
        "wallEndUtm25833": list(preview.WALL_END_UTM),
        "wallTopM": preview.WALL_TOP,
        "estimatedStripLowerHeightM": preview.STRIP_BOTTOM,
        "photoControlPixels": [[x * preview.SOURCE_SIZE[0] / preview.PREVIEW_SIZE[0],
                                y * preview.SOURCE_SIZE[1] / preview.PREVIEW_SIZE[1]]
                               for x, y in preview.SAMPLE_POINTS],
        "texture": preview.TEXTURE_FILE,
        "textureDimensions": list(preview.TEXTURE_SIZE),
    }


def prepare_haus_huth_photo(cache_dir, asset_dir, source_file=None):
    """Use the verified registered crop, or rectify the pinned original supplied by the caller."""
    output = Path(asset_dir)
    output.mkdir(parents=True, exist_ok=True)
    bundled = BUNDLE / preview.TEXTURE_FILE
    expected = {**haus_huth_photo_reference(), **wall_registration()}
    with tempfile.TemporaryDirectory(dir=output, prefix=".photo-") as scratch:
        scratch = Path(scratch)
        texture = scratch / preview.TEXTURE_FILE
        if source_file is None and bundled.is_file():
            bundled_record = json.loads((BUNDLE / "haus_huth_photo_credit.json").read_bytes())
            if bundled_record != {**expected, "textureSha256": BUNDLED_CROP_SHA256}:
                raise ValueError("Bundled Haus Huth crop does not match the current source and wall registration")
            shutil.copyfile(bundled, texture)
            if preview.sha256(texture) != BUNDLED_CROP_SHA256:
                raise ValueError("Bundled Haus Huth crop checksum mismatch")
            acquisition = {"sourceMode": "bundled-verified-derivative"}
        else:
            original = cached_original(cache_dir, source_file)
            preview.make_texture(original, texture)
            acquisition = {"sourceMode": "verified-original",
                           "sourceVerifiedSha256": preview.sha256(original)}
        evidence = {**expected, **acquisition, "textureSha256": preview.sha256(texture)}
        record = scratch / "photo-evidence.json"
        record.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        texture.replace(output / texture.name)
        record.replace(output / record.name)
    return evidence
