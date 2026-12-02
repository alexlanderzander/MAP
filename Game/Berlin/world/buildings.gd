extends Node3D
## Berlin's surveyed building volumes stream from shared BLC1 tile archives.

const TILE_SIZE := 1000
const RECORD_BYTES := 14
const CELL_SIZE := 25
const RENDER_STEP := 180.0
const COLLISION_RADIUS := 105.0
# Farthest footprint edge from its source tile centre, including border-crossing records.
const MAX_SOURCE_EXTENT := 1350.0
const SHARD_LIMIT := 2 * 1024 * 1024
const SHARD_CACHE_LIMIT := 16 * 1024 * 1024

@export var near_radius := 1250.0
@export var far_radius := 5600.0
@export var tile_budget := 96
@export var instance_budget := 85000

var _tiles: Dictionary = {}
var _tile_centers: Dictionary = {}
var _shards: Dictionary = {}
var _resident: Dictionary = {}
var _exact_tiles: Dictionary = {}
var _cache: Dictionary = {}
var _collision_indexes: Dictionary = {}
var _active_shapes: Dictionary = {}
var _asset_directory := ""
var _height_sampler := Callable()
var _exclude_building := Callable()
var _box_mesh: BoxMesh
var _far_box_mesh: BoxMesh
var _body: StaticBody3D
var _render_cell := Vector2i.MAX
var _collision_cell := Vector2i.MAX
var _tasks: Array[Dictionary] = []
var _cache_bytes := 0
var _manifest_instances := 0
var _failures := 0

const FACADES := """
shader_type spatial;
render_mode cull_back, specular_disabled;
uniform bool details = true;
varying vec3 local_normal;
varying vec2 wall_position;
varying vec3 facade_tint;

void vertex() {
	local_normal = NORMAL;
	vec3 sizes = vec3(length(MODEL_MATRIX[0].xyz), length(MODEL_MATRIX[1].xyz), length(MODEL_MATRIX[2].xyz));
	float horizontal = abs(NORMAL.x) > 0.5 ? VERTEX.z * sizes.z : VERTEX.x * sizes.x;
	wall_position = vec2(horizontal, (VERTEX.y + 0.5) * sizes.y);
	float tone = fract(sin(dot(MODEL_MATRIX[3].xz, vec2(0.13, 0.71))) * 7187.31);
	facade_tint = mix(vec3(0.52, 0.48, 0.42), vec3(0.80, 0.73, 0.63), tone);
}

void fragment() {
	vec3 base = facade_tint;
	if (local_normal.y > 0.5) {
		base = mix(vec3(0.29, 0.25, 0.23), vec3(0.52, 0.32, 0.26), facade_tint.r);
	} else if (details) {
		vec2 pane = abs(fract(wall_position / vec2(2.6, 3.2)) - vec2(0.5));
		vec2 aa = clamp(fwidth(wall_position) * 0.3, vec2(0.003), vec2(0.24));
		vec2 openings = 1.0 - smoothstep(vec2(0.18, 0.24) - aa, vec2(0.18, 0.24) + aa, pane);
		float mask = openings.x * openings.y * (1.0 - smoothstep(0.06, 0.34, max(aa.x, aa.y)));
		base = mix(base, vec3(0.16, 0.18, 0.19), mask * 0.86);
	}
	ALBEDO = base;
	ROUGHNESS = 0.94;
}
"""


