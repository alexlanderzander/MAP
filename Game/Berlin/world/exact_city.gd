extends Node3D
## Streams Geoportal Berlin's untextured surveyed building shells in Mitte.

const DEFAULT_MANIFEST := "res://assets/exact_city/manifest.json"
const LOAD_DISTANCE := 1320.0
const RETAIN_DISTANCE := 1560.0
const UPDATE_STEP := 120.0
const SYNCHRONIZE_DISTANCE := 90.0
const REQUEST_LIMIT := 2
const TILE_HALF := 500.0

const SURFACE_SHADER := """
shader_type spatial;
render_mode specular_disabled;
uniform vec3 tint : source_color;
uniform bool facade = false;
varying vec3 world_position;

void vertex() {
	world_position = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}

void fragment() {
	vec3 normal = normalize(cross(dFdx(VERTEX), dFdy(VERTEX)));
	NORMAL = dot(normal, VIEW) < 0.0 ? -normal : normal;
	float tone = 0.91 + 0.085 * sin(world_position.x * 0.024 + world_position.z * 0.019);
	vec3 base = tint * tone;
	if (facade) {
		vec3 world_normal = (INV_VIEW_MATRIX * vec4(NORMAL, 0.0)).xyz;
		vec2 direction = normalize(vec2(-world_normal.z, world_normal.x) + vec2(0.00001));
		vec2 grid = vec2(dot(world_position.xz, direction) / 2.8, (world_position.y + 0.6) / 3.25);
		vec2 aa = clamp(fwidth(grid), vec2(0.002), vec2(0.24));
		vec2 opening = 1.0 - smoothstep(vec2(0.17, 0.23) - aa,
			vec2(0.17, 0.23) + aa, abs(fract(grid) - vec2(0.5)));
		float mask = opening.x * opening.y * (1.0 - smoothstep(0.04, 0.24, max(aa.x, aa.y)));
		base = mix(base, vec3(0.095, 0.12, 0.14), mask * 0.77);
	}
	ALBEDO = base;
	ROUGHNESS = 0.94;
}
"""

var _city: Node3D
var _tiles: Dictionary = {}
var _wanted: Array[String] = []
var _active: Dictionary = {}
var _loading: Dictionary = {}
var _failed: Dictionary = {}
var _last_cell := Vector2i.MAX
var _wall_material: ShaderMaterial
var _roof_material: ShaderMaterial
var _base_material: ShaderMaterial
var _closure_material: ShaderMaterial


func setup(city: Node3D, manifest_path: String = DEFAULT_MANIFEST) -> bool:
	if is_instance_valid(_city) or not city.has_method("set_tile_exact") \
			or not FileAccess.file_exists(manifest_path):
		return false
	var manifest: Variant = JSON.parse_string(FileAccess.get_file_as_string(manifest_path))
	if not manifest is Dictionary or manifest.get("format") != "berlin-godot-exact-buildings-1" \
			or int(manifest.get("tileSize", 0)) != 1000:
		return false
	var origin: Array = manifest.get("origin", [])
	if origin.size() != 2 or origin[0] != 391500 or origin[1] != 5820500:
		return false
	var catalog: Dictionary = {}
	for tile: Dictionary in manifest["tiles"]:
		var tile_id := String(tile["id"])
		var filename := String(tile["file"])
		if filename != tile_id + ".glb" or filename.get_file() != filename or catalog.has(tile_id):
			return false
		var center: Array = tile["center"]
		catalog[tile_id] = {"path": manifest_path.get_base_dir().path_join(filename),
			"center": Vector2(float(center[0]), float(center[1])), "buildings": int(tile["buildings"])}
	if catalog.is_empty() or catalog.size() > 9:
		return false
	_city = city
	_tiles = catalog
	var shader := Shader.new()
	shader.code = SURFACE_SHADER
	_wall_material = _material(shader, Color("bdb0a0"), true)
	_roof_material = _material(shader, Color("8a6357"), false)
	_base_material = _material(shader, Color("77736a"), false)
	_closure_material = _material(shader, Color("b0a698"), false)
	return true


func _material(shader: Shader, tone: Color, facade: bool) -> ShaderMaterial:
	var material := ShaderMaterial.new()
	material.shader = shader
	material.set_shader_parameter("tint", tone)
	material.set_shader_parameter("facade", facade)
	return material


func _apply_materials(instance: MeshInstance3D) -> void:
	for index in range(instance.mesh.get_surface_count()):
		var source := instance.mesh.surface_get_material(index)
		var name := source.resource_name.to_lower() if source != null else ""
		var material := _wall_material
		if "roof" in name:
			material = _roof_material
		elif "base" in name:
			material = _base_material
		elif "closure" in name:
			material = _closure_material
		instance.set_surface_override_material(index, material)


