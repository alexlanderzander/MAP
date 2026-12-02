extends Node3D
## Monbijou crossings and the detailed surveyed buildings around Berlin-Mitte.

const DATA_ROOT := "res://data/native_details/"
const ORIGIN_E := 391500.0
const ORIGIN_N := 5820500.0
const FOOTPRINT_CELL := 96.0
const DETAIL_DISTANCE := 2400.0
const APPROACH_LENGTH := 2.20
const APPROACH_BLEND := 0.04
const BRIDGE_PALETTE := {
	"deck": Color(0.47, 0.45, 0.42),
	"granite": Color(0.43, 0.44, 0.43),
	"grit": Color(0.32, 0.33, 0.34),
	"metal": Color(0.19, 0.24, 0.23),
	"rail": Color(0.44, 0.40, 0.34),
	"sett": Color(0.43, 0.42, 0.40),
	"stone": Color(0.50, 0.44, 0.37),
}

@export var include_landmarks := true

var _bridge_materials: Dictionary = {}
var _bridge_road_vertices: Dictionary = {}
var _approach_triangles := PackedVector3Array()
var _shell_materials: Dictionary = {}
var _detail_textures: Dictionary = {}
var _footprints: Array[PackedVector2Array] = []
var _footprint_bounds: Array[Rect2] = []
var _footprint_cells: Dictionary = {}
var _catalog_bounds := Rect2()
var _footprints_ready := false


func _ready() -> void:
	for asset in ["monbijou_south.json", "monbijou_north.json"]:
		var bridge: Variant = _read_json(asset)
		if bridge is Dictionary:
			_add_bridge(bridge)
	if include_landmarks:
		var landmarks: Variant = _read_json("lod2_landmarks.json")
		if landmarks is Array:
			for building: Dictionary in landmarks:
				_add_building(building)


func _read_json(asset: String) -> Variant:
	var path := DATA_ROOT + asset
	if not FileAccess.file_exists(path):
		push_error("Fehlende Berlin-Geometrie: " + path)
		return null
	var parser := JSON.new()
	if parser.parse(FileAccess.get_file_as_string(path)) != OK:
		push_error("Ungültige Berlin-Geometrie: " + path)
		return null
	return parser.data


func _local_point(source: Array) -> Vector3:
	return Vector3(float(source[0]), float(source[2]), -float(source[1]))


func _add_body(data: Dictionary) -> StaticBody3D:
	var origin: Array = data["originUtm"]
	var body := StaticBody3D.new()
	body.name = data["name"]
	body.position = Vector3(float(origin[0]) - ORIGIN_E, float(origin[2]), ORIGIN_N - float(origin[1]))
	body.collision_layer = 1
	body.collision_mask = 0
	add_child(body)
	return body


func _face_triangles(points: Array, faces: Array) -> PackedVector3Array:
	var local := PackedVector3Array()
	for point: Array in points:
		local.append(_local_point(point))
	var triangles := PackedVector3Array()
	# The east/north/up transform preserves orientation. Godot mesh fronts use clockwise indices.
	for face: Array in faces:
		var first := local[int(face[0])]
		for index in range(1, face.size() - 1):
			triangles.append(first)
			triangles.append(local[int(face[index + 1])])
			triangles.append(local[int(face[index])])
	return triangles


func _add_surface(mesh: ArrayMesh, triangles: PackedVector3Array, material: Material,
		with_uv: bool, supplied_uvs := PackedVector2Array()) -> void:
	var normals := PackedVector3Array()
	var uv := PackedVector2Array()
	for index in range(0, triangles.size(), 3):
		var x := triangles[index]
		var normal := (triangles[index + 2] - x).cross(triangles[index + 1] - x).normalized()
		var across := Vector3.ZERO
		var wide := Vector3.ZERO
		if with_uv:
			if absf(normal.y) >= 0.65:
				across = (Vector3.RIGHT - normal.x * normal).normalized()
			else:
				across = Vector3.UP.cross(normal).normalized()
			wide = normal.cross(across)
		for corner in range(3):
			normals.append(normal)
			if with_uv:
				var point := triangles[index + corner]
				uv.append(Vector2(point.dot(across), -point.dot(wide)) * 0.5)
	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = triangles
	arrays[Mesh.ARRAY_NORMAL] = normals
	if with_uv:
		arrays[Mesh.ARRAY_TEX_UV] = uv
	elif not supplied_uvs.is_empty():
		arrays[Mesh.ARRAY_TEX_UV] = supplied_uvs
	mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
	mesh.surface_set_material(mesh.get_surface_count() - 1, material)


func _add_render(body: StaticBody3D, mesh: ArrayMesh, node_name: String = "Visual") -> void:
	var render := MeshInstance3D.new()
	render.name = node_name
	render.mesh = mesh
	render.visibility_range_end = DETAIL_DISTANCE
	body.add_child(render)


