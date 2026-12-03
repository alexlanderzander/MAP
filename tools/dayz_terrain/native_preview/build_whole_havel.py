"""Save a navigable low-poly Berlin overview from the authenticated native world."""

import argparse
from collections import Counter
import hashlib
import json
from math import pi, sqrt
from pathlib import Path
import sys

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector
import numpy as np


NAMES = {
    'verified': '01 · Signierte Gebäudestandorte · vereinfachte Modelle',
    'buildings': '02 · DayZ-Gebäude · Platzhalter',
    'leafy': '03 · Laubbäume · Platzhalter',
    'conifers': '04 · Nadelbäume · Platzhalter',
    'special': '05 · Sehenswürdigkeiten · Standortmarker',
    'bridges': '06 · Brücken · Standortmarker',
    'roads': '07 · Native Straßenkörper · Standortmarker',
    'water': '08 · Wasserobjekt des Prüfbaus · Standortmarker',
}
HIDDEN_ON_OPEN = {'buildings', 'leafy', 'conifers', 'roads', 'water'}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def hash_file(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def material(name, color):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1.)
    mat.use_nodes = True
    principled = mat.node_tree.nodes.get('Principled BSDF')
    principled.inputs['Base Color'].default_value = (*color, 1.)
    principled.inputs['Roughness'].default_value = .88
    return mat


def collection(scene, name, overlay=False):
    coll = bpy.data.collections.new(name)
    scene.collection.children.link(coll)
    coll.hide_render = overlay
    return coll


def ground(scene, axis, heights, image_path):
    n = len(axis)
    x, y = np.meshgrid(axis, axis)
    coords = np.column_stack((x.ravel(), y.ravel(), heights.ravel()))
    anchor = np.arange(n*n, dtype=np.int32).reshape(n,n)[:-1,:-1].ravel()
    faces = np.vstack((np.column_stack((anchor, anchor+1, anchor+n)),
                       np.column_stack((anchor+1, anchor+n+1, anchor+n))))
    mesh = bpy.data.meshes.new('BerlinFull · 96 m Übersichtsraster')
    mesh.from_pydata(coords.tolist(), [], faces.tolist())
    mesh.update()
    uv = mesh.uv_layers.new(name='EPSG:25833 · 49,152 km')
    loops = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get('vertex_index', loops)
    uv.data.foreach_set('uv', np.ascontiguousarray((coords[loops,:2] + 24576.) / 49152., dtype=np.float32).ravel())
    soil = material('Landbedeckung · Berlin und Brandenburg', (.63, .49, .30))
    image = bpy.data.images.load(str(image_path), check_existing=False)
    image.name = 'Berlin · Landbedeckung, warme Farbpalette · 2048 px'
    image.pack()
    texture = soil.node_tree.nodes.new('ShaderNodeTexImage')
    texture.image = image
    soil.node_tree.nodes.active = texture
    soil.node_tree.links.new(texture.outputs['Color'], soil.node_tree.nodes.get('Principled BSDF').inputs['Base Color'])
    mesh.materials.append(soil)
    obj = bpy.data.objects.new('Berliner Gelände aus der aktuellen WRP', mesh)
    collection(scene, '00 · Gelände und Landbedeckung').objects.link(obj)
    return obj, image


def add_cube(nodes, links, mat, size, offset):
    cube = nodes.new('GeometryNodeMeshCube')
    cube.inputs['Size'].default_value = size
    cube.inputs['Vertices X'].default_value = 2
    cube.inputs['Vertices Y'].default_value = 2
    cube.inputs['Vertices Z'].default_value = 2
    tx = nodes.new('GeometryNodeTransform')
    tx.inputs['Translation'].default_value = offset
    links.new(cube.outputs['Mesh'], tx.inputs['Geometry'])
    skin = nodes.new('GeometryNodeSetMaterial')
    skin.inputs['Material'].default_value = mat
    links.new(tx.outputs['Geometry'], skin.inputs['Geometry'])
    return skin.outputs['Geometry']


