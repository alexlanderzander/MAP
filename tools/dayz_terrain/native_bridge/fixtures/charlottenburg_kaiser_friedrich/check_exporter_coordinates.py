"""Independently check the bridge exporter coordinate contract in Float32."""

import hashlib
import json
from pathlib import Path
import sys

import numpy as np


source_path = Path(sys.argv[1])
source = json.loads(source_path.read_bytes())
groups = {"visual": [source["visual"]], "collision": source["colliders"], "roadway": [source["roadway"]]}
checks = {}
for group, meshes in groups.items():
    mins, planarity, signed_max, facing = [], [], [], []
    for mesh in meshes:
        # Match the Enfusion axis mapping and the Rust exporter face winding.
        points = np.array(mesh["vertices"], dtype=np.float32)[:, [0, 2, 1]]
        assert np.all(np.abs(points) < 200)
        for indices in mesh["faces"]:
            vertices = points[indices[::-1]]
            a, b, c = vertices[:3]
            normal = np.cross(b - a, c - a)
            length = float(np.linalg.norm(normal))
            mins.append(length)
            unit = normal / length
            distances = (vertices - a) @ unit
            planarity.extend(np.abs(distances))
            if group == "collision":
                signed_max.extend((points - a) @ unit)
            if group == "roadway":
                facing.append(float(unit[1]))
    checks[group] = {
        "minimumCrossNorm": min(mins),
        "maximumFacePlanarityErrorM": float(max(planarity)),
        "maximumSignedCollisionHalfspaceErrorM": float(max(signed_max)) if signed_max else None,
        "minimumUpwardRoadwayNormal": min(facing) if facing else None,
    }
    assert min(mins) > 1e-4
    assert max(planarity) <= 1e-4
    assert not signed_max or max(signed_max) <= 1e-4
    assert not facing or min(facing) > 0.01
print(json.dumps({
    "geometrySha256": hashlib.sha256(source_path.read_bytes()).hexdigest(),
    "originUtm": source["originUtm"],
    "float32FaceChecks": checks,
    "status": "Float32 coordinate/normal tolerances pass. Exact upper-cap contact remains the separate export rule.",
}, indent=2))