func _add_concave(body: StaticBody3D, triangles: PackedVector3Array, shape_name: String) -> void:
	var shape := ConcavePolygonShape3D.new()
	shape.set_faces(triangles)
	shape.backface_collision = true
	var collision := CollisionShape3D.new()
	collision.name = shape_name
	collision.shape = shape
	body.add_child(collision)


func _bridge_material(label: String) -> StandardMaterial3D:
	if _bridge_materials.has(label):
		return _bridge_materials[label]
	var material := StandardMaterial3D.new()
	material.albedo_color = BRIDGE_PALETTE.get(label, Color(0.44, 0.43, 0.40))
	material.roughness = 0.83
	var path := DATA_ROOT + "bridge_textures/berlin_bridge_%s_co.png" % label
	if ResourceLoader.exists(path):
		material.albedo_texture = load(path) as Texture2D
		material.albedo_color = Color.WHITE
	_bridge_materials[label] = material
	return material


func _add_bridge(data: Dictionary) -> void:
	var body := _add_body(data)
	body.set_meta("bridge", true)
	var visual: Dictionary = data["visual"]
	var groups: Dictionary = {}
	var labels: Array = visual["material"]
	var faces: Array = visual["faces"]
	for index in range(faces.size()):
		var label: String = labels[index]
		if not groups.has(label):
			groups[label] = []
		groups[label].append(faces[index])
	var mesh := ArrayMesh.new()
	for label: String in groups:
		_add_surface(mesh, _face_triangles(visual["vertices"], groups[label]), _bridge_material(label), true)
	_add_render(body, mesh)
	var roadway: Dictionary = data["roadway"]
	_bridge_road_vertices[data["name"]] = roadway["vertices"]
	_add_concave(body, _face_triangles(roadway["vertices"], roadway["faces"]), "Roadway")
	for piece: Dictionary in data["colliders"]:
		var points := PackedVector3Array()
		for point: Array in piece["vertices"]:
			points.append(_local_point(point))
		var shape := ConvexPolygonShape3D.new()
		shape.points = points
		var collision := CollisionShape3D.new()
		collision.shape = shape
		body.add_child(collision)


func _ground_quad(a: Vector3, b: Vector3, c: Vector3, d: Vector3) -> PackedVector3Array:
	if (b - a).cross(c - a).y > 0.0:
		return PackedVector3Array([a, c, b, b, c, d])
	return PackedVector3Array([a, b, c, b, d, c])


func _fit_edge(body: StaticBody3D, left: Vector3, right: Vector3, heading: Vector2,
		ground: Callable, name_suffix: String) -> void:
	var edge := Vector2(right.x - left.x, right.z - left.z).normalized()
	var outward := Vector2(-edge.y, edge.x)
	if outward.dot(heading) < 0.0:
		outward = -outward
	var offset := Vector3(outward.x, 0, outward.y) * APPROACH_LENGTH
	var far_left := left + offset
	var far_right := right + offset
	far_left.y = float(ground.call(far_left.x, far_left.z)) - APPROACH_BLEND
	far_right.y = float(ground.call(far_right.x, far_right.z)) - APPROACH_BLEND
	var world_faces := _ground_quad(left, right, far_left, far_right)
	_approach_triangles.append_array(world_faces)
	var local_faces := PackedVector3Array()
	for point: Vector3 in world_faces:
		local_faces.append(body.to_local(point))
	var mesh := ArrayMesh.new()
	_add_surface(mesh, local_faces, _bridge_material("grit"), true)
	_add_render(body, mesh, name_suffix + "Visual")
	_add_concave(body, local_faces, name_suffix)


func fit_approaches(ground: Callable) -> void:
	if not _approach_triangles.is_empty() or not ground.is_valid():
		return
	var manifest: Variant = _read_json("manifest.json")
	if not manifest is Dictionary:
		return
	# Preserve the surveyed bridge meshes. Small blending aprons join only the outer edges to the game terrain.
	for settings: Dictionary in manifest["bridges"]:
		var model_name: String = settings["name"]
		var body := get_node_or_null(NodePath(model_name)) as StaticBody3D
		if body == null:
			continue
		var leads: Array[Vector2] = []
		for sample: Dictionary in settings["verificationPoints"]:
			if sample["kind"] == "approach":
				leads.append(Vector2(sample["x"], sample["z"]))
		if leads.size() != 2:
			continue
		var heading := (leads[1] - leads[0]).normalized()
		var vertices: Array[Vector3] = []
		for vertex: Array in _bridge_road_vertices[model_name]:
			vertices.append(body.to_global(_local_point(vertex)))
		vertices.sort_custom(func(a: Vector3, b: Vector3) -> bool:
			return Vector2(a.x, a.z).dot(heading) < Vector2(b.x, b.z).dot(heading))
		_fit_edge(body, vertices[0], vertices[1], -heading, ground, "ApproachStart")
		_fit_edge(body, vertices[-2], vertices[-1], heading, ground, "ApproachEnd")