def add_cone(nodes, links, mat, sides, radius, depth, offset, rotate=0.):
    cone = nodes.new('GeometryNodeMeshCone')
    cone.inputs['Vertices'].default_value = sides
    cone.inputs['Radius Top'].default_value = 0.
    cone.inputs['Radius Bottom'].default_value = radius
    cone.inputs['Depth'].default_value = depth
    tx = nodes.new('GeometryNodeTransform')
    tx.inputs['Translation'].default_value = offset
    tx.inputs['Rotation'].default_value = (0., 0., rotate)
    links.new(cone.outputs['Mesh'], tx.inputs['Geometry'])
    skin = nodes.new('GeometryNodeSetMaterial')
    skin.inputs['Material'].default_value = mat
    links.new(tx.outputs['Geometry'], skin.inputs['Geometry'])
    return skin.outputs['Geometry']


def instanced_style(name, mats):
    group = bpy.data.node_groups.new('Havel-25 · maßstäbliche Instanzen · ' + name, 'GeometryNodeTree')
    for direction in ('INPUT', 'OUTPUT'):
        group.interface.new_socket(name='Geometry', in_out=direction, socket_type='NodeSocketGeometry')
    nodes, links = group.nodes, group.links
    source = nodes.new('NodeGroupInput')
    output = nodes.new('NodeGroupOutput')
    instance = nodes.new('GeometryNodeInstanceOnPoints')
    links.new(source.outputs['Geometry'], instance.inputs['Points'])
    links.new(instance.outputs['Instances'], output.inputs['Geometry'])
    scale = nodes.new('GeometryNodeInputNamedAttribute')
    scale.data_type = 'FLOAT_VECTOR'
    scale.inputs['Name'].default_value = 'proxy_scale'
    links.new(scale.outputs['Attribute'], instance.inputs['Scale'])
    heading = nodes.new('GeometryNodeInputNamedAttribute')
    heading.data_type = 'FLOAT'
    heading.inputs['Name'].default_value = 'yaw'
    xyz = nodes.new('ShaderNodeCombineXYZ')
    links.new(heading.outputs['Attribute'], xyz.inputs['Z'])
    rotate = nodes.new('FunctionNodeEulerToRotation')
    links.new(xyz.outputs['Vector'], rotate.inputs['Euler'])
    links.new(rotate.outputs['Rotation'], instance.inputs['Rotation'])
    if name in ('verified', 'buildings'):
        base = add_cube(nodes, links, mats[name], (1., 1., .74), (0., 0., -.13))
        roof = add_cone(nodes, links, mats[f'{name}_roof'], 4, sqrt(.5), .26, (0., 0., .37), pi/4)
    elif name in ('leafy', 'conifers'):
        base = add_cube(nodes, links, mats['trunk'], (.16, .16, .36), (0., 0., -.32))
        roof = add_cone(nodes, links, mats[name], 5, .5, .77, (0., 0., .115))
    else:
        links.new(add_cube(nodes, links, mats[name], (1., 1., 1.), (0., 0., 0.)), instance.inputs['Instance'])
        return group
    joined = nodes.new('GeometryNodeJoinGeometry')
    links.new(base, joined.inputs['Geometry'])
    links.new(roof, joined.inputs['Geometry'])
    links.new(joined.outputs['Geometry'], instance.inputs['Instance'])
    return group


def placements(scene, name, rows, ids, mats):
    mesh = bpy.data.meshes.new(NAMES[name])
    mesh.vertices.add(len(rows))
    mesh.vertices.foreach_set('co', np.ascontiguousarray(rows[:,:3]).ravel())
    mesh.attributes.new('proxy_scale', 'FLOAT_VECTOR', 'POINT').data.foreach_set(
        'vector', np.ascontiguousarray(rows[:,3:6]).ravel())
    mesh.attributes.new('yaw', 'FLOAT', 'POINT').data.foreach_set('value', np.ascontiguousarray(rows[:,6]))
    mesh.attributes.new('DayZXYZ', 'FLOAT_VECTOR', 'POINT').data.foreach_set(
        'vector', np.ascontiguousarray(rows[:,7:10]).ravel())
    mesh.attributes.new('WRP_ID', 'INT', 'POINT').data.foreach_set('value', ids)
    mesh.update()
    obj = bpy.data.objects.new(NAMES[name], mesh)
    coll = collection(scene, NAMES[name], name in HIDDEN_ON_OPEN)
    coll.hide_viewport = name in HIDDEN_ON_OPEN
    coll.objects.link(obj)
    obj.modifiers.new('Originale Low-Poly-Silhouetten pro Standort', 'NODES').node_group = instanced_style(name, mats)
    obj['represented_wrp_objects'] = len(rows)
    obj['location_source'] = 'Native WRP transform. Exact source field is DayZXYZ.'
    obj['model_geometry'] = ('Approximation using signed ODOL envelope dimensions' if name == 'verified'
                             else 'Schematic marker with approximate dimensions')
    return obj


