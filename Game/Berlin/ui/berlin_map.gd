extends Control

signal district_selected(id: String)

const MAP_INK := Color("#ebf0e2")
const MAP_GROUND := Color("#233229")
const MARKER := Color("#d3ef98")
const ROUTE := Color("#f1c265")

var districts: Array = []
var objectives: Array = []
var map_texture: Texture2D
var map_bounds := Rect2(-24576, -24576, 49152, 49152)
var player_position := Vector3.ZERO
var player_yaw := 0.0
var selected_id := ""
var next_objective := 0
var route_focus := false


func _ready() -> void:
	custom_minimum_size = Vector2(280, 280)
	mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND


func _area() -> Rect2:
	if not route_focus or objectives.is_empty():
		return map_bounds
	var first: Vector3 = objectives[0]["position"]
	var minimum := Vector2(first.x, first.z)
	var maximum := minimum
	for objective: Dictionary in objectives:
		var position: Vector3 = objective["position"]
		minimum = minimum.min(Vector2(position.x, position.z))
		maximum = maximum.max(Vector2(position.x, position.z))
	var side := maxf(maxf(maximum.x - minimum.x, maximum.y - minimum.y) * 1.65, 900.0)
	var center := (minimum + maximum) / 2.0
	return Rect2(center - Vector2.ONE * side / 2.0, Vector2.ONE * side)


func _frame(geo: Rect2) -> Rect2:
	var scale := minf((size.x - 24.0) / geo.size.x, (size.y - 24.0) / geo.size.y)
	var dimensions := geo.size * scale
	return Rect2((size - dimensions) * 0.5, dimensions)


func _screen(position: Vector3, geo: Rect2, frame: Rect2) -> Vector2:
	return frame.position + ((Vector2(position.x, position.z) - geo.position) / geo.size) * frame.size


func _draw() -> void:
	var geo := _area()
	var frame := _frame(geo)
	if frame.size.x <= 0 or frame.size.y <= 0:
		return
	draw_rect(frame, MAP_GROUND)
	if map_texture != null:
		var pixels := map_texture.get_size()
		var source := Rect2((geo.position - map_bounds.position) / map_bounds.size * pixels,
			geo.size / map_bounds.size * pixels)
		draw_texture_rect_region(map_texture, frame, source)
		draw_rect(frame, Color(0.06, 0.12, 0.08, 0.20))
	else:
		for i in range(1, 8):
			var x := frame.position.x + frame.size.x * i / 8.0
			var y := frame.position.y + frame.size.y * i / 8.0
			var line_color := Color(0.82, 0.90, 0.73, 0.10)
			draw_line(Vector2(x, frame.position.y), Vector2(x, frame.end.y), line_color)
			draw_line(Vector2(frame.position.x, y), Vector2(frame.end.x, y), line_color)

	var route_points := PackedVector2Array()
	for objective: Dictionary in objectives:
		var point := _screen(objective["position"], geo, frame)
		route_points.append(point)
	if route_points.size() > 1:
		draw_polyline(route_points, Color(0.06, 0.09, 0.07, 0.75), 5.0, true)
		draw_polyline(route_points, ROUTE, 2.5, true)
	for i in route_points.size():
		var point := route_points[i]
		var dot := ROUTE if i >= next_objective else MARKER
		draw_circle(point, 7.0 if i == next_objective else 5.5, MAP_GROUND)
		draw_circle(point, 5.0 if i == next_objective else 3.5, dot)

	for district: Dictionary in districts:
		var point := _screen(district["position"], geo, frame)
		if not frame.has_point(point):
			continue
		var selected: bool = district["id"] == selected_id
		draw_circle(point, 8.0 if selected else 6.0, MAP_GROUND)
		draw_circle(point, 5.0 if selected else 3.0, MARKER if selected else MAP_INK)
		if selected:
			_draw_caption(district["name"], point, frame)

	var player := _screen(player_position, geo, frame)
	if frame.has_point(player):
		var forward := Vector2(-sin(player_yaw), -cos(player_yaw))
		var right := forward.orthogonal()
		var arrow := PackedVector2Array([
			player + forward * 12.0, player - forward * 5.0 + right * 6.0,
			player - forward * 2.0, player - forward * 5.0 - right * 6.0,
		])
		draw_colored_polygon(arrow, Color("#ffffff"))
		draw_polyline(PackedVector2Array([arrow[0], arrow[1], arrow[2], arrow[3], arrow[0]]),
			MAP_GROUND, 1.5, true)

	draw_rect(frame, Color(0.78, 0.84, 0.72, 0.4), false, 1.0)
	var north_point := frame.position + Vector2(20, 33)
	draw_string(get_theme_default_font(), north_point, "N", HORIZONTAL_ALIGNMENT_LEFT, -1, 17, MAP_INK)
	var length := 100.0 if geo.size.x < 4000 else 5000.0
	var line_pixels := length / geo.size.x * frame.size.x
	var scale_point := frame.end - Vector2(line_pixels + 18.0, 18.0)
	draw_line(scale_point, scale_point + Vector2(line_pixels, 0), MAP_INK, 2.0)
	draw_string(get_theme_default_font(), scale_point + Vector2(0, -6), "100 m" if length == 100.0 else "5 km",
		HORIZONTAL_ALIGNMENT_LEFT, -1, 14, MAP_INK)


func _draw_caption(caption: String, point: Vector2, frame: Rect2) -> void:
	var font := get_theme_default_font()
	var width := font.get_string_size(caption, HORIZONTAL_ALIGNMENT_LEFT, -1, 15).x + 14.0
	var left := clampf(point.x + 12.0, frame.position.x + 4.0, maxf(frame.position.x + 4.0, frame.end.x - width - 4.0))
	var top := clampf(point.y - 13.0, frame.position.y + 4.0, frame.end.y - 26.0)
	draw_rect(Rect2(left, top, width, 23), Color(0.05, 0.09, 0.07, 0.93))
	draw_string(font, Vector2(left + 7, top + 16), caption, HORIZONTAL_ALIGNMENT_LEFT, -1, 15, MAP_INK)


func _gui_input(event: InputEvent) -> void:
	if not event is InputEventMouseButton or event.button_index != MOUSE_BUTTON_LEFT or not event.pressed:
		return
	var geo := _area()
	var frame := _frame(geo)
	var best := 14.0
	var candidate := ""
	for district: Dictionary in districts:
		var point := _screen(district["position"], geo, frame)
		if not frame.has_point(point):
			continue
		var distance := point.distance_to(event.position)
		if distance < best:
			best = distance
			candidate = district["id"]
	if not candidate.is_empty():
		district_selected.emit(candidate)
		accept_event()
