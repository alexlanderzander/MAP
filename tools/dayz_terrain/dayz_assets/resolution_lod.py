"""Generate a conservative secondary Resolution LOD for native DayZ models."""

import math
from collections import defaultdict

import bmesh
import bpy
from mathutils.bvhtree import BVHTree


FAR_RESOLUTION = 3
MIN_DETAIL_TRIANGLES = 128
MIN_TRIANGLES_SAVED = 24
MIN_REDUCTION = 0.20
MAX_BOUNDARY_ERROR = 0.02  # metres per removed boundary vertex
MAX_SURFACE_ERROR = 0.06  # metres, checked in both directions
MAX_UV_ERROR = 0.005
MAX_TEXTURE_ERROR_PIXELS = 3


def remove_collinear_boundary_vertices(mesh, uv_tolerances):
    uv_layers = list(mesh.loops.layers.uv.values())
    for vertex in mesh.verts[:]:
        if not vertex.is_valid or len(vertex.link_edges) != 2 or len(vertex.link_faces) != 1:
            continue
        loop = vertex.link_loops[0]
        if len(loop.face.verts) <= 3 or any(edge.seam or not edge.smooth for edge in vertex.link_edges):
            continue
        previous, following = loop.link_loop_prev, loop.link_loop_next
        start = previous.vert.co
        segment = following.vert.co - start
        if segment.length_squared < 1e-8:
            continue
        fraction = (vertex.co - start).dot(segment) / segment.length_squared
        if not 0 < fraction < 1:
            continue
        if (vertex.co - start - fraction * segment).length > MAX_BOUNDARY_ERROR:
            continue
        uv_tolerance = uv_tolerances[loop.face.material_index]
        if any((loop[layer].uv - previous[layer].uv.lerp(following[layer].uv, fraction)).length > uv_tolerance
               for layer in uv_layers):
            continue
        bmesh.ops.dissolve_verts(mesh, verts=[vertex], use_face_split=False, use_boundary_tear=False)


def surface_groups(mesh):
    points = [vertex.co.copy() for vertex in mesh.vertices]
    mesh.calc_loop_triangles()
    faces = defaultdict(list)
    for triangle in mesh.loop_triangles:
        faces[triangle.material_index].append(tuple(triangle.vertices))
    return points, faces


def preserves_surfaces(source, simplified):
    original_points, original_faces = surface_groups(source)
    reduced_points, reduced_faces = surface_groups(simplified)
    if original_faces.keys() != reduced_faces.keys():
        return False

    original_bounds = [(min(axis), max(axis)) for axis in zip(*original_points)]
    reduced_bounds = [(min(axis), max(axis)) for axis in zip(*reduced_points)]
    if original_bounds != reduced_bounds:
        return False

    for source_points, source_faces, target_points, target_faces in (
        (original_points, original_faces, reduced_points, reduced_faces),
        (reduced_points, reduced_faces, original_points, original_faces),
    ):
        for slot, faces in source_faces.items():
            target = BVHTree.FromPolygons(target_points, target_faces[slot], all_triangles=True)
            for i, j, k in faces:
                a, b, c = source_points[i], source_points[j], source_points[k]
                samples = (a, b, c, (a + b) / 2, (b + c) / 2, (c + a) / 2, (a + b + c) / 3)
                for sample in samples:
                    _, _, _, distance = target.find_nearest(sample, MAX_SURFACE_ERROR)
                    if distance is None:
                        return False
    return True


def create_far_visual(detailed, collection):
    source = detailed.data
    source.calc_loop_triangles()
    original_count = len(source.loop_triangles)
    if original_count < MIN_DETAIL_TRIANGLES:
        return None
    uv_tolerances = defaultdict(lambda: MAX_UV_ERROR)
    for slot, material in enumerate(source.materials):
        if not (material and material.node_tree):
            continue
        image_size = max((max(node.image.size) for node in material.node_tree.nodes
                          if node.type == "TEX_IMAGE" and node.image), default=0)
        if image_size:
            uv_tolerances[slot] = min(MAX_UV_ERROR, MAX_TEXTURE_ERROR_PIXELS / image_size)

    editable = bmesh.new()
    try:
        editable.from_mesh(source)
        editable.normal_update()
        # Merge almost coplanar faces within each material and texture chart.
        bmesh.ops.dissolve_limit(
            editable, angle_limit=math.radians(0.25), use_dissolve_boundaries=False,
            verts=[], edges=editable.edges[:], delimit={"NORMAL", "MATERIAL", "SEAM", "SHARP", "UV"},
        )
        remove_collinear_boundary_vertices(editable, uv_tolerances)
        bmesh.ops.triangulate(editable, faces=editable.faces[:])
        saved = original_count - len(editable.faces)
        if saved < max(MIN_TRIANGLES_SAVED, original_count * MIN_REDUCTION):
            return None

        reduced = source.copy()
        editable.to_mesh(reduced)
    finally:
        editable.free()

    reduced.update()
    if reduced.validate() or not preserves_surfaces(source, reduced):
        bpy.data.meshes.remove(reduced)
        return None

    far = bpy.data.objects.new(detailed.name + " Lower resolution", reduced)
    collection.objects.link(far)
    props = far.a3ob_properties_object
    props.is_a3_lod = True
    props.lod = detailed.a3ob_properties_object.lod
    props.resolution = FAR_RESOLUTION
    far.hide_render = True
    return far
