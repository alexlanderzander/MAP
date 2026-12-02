"""Project Berlin TrueDOP onto landmark roofs and provide the PAA dependencies."""

import hashlib
from pathlib import Path
import re
import shutil
import subprocess

import bpy

from pilot_materials import PREFIX


def roof_material(out, directory, source, converter):
    name = source["file"]
    if not re.fullmatch(r"berlin_[a-z0-9_]+_photo_co\.png", name):
        raise ValueError(f"Unexpected roof atlas name: {name}")
    tag = "Berlin TrueDOP · " + Path(name).stem
    material = bpy.data.materials.get(tag)
    if material:
        return material

    original = directory / name
    with original.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != source["sha256"]:
            raise ValueError(f"Roof photography checksum differs: {original}")
    copied = out / "texture_sources" / name
    shutil.copyfile(original, copied)
    paa = out / "models" / copied.with_suffix(".paa").name
    subprocess.run([str(converter), "img2paa", "-t", "dxt1", str(copied), str(paa)], check=True)
    material = bpy.data.materials.new(tag)
    material.a3ob_properties_material.texture_type = "CUSTOM"
    material.a3ob_properties_material.color_raw = PREFIX + paa.name
    material.use_nodes = True
    shader = material.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Roughness"].default_value = 0.86
    texture = material.node_tree.nodes.new("ShaderNodeTexImage")
    texture.extension = "EXTEND"
    texture.image = bpy.data.images.load(str(copied))
    if texture.image.size[0] != texture.image.size[1] or texture.image.size[0] not in (256, 512, 1024):
        raise ValueError(f"Roof atlas has an unsupported size: {copied}")
    texture.image.pack()
    texture.image.filepath = "//texture_sources/" + name
    material.node_tree.links.new(texture.outputs["Color"], shader.inputs["Base Color"])
    return material


def apply_roof_atlas(obj, model, out, converter, directory):
    mesh = obj.data
    source = model.get("roofAtlas")
    if source:
        offset = 0
        faces = []
        for surface in model["visualSurfaces"]:
            end = offset + len(surface["faces"])
            if surface["color"][0] == 0.38:
                # The aerial camera does not capture vertical faces. Keep the
                # generated material where a steeple or roof edge is too steep.
                faces.extend(f for f in mesh.polygons[offset:end] if abs(f.normal.z) >= 0.35)
            offset = end
        if faces:
            material = roof_material(out, directory, source, converter)
            slot = len(mesh.materials)
            mesh.materials.append(material)
            east, north, _ = model["originUtm"]
            west, south, right, top = source["bounds"]
            uv = mesh.uv_layers.active.data
            for face in faces:
                face.material_index = slot
                for index, vertex in zip(face.loop_indices, face.vertices):
                    x, y, _ = mesh.vertices[vertex].co
                    u, v = (east + x - west) / (right - west), (north + y - south) / (top - south)
                    if not (0 <= u <= 1 and 0 <= v <= 1):
                        raise ValueError(f"Roof lies outside the aerial atlas: {model['name']}")
                    uv[index].uv = (u, v)
    return sorted({mesh.materials[face.material_index].a3ob_properties_material.color_raw for face in mesh.polygons})
