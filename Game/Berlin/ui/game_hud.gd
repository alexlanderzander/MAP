extends CanvasLayer

const MapView = preload("res://ui/berlin_map.gd")
const INK := Color("#eef2e7")
const MUTED := Color("#c0cabc")
const ACCENT := Color("#d3ef98")
const PANEL_COLOR := Color(0.055, 0.086, 0.071, 0.94)
const MENU_COLOR := Color("#14201a")
const BORDER := Color(0.63, 0.72, 0.61, 0.30)
const DEFAULT_BOUNDS := Rect2(-24576, -24576, 49152, 49152)
const WALK_KEYS := "WASD  Bewegen   ·   Maus  Umsehen   ·   Shift  Sprinten   ·   Leertaste  Springen   ·   M  Karte   ·   R  Startpunkt"

signal travel_requested(id: String)
signal reset_requested
signal menu_toggled(open: bool)
signal objective_reached(id: String)
signal route_completed

var _districts: Array = []
var _objectives: Array = []
var _district_buttons := {}
var _selected_id := ""
var _next := 0
var _menu_open := false
var _swimming := false
var _underwater := false
var _water_access_enabled := false
var _position := Vector3.ZERO
var _yaw := 0.0
var _map_texture: Texture2D
var _map_bounds := DEFAULT_BOUNDS

var _play: Control
var _menu: Control
var _location_card: PanelContainer
var _location: Label
var _route_card: PanelContainer
var _route_status: Label
var _next_name: Label
var _next_distance: Label
var _control_help: Label
var _district_list: VBoxContainer
var _district_name: Label
var _district_detail: Label
var _travel_button: Button
var _city_button: Button
var _route_button: Button
var _water_access_button: Button
var _map: MapView


func configure(districts: Array, objectives: Array, map_texture: Texture2D = null,
		map_bounds: Rect2 = DEFAULT_BOUNDS) -> void:
	_districts = districts.duplicate(true)
	_objectives = objectives.duplicate(true)
	_map_texture = map_texture
	_map_bounds = map_bounds
	_selected_id = str(_districts[0]["id"]) if not _districts.is_empty() else ""
	_next = 0
	if is_node_ready():
		_refresh_catalog()


func _ready() -> void:
	var screen := Control.new()
	add_child(screen)
	screen.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	screen.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_play = _surface(screen)
	_build_play()
	_menu = _surface(screen)
	_build_menu()
	_menu.hide()
	_refresh_catalog()


func _surface(parent: Control) -> Control:
	var surface := Control.new()
	parent.add_child(surface)
	surface.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	surface.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return surface


func _panel_style(fill: Color, padding: int, outline: Color = BORDER) -> StyleBoxFlat:
	var style := StyleBoxFlat.new()
	style.bg_color = fill
	style.border_color = outline
	style.set_border_width_all(1)
	style.set_corner_radius_all(10)
	style.content_margin_left = padding
	style.content_margin_top = padding
	style.content_margin_right = padding
	style.content_margin_bottom = padding
	return style


func _panel(parent: Control, fill: Color, padding: int) -> PanelContainer:
	var panel := PanelContainer.new()
	panel.add_theme_stylebox_override("panel", _panel_style(fill, padding))
	parent.add_child(panel)
	return panel


func _label(parent: Control, caption: String, size: int, color: Color = INK) -> Label:
	var label := Label.new()
	label.text = caption
	label.add_theme_font_size_override("font_size", size)
	label.add_theme_color_override("font_color", color)
	label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	parent.add_child(label)
	return label


func _column(parent: Control, spacing: int) -> VBoxContainer:
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", spacing)
	parent.add_child(box)
	return box


func _button(parent: Control, caption: String, primary: bool = false) -> Button:
	var button := Button.new()
	button.text = caption
	button.custom_minimum_size.y = 36.0
	button.add_theme_font_size_override("font_size", 15)
	var normal := Color("#334737") if primary else Color("#223029")
	var hover := Color("#425c44") if primary else Color("#324539")
	button.add_theme_stylebox_override("normal", _panel_style(normal, 8))
	button.add_theme_stylebox_override("hover", _panel_style(hover, 8))
	button.add_theme_stylebox_override("pressed", _panel_style(Color("#48614a"), 8, ACCENT))
	var focus := _panel_style(Color(0, 0, 0, 0), 8, ACCENT)
	focus.set_border_width_all(2)
	button.add_theme_stylebox_override("focus", focus)
	button.add_theme_color_override("font_color", ACCENT if primary else INK)
	button.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	parent.add_child(button)
	return button


