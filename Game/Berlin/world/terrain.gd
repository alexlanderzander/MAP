extends Node3D
## Stream the 12 m terrain close to the player and lighter render meshes beyond it.

const MAGIC := 0x31475442  # BTG1, little endian
const TILE_METRES := 1536.0
const CELL_METRES := 12.0
const CELLS := 128
const SAMPLES := 129
const TILE_COUNT := 32
const HEIGHT_BYTES := SAMPLES * SAMPLES * 2
const HEADER_BYTES := 12
const NEAR_RADIUS := 1
const VIEW_RADIUS := 4
const WEST := -23500.0
const NORTH := -24652.0
const TILE_DIRECTORY := "res://assets/terrain"
const WORLD_BOUNDS := Rect2(WEST, NORTH, TILE_METRES * TILE_COUNT, TILE_METRES * TILE_COUNT)
const SPREE_PHOTO := preload("res://assets/spree/truedop-2025.jpg")
const SPREE_PHOTO_BOUNDS := Rect2(-540.0, 20.0, 480.0, 400.0)
const SPREE_PHOTO_SHADER := """
shader_type spatial;

uniform sampler2D base_photo : source_color, filter_linear_mipmap_anisotropic, repeat_disable;
uniform sampler2D detail_photo : source_color, filter_linear_mipmap_anisotropic, repeat_disable;
uniform vec2 photo_corner;
uniform vec2 photo_size;
varying vec2 world_xz;

void vertex() {
	world_xz = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xz;
}

void fragment() {
	vec2 p = world_xz - photo_corner;
	vec2 edge = min(p, photo_size - p);
	float blend = smoothstep(0.0, 16.0, min(edge.x, edge.y));
	ALBEDO = mix(texture(base_photo, UV).rgb, texture(detail_photo, p / photo_size).rgb, blend);
	ROUGHNESS = 1.0;
}
"""

var _center := Vector2i(-200, -200)
var _active: Dictionary = {}
var _cache: Dictionary = {}
var _cache_order: Array[Vector2i] = []
var _bed_vertices: Array = []
var _pending: Array[Vector2i] = []
var _wood: CylinderMesh
var _canopy: Array[Mesh] = []
var _photo_overlay := Shader.new()


func setup(bed_vertices: Array = []) -> bool:
	var manifest = JSON.parse_string(FileAccess.get_file_as_string(TILE_DIRECTORY + "/manifest.json"))
	if not manifest is Dictionary or manifest.get("tilesPerSide") != TILE_COUNT:
		push_error("Die Berliner Geländedaten fehlen oder sind ungültig.")
		return false
	_bed_vertices = bed_vertices
	_photo_overlay.code = SPREE_PHOTO_SHADER
	_create_tree_meshes()
	return true


func tile_at(x: float, z: float) -> Vector2i:
	return Vector2i(clampi(floori((x - WEST) / TILE_METRES), 0, TILE_COUNT - 1),
		clampi(floori((z - NORTH) / TILE_METRES), 0, TILE_COUNT - 1))


func origin(key: Vector2i) -> Vector2:
	return Vector2(WEST + key.x * TILE_METRES, NORTH + key.y * TILE_METRES)


func _valid(key: Vector2i) -> bool:
	return key.x >= 0 and key.y >= 0 and key.x < TILE_COUNT and key.y < TILE_COUNT


func _read(key: Vector2i) -> PackedByteArray:
	if _cache.has(key):
		return _cache[key]
	var path := "%s/%d_%d.tbin" % [TILE_DIRECTORY, key.x, key.y]
	var data := FileAccess.get_file_as_bytes(path)
	if data.size() < HEADER_BYTES + HEIGHT_BYTES or data.decode_u32(0) != MAGIC:
		push_error("Ungültige Geländekachel " + path)
		return PackedByteArray()
	var jpeg_size := data.decode_u32(4)
	var tree_count := data.decode_u32(8)
	if HEADER_BYTES + HEIGHT_BYTES + jpeg_size + tree_count * 6 != data.size():
		push_error("Beschädigte Geländekachel " + path)
		return PackedByteArray()
	var start := key * CELLS
	for vertex: Array in _bed_vertices:
		var i := int(vertex[0]) - start.x
		var j := int(vertex[1]) - start.y
		if i >= 0 and i <= CELLS and j >= 0 and j <= CELLS:
			var offset := HEADER_BYTES + 2 * (j * SAMPLES + i)
			data.encode_u16(offset, mini(data.decode_u16(offset), roundi(float(vertex[2]) * 100.0)))
	_cache[key] = data
	_cache_order.append(key)
	if _cache_order.size() > 84:
		_cache.erase(_cache_order.pop_front())
	return data


func _sample(data: PackedByteArray, x: int, z: int) -> float:
	return data.decode_u16(HEADER_BYTES + 2 * (z * SAMPLES + x)) * 0.01


