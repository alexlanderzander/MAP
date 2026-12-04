#!/usr/bin/env python3
"""Apply the audited western roadbed vertices to a separate editable WRP."""

import argparse
from hashlib import sha256
from mmap import ACCESS_READ, mmap
from pathlib import Path
from struct import pack
import subprocess
import sys
from tempfile import TemporaryDirectory

from shapely import union_all
from shapely.geometry import MultiPoint, Point

from plan_heerstrasse_west_roadbed import FRAME, support_footprint
from package_catalog import read_json, require_new, write_json
from verify_city_wrp import digest, objects, prefix_end, require

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_roads"))
from screen_city_building_cohort import conservative_box, near_window


LANDING = "riffy/berlinfull/models/bridge/berlin_stoessenseebruecke_deck_west_raised_landing.p3d"
BIRCH = "dz/plants/tree/t_betulapendula_2f.p3d"


def audit_birch(lods, dimensions, pose, changed):
    sha = digest(Path(lods["sourceFile"]))
    require(dimensions["sha256"] == sha == digest(Path(dimensions["verifiedNativeFile"])),
            "The original native tree differs from the decoded collision mesh")
    anchor = Point(FRAME[0]+pose[9], FRAME[1]+pose[11])
    require(anchor.distance(changed) > 2.5, "The terrain correction reaches the native birch root anchor")
    checked = []
    for mode, center in (("as_read", (0.,0.,0.)), ("minus_header_centre", lods["centerXYZ"])):
        for mesh in lods["collisionMeshes"]:
            vertices = []
            for point in mesh["vertices"]:
                local = [point[j]-center[j] for j in range(3)]
                world = [pose[9+i]+sum(local[j]*pose[i+3*j] for j in range(3)) for i in range(3)]
                vertices.append((world[0]+FRAME[0],world[2]+FRAME[1]))
            contacts = sum(MultiPoint([vertices[index] for index in face]).convex_hull.intersects(changed)
                           for face in mesh["faces"])
            require(not contacts, f"{mesh['lod']} of the protected birch reaches changed terrain")
            checked.append({"lod": mesh["lod"], "convention": mode, "faces": len(mesh["faces"])})
    require({row["lod"] for row in checked} == {"Geometry", "View Geometry", "Fire Geometry"},
            "The protected stock tree is missing a native collision layer")
    return {"conservativeBoundsOnly": True, "anchorDistanceM": anchor.distance(changed),
            "compiledStockModelSha256": sha, "nativeLodsChecked": checked}


def scene(wrp, world, atlas, tree_lods, changed):
    require(atlas["editableWrpSha256"] == world["editableWrpSha256"], "Model bounds describe another world")
    models = atlas["models"]
    dims = {name: tuple(map(tuple,row["bounds"])) for name,row in models.items()}
    tree = next(row for row in tree_lods if row["model"] == Path(BIRCH).name)
    window = changed.bounds
    contacts = []
    with wrp.open("rb") as stream, mmap(stream.fileno(),0,access=ACCESS_READ) as data:
        for count, (ident,name,pose,raw) in enumerate(objects(data,prefix_end(data)), start=1):
            bounds = dims[name]
            if not near_window(bounds,pose,window):
                continue
            hull, _, _ = conservative_box(bounds,pose)
            if not hull.intersects(changed):
                continue
            item = {"worldId": ident, "model": name, "recordSha256": sha256(raw).hexdigest(),
                    "conservativeChangedAreaM2": hull.intersection(changed).area}
            if name == LANDING and ident == 33860092:
                # All edits lower the support bed. The already-authored rigid
                # roadway and its fixed transform remain above the terrain.
                item["inheritedRigidDeckRecordPreserved"] = True
            elif name == BIRCH and ident == 33738496:
                item.update(audit_birch(tree,models[name],pose,changed))
            else:
                raise ValueError(f"Existing model {name} has a potentially affected terrain support at record {ident}")
            contacts.append(item)
    require(count == world["editableObjectCount"] and len(contacts) == 2,
            "The exact terrain edit did not see the reviewed inherited model inventory")
    return contacts