func _build_play() -> void:
	_location_card = _panel(_play, PANEL_COLOR, 13)
	_place(_location_card, Vector2.ZERO, Rect2(24, 24, 146, 73))
	_location_card.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var loc_labels := _column(_location_card, 0)
	loc_labels.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_label(loc_labels, "BERLIN", 13, ACCENT)
	_location = _label(loc_labels, "Mitte", 27)
	_location.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS

	_route_card = _panel(_play, PANEL_COLOR, 13)
	_place(_route_card, Vector2(1.0, 0.0), Rect2(-330, 24, 306, 97))
	_route_card.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var route_labels := _column(_route_card, 2)
	route_labels.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_route_status = _label(route_labels, "Stadtroute", 13, ACCENT)
	_next_name = _label(route_labels, "", 21)
	_next_name.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_next_distance = _label(route_labels, "", 14, MUTED)

	var crosshair := ColorRect.new()
	crosshair.color = Color(0.98, 1.0, 0.96, 0.86)
	_play.add_child(crosshair)
	_place(crosshair, Vector2(0.5, 0.5), Rect2(-1, -1, 2, 2))
	crosshair.mouse_filter = Control.MOUSE_FILTER_IGNORE

	var keys := _panel(_play, PANEL_COLOR, 9)
	keys.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_place(keys, Vector2(0.0, 1.0), Rect2(24, -61, 0, 37))
	_control_help = _label(keys, WALK_KEYS, 14, MUTED)
	_refresh_controls()


func _place(control: Control, anchor: Vector2, box: Rect2) -> void:
	control.set_anchor_and_offset(SIDE_RIGHT, anchor.x, box.end.x)
	control.set_anchor_and_offset(SIDE_BOTTOM, anchor.y, box.end.y)
	control.set_anchor_and_offset(SIDE_LEFT, anchor.x, box.position.x)
	control.set_anchor_and_offset(SIDE_TOP, anchor.y, box.position.y)


func _build_menu() -> void:
	var scrim := ColorRect.new()
	scrim.color = Color(0.026, 0.045, 0.035, 0.83)
	_menu.add_child(scrim)
	scrim.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var shell := _panel(_menu, MENU_COLOR, 22)
	shell.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	shell.offset_left = 40
	shell.offset_top = 34
	shell.offset_right = -40
	shell.offset_bottom = -34
	var menu_box := _column(shell, 16)

	var header := HBoxContainer.new()
	menu_box.add_child(header)
	header.add_theme_constant_override("separation", 20)
	var heading := _label(header, "Berlin erkunden", 34)
	heading.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var close := _button(header, "Weiter erkunden")
	close.pressed.connect(func() -> void: set_menu_open(false))

	var body := HBoxContainer.new()
	menu_box.add_child(body)
	body.size_flags_vertical = Control.SIZE_EXPAND_FILL
	body.add_theme_constant_override("separation", 20)

	var left := _column(body, 11)
	left.custom_minimum_size.x = 275.0
	_label(left, "Bezirke · Schnellreise", 16, ACCENT)
	var district_scroll := ScrollContainer.new()
	district_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	district_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	district_scroll.follow_focus = true
	left.add_child(district_scroll)
	_district_list = _column(district_scroll, 5)
	_district_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL

	var district_info := _panel(left, Color("#202f26"), 12)
	var info := _column(district_info, 6)
	_district_name = _label(info, "", 20)
	_district_name.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_district_detail = _label(info, "", 14, MUTED)
	_district_detail.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_travel_button = _button(info, "Dorthin reisen", true)
	_travel_button.pressed.connect(_travel)

	var right := _column(body, 6)
	right.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var map_actions := HBoxContainer.new()
	right.add_child(map_actions)
	_city_button = _button(map_actions, "Stadtkarte")
	_city_button.toggle_mode = true
	_city_button.pressed.connect(func() -> void: _focus_route(false))
	_route_button = _button(map_actions, "Route")
	_route_button.toggle_mode = true
	_route_button.pressed.connect(func() -> void: _focus_route(true))
	var footer := _label(map_actions, "M / Esc  Schließen", 14, MUTED)
	footer.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	footer.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT

	_map = MapView.new()
	_map.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_map.size_flags_vertical = Control.SIZE_EXPAND_FILL
	right.add_child(_map)
	_map.district_selected.connect(_select_district)
	var actions := HBoxContainer.new()
	actions.add_theme_constant_override("separation", 8)
	right.add_child(actions)
	_water_access_button = _button(actions, "Zum Spreeufer", true)
	_water_access_button.visible = _water_access_enabled
	_water_access_button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_water_access_button.pressed.connect(func() -> void:
		travel_requested.emit("spreeufer")
		set_menu_open(false)
	)
	var reset := _button(actions, "Zum Startpunkt zurück")
	reset.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	reset.pressed.connect(func() -> void:
		reset_requested.emit()
		set_menu_open(false)
	)


func _refresh_catalog() -> void:
	for child in _district_list.get_children():
		_district_list.remove_child(child)
		child.queue_free()
	_district_buttons.clear()
	for district: Dictionary in _districts:
		var id: String = district["id"]
		var button := _button(_district_list, district["name"])
		button.alignment = HORIZONTAL_ALIGNMENT_LEFT
		button.toggle_mode = true
		button.pressed.connect(_select_district.bind(id))
		_district_buttons[id] = button
	_map.districts = _districts
	_map.objectives = _objectives
	_map.map_texture = _map_texture
	_map.map_bounds = _map_bounds
	_route_button.disabled = _objectives.is_empty()
	_focus_route(false)
	_select_district(_selected_id)
	_refresh_route()