func approach_height_at(x: float, z: float) -> float:
	var height := -INF
	for i in range(0, _approach_triangles.size(), 3):
		var a := _approach_triangles[i]
		var b := _approach_triangles[i + 1]
		var c := _approach_triangles[i + 2]
		var displacement := Vector2(x - a.x, z - a.z)
		var ab := Vector2(b.x - a.x, b.z - a.z)
		var ac := Vector2(c.x - a.x, c.z - a.z)
		var denominator := ab.cross(ac)
		var u := displacement.cross(ac) / denominator
		var v := ab.cross(displacement) / denominator
		if u >= 0.0 and v >= 0.0 and u + v <= 1.0:
			height = maxf(height, a.y + u * (b.y - a.y) + v * (c.y - a.y))
	return height


func _shell_material(rgba: Array) -> StandardMaterial3D:
	var color := Color(float(rgba[0]), float(rgba[1]), float(rgba[2]))
	if not _shell_materials.has(color):
		var material := StandardMaterial3D.new()
		material.albedo_color = color
		material.roughness = 0.88
		_shell_materials[color] = material
	return _shell_materials[color]


func _detail_material(file: String, repeated: bool) -> StandardMaterial3D:
	if file.is_empty():
		return null
	if not _detail_textures.has(file):
		var path := DATA_ROOT + "building_textures/" + file
		var material: StandardMaterial3D = null
		if ResourceLoader.exists(path):
			material = StandardMaterial3D.new()
			material.resource_name = file
			material.roughness = 0.86
			material.albedo_texture = load(path) as Texture2D
			material.texture_repeat = repeated
		_detail_textures[file] = material
	return _detail_textures[file]


func _roof_uvs(points: Array[Vector3], offset: Vector2, scale: Vector2) -> PackedVector2Array:
	var uvs := PackedVector2Array()
	for point: Vector3 in points:
		# Godot's negative north and top-left image origin make v increase towards the south.
		var uv := offset + Vector2(point.x, point.z) * scale
		if not Rect2(-0.00001, -0.00001, 1.00002, 1.00002).has_point(uv):
			return PackedVector2Array()
		uvs.append(uv.clamp(Vector2.ZERO, Vector2.ONE))
	if absf((uvs[1] - uvs[0]).cross(uvs[2] - uvs[0])) <= 0.0000000001:
		return PackedVector2Array()
	return uvs


func _building_uvs(points: Array[Vector3], normal: Vector3, metres_u: float, metres_v: float) -> PackedVector2Array:
	# Project in the face plane. Vertical roofs and façades cannot collapse into a line.
	var tangent := normal.cross(Vector3.UP)
	if tangent.length_squared() < 0.03:
		tangent = Vector3.RIGHT - normal.x * normal
	tangent = tangent.normalized()
	var up := tangent.cross(normal)
	var uvs := PackedVector2Array()
	for point: Vector3 in points:
		uvs.append(Vector2(point.dot(tangent) / metres_u, -point.dot(up) / metres_v))
	return uvs