def write_exact_wrp(source, target, edits):
    subprocess.run(("cp","--reflink=auto","--",source,target),check=True)
    changes = {24 + 4*(row["row"]*4096 + row["column"]): (pack("<f",row["beforeM"]),pack("<f",row["candidateM"]))
               for row in edits}
    require(len(changes) == len(edits) and all(0 <= row["row"] < 4096 and 0 <= row["column"] < 4096
                                              and 0 < row["beforeM"]-row["candidateM"] <= .80 for row in edits),
            "The solver receipt attempts to change an invalid or non-lowering WRP vertex")
    with target.open("r+b") as output:
        for offset, (prior,next_value) in sorted(changes.items()):
            output.seek(offset)
            require(output.read(4) == prior,"The inherited raw ground value changed")
            output.seek(offset)
            output.write(next_value)
    with (source.open("rb") as old, target.open("rb") as new,
          mmap(old.fileno(),0,access=ACCESS_READ) as left, mmap(new.fileno(),0,access=ACCESS_READ) as right,
          memoryview(left) as before, memoryview(right) as after):
        require(len(left) == len(right), "The roadbed edit changed the WRP structure")
        prev = 0
        for offset, (_, next_value) in sorted(changes.items()):
            require(before[prev:offset] == after[prev:offset] and right[offset:offset+4] == next_value,
                    "The editable map changed outside its measured height fields")
            prev = offset+4
        require(before[prev:] == after[prev:], "Existing terrain materials or the object table changed")


def stage(args):
    require_new(args.output)
    wrp, world_path = args.world/"berlinfull.wrp", args.world/"proof.json"
    world, study, atlas, tree_lods = map(read_json,(world_path,args.study,args.atlas,args.tree_lods))
    require(study["format"] == "riffy-berlin-heerstrasse-west-roadbed-study-1"
            and study["editableWorldChanged"] is False
            and study["editableWrpSha256"] == world["editableWrpSha256"] == digest(wrp)
            and study["worldProofSha256"] == digest(world_path)
            and study["smallestSolvedRoadClearanceM"] > .11
            and study["unchangedAbutmentAndWaterTerrain"] is True,
            "The solved approach differs from the bound native terrain")
    edits=study["nativeVertexEdits"]
    affected=union_all([support_footprint((row["column"],row["row"]),12.) for row in edits])
    require(abs(affected.area-study["affectedTerrainAreaM2"]) < .001, "The candidate covers a different terrain area")
    contacts=scene(wrp,world,atlas,tree_lods,affected)
    with TemporaryDirectory(prefix="heerstrasse-west-roadbed-",dir=args.output.parent) as temp:
        target=Path(temp)/"world"
        target.mkdir()
        source=target/"berlinfull.wrp"
        write_exact_wrp(wrp,source,edits)
        write_json(target/"proof.json",{"format":"riffy-berlin-heerstrasse-west-roadbed-editable-1",
                                        "parentEditableWrpSha256":world["editableWrpSha256"],
                                        "parentEditableWorldProofSha256":digest(world_path),
                                        "editableWrpSha256":digest(source),"terrainStudySha256":digest(args.study),
                                        "nativeBoundsLedgerSha256":digest(args.atlas),"stockLodReceiptSha256":digest(args.tree_lods),
                                        "retainedWorldRecordsMaterialAndOtherNativeBytesExact":True,
                                        "retainedObjectCount":world["editableObjectCount"],"changedNativeVertices":len(edits),
                                        "allConservativeNativeContactsReviewed":contacts,
                                        "newDriveableRoadPavementAdded":False,"nativePhysicsVerified":False,"releaseApproval":False})
        require_new(args.output)
        target.rename(args.output)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("world","study","atlas","tree-lods","output"):
        parser.add_argument("--"+name,type=Path,required=True)
    try:
        stage(parser.parse_args())
    except (OSError,KeyError,TypeError,ValueError,subprocess.SubprocessError) as error:
        parser.exit(2,f"Heerstraße west roadbed staging: {error}\n")


if __name__=="__main__":
    main()
