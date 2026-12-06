"""Temporary, untextured adjoining masses for a courtyard review render in Blender."""

from contextlib import contextmanager
import json
from pathlib import Path

import bpy


def front_cut(ring, origin, inward):
    """Cut the contextual mass at the viewing side of the courtyard front."""
    def distance(point):
        return (point[0] - origin[0])*inward[0] + (point[1] - origin[1])*inward[1] + 0.25

    result = []
    for a, b in zip(ring, ring[1:] + ring[:1]):
        sa, sb = distance(a), distance(b)
        if sa >= 0:
            result.append(a)
        if (sa >= 0) != (sb >= 0):
            t = sa/(sa-sb)
            result.append((a[0] + t*(b[0]-a[0]), a[1] + t*(b[1]-a[1])))
    return result


@contextmanager
def courtyard_context(survey, model):
    """Temporarily draw neighboring ground rings up to representative measured eave heights."""
    if not survey:
        yield
        return
    if isinstance(survey, (str, Path)):
        survey = json.loads(Path(survey).read_bytes())
    if survey["building_id"] != model["cityGmlId"] or survey["origin_utm"] != model["originUtm"]:
        raise ValueError("Review context belongs to a different building or frame")
    heights = {}
    for edge in survey.get("facade_edge_survey", []):
        if not edge["adjacent_roof_sample_range_m"]:
            continue
        for neighbor in edge["neighbor_ids"]:
            heights.setdefault(neighbor, []).extend(edge["adjacent_roof_sample_range_m"])

    created = []
    material = bpy.data.materials.new("Context only · untextured mass")
    material.diffuse_color = (.36, .37, .36, 1)
    entry = model["interior"]["entrance"]
    try:
        for neighbor in survey["neighbors"]:
            if neighbor["id"] not in heights or len(neighbor["rings"]) != 1:
                continue
            ring = front_cut(neighbor["rings"][0], entry["localXYZ"], entry["inwardXY"])
            if len(ring) < 3:
                continue
            signed_area = sum(a[0]*b[1] - b[0]*a[1] for a, b in zip(ring, ring[1:] + ring[:1]))
            if signed_area < 0:
                ring.reverse()
            z = sum(heights[neighbor["id"]]) / len(heights[neighbor["id"]])
            vertices = [(x,y,level) for level in (0.,z) for x,y in ring]
            count = len(ring)
            faces = [(i,(i+1)%count,(i+1)%count+count,i+count) for i in range(count)]
            faces.append(tuple(range(count, 2*count)))
            mesh = bpy.data.meshes.new("Context only · LoD2 mass")
            mesh.from_pydata(vertices, [], faces)
            mesh.update()
            obj = bpy.data.objects.new(neighbor["id"] + " · context", mesh)
            bpy.context.collection.objects.link(obj)
            mesh.materials.append(material)
            created.append((obj, mesh))
        yield
    finally:
        for obj, mesh in created:
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)
        bpy.data.materials.remove(material)
