extends Node3D
## Mapped water footprint with a modeled bed and two walkable shore ramps.

const DATA := "res://data/spree.json"
const HALF_WIDTH := 1.45
const WATER_SHADER := """
shader_type spatial;
render_mode cull_disabled;

varying vec2 world_xz;

void vertex() {
	world_xz = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xz;
}

void fragment() {
	vec2 p = world_xz;
	float shift = 0.65 * sin(dot(p, vec2(0.41, 0.18))) + 0.45 * sin(dot(p, vec2(-0.23, 0.58)));
	float a = dot(p, vec2(0.9, 0.3)) * 1.8 + TIME * 1.25 + shift;
	float b = dot(p, vec2(-0.15, 1.0)) * 3.2 - TIME * 1.65 - shift;
	float c = dot(p, vec2(0.8, -0.5)) * 7.0 + TIME * 1.8;
	vec3 wave = normalize(vec3(0.034 * cos(a) + 0.014 * cos(c), 1.0,
		0.031 * cos(b) - 0.009 * cos(c)));
	NORMAL = mat3(VIEW_MATRIX) * (FRONT_FACING ? wave : -wave);
	float grazing = pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), 3.0);
	float ripple = sin(a) * sin(b) * 0.008;
	ALBEDO = mix(vec3(0.046, 0.083, 0.078), vec3(0.18, 0.25, 0.27), grazing) + ripple;
	ROUGHNESS = 0.42 + 0.06 * sin(b);
	SPECULAR = 0.34;
}
"""

var surface_y := 0.0
var bed_vertices: Array = []
var ramps: Array = []
var cross_section := Vector3.ZERO
var _bounds := Rect2()
var _footprints: Array = []


func setup() -> bool:
	var data: Variant = JSON.parse_string(FileAccess.get_file_as_string(DATA))
	if not data is Dictionary or data.get("schema") != 1 or data.get("ramps", []).size() != 2:
		return false
	surface_y = float(data.surfaceMetres)
	bed_vertices = data.bed
	_bounds = Rect2(_pair(data.bounds), Vector2(data.bounds[2], data.bounds[3]) - _pair(data.bounds))
	var center := _pair(data.testPoint)
	cross_section = Vector3(center.x, surface_y, center.y)
	for ramp: Dictionary in data.ramps:
		ramps.append({"bank": _pair(ramp.bank), "wet": _pair(ramp.wet)})
	var vertices := PackedVector3Array()
	for polygon: Dictionary in data.polygons:
		var footprint: Array[PackedVector2Array] = []
		var points := PackedVector2Array()
		for ring: Array in polygon.rings:
			var outline := PackedVector2Array()
			for pair: Array in ring:
				outline.append(_pair(pair))
			footprint.append(outline)
			points.append_array(outline)
		_footprints.append(footprint)
		for index: float in polygon.triangles:
			var point := points[int(index)]
			vertices.append(Vector3(point.x, surface_y, point.y))
	if vertices.is_empty() or bed_vertices.is_empty():
		return false
	var shader := Shader.new()
	shader.code = WATER_SHADER
	var material := ShaderMaterial.new()
	material.shader = shader
	_add_surface("SpreeWasser", vertices, material, false)
	return true


func _pair(row: Array) -> Vector2:
	return Vector2(float(row[0]), float(row[1]))


func surface_at(x: float, z: float) -> float:
	var point := Vector2(x, z)
	if not _bounds.has_point(point):
		return -INF
	for rings: Array in _footprints:
		if not Geometry2D.is_point_in_polygon(point, rings[0]):
			continue
		var in_hole := false
		for i in range(1, rings.size()):
			if Geometry2D.is_point_in_polygon(point, rings[i]):
				in_hole = true
				break
		if not in_hole:
			return surface_y
	return -INF


func bank_spawn(index := 0) -> Vector3:
	var ramp: Dictionary = ramps[index]
	var bank: Vector2 = ramp.bank
	var wet: Vector2 = ramp.wet
	var point := bank + (bank - wet).normalized() * 2.0
	return Vector3(point.x, 0.0, point.y)


func fit_ramps(height_at: Callable) -> void:
	var material := StandardMaterial3D.new()
	material.albedo_color = Color("#675e4f")
	material.roughness = 0.96
	for i in range(ramps.size()):
		var ramp: Dictionary = ramps[i]
		var bank: Vector2 = ramp.bank
		var wet: Vector2 = ramp.wet
		var tangent := (wet - bank).orthogonal().normalized() * HALF_WIDTH
		var sections := ceili(bank.distance_to(wet) / 1.7)
		var start_y: float = height_at.call(bank.x, bank.y) - 0.025
		var vertices := PackedVector3Array()
		var last_a := Vector3.ZERO
		var last_b := Vector3.ZERO
		for section in range(sections + 1):
			var t := float(section) / sections
			var center := bank.lerp(wet, t)
			var left := center - tangent
			var right := center + tangent
			var design_y := lerpf(start_y, surface_y - 1.75, t)
			var clearance := lerpf(-0.025, 0.045, minf(1.0, t * 5.0))
			var a := Vector3(left.x, maxf(design_y, height_at.call(left.x, left.y) + clearance), left.y)
			var b := Vector3(right.x, maxf(design_y, height_at.call(right.x, right.y) + clearance), right.y)
			if section > 0:
				vertices.append_array([last_a, last_b, a, last_b, b, a])
			last_a = a
			last_b = b
		_add_surface("SpreeUfer_%d" % (i + 1), vertices, material, true)


func _add_surface(label: String, vertices: PackedVector3Array, material: Material, collision: bool) -> void:
	var mesh_data: Array = []
	mesh_data.resize(Mesh.ARRAY_MAX)
	mesh_data[Mesh.ARRAY_VERTEX] = vertices
	var normals := PackedVector3Array()
	normals.resize(vertices.size())
	normals.fill(Vector3.UP)
	mesh_data[Mesh.ARRAY_NORMAL] = normals
	var mesh := ArrayMesh.new()
	mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, mesh_data)
	var instance := MeshInstance3D.new()
	instance.name = label
	instance.mesh = mesh
	instance.material_override = material
	instance.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	add_child(instance)
	if collision:
		var shape := ConcavePolygonShape3D.new()
		shape.set_faces(vertices)
		shape.backface_collision = true
		var body := StaticBody3D.new()
		body.name = label + "Kollision"
		var collider := CollisionShape3D.new()
		collider.shape = shape
		body.add_child(collider)
		add_child(body)