def curves(coll, name, lines, shade, radius):
    data = bpy.data.curves.new(name, 'CURVE')
    data.dimensions = '3D'
    data.bevel_depth = radius
    data.bevel_resolution = 0
    data.materials.append(shade)
    for coords, closed in lines:
        spline = data.splines.new('POLY')
        spline.points.add(len(coords)-1)
        spline.points.foreach_set('co', np.asarray([(*v, 1.) for v in coords], dtype=np.float32).ravel())
        spline.use_cyclic_u = closed
    obj = bpy.data.objects.new(name, data)
    coll.objects.link(obj)
    return obj


def guides(scene, facts, heights, materials):
    ox, on = 392576., 5820576.
    districts = collection(scene, '09 · Bezirksgrenzen und Ortsnamen', True)
    signed = collection(scene, '10 · Abdeckung der 25 signierten 1-km-Kacheln', True)

    def ground_level(x, y):
        i = min(max(int(round((x + 24576.) / 96.)),0),512)
        j = min(max(int(round((y + 24576.) / 96.)),0),512)
        return float(heights[j,i])

    def local(points, lift):
        return [(x - ox, y - on, ground_level(x - ox, y - on) + lift) for x,y in points]

    for district in facts['districts']:
        geo = district['shape']
        areas = geo['coordinates'] if geo['type']=='MultiPolygon' else [geo['coordinates']]
        lines = [(local(ring[:-1], 40.),True) for area in areas for ring in area]
        curves(districts, district['name']+' · amtliche Grenze', lines, materials['boundary'], 14.)
        tx, ty, tz = local([district['label']], 70.)[0]
        label = bpy.data.curves.new(district['name'], 'FONT')
        label.body = district['name']
        label.align_x = 'CENTER'
        label.size = 460.
        label.materials.append(materials['label'])
        obj = bpy.data.objects.new(district['name']+' · Bezirksname', label)
        districts.objects.link(obj)
        obj.location = (tx,ty,tz)
    for tile in facts['signedTiles']:
        _, e, n = tile.split('_')
        e, n = int(e)*1000, int(n)*1000
        sweep = list(range(0,1000,100))
        outline = [(e+x,n) for x in sweep] + [(e+1000,n+x) for x in sweep]
        outline += [(e+1000-x,n+1000) for x in sweep] + [(e,n+1000-x) for x in sweep]
        curves(signed, tile, [(local(outline, 55.),True)], materials['coverage'], 19.)
    context = collection(scene, '11 · Kartenrahmen, Ansichten und warmes Tageslicht')
    extent = [(368000,5796000),(417152,5796000),(417152,5845152),(368000,5845152)]
    curves(context, 'Kartenrahmen · 49 152 × 49 152 m', [(local(extent, 95.),True)], materials['frame'], 24.)
    return context


def camera(coll, name, focus, offset, width):
    data = bpy.data.cameras.new(name)
    obj = bpy.data.objects.new(name, data)
    coll.objects.link(obj)
    obj.location = Vector(focus) + Vector(offset)
    obj.rotation_euler = (Vector(focus) - obj.location).to_track_quat('-Z','Y').to_euler()
    data.type = 'ORTHO'
    data.ortho_scale = width
    data.clip_start, data.clip_end = 12., 220000.
    return obj


