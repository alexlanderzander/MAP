"""Rank original facade presets locally with a pinned quantized sentence encoder."""

import argparse
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageColor
from tokenizers import Tokenizer


MODEL = "Xenova/all-MiniLM-L6-v2"
REVISION = "751bff37182d3f1213fa05d7196b954e230abad9"
FILES = {
    "onnx/model_quantized.onnx": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
    "tokenizer.json": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",
}
# Periodic facade finishes. Bay spacing is a design suggestion in metres.
PRESETS = {
    "brick": ("Exposed red brick and mortar on a masonry warehouse or a historic factory.", (151, 94, 77), 2.7),
    "stucco": ("Painted plaster or stucco on an urban apartment house with repeated residential windows.", (196, 184, 160), 3.1),
    "concrete": ("Grey precast concrete panel facade on a post-war office or apartment block.", (156, 155, 149), 3.6),
    "timber": ("Wooden boards and timber siding on a small wooden cabin or pavilion.", (151, 125, 94), 2.4),
    "metal": ("Corrugated metal siding on a steel-clad industrial shed or workshop.", (139, 148, 148), 4.0),
    "stone": ("Dressed stone masonry facade on a historic public or monumental building.", (179, 168, 151), 3.0),
    "glass": ("Glass curtain wall with metal mullions on a contemporary office tower.", (102, 128, 140), 2.8),
}


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified_file(cache, name):
    target = cache / REVISION / Path(name).name
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and sha256(target) == FILES[name]:
        return target
    url = f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{name}"
    for attempt in range(3):
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as output:
            partial = Path(output.name)
        try:
            with urlopen(url, timeout=60) as response, partial.open("wb") as output:
                shutil.copyfileobj(response, output)
            if sha256(partial) != FILES[name]:
                raise ValueError(f"Unexpected SHA-256 for {name} at {REVISION}")
            os.replace(partial, target)
            return target
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
        finally:
            partial.unlink(missing_ok=True)


@lru_cache(maxsize=1)
def load_encoder(cache):
    tokenizer = Tokenizer.from_file(str(verified_file(cache, "tokenizer.json")))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(verified_file(cache, "onnx/model_quantized.onnx")),
                                   sess_options=options, providers=["CPUExecutionProvider"])
    descriptions = [description for description, _, _ in PRESETS.values()]
    return tokenizer, session, embed(descriptions, tokenizer, session)


def embed(documents, tokenizer, session):
    batch = tokenizer.encode_batch(documents)
    inputs = {key: np.asarray([getattr(item, field) for item in batch], dtype=np.int64)
              for key, field in (("input_ids", "ids"), ("attention_mask", "attention_mask"),
                                 ("token_type_ids", "type_ids"))}
    hidden = session.run(["last_hidden_state"], inputs)[0]
    mask = inputs["attention_mask"][:, :, None].astype(np.float32)
    pooled = (hidden * mask).sum(axis=1) / mask.sum(axis=1)
    return pooled / np.linalg.norm(pooled, axis=1, keepdims=True)


def rank_materials(query, tokenizer, session, presets):
    scores = presets @ embed([query], tokenizer, session)[0]
    if not np.isfinite(scores).all():
        raise ValueError("Encoder produced non-finite cosine similarities")
    return dict(sorted(zip(PRESETS, map(float, scores)), key=lambda pair: -pair[1]))


