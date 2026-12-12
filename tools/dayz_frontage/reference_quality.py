"""Build a source-quality receipt and a fail-closed expansion plan.

Do not turn an MLOD or an offline rendering into an engine/visual approval.
This entry point deliberately only evaluates source evidence and plans tiles.
It does not dispatch any regional builds.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
from pathlib import Path


def sha(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()


def read(path):return json.loads(path.read_text(encoding="utf-8-sig"))


def packed_source_checks(addon, animated, source_pbo, report):
    """Bind the packer's receipt to the exact staged model and material bytes."""
    assets = sorted(p for p in animated.parent.iterdir()
                    if p.is_file() and p.suffix.lower() in (".paa", ".rvmat"))
    expected = {p.relative_to(addon).as_posix().replace("/", "\\").lower(): sha(p)
                for p in assets}
    packed = report.get("packed_asset_sha256")
    # The Rust packer checks every RVMAT against its exact rapified source
    # and every PAA byte-for-byte, before recording both digest maps.
    packed_matches = (
        isinstance(packed, dict) and packed.keys() == expected.keys()
        and all(isinstance(value, str) and len(value) == 64
                and all(c in "0123456789abcdef" for c in value)
                for value in packed.values())
        and all(packed[k] == v for k, v in expected.items() if k.endswith(".paa"))
    )
    return {
        "packed_pbo_hash": report.get("pbo_sha256") == sha(source_pbo),
        "packed_model_hash": report.get("model_sha256") == sha(animated),
        "packed_material_hashes": (
            sum(p.suffix.lower() == ".paa" for p in assets) == 27
            and sum(p.suffix.lower() == ".rvmat" for p in assets) == 9
            and len(expected) == 36
            and report.get("source_asset_sha256") == expected
            and packed_matches
        ),
    }


def packed_config_checks(addon, animated, report, door):
    """Bind staged vehicle/skeleton configs to the door proof and packer receipt."""
    vehicle = addon / "config.cpp"
    skeleton = animated.parent / "model.cfg"
    if not vehicle.is_file() or not skeleton.is_file():
        return False
    key = skeleton.relative_to(addon).as_posix().replace("/", "\\").lower()
    vehicle_hash, skeleton_hash = sha(vehicle), sha(skeleton)
    packed = report.get("packed_config_sha256")
    return (
        door.get("vehicle_config_sha256") == vehicle_hash
        and door.get("model_config_sha256") == skeleton_hash
        and report.get("source_config_sha256") == {"config.cpp": vehicle_hash, key: skeleton_hash}
        and isinstance(packed, dict) and packed.keys() == {"config.bin", key}
        and packed[key] == skeleton_hash
        and isinstance(packed["config.bin"], str) and len(packed["config.bin"]) == 64
        and all(c in "0123456789abcdef" for c in packed["config.bin"])
    )


def visual_preview_check(path, validation):
    """Reject missing, substituted or non-GLB preview bytes before visual review."""
    if not path.is_file():
        return False
    with path.open("rb") as f:
        header = f.read(12)
    return (len(header) == 12 and header[:4] == b"glTF"
            and int.from_bytes(header[4:8], "little") == 2
            and int.from_bytes(header[8:12], "little") == path.stat().st_size
            and validation.get("glb_sha256") == sha(path))


