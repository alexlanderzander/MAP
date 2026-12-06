"""Prepare a mobile-friendly comparison from the identical Blender camera views."""
import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


def comparison(before, after, target):
    panel_w, panel_h = 536, 454
    gap, margin, heading = 8, 18, 56
    sheet = Image.new("RGB", (2*panel_w + 2*margin + gap, 2*panel_h + heading + margin + gap), "#efece5")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.truetype("DejaVuSans.ttf", 24)
    for i, (label, folder) in enumerate((("Erster Stand", before), ("Überarbeitet", after))):
        x = margin + i * (panel_w + gap)
        draw.text((x, 13), label, font=font, fill="#252a29")
        for j, view in enumerate(("entrance", "room")):
            with Image.open(folder / (view + ".png")) as img:
                panel = ImageOps.fit(img.convert("RGB"), (panel_w, panel_h), Image.Resampling.LANCZOS)
                sheet.paste(panel, (x, heading + j * (panel_h + gap)))
    sheet.save(target, quality=91, method=6)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("asset", type=Path)
    parser.add_argument("views", type=Path)
    args = parser.parse_args()
    for name in ("courtyard", "entrance", "room", "kitchen"):
        with Image.open(args.views / (name + ".png")) as img:
            img.save(args.views / (name + ".webp"), quality=92, method=6)
    if (args.views / "before").exists():
        comparison(args.views / "before", args.views, args.views / "comparison.webp")
    report = json.loads((args.asset / "report.json").read_bytes())
    (args.views / "view-source.json").write_text(json.dumps({
        "building": report["building_id"], "commit": report["commit"], "renderer": "Blender Cycles CPU 4.3.2",
        "mesh": "preview.glb", "scope": "Asset render with studio lighting. The courtyard overview includes untextured adjoining masses derived from survey data.",
        "earlier_glb_sha256": "93eb73d4d7786edf3c1b7471f2c0ad2d75c590b494420eadd8ccbd5480c66f59"
            if (args.views / "before").exists() else None}, indent=2) + "\n")
