"""Blender importer for the georeferenced Berlin LoD2 tile manifest."""

import json
from pathlib import Path
import re

import bpy
from bpy.props import StringProperty
from bpy_extras.io_utils import ImportHelper


bl_info = {
    "name": "Berlin LoD2 Buildings",
    "blender": (4, 3, 0),
    "version": (1, 0, 0),
    "location": "File > Import > Berlin LoD2 Buildings",
    "category": "Import-Export",
}

ORIGIN_FIELDS = ("horizontal_crs", "origin_easting", "origin_northing")
TILE_NAME = re.compile(r"LoD2_\d{3}_\d{4}")


def search_places(operator, _context, query):
    term = query.strip().casefold()
    options = ["Hackescher Markt", "Berlin"]
    if operator.filepath and len(term) >= 3:
        try:
            manifest = json.loads(Path(operator.filepath).read_text(encoding="utf-8"))
            options.extend(tile["id"] for tile in manifest["tiles"] if tile["file"])
        except (OSError, ValueError, KeyError):
            pass
    return [name for name in options if term in name.casefold()]


def load_tiles(manifest_path, place):
    manifest_path = Path(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") != "berlin-lod2-glb-v1" or manifest.get("crs") != "EPSG:25833":
        raise ValueError("Choose a Berlin LoD2 manifest")
    names = {name.casefold(): name for name in manifest["places"]}
    term = place.strip().casefold()
    place_name = names.get(term)
    if place_name == "Berlin" and (
        manifest["place"] != "Berlin" or manifest["errors"]
        or len(manifest["tiles"]) != manifest["expectedTiles"]
    ):
        raise ValueError("Choose a complete full-city package for Berlin")
    selection = manifest["tiles"]
    if place_name is None:
        selection = [tile for tile in selection if tile["id"].casefold() == term]
        if not selection:
            raise ValueError("Choose Berlin, Hackescher Markt or a tile ID")
        west, south, east, north = selection[0]["bounds"]
    else:
        west, south, east, north = manifest["places"][place_name]
    tiles = []
    for tile in selection:
        left, bottom, right, top = tile["bounds"]
        if place_name != "Berlin" and (left >= east or right <= west or bottom >= north or top <= south):
            continue
        file_name = tile["file"]
        if file_name is None:
            continue
        if not TILE_NAME.fullmatch(tile["id"]) or file_name != tile["id"] + ".glb":
            raise ValueError("Invalid LoD2 tile filename")
        path = manifest_path.parent / file_name
        if not path.is_file():
            raise FileNotFoundError(path)
        tiles.append((tile["id"], path, tile["origin"]))
    if not tiles:
        raise ValueError(f"No building tiles for {place} in this manifest")
    return tiles, ((west + east) / 2, (south + north) / 2)


def import_tiles(scene, manifest_path, place):
    tiles, place_origin = load_tiles(manifest_path, place)
    previous_origin = {key: scene[key] for key in ORIGIN_FIELDS if key in scene}
    old_objects = set(scene.objects)
    seen = {obj.get("berlin_lod2_tile") for obj in old_objects}
    if previous_origin and (len(previous_origin) != 3 or previous_origin["horizontal_crs"] != "EPSG:25833"):
        raise ValueError("The scene origin must use EPSG:25833")
    origin_e, origin_n = place_origin
    if previous_origin:
        origin_e = previous_origin["origin_easting"]
        origin_n = previous_origin["origin_northing"]
    collection = bpy.data.collections.new(f"LoD2 · {place}")
    scene.collection.children.link(collection)
    imported_count = 0
    try:
        for tile_id, path, (e, n) in tiles:
            if tile_id in seen:
                continue
            before_tile = set(scene.objects)
            status = bpy.ops.import_scene.gltf(filepath=str(path))
            if "FINISHED" not in status:
                raise ValueError(f"Unable to import {path.name}")
            for obj in set(scene.objects) - before_tile:
                obj.name = tile_id
                obj.location.x += e - origin_e
                obj.location.y += n - origin_n
                obj["berlin_lod2_tile"] = tile_id
                for existing in list(obj.users_collection):
                    existing.objects.unlink(obj)
                collection.objects.link(obj)
            imported_count += 1
    except (OSError, RuntimeError, ValueError):
        for obj in set(scene.objects) - old_objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        for key in ORIGIN_FIELDS:
            if key in previous_origin:
                scene[key] = previous_origin[key]
            elif key in scene:
                del scene[key]
        bpy.data.collections.remove(collection)
        raise
    if not imported_count:
        bpy.data.collections.remove(collection)
    scene["horizontal_crs"] = "EPSG:25833"
    scene["origin_easting"] = origin_e
    scene["origin_northing"] = origin_n
    scene.unit_settings.system = "METRIC"
    return imported_count


class IMPORT_SCENE_OT_berlin_lod2(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.berlin_lod2"
    bl_label = "Berlin LoD2 Buildings"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".json"
    filter_glob: StringProperty(default="manifest.json", options={"HIDDEN"})
    place: StringProperty(
        name="Ort", default="Hackescher Markt", search=search_places,
        description="Berlin, Hackescher Markt oder Kachel-ID",
    )

    def draw(self, _context):
        self.layout.prop(self, "place")

    def execute(self, context):
        try:
            count = import_tiles(context.scene, self.filepath, self.place)
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        self.report({"INFO"}, f"{count} LoD2-Kacheln geladen")
        return {"FINISHED"}


def import_menu(self, _context):
    self.layout.operator(IMPORT_SCENE_OT_berlin_lod2.bl_idname, text="Berlin LoD2 Buildings")


def register():
    bpy.utils.register_class(IMPORT_SCENE_OT_berlin_lod2)
    bpy.types.TOPBAR_MT_file_import.append(import_menu)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(import_menu)
    bpy.utils.unregister_class(IMPORT_SCENE_OT_berlin_lod2)


if __name__ == "__main__":
    register()