def setup_scene(scene, coll):
    main = camera(coll, 'Gesamtes Berlin · Übersicht', (0.,0.,60.), (-7000.,-28500.,70000.), 79000.)
    camera(coll, 'Zentrum · Potsdamer Platz', (-3320.,-2004.,45.), (-1800.,-3100.,4800.), 5400.)
    camera(coll, 'Südwesten · Wannsee', (-17826.,-11166.,40.), (-1600.,-3300.,6000.), 9850.)
    scene.camera = main
    scene.unit_settings.system = 'METRIC'
    scene.unit_settings.length_unit = 'METERS'
    scene.world = bpy.data.worlds.new('Warmes Berliner Tageslicht')
    scene.world.use_nodes = True
    sky = scene.world.node_tree.nodes.get('Background')
    sky.inputs['Color'].default_value = (.58,.72,.90,1.)
    sky.inputs['Strength'].default_value = .35
    light_data = bpy.data.lights.new('Nachmittagssonne', 'SUN')
    light_data.color = (1., .86, .65)
    light_data.energy = 2.1
    light_data.angle = .12
    light = bpy.data.objects.new('Warme Sonne · Südwesten', light_data)
    coll.objects.link(light)
    light.rotation_euler = (.51,-.47,-.37)
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 8
    scene.render.resolution_x = 1400
    scene.render.resolution_y = 1080
    scene.render.resolution_percentage = 100
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                view = area.spaces.active
                view.clip_start, view.clip_end = 12.,220000.
                view.region_3d.view_distance = 61500.
                view.region_3d.view_location = (0.,0.,60.)
                view.region_3d.view_rotation = main.rotation_euler.to_quaternion()
                view.region_3d.view_perspective = 'CAMERA'
                view.shading.type = 'SOLID'
                view.shading.color_type = 'TEXTURE'
                view.shading.background_type = 'WORLD'
                view.shading.show_cavity = False
                view.shading.show_shadows = True
                view.overlay.show_floor = False
                view.overlay.show_axis_x = view.overlay.show_axis_y = False
                view.overlay.show_extras = False