def inspect(root):
    root=Path(root)
    validation=read(root/"validation.json")
    geometry=root/"dayz-native-source.json"
    preview=root/"sophienstrasse5-real-geometry.glb"
    manifest=read(root/"native/manifest.json")
    record,=manifest["buildings"]
    source,=read(geometry)["buildings"]
    door=read(root/"door/door-source-proof.json")
    pbo=read(root/"source-pbo/report.json")
    model=root/"native"/record["file"]
    animated=root/"door/addon"/source["tile"].lower()/(source["name"]+".p3d")
    source_pbo=root/"source-pbo/berlin_building.pbo"
    near=record["lods"]["Resolution 1"];far=record["lods"]["Resolution 3"]
    opt=record["visualOptimization"]
    checks={
        "visual_preview_hash":visual_preview_check(preview, validation),
        "identity":source["cityGmlId"]==record["cityGmlId"]==validation["survey_citygml_id"],
        "source_hash":manifest["sourceGeometrySha256"]==sha(geometry)==door["base_geometry_sha256"],
        "native_hash":record["sha256"]==sha(model)==door["base_mlod_sha256"],
        "animated_hash":door["source_mlod_sha256"]==sha(animated),
        "mlod_header":model.open("rb").read(4)==b"MLOD" and animated.open("rb").read(4)==b"MLOD",
        "pbo_checksum_and_class":pbo["pbo_checksum_validated"] is True and pbo["class"]==source["className"]
                                 and pbo["format"]=="MLOD" and pbo["bytes"]==source_pbo.stat().st_size,
        **packed_source_checks(root/"door/addon", animated, source_pbo, pbo),
        "packed_config_hashes": packed_config_checks(root/"door/addon", animated, pbo, door),
        "material_dependencies":all(len(pbo[k])==9 for k in ("materials","normal_maps","specular_maps")),
        "lods":pbo["lod_count"]==7 and all(k in record["lods"] for k in
                ("Geometry","View Geometry","Fire Geometry","Roadway")),
        "measured_wall_area":abs(validation["area_conservation_error_m2"])<.025 and
            all(w["collision_cross_section_error_m2"]<.005 for w in validation["courtyard_facades"]),
        "ground_fitout":len(validation["ground_floor_fitout"]["verified_ground_routes"])>=5,
        "no_spurious_foundation":opt["automaticPlinthFaces"]==0 and source["visualLodPolicy"]["explicitFoundation"],
        "near_exact_coalescence":opt["nearMergedFaces"]>0,
        "far_detail_policy":opt["farOmittedSurfaces"]==7 and opt["farOmittedSourceFaces"]>0,
        "source_face_budget":near["faces"]<=16000 and far["faces"]<=6500,
        "far_face_ratio":far["faces"]<=near["faces"]*.55,
        "photo_pixels_excluded":validation["source_photo_used_as_texture"] is False,
    }
    # Source-level proof is a milestone, not permission for mass production.
    pending=["real DayZ Tools ODOL compiler receipt bound to this animated P3D",
             "packed ODOL plus DayZServer and client-side visual/gameplay acceptance",
             "client-tested staircase and upper storey plus valid loot/AI behavior for the chosen gameplay profile",
             "approved street/courtyard visual reference review and terrain fit",
             "measured client and server performance in dense building scenes",
             "generalized building recipes validated on representative non-pilot houses"]
    return {
        "schema":"dayz.reference-quality.v1","building_id":validation["survey_citygml_id"],
        "source_sha256":sha(geometry),"animated_mlod_sha256":sha(animated),
        "visual_preview_sha256":sha(preview) if preview.is_file() else None,
        "source_pbo_sha256":sha(source_pbo),
        "source_checks":checks,"source_quality_pass":all(checks.values()),
        "native_odol_verified":False,"engine_verified":False,"visual_approved":False,
        "scale_authorized":False,"remaining_release_gates":pending,
        "source_metrics":{"near_faces":near["faces"],"far_faces":far["faces"],
                          "pbo_bytes":source_pbo.stat().st_size,"mlod_bytes":model.stat().st_size,
                          **opt}
    }


def plan(reference,area_file):
    area=read(area_file)
    west,south,east,north=area["bbox"]
    # Nearest grid-aligned 2 km square containing the verified pilot.
    e,n=391565.897,5820657.231
    cx,cy=round(e/1000)*1000,round(n/1000)*1000
    bounds=[cx-1000,cy-1000,cx+1000,cy+1000]
    if not (west<=bounds[0]<bounds[2]<=east and south<=bounds[1]<bounds[3]<=north):
        raise ValueError("Planned extent outside BerlinFull")
    tiles=[f"LoD2_{x//1000}_{y//1000}" for x in range(bounds[0],bounds[2],1000)
           for y in range(bounds[1],bounds[3],1000)]
    return {"schema":"dayz.rollout-plan.v1","status":"PLAN_ONLY_BLOCKED",
            "scale_authorized":False,"reference_source_sha256":reference["source_sha256"],
            "bounds_epsg25833":bounds,"area_km2":4,"tiles":tiles,
            "building_count":None,"building_count_reason":"requires a fresh official catalog/source-only inventory",
            "stages":["one verified pilot","five distinct archetype pilots","250x250m block",
                      "2x2km four-tile pilot","expand proven tile batches"],
            "required_before_execution":reference["remaining_release_gates"],
            "inventory_command":"Use existing extract_city.py --audit-only with a pinned official catalog and requested bounds; no geometry build yet.",
            "batch_policy":{"initial_concurrency":2,"content_addressed_cache":True,
                            "per_building_retry":True,"tile_publish_atomic":True},
            "geometry_jobs_dispatched":0}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--asset-dir",type=Path,required=True)
    p.add_argument("--area",type=Path,required=True)
    a=p.parse_args()
    result=inspect(a.asset_dir)
    (a.asset_dir/"reference-quality.json").write_text(json.dumps(result,indent=2)+"\n")
    rollout=plan(result,a.area)
    (a.asset_dir/"scale-plan-2km.json").write_text(json.dumps(rollout,indent=2)+"\n")
    print(json.dumps({"source_quality_pass":result["source_quality_pass"],
                      "scale_authorized":False,"metrics":result["source_metrics"],"tiles":rollout["tiles"]}))
    if not result["source_quality_pass"]:
        raise SystemExit("Failed source gates: "+", ".join(k for k,v in result["source_checks"].items() if not v))


if __name__=="__main__":main()