func _height_in(data: PackedByteArray, x: float, z: float) -> float:
	var u := clampf(x / CELL_METRES, 0, CELLS)
	var v := clampf(z / CELL_METRES, 0, CELLS)
	var i := mini(floori(u), CELLS - 1)
	var j := mini(floori(v), CELLS - 1)
	var a := _sample(data, i, j)
	var b := _sample(data, i + 1, j)
	var c := _sample(data, i, j + 1)
	var d := _sample(data, i + 1, j + 1)
	u -= i
	v -= j
	if u + v <= 1:
		return a + (b - a) * u + (c - a) * v
	return d + (c - d) * (1 - u) + (b - d) * (1 - v)


func height_at(x: float, z: float) -> float:
	var key := tile_at(x, z)
	var data := _read(key)
	if data.is_empty():
		return 0.0
	var corner := origin(key)
	return _height_in(data, x - corner.x, z - corner.y)


func sync_at(position: Vector3) -> void:
	var center := tile_at(position.x, position.z)
	if center == _center:
		return
	_center = center
	_pending.clear()
	for key in _active.keys():
		var delta: Vector2i = key - center
		var distance := maxi(absi(delta.x), absi(delta.y))
		if distance > VIEW_RADIUS or bool(_active[key].near) != (distance <= NEAR_RADIUS):
			var old: Node3D = _active[key].node
			remove_child(old)
			old.queue_free()
			_active.erase(key)
	for radius in range(VIEW_RADIUS + 1):
		for z in range(-radius, radius + 1):
			for x in range(-radius, radius + 1):
				if maxi(absi(x), absi(z)) != radius:
					continue
				var key := center + Vector2i(x, z)
				if not _valid(key) or _active.has(key):
					continue
				if radius <= NEAR_RADIUS:
					_add_tile(key, true)
				else:
					_pending.append(key)


func update_at(position: Vector3) -> void:
	sync_at(position)
	if not _pending.is_empty():
		var key: Vector2i = _pending.pop_front()
		_add_tile(key, false)


func _terrain_mesh(data: PackedByteArray, stride: int) -> ArrayMesh:
	var side := CELLS / stride + 1
	var vertices := PackedVector3Array()
	var normals := PackedVector3Array()
	var uv := PackedVector2Array()
	var indices := PackedInt32Array()
	vertices.resize(side * side)
	normals.resize(side * side)
	uv.resize(side * side)
	for j in range(side):
		for i in range(side):
			var x := i * stride
			var z := j * stride
			var index := j * side + i
			vertices[index] = Vector3(x * CELL_METRES, _sample(data, x, z), z * CELL_METRES)
			uv[index] = Vector2(float(x) / CELLS, float(z) / CELLS)
			var left := maxi(0, x - stride)
			var right := mini(CELLS, x + stride)
			var n := maxi(0, z - stride)
			var s := mini(CELLS, z + stride)
			normals[index] = Vector3((_sample(data, left, z) - _sample(data, right, z)) / ((right - left) * CELL_METRES),
				1, (_sample(data, x, n) - _sample(data, x, s)) / ((s - n) * CELL_METRES)).normalized()
			if i + 1 < side and j + 1 < side:
				indices.append_array(PackedInt32Array([index, index + 1, index + side,
					index + 1, index + side + 1, index + side]))
	# Coarse visual tiles get a short skirt along LOD edges. Physics uses the
	# original full grid and never includes the skirt.
	if stride > 1:
		for i in range(side - 1):
			for edge in [Vector2i(i + 1, i), Vector2i((side - 1) * side + i, (side - 1) * side + i + 1),
					Vector2i(i * side, (i + 1) * side), Vector2i((i + 2) * side - 1, (i + 1) * side - 1)]:
				var bottom := vertices.size()
				vertices.append(vertices[edge.x] - Vector3(0, 20, 0))
				vertices.append(vertices[edge.y] - Vector3(0, 20, 0))
				normals.append(Vector3.UP)
				normals.append(Vector3.UP)
				uv.append(uv[edge.x])
				uv.append(uv[edge.y])
				indices.append_array(PackedInt32Array([edge.x, edge.y, bottom, bottom, edge.y, bottom + 1]))
	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = vertices
	arrays[Mesh.ARRAY_NORMAL] = normals
	arrays[Mesh.ARRAY_TEX_UV] = uv
	arrays[Mesh.ARRAY_INDEX] = indices
	var mesh := ArrayMesh.new()
	mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
	return mesh