func setup(manifest_path: String, height_sampler: Callable = Callable(),
		exclude_building: Callable = Callable()) -> bool:
	if not _tiles.is_empty():
		return false
	var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(manifest_path))
	if not parsed is Dictionary or parsed.get("format") != "berlin-browser-city-1" \
			or int(parsed.get("tileSize", 0)) != TILE_SIZE:
		push_error("Berliner Gebäudekatalog konnte nicht geladen werden: " + manifest_path)
		return false
	var origin: Array = parsed.get("origin", [])
	if origin.size() != 2 or origin[0] != 391500 or origin[1] != 5820500:
		push_error("Berliner Gebäudekatalog konnte nicht geladen werden: " + manifest_path)
		return false
	var tiles: Dictionary = {}
	var box_count := 0
	for info: Dictionary in parsed["tiles"]:
		var center := Vector2i(int(info["x"]), int(info["z"]))
		if center in tiles or not parsed["shards"].has(info["shard"]):
			push_error("Berliner Gebäudekatalog enthält eine ungültige Kachel")
			return false
		tiles[center] = info
		_tile_centers[info["id"]] = center
		box_count += int(info["near"])
	if tiles.is_empty() or box_count <= 0:
		return false
	_tiles = tiles
	_shards = parsed["shards"]
	_manifest_instances = box_count
	_asset_directory = manifest_path.get_base_dir()
	_height_sampler = height_sampler
	_exclude_building = exclude_building
	var shader := Shader.new()
	shader.code = FACADES
	_box_mesh = _make_box(shader, true)
	_far_box_mesh = _make_box(shader, false)
	_body = StaticBody3D.new()
	_body.name = "BerlinBuildingCollision"
	_body.collision_mask = 0
	add_child(_body)
	return true


func _make_box(shader: Shader, details: bool) -> BoxMesh:
	var material := ShaderMaterial.new()
	material.shader = shader
	material.set_shader_parameter("details", details)
	var mesh := BoxMesh.new()
	mesh.size = Vector3.ONE
	mesh.material = material
	return mesh


func update_at(world_position: Vector3) -> void:
	if _body == null:
		return
	var at := Vector2(world_position.x, world_position.z)
	var render_cell := Vector2i((at / RENDER_STEP).floor())
	if render_cell != _render_cell:
		_render_cell = render_cell
		_plan_render(at)
	var collision_cell := Vector2i((at / CELL_SIZE).floor())
	if collision_cell != _collision_cell:
		_collision_cell = collision_cell
		_refresh_collision(collision_cell)


func sync_at(world_position: Vector3) -> bool:
	if _body == null:
		return false
	update_at(world_position)
	var initial_failures := _failures
	while not _tasks.is_empty() and float(_tasks[0]["distance"]) <= 620.0:
		_mount_next()
	return initial_failures == _failures and _failures == 0


func stats() -> Dictionary:
	var total := 0
	var near := 0
	for entry: Dictionary in _resident.values():
		if entry["node"].visible:
			total += int(entry["count"])
		near += int(entry["level"] == "near")
	return {"city_tiles": _tiles.size(), "city_buildings": _manifest_instances,
		"near_tiles": near, "far_tiles": _resident.size() - near,
		"visible_instances": total, "colliders": _active_shapes.size(),
		"cached_bytes": _cache_bytes, "pending_tiles": _tasks.size(), "failed_loads": _failures,
		"exact_tiles": _exact_tiles.size()}


func set_tile_exact(tile_id: String, enabled: bool) -> void:
	# Precise visuals replace the proxy mesh after streaming, while proxy shapes
	# still provide local physics and the hidden mesh remains available as fallback.
	if not _tile_centers.has(tile_id):
		return
	var center: Vector2i = _tile_centers[tile_id]
	if enabled:
		_exact_tiles[center] = true
	else:
		_exact_tiles.erase(center)
	if _resident.has(center):
		_resident[center]["node"].visible = not enabled


func blocked_at(x: float, z: float, radius: float = 0.45) -> bool:
	# This check is for candidate spawn points around the last synchronized position.
	for collision: CollisionShape3D in _active_shapes.values():
		var size: Vector3 = collision.shape.size
		var local := (Vector2(x, z) - Vector2(collision.position.x, collision.position.z)).rotated(collision.rotation.y).abs()
		var gap := local - Vector2(size.x, size.z) * 0.5
		if Vector2(maxf(gap.x, 0.0), maxf(gap.y, 0.0)).length_squared() <= radius * radius:
			return true
	return false


func _process(_delta: float) -> void:
	var start := Time.get_ticks_usec()
	for _index in range(2):
		if _tasks.is_empty():
			return
		_mount_next()
		if Time.get_ticks_usec() - start > 3500:
			return