def save(args):
    sources = json.loads((args.input/'source-proof.json').read_text())
    require(hash_file(args.input/'scene-data.npz') == sources['sceneDataSha256'] and
            hash_file(args.input/'guide-data.json') == sources['guideDataSha256'] and
            hash_file(args.input/'land-cover.png') == sources['styledLandCoverSha256'], 'Prepared scene inputs changed')
    facts = json.loads((args.input/'guide-data.json').read_text())
    if args.blend.exists():
        raise FileExistsError(args.blend)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.name = 'Berlin-Gesamtkarte · Havel-25'
    palette = {
        'verified':(.65,.39,.23), 'verified_roof':(.56,.13,.06),
        'buildings':(.76,.55,.37), 'buildings_roof':(.59,.29,.12),
        'leafy':(.22,.37,.09), 'conifers':(.12,.23,.08), 'trunk':(.30,.16,.08),
        'special':(.73,.48,.21), 'bridges':(.61,.43,.24), 'roads':(.24,.25,.23), 'water':(.06,.32,.54),
        'boundary':(.22,.14,.08), 'label':(.23,.14,.08), 'frame':(.20,.17,.12), 'coverage':(.67,.26,.08),
    }
    mats = {key: material(key, color) for key,color in palette.items()}
    with np.load(args.input/'scene-data.npz',allow_pickle=False) as arrays:
        heights = arrays['terrain_height']
        axis = arrays['terrain_axis']
        terrain, image = ground(scene, axis, heights, args.input/'land-cover.png')
        placed = {name: placements(scene, name, arrays[name], arrays[name+'_id'], mats) for name in NAMES}
    guide = guides(scene, facts, heights, mats)
    setup_scene(scene, guide)
    scene['coord_system'] = 'EPSG:25833 · DHHN2016 · X east, Y north, Z up, metres'
    scene['geographic_center_easting'] = 392576
    scene['geographic_center_northing'] = 5820576
    scene['frame_west_south_east_north'] = sources['frameEpsg25833']
    scene['Havel25_WRP_SHA256'] = sources['nativeEditableWrpSha256']
    scene['Havel25_signed_tiles'] = len(sources['signedCityTiles'])
    scene['Havel25_actual_WRP_placements'] = sources['wrpObjects']
    scene['overview_resolution_in_metres'] = sources['previewTerrainCellM']
    notes = bpy.data.texts.new('Projektinfo · Berlin-Gesamtkarte')
    notes.write('''BERLIN · HAVEL-25

49,152 × 49,152 km · UTM-Zone 33N, EPSG:25833 · 1 m je Szeneinheit.
Das Textfeld DayZXYZ bewahrt je Instanz den originalen WRP-Mittelpunkt in der Reihenfolge Ost, Höhe, Nord.
Die IDs in WRP_ID stammen direkt aus der aktuellen editierbaren Karte.

Signierte Gebäudestandorte sind als warme Terrakotta-Silhouetten mit den Maßen der nativen Modellhülle dargestellt.
Helle Gebäude und Bäume bleiben als optionale Platzhalter an den echten Kartenstandorten gespeichert.
Bestandsgebäude, Bäume, Straßenkörper und das Wasser-Prüfobjekt sind beim Öffnen ausgeblendet.
Im Outliner können die Sammlungen über die Monitor-Spalte einzeln aktiviert werden.
Die Farblage zeigt das ursprüngliche OSM-Landbedeckungsraster in einer eigenen warmen Palette.
Blaue Farbe markiert Flächen im Raster. Spielphysik und Streckentauglichkeit brauchen einen DayZ-Test.
Die Übersicht verwendet jedes achte native Geländesample. Ganz außen ist das letzte Sample bis zum Kartenrahmen verlängert.
Die Bezirke sind als amtliche Grenzen eingetragen. Die dunkelorangen Quadrate markieren die 25 signierten Gebäudekacheln.

Outliner: Ansichten für Gesamtberlin, Potsdamer Platz und Wannsee.
''')
    notes.write('\n'+sources['landCoverAttribution']+'\n'+sources['terrainAttribution']+'\n')
    require(terrain.data.vertices[0].co[:2] == (-24576., -24576.) and
            terrain.data.vertices[-1].co[:2] == (24576., 24576.) and bool(image.packed_file),
            'Scene lost its full frame or packed surface')
    counts = {name: len(obj.data.vertices) for name,obj in placed.items()}
    require(counts == sources['placementsByLayer'] and sum(counts.values()) == 300368, 'Scene lost native placement records')
    dg = bpy.context.evaluated_depsgraph_get()
    camera_view = scene.camera.evaluated_get(dg)
    corners = [world_to_camera_view(scene, camera_view, Vector((x,y,0.)))
               for x in (-24576.,24576.) for y in (-24576.,24576.)]
    require(all(0. <= p.x <= 1. and 0. <= p.y <= 1. and p.z > 0. for p in corners),
            f'The opening camera crops the full native frame: {[tuple(p) for p in corners]}')
    # Count model instances by owning object to exclude repeated glyphs from the map labels.
    expected_visible = {placed[name].name: counts[name] for name in NAMES if name not in HIDDEN_ON_OPEN}
    observed = Counter(entry.parent.original.name for entry in dg.object_instances
                       if entry.is_instance and entry.parent and entry.parent.original.name in expected_visible)
    require(observed == expected_visible, f'Visible proxy instances differ from the input: {observed}')
    instances = sum(observed.values())
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(args.blend), compress=True)
    bpy.ops.wm.open_mainfile(filepath=str(args.blend), load_ui=True)
    reopened = bpy.context.scene
    require(reopened['Havel25_WRP_SHA256'] == sources['nativeEditableWrpSha256'] and
            reopened.camera.name == 'Gesamtes Berlin · Übersicht' and
            bpy.data.images.get('Berlin · Landbedeckung, warme Farbpalette · 2048 px').packed_file,
            'Saved Blender scene fails the full-frame reopen check')
    require(all(bpy.data.collections[label].hide_viewport == (name in HIDDEN_ON_OPEN)
                for name, label in NAMES.items()), 'Saved scene changed opening layer visibility')
    report = {
        **sources, 'format': 'berlin-havel25-whole-blender-verified-1', 'blenderVersion': bpy.app.version_string,
        'blendFile': args.blend.name, 'blendSha256': hash_file(args.blend),
        'exactVerifiedVisibleInstances': instances, 'standalonePackedSurface': True,
        'hiddenOnOpen': [name for name in NAMES if name in HIDDEN_ON_OPEN],
        'fullFrameInsideOpeningCamera': True, 'reopenedInBlender': True, 'nativeGameRun': False,
    }
    args.blend.with_suffix('.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n')
    print(f'Verified {instances} visible instances, {sum(counts.values())} native records: {args.blend}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--blend', type=lambda path: Path(path).resolve(), required=True)
    save(parser.parse_args(sys.argv[sys.argv.index('--')+1:]))


if __name__ == '__main__':
    main()