func _add_tile(key: Vector2i, near: bool) -> void:
	var data := _read(key)
	if data.is_empty():
		return
	var root := Node3D.new()
	root.name = "Terrain_%d_%d" % [key.x, key.y]
	var corner := origin(key)
	root.position = Vector3(corner.x, 0, corner.y)
	add_child(root)
	var instance := MeshInstance3D.new()
	instance.mesh = _terrain_mesh(data, 1 if near else 8)
	instance.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	root.add_child(instance)
	var jpg_start := HEADER_BYTES + HEIGHT_BYTES
	var jpeg_size := data.decode_u32(4)
	var image := Image.new()
	if image.load_jpg_from_buffer(data.slice(jpg_start, jpg_start + jpeg_size)) == OK:
		image.generate_mipmaps()
		instance.material_override = _tile_material(corner, ImageTexture.create_from_image(image))
	else:
		var material := StandardMaterial3D.new()
		material.albedo_color = Color("#777d5d")
		material.roughness = 1.0
		instance.material_override = material
	if near:
		var body := StaticBody3D.new()
		body.name = "Ground"
		body.collision_layer = 1
		body.collision_mask = 0
		var collision := CollisionShape3D.new()
		var shape := instance.mesh.create_trimesh_shape()
		shape.backface_collision = true
		collision.shape = shape
		body.add_child(collision)
		root.add_child(body)
		_add_trees(root, data, jpg_start + jpeg_size)
	_active[key] = {"node": root, "near": near}


func _tile_material(corner: Vector2, base_photo: Texture2D) -> Material:
	if Rect2(corner, Vector2.ONE * TILE_METRES).intersects(SPREE_PHOTO_BOUNDS):
		var overlay := ShaderMaterial.new()
		overlay.shader = _photo_overlay
		overlay.set_shader_parameter("base_photo", base_photo)
		overlay.set_shader_parameter("detail_photo", SPREE_PHOTO)
		overlay.set_shader_parameter("photo_corner", SPREE_PHOTO_BOUNDS.position)
		overlay.set_shader_parameter("photo_size", SPREE_PHOTO_BOUNDS.size)
		return overlay
	var material := StandardMaterial3D.new()
	material.roughness = 1.0
	material.albedo_texture = base_photo
	return material


func _create_tree_meshes() -> void:
	_wood = CylinderMesh.new()
	_wood.top_radius = 0.15
	_wood.bottom_radius = 0.22
	_wood.height = 3.8
	_wood.radial_segments = 6
	_wood.rings = 0
	var bark := StandardMaterial3D.new()
	bark.albedo_color = Color("#534b3a")
	bark.roughness = 1.0
	_wood.material = bark
	var leaves := StandardMaterial3D.new()
	leaves.vertex_color_use_as_albedo = true
	leaves.roughness = 1.0
	var deciduous := SphereMesh.new()
	deciduous.radial_segments = 8
	deciduous.rings = 4
	deciduous.radius = 2.45
	deciduous.height = 5.7
	deciduous.material = leaves
	var fir := CylinderMesh.new()
	fir.top_radius = 0
	fir.bottom_radius = 2.45
	fir.height = 8.0
	fir.radial_segments = 7
	fir.rings = 0
	fir.material = leaves
	_canopy = [deciduous, fir]


func _plant_mesh(root: Node3D, transforms: Array, colors: Array, shape: Mesh) -> void:
	if transforms.is_empty():
		return
	var multimesh := MultiMesh.new()
	multimesh.transform_format = MultiMesh.TRANSFORM_3D
	multimesh.use_colors = not colors.is_empty()
	multimesh.mesh = shape
	multimesh.instance_count = transforms.size()
	for i in range(transforms.size()):
		multimesh.set_instance_transform(i, transforms[i])
		if not colors.is_empty():
			multimesh.set_instance_color(i, colors[i])
	var node := MultiMeshInstance3D.new()
	node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	node.multimesh = multimesh
	root.add_child(node)


func _add_trees(root: Node3D, data: PackedByteArray, offset: int) -> void:
	var trunks := []
	var canopy := [[], []]
	var colors := [[], []]
	for i in range(data.decode_u32(8)):
		var p := offset + i * 6
		var x := data.decode_u16(p) * 0.1
		var z := data.decode_u16(p + 2) * 0.1
		var scale := data.decode_u8(p + 4) * 0.01
		var species := mini(data.decode_u8(p + 5), 1)
		var y := _height_in(data, x, z)
		var basis := Basis.from_scale(Vector3.ONE * scale)
		trunks.append(Transform3D(basis, Vector3(x, y + 1.9 * scale, z)))
		canopy[species].append(Transform3D(basis, Vector3(x, y + (4.7 if species == 0 else 5.4) * scale, z)))
		var tint := 0.82 + float((i * 43) % 29) / 100
		colors[species].append(Color("#48603b").lightened(0.13 if species == 0 else 0.0) * Color(tint, tint, tint))
	_plant_mesh(root, trunks, [], _wood)
	for species in range(2):
		_plant_mesh(root, canopy[species], colors[species], _canopy[species])