func _plan_render(at: Vector2) -> void:
	var candidates: Array[Dictionary] = []
	for center: Vector2i in _tiles:
		var delta := (Vector2(center) - at).abs() - Vector2.ONE * (TILE_SIZE * 0.5)
		var distance := Vector2(maxf(delta.x, 0.0), maxf(delta.y, 0.0)).length()
		if distance <= far_radius:
			candidates.append({"center": center, "distance": distance})
	candidates.sort_custom(func(a: Dictionary, b: Dictionary) -> bool: return a["distance"] < b["distance"])
	var wanted: Dictionary = {}
	var remaining := instance_budget
	_tasks.clear()
	for task in candidates:
		var center: Vector2i = task["center"]
		var info: Dictionary = _tiles[center]
		var level := "near" if float(task["distance"]) <= near_radius else "far"
		var count := int(info[level])
		if count > remaining:
			level = "far"
			count = int(info[level])
		if count == 0 or count > remaining:
			continue
		wanted[center] = level
		remaining -= count
		if not _resident.has(center) or _resident[center]["level"] != level:
			_tasks.append({"center": center, "level": level, "distance": task["distance"]})
		if wanted.size() >= tile_budget:
			break
	for center: Vector2i in _resident.keys():
		if not wanted.has(center):
			_remove_tile(center)
		elif _resident[center]["level"] != wanted[center] and wanted[center] == "far":
			# Retire heavier geometry first so the instance cap also holds during reloads.
			_remove_tile(center)


func _remove_tile(center: Vector2i) -> void:
	var node: MultiMeshInstance3D = _resident[center]["node"]
	remove_child(node)
	node.queue_free()
	_resident.erase(center)


func _mount_next() -> void:
	var task: Dictionary = _tasks.pop_front()
	var center: Vector2i = task["center"]
	var level: String = task["level"]
	var chunk := _tile_data(center, level)
	if chunk.is_empty():
		return
	var records: PackedByteArray = chunk["bytes"]
	var range_info: Vector2i = chunk["range"]
	var transforms := PackedFloat32Array()
	transforms.resize(range_info.y * 12)
	var lower := INF
	var upper := -INF
	var min_x := INF
	var max_x := -INF
	var min_z := INF
	var max_z := -INF
	var rendered := 0
	for i in range(range_info.y):
		var offset := range_info.x + i * RECORD_BYTES
		var box := _read_box(records, offset)
		var x := float(center.x) + box[0]
		var z := float(center.y) + box[1]
		if level == "near" and _is_excluded(box, x, z):
			continue
		var base := _base_height(x, z, box[4])
		var cos_y := cos(box[6])
		var sin_y := sin(box[6])
		var cursor := rendered * 12
		transforms[cursor] = cos_y * box[2]
		transforms[cursor + 2] = -sin_y * box[3]
		transforms[cursor + 3] = box[0]
		transforms[cursor + 5] = box[5]
		transforms[cursor + 7] = base + box[5] * 0.5
		transforms[cursor + 8] = sin_y * box[2]
		transforms[cursor + 10] = cos_y * box[3]
		transforms[cursor + 11] = box[1]
		var x_radius := (absf(cos_y) * box[2] + absf(sin_y) * box[3]) * 0.5
		var z_radius := (absf(sin_y) * box[2] + absf(cos_y) * box[3]) * 0.5
		min_x = minf(min_x, box[0] - x_radius)
		max_x = maxf(max_x, box[0] + x_radius)
		min_z = minf(min_z, box[1] - z_radius)
		max_z = maxf(max_z, box[1] + z_radius)
		lower = minf(lower, base)
		upper = maxf(upper, base + box[5])
		rendered += 1
	if _resident.has(center):
		_remove_tile(center)
	if rendered == 0:
		return
	transforms.resize(rendered * 12)
	var instances := MultiMesh.new()
	instances.transform_format = MultiMesh.TRANSFORM_3D
	instances.mesh = _box_mesh if level == "near" else _far_box_mesh
	instances.instance_count = rendered
	instances.buffer = transforms
	instances.custom_aabb = AABB(Vector3(min_x, lower, min_z), Vector3(max_x-min_x, upper-lower, max_z-min_z))
	var node := MultiMeshInstance3D.new()
	node.name = String(_tiles[center]["id"])
	node.position = Vector3(center.x, 0, center.y)
	node.multimesh = instances
	node.visible = not _exact_tiles.has(center)
	if level == "far":
		node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	add_child(node)
	_resident[center] = {"node": node, "level": level, "count": rendered}