func _select_district(id: String) -> void:
	_selected_id = id
	for candidate: String in _district_buttons:
		_district_buttons[candidate].set_pressed_no_signal(candidate == id)
	for district: Dictionary in _districts:
		if district["id"] == id:
			_district_name.text = district["name"]
			var detail := str(district.get("detail", ""))
			_district_detail.visible = not detail.is_empty()
			_district_detail.text = detail
			break
	_travel_button.disabled = id.is_empty()
	_map.selected_id = id
	_map.queue_redraw()


func _focus_route(focus: bool) -> void:
	_map.route_focus = focus
	_city_button.set_pressed_no_signal(not focus)
	_route_button.set_pressed_no_signal(focus)
	_map.queue_redraw()


func set_menu_open(open: bool) -> void:
	if _menu_open == open:
		return
	_menu_open = open
	_play.visible = not open
	_menu.visible = open
	menu_toggled.emit(open)
	if open and _district_buttons.has(_selected_id):
		_district_buttons[_selected_id].grab_focus.call_deferred()


func _input(event: InputEvent) -> void:
	if not event is InputEventKey or not event.pressed or event.echo:
		return
	if event.physical_keycode == KEY_M or event.keycode in [KEY_M, KEY_ESCAPE]:
		set_menu_open(not _menu_open)
		get_viewport().set_input_as_handled()


func _travel() -> void:
	if not _selected_id.is_empty():
		travel_requested.emit(_selected_id)
		set_menu_open(false)


func enable_water_access(enabled: bool) -> void:
	_water_access_enabled = enabled
	if is_instance_valid(_water_access_button):
		_water_access_button.visible = enabled


func update_swimming(swimming: bool) -> void:
	_swimming = swimming
	if not swimming:
		_underwater = false
	_refresh_controls()


func update_underwater(underwater: bool) -> void:
	_underwater = underwater
	_refresh_controls()


func _refresh_controls() -> void:
	if not is_instance_valid(_control_help):
		return
	if _swimming:
		var status := "Unter Wasser" if _underwater else "Im Wasser"
		_control_help.text = "%s   ·   WASD  Schwimmen   ·   Leertaste  Aufsteigen   ·   C  Tauchen   ·   M  Karte   ·   R  Startpunkt" % status
		_control_help.add_theme_color_override("font_color", Color("#cee8ed"))
	else:
		_control_help.text = WALK_KEYS
		_control_help.add_theme_color_override("font_color", MUTED)


func update_frame(district_name: String, world_position: Vector3, player_yaw: float) -> void:
	_position = world_position
	_yaw = player_yaw
	if not is_node_ready():
		return
	if not district_name.is_empty() and _location.text != district_name:
		_location.text = district_name
		var font := _location.get_theme_font("font")
		var pixels := font.get_string_size(district_name, HORIZONTAL_ALIGNMENT_LEFT, -1, 27).x
		_location_card.offset_right = 24.0 + clampf(ceilf(pixels) + 32.0, 146.0, 421.0)
	_map.player_position = world_position
	_map.player_yaw = player_yaw
	if _menu_open:
		_map.queue_redraw()
		return
	if _next < _objectives.size():
		var objective: Dictionary = _objectives[_next]
		var point: Vector3 = objective["position"]
		if Vector2(point.x, point.z).distance_to(Vector2(world_position.x, world_position.z)) <= float(objective.get("radius", 12.0)):
			_next += 1
			objective_reached.emit(objective["id"])
			if _next == _objectives.size():
				route_completed.emit()
	_refresh_route()


func _refresh_route() -> void:
	_route_card.visible = not _objectives.is_empty()
	if _objectives.is_empty():
		return
	_map.next_objective = _next
	_route_status.text = "Stadtroute   %d/%d" % [_next, _objectives.size()]
	if _next == _objectives.size():
		_next_name.text = "Route abgeschlossen"
		_next_distance.text = "Alle Orte besucht."
		return
	var objective: Dictionary = _objectives[_next]
	var point: Vector3 = objective["position"]
	var delta := Vector2(point.x - _position.x, point.z - _position.z)
	var bearing := wrapf(atan2(delta.x, -delta.y) + _yaw, -PI, PI)
	var arrows := ["↑", "↗", "→", "↘", "↓", "↙", "←", "↖"]
	var arrow: String = arrows[posmod(roundi(bearing / (PI / 4.0)), 8)]
	var distance := "%.1f km" % (delta.length() / 1000.0) if delta.length() >= 1000.0 else "%d m" % roundi(delta.length())
	_next_name.text = objective["name"]
	_next_distance.text = "%s   %s" % [arrow, distance]