def material_tile(material, rgb, feature_id, output):
    size = 128
    seed = hashlib.sha256(f"facade-v1/{feature_id}/{material}".encode()).digest()
    rng = np.random.default_rng(int.from_bytes(seed[:8], "big"))
    y, x = np.indices((size, size))
    noise = rng.normal(0, 2.5, x.shape) + 1.5 * np.cos(2 * np.pi * (x + y) / size)
    if material in ("brick", "stone"):
        h, w = (8, 32) if material == "brick" else (16, 32)
        row = y // h
        col = (x + (row % 2) * (w // 2)) % size
        noise += rng.normal(0, 5, (size // h, size // w))[row, col // w]
        noise += np.where((col % w == 0) | (y % h == 0), 26, 0)
    elif material == "concrete":
        noise += np.where((x % 64 < 2) | (y % 64 < 2), -19, 0)
    elif material == "metal":
        noise += 13 * np.cos(2 * np.pi * x / 8)
    elif material == "timber":
        noise += 3 * np.sin(2 * np.pi * x / 8 + np.cos(2 * np.pi * y / size)) - 21 * (x % 16 == 0)
    elif material == "glass":
        noise += 9 * np.cos(2 * np.pi * (x + y) / size) - 22 * ((x % 32 < 2) | (y % 64 < 2))
    pixels = np.clip(np.asarray(rgb) + noise[..., None], 0, 255).astype(np.uint8)
    Image.fromarray(pixels).save(output)


def design(building, out_dir, cache_dir):
    """Return the selected parameters, with facade.png and a provenance report in out_dir."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tags = building.get("tags", {})
    polygon = building["footprint"]
    area = abs(sum(x * v - u * y for (x, y), (u, v) in zip(polygon, polygon[1:] + polygon[:1]))) / 2
    # AdV CityGML BuildingFunctionTypeAdV and RoofTypeTypeAdV code lists.
    functions = {"31001_1000": "residential building", "31001_1010": "residential house"}
    roof_types = {"1000": "flat", "2100": "single-pitch", "3100": "gable"}
    function = functions.get(str(tags.get("function", "")), "building")
    facts = [f"A {function} in Berlin, {building['height_m']:.1f} metres high with a {area:.0f} square metre footprint."]
    roof = roof_types.get(str(tags.get("roof_type", "")))
    if roof:
        facts.append(f"A {roof} roof.")
    for key in ("building", "building:use", "building:levels", "storeys", "roof:shape", "building:material", "start_date"):
        if tags.get(key):
            facts.append(f"{key.replace(':', ' ')}: {tags[key]}.")
    query = " ".join(facts)
    start = time.perf_counter()
    tokenizer, session, presets = load_encoder(Path(cache_dir).resolve())
    loaded = time.perf_counter()
    scores = rank_materials(query, tokenizer, session, presets)
    scored = time.perf_counter()
    predicted = next(iter(scores))
    mapped = str(tags.get("building:material", "")).strip().lower()
    mapped = {"plaster": "stucco", "wood": "timber"}.get(mapped, mapped)
    material = mapped if mapped in PRESETS else predicted
    description, rgb, spacing = PRESETS[material]
    color_source = "preset"
    if tags.get("building:colour"):
        try:
            rgb = ImageColor.getcolor(str(tags["building:colour"]), "RGB")
            color_source = "mapped building:colour"
        except ValueError:
            pass
    texture = out_dir / "facade.png"
    material_tile(material, rgb, building["id"], texture)
    result = {
        "building_id": building["id"], "query": query, "model": MODEL, "revision": REVISION,
        "model_file_sha256": FILES, "engine": f"onnxruntime {ort.__version__}", "provider": session.get_providers()[0],
        "preset_descriptions": {name: data[0] for name, data in PRESETS.items()},
        "cosine_similarities": scores, "model_choice": predicted, "material": material,
        "material_source": "mapped building:material" if mapped in PRESETS else "model-ranked preset",
        "description": description, "facade_rgb": list(rgb), "color_source": color_source,
        "bay_width_m": spacing, "texture": texture.name, "texture_sha256": sha256(texture),
        "texture_method": "seeded periodic procedural tile", "texture_size_px": [128, 128],
        "encoder_load_seconds": round(loaded - start, 4), "inference_seconds": round(scored - loaded, 4),
    }
    (out_dir / "inference.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--building", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    result = design(json.loads(args.building.read_text()), args.out, args.cache)
    print(f"{result['building_id']}: {result['material']} ({result['material_source']}) on {result['provider']}")