func _base_height(x: float, z: float, recorded_base: float) -> float:
	if _height_sampler.is_valid():
		return float(_height_sampler.call(x, z)) - 0.18
	return recorded_base - 0.05


func _read_box(data: PackedByteArray, offset: int) -> PackedFloat32Array:
	return PackedFloat32Array([
		data.decode_s16(offset) * 0.1, data.decode_s16(offset + 2) * 0.1,
		data.decode_s16(offset + 4) * 0.1, data.decode_s16(offset + 6) * 0.1,
		data.decode_s16(offset + 8) * 0.1, data.decode_s16(offset + 10) * 0.1,
		data.decode_s16(offset + 12) * PI / 32767.0,
	])


func _is_excluded(box: PackedFloat32Array, x: float, z: float) -> bool:
	return _exclude_building.is_valid() and bool(_exclude_building.call(x, z, box[2], box[3], box[6]))


func _tile_data(center: Vector2i, level: String) -> Dictionary:
	var tile: Dictionary = _tiles[center]
	var key := String(tile["shard"]) + "/" + level
	if not _cache.has(key):
		var filename := String(_shards[tile["shard"]][level]["file"])
		if filename.get_file() != filename:
			return {}
		var data := _decode_shard(_asset_directory.path_join(filename))
		if data.is_empty():
			return {}
		_cache[key] = data
		_cache_bytes += data["bytes"].size()
	var shard: Dictionary = _cache[key]
	shard["used"] = Time.get_ticks_usec()
	while _cache_bytes > SHARD_CACHE_LIMIT and _cache.size() > 1:
		var oldest: String = key
		for cached: String in _cache:
			if _cache[cached]["used"] < _cache[oldest]["used"]:
				oldest = cached
		if oldest == key:
			break
		_cache_bytes -= _cache[oldest]["bytes"].size()
		_cache.erase(oldest)
	if not shard["tiles"].has(center) or shard["tiles"][center].y != int(tile[level]):
		_failures += 1
		push_error("Ungültiger Eintrag für Berliner Gebäudekachel " + String(tile["id"]))
		return {}
	return {"bytes": shard["bytes"], "range": shard["tiles"][center]}


func _decode_shard(path: String) -> Dictionary:
	var packed := FileAccess.get_file_as_bytes(path)
	var bytes := packed.decompress_dynamic(SHARD_LIMIT, FileAccess.COMPRESSION_GZIP) if not packed.is_empty() else PackedByteArray()
	var ranges: Dictionary = {}
	var cursor := 6
	if bytes.size() >= cursor and bytes.slice(0, 4).get_string_from_ascii() == "BLC1":
		for _index in range(bytes.decode_u16(4)):
			if cursor + 8 > bytes.size():
				break
			var center := Vector2i(bytes.decode_s16(cursor), bytes.decode_s16(cursor + 2))
			var count := bytes.decode_u32(cursor + 4)
			cursor += 8
			if center in ranges or count * RECORD_BYTES > bytes.size() - cursor:
				break
			ranges[center] = Vector2i(cursor, count)
			cursor += count * RECORD_BYTES
		if cursor == bytes.size() and ranges.size() == bytes.decode_u16(4):
			return {"bytes": bytes, "tiles": ranges, "used": Time.get_ticks_usec()}
	_failures += 1
	push_error("Berliner Gebäude-Shard konnte nicht gelesen werden: " + path)
	return {}


