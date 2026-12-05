"""Render the CI measurement record as a GitHub run summary."""
import json
from pathlib import Path
import sys

report = json.loads(Path(sys.argv[1]).read_bytes())
print("## Haus Huth · Berlin DayZ")
print()
print("| Check | Measured result |")
print("| --- | --- |")
print(f"| Survey building ID | {report['cityGmlId']} |")
print(f"| DayZ X / Y / Z (m) | {' / '.join(map(str, report['dayzXYZ']))} |")
print(f"| Distance to documented anchor | {report['knownAnchorResidualMetres'] * 1000:.3f} mm |")
print(f"| Collision components of base mesh | {report['collisionComponents']} |")
print(f"| Texture selected on validation pixels | {report['selectedTexture']} |")
for method, numbers in report["test"].items():
    psnr = numbers["psnr_db"]
    value = f"{psnr:.3f} dB" if psnr is not None else "exact reconstruction"
    print(f"| Held-out 2× reconstruction · {method} | {value} |")
print()
print("The photo covers the upper Fontaneplatz facade. The generated entry room is a gameplay approximation.")
print("The artifact contains the editable DayZ model, placement, texture, oblique preview and source receipts.")
print("Door, collision and placement checks here are file-based. A running DayZ client was not part of this job.")