func update_at(world_position: Vector3) -> void:
	if not is_instance_valid(_city):
		return
	var at := Vector2(world_position.x, world_position.z)
	var cell := Vector2i((at / UPDATE_STEP).floor())
	if cell == _last_cell:
		return
	_last_cell = cell
	var nearby: Array[String] = []
	for tile_id: String in _tiles:
		var distance := _distance_for(tile_id, at)
		if distance <= LOAD_DISTANCE or (_active.has(tile_id) and distance <= RETAIN_DISTANCE):
			nearby.append(tile_id)
	nearby.sort_custom(func(a: String, b: String) -> bool: return _distance_for(a, at) < _distance_for(b, at))
	_wanted = nearby
	for tile_id: String in _active.keys():
		if tile_id not in _wanted:
			_release(tile_id)


func sync_at(world_position: Vector3) -> void:
	update_at(world_position)
	var at := Vector2(world_position.x, world_position.z)
	for tile_id in _wanted:
		if _distance_for(tile_id, at) > SYNCHRONIZE_DISTANCE:
			break
		if _active.has(tile_id) or _failed.has(tile_id):
			continue
		var path: String = _tiles[tile_id]["path"]
		var asset: Resource
		if _loading.has(tile_id):
			asset = ResourceLoader.load_threaded_get(path)
			_loading.erase(tile_id)
		elif ResourceLoader.exists(path, "PackedScene"):
			asset = ResourceLoader.load(path, "PackedScene")
		_mount(tile_id, asset)


func stats() -> Dictionary:
	var models := 0
	for tile_id: String in _active:
		models += int(_tiles[tile_id]["buildings"])
	return {"active_tiles": _active.size(), "exact_buildings": models,
		"tile_catalog": _tiles.size(), "loading_tiles": _loading.size(), "failed_tiles": _failed.size()}


func _distance_for(tile_id: String, at: Vector2) -> float:
	var center: Vector2 = _tiles[tile_id]["center"]
	var delta := (center - at).abs() - Vector2.ONE * TILE_HALF
	return Vector2(maxf(delta.x, 0), maxf(delta.y, 0)).length()


func _process(_delta: float) -> void:
	if not is_instance_valid(_city):
		return
	for tile_id: String in _loading.keys():
		var path: String = _tiles[tile_id]["path"]
		match ResourceLoader.load_threaded_get_status(path):
			ResourceLoader.THREAD_LOAD_LOADED:
				var asset := ResourceLoader.load_threaded_get(path)
				_loading.erase(tile_id)
				if tile_id in _wanted:
					_mount(tile_id, asset)
			ResourceLoader.THREAD_LOAD_FAILED, ResourceLoader.THREAD_LOAD_INVALID_RESOURCE:
				_loading.erase(tile_id)
				_mark_failed(tile_id)
	for tile_id in _wanted:
		if _loading.size() >= REQUEST_LIMIT:
			break
		if _active.has(tile_id) or _loading.has(tile_id) or _failed.has(tile_id):
			continue
		var path: String = _tiles[tile_id]["path"]
		if ResourceLoader.exists(path, "PackedScene") \
				and ResourceLoader.load_threaded_request(path, "PackedScene") == OK:
			_loading[tile_id] = true
		else:
			_mark_failed(tile_id)


func _mark_failed(tile_id: String) -> void:
	_failed[tile_id] = true
	push_warning("LoD2-Kachel nicht verfügbar, vereinfachte Gebäude bleiben sichtbar: " + tile_id)


func _mount(tile_id: String, asset: Resource) -> void:
	if not asset is PackedScene:
		_mark_failed(tile_id)
		return
	var node: Node = asset.instantiate()
	if not node is Node3D or (not node is MeshInstance3D and node.find_children("*", "MeshInstance3D", true, false).is_empty()):
		node.free()
		_mark_failed(tile_id)
		return
	if node is MeshInstance3D and node.mesh != null:
		_apply_materials(node)
	for instance: MeshInstance3D in node.find_children("*", "MeshInstance3D", true, false):
		if instance.mesh != null:
			_apply_materials(instance)
	var center: Vector2 = _tiles[tile_id]["center"]
	node.name = tile_id
	node.position = Vector3(center.x, 0, center.y)
	add_child(node)
	_active[tile_id] = node
	_city.set_tile_exact(tile_id, true)


func _release(tile_id: String) -> void:
	_city.set_tile_exact(tile_id, false)
	var node: Node3D = _active[tile_id]
	remove_child(node)
	node.queue_free()
	_active.erase(tile_id)


func _exit_tree() -> void:
	if is_instance_valid(_city) and _city.is_inside_tree():
		for tile_id: String in _active:
			_city.set_tile_exact(tile_id, false)