func _index_tile(center: Vector2i, data: Dictionary) -> Dictionary:
	var cells: Dictionary = {}
	var records: PackedByteArray = data["bytes"]
	var info: Vector2i = data["range"]
	for i in range(info.y):
		var offset := info.x + i * RECORD_BYTES
		var box := _read_box(records, offset)
		var x := float(center.x) + box[0]
		var z := float(center.y) + box[1]
		if _is_excluded(box, x, z):
			continue
		var radius := Vector2(box[2], box[3]).length() * 0.5
		var west := floori((x - radius) / CELL_SIZE)
		var east := floori((x + radius) / CELL_SIZE)
		var north := floori((z - radius) / CELL_SIZE)
		var south := floori((z + radius) / CELL_SIZE)
		for col in range(west, east + 1):
			for row in range(north, south + 1):
				var cell := Vector2i(col, row)
				if not cells.has(cell):
					cells[cell] = PackedInt32Array()
				cells[cell].append(offset)
	return {"cells": cells, "bytes": records}


func _refresh_collision(cell: Vector2i) -> void:
	var around := (Vector2(cell) + Vector2.ONE * 0.5) * CELL_SIZE
	var radius := COLLISION_RADIUS + CELL_SIZE * 0.72
	var extent := radius + MAX_SOURCE_EXTENT
	var first := Vector2i(((around - Vector2.ONE * extent) / TILE_SIZE).ceil())
	var last := Vector2i(((around + Vector2.ONE * extent) / TILE_SIZE).floor())
	var next_tiles: Dictionary = {}
	var wanted: Dictionary = {}
	for tile_z in range(first.y, last.y + 1):
		for tile_x in range(first.x, last.x + 1):
			var center := Vector2i(tile_x, tile_z) * TILE_SIZE
			if not _tiles.has(center) or int(_tiles[center]["near"]) == 0:
				continue
			if not _collision_indexes.has(center):
				var data := _tile_data(center, "near")
				if data.is_empty():
					continue
				_collision_indexes[center] = _index_tile(center, data)
			var indexed: Dictionary = _collision_indexes[center]
			next_tiles[center] = true
			var cells: Dictionary = indexed["cells"]
			var records: PackedByteArray = indexed["bytes"]
			var visited: Dictionary = {}
			var region := ceili(radius / CELL_SIZE)
			for col in range(cell.x - region, cell.x + region + 1):
				for row in range(cell.y - region, cell.y + region + 1):
					for offset: int in cells.get(Vector2i(col, row), PackedInt32Array()):
						if visited.has(offset):
							continue
						visited[offset] = true
						var box := _read_box(records, offset)
						var x := float(center.x) + box[0]
						var z := float(center.y) + box[1]
						var delta := (around - Vector2(x, z)).rotated(-box[6]).abs()
						var gap := delta - Vector2(box[2], box[3]) * 0.5
						if Vector2(maxf(gap.x, 0.0), maxf(gap.y, 0.0)).length_squared() > radius * radius:
							continue
						var key := Vector3i(center.x, center.y, offset)
						wanted[key] = true
						if not _active_shapes.has(key):
							_add_shape(key, box, x, z)
	for key: Vector3i in _active_shapes.keys():
		if not wanted.has(key):
			var shape: CollisionShape3D = _active_shapes[key]
			_body.remove_child(shape)
			shape.queue_free()
			_active_shapes.erase(key)
	for center: Vector2i in _collision_indexes.keys():
		if not next_tiles.has(center):
			_collision_indexes.erase(center)


func _add_shape(key: Vector3i, box: PackedFloat32Array, x: float, z: float) -> void:
	var bounds := BoxShape3D.new()
	bounds.size = Vector3(box[2], box[5], box[3])
	var collision := CollisionShape3D.new()
	collision.shape = bounds
	collision.rotation.y = -box[6]
	collision.position = Vector3(x, _base_height(x, z, box[4]) + bounds.size.y * 0.5, z)
	_body.add_child(collision)
	_active_shapes[key] = collision