func _add_building(data: Dictionary) -> void:
	var body := _add_body(data)
	body.set_meta("city_gml_id", data["cityGmlId"])
	var mesh := ArrayMesh.new()
	var shell := PackedVector3Array()
	var materials: Dictionary = {}
	var wall_file: String = data.get("wallMaterial", "")
	var fallback_roof: String = data.get("roofMaterial", "")
	var roof: Dictionary = data.get("roofAtlas", {})
	var photo := _detail_material(roof.get("file", ""), false)
	var photo_offset := Vector2.ZERO
	var photo_scale := Vector2.ZERO
	if photo != null:
		var bounds: Array = roof["bounds"]
		var origin: Array = data["originUtm"]
		var width := float(bounds[2]) - float(bounds[0])
		var depth := float(bounds[3]) - float(bounds[1])
		photo_scale = Vector2(1.0 / width, 1.0 / depth)
		photo_offset = Vector2((float(origin[0]) - float(bounds[0])) / width,
			(float(bounds[3]) - float(origin[1])) / depth)
	for surface: Dictionary in data["visualSurfaces"]:
		var triangles := _face_triangles(surface["vertices"], surface["faces"])
		shell.append_array(triangles)
		var rgba: Array = surface["color"]
		var is_roof := is_equal_approx(float(rgba[0]), 0.38)
		var is_wall := is_equal_approx(float(rgba[0]), 0.66)
		var pattern := "masonry" if not wall_file.is_empty() else ""
		if is_roof:
			pattern = fallback_roof
		elif is_wall:
			pattern = wall_file
		var palette := _detail_material("berlin_%s_co.png" % pattern if not pattern.is_empty() else "", true)
		var fallback := palette if palette != null else _shell_material(rgba)
		var scale_u := 3.3 if is_roof else 2.8 if pattern == "masonry" else 5.6
		var scale_v := 5.2 if is_roof else 2.8 if pattern == "masonry" else float(data.get("floorHeightMetres", 3.3)) * 2.0
		for i in range(0, triangles.size(), 3):
			var points: Array[Vector3] = [triangles[i], triangles[i + 1], triangles[i + 2]]
			var normal := (points[2] - points[0]).cross(points[1] - points[0]).normalized()
			var material := fallback
			var uvs := PackedVector2Array()
			if is_roof and photo != null and normal.y >= 0.35:
				uvs = _roof_uvs(points, photo_offset, photo_scale)
				if not uvs.is_empty():
					material = photo
			if uvs.is_empty() and palette != null:
				uvs = _building_uvs(points, normal, scale_u, scale_v)
			if not materials.has(material):
				materials[material] = {"points": [], "uvs": []}
			materials[material]["points"].append_array(points)
			materials[material]["uvs"].append_array(uvs)
	for material: StandardMaterial3D in materials:
		var batch: Dictionary = materials[material]
		_add_surface(mesh, PackedVector3Array(batch["points"]), material, false, PackedVector2Array(batch["uvs"]))
	_add_render(body, mesh)
	_add_concave(body, shell, "Lod2Shell")


func _cell(point: Vector2) -> Vector2i:
	return Vector2i(floori(point.x / FOOTPRINT_CELL), floori(point.y / FOOTPRINT_CELL))


func _load_footprint_index() -> void:
	_footprints_ready = true
	if not include_landmarks:
		return
	var data: Variant = _read_json("lod2_footprints.json")
	if not data is Dictionary:
		return
	for outlines: Array in data["cityGmlFootprints"].values():
		for ring: Array in outlines:
			var polygon := PackedVector2Array()
			for point: Array in ring:
				polygon.append(Vector2(float(point[0]) - ORIGIN_E, ORIGIN_N - float(point[1])))
			var bounds := Rect2(polygon[0], Vector2.ZERO)
			for point: Vector2 in polygon:
				bounds = bounds.expand(point)
			var index := _footprints.size()
			_catalog_bounds = bounds if index == 0 else _catalog_bounds.merge(bounds)
			_footprints.append(polygon)
			_footprint_bounds.append(bounds)
			var first := _cell(bounds.position)
			var last := _cell(bounds.end)
			for z in range(first.y, last.y + 1):
				for x in range(first.x, last.x + 1):
					var cell := Vector2i(x, z)
					if not _footprint_cells.has(cell):
						_footprint_cells[cell] = []
					_footprint_cells[cell].append(index)


func _polygon_area(polygon: PackedVector2Array) -> float:
	var total := 0.0
	for index in range(1, polygon.size() - 1):
		total += (polygon[index] - polygon[0]).cross(polygon[index + 1] - polygon[0])
	return absf(total * 0.5)


func exclude_building(x: float, z: float, width: float, depth: float, yaw: float) -> bool:
	if not _footprints_ready:
		_load_footprint_index()
	if width <= 0.0 or depth <= 0.0 or _footprint_cells.is_empty():
		return false
	var center := Vector2(x, z)
	var half := Vector2(width, depth) * 0.5
	if not _catalog_bounds.grow(half.length()).has_point(center):
		return false
	var rectangular := PackedVector2Array([
		center + Vector2(-half.x, -half.y).rotated(yaw),
		center + Vector2(half.x, -half.y).rotated(yaw),
		center + Vector2(half.x, half.y).rotated(yaw),
		center + Vector2(-half.x, half.y).rotated(yaw),
	])
	var bounds := Rect2(rectangular[0], Vector2.ZERO)
	for point: Vector2 in rectangular:
		bounds = bounds.expand(point)
	var start := _cell(bounds.position)
	var end := _cell(bounds.end)
	var visited: Dictionary = {}
	var overlap := 0.0
	for row in range(start.y, end.y + 1):
		for column in range(start.x, end.x + 1):
			for index: int in _footprint_cells.get(Vector2i(column, row), []):
				if visited.has(index) or not bounds.intersects(_footprint_bounds[index]):
					continue
				visited[index] = true
				var detail := _footprints[index]
				if Geometry2D.is_point_in_polygon(center, detail):
					return true
				for actual: PackedVector2Array in Geometry2D.intersect_polygons(rectangular, detail):
					overlap += _polygon_area(actual)
	return overlap > width * depth * 0.28
