extends Node3D
## Standalone exploration world in the local, metre-scale Berlin frame.

const TerrainWorld = preload("res://world/terrain.gd")
const BuildingWorld = preload("res://world/buildings.gd")
const ExactCity = preload("res://world/exact_city.gd")
const NativeDetails = preload("res://world/monbijou.gd")
const SpreeWorld = preload("res://world/spree.gd")
const PLAYER_SCENE := preload("res://player/player.tscn")
const HUD_SCENE := preload("res://ui/game_hud.tscn")
const OVERVIEW_PATH := "res://assets/terrain/overview.jpg"
const BOUNDS := Rect2(-23500, -24652, 49152, 49152)
const SPAWN_OFFSET := 0.14

var terrain: TerrainWorld
var city: BuildingWorld
var exact_city: ExactCity
var details: NativeDetails
var water: SpreeWorld
var player
var hud
var districts: Array = []
var route: Array = []
var markers: Dictionary = {}
var spawn := Vector3.ZERO
var spawn_yaw := 0.0
var ready_for_input := false


func _ready() -> void:
	call_deferred("_boot")


func _json(path: String) -> Variant:
	return JSON.parse_string(FileAccess.get_file_as_string(path))


func _boot() -> void:
	water = SpreeWorld.new()
	water.name = "BerlinSpree"
	add_child(water)
	if not water.setup():
		return _fail("Die Daten für den Spreeabschnitt fehlen.")
	terrain = TerrainWorld.new()
	terrain.name = "BerlinTerrain"
	add_child(terrain)
	if not terrain.setup(water.bed_vertices):
		return _fail("Gelände konnte nicht geladen werden.")
	water.fit_ramps(terrain.height_at)
	details = NativeDetails.new()
	details.name = "BerlinDetails"
	add_child(details)
	details.fit_approaches(terrain.height_at)
	city = BuildingWorld.new()
	city.name = "BerlinBuildings"
	add_child(city)
	if not city.setup("res://assets/city/manifest.json", terrain.height_at, details.exclude_building):
		return _fail("Gebäudekatalog konnte nicht geladen werden.")
	var exact_layer := ExactCity.new()
	exact_layer.name = "BerlinLoD2"
	if exact_layer.setup(city):
		add_child(exact_layer)
		exact_city = exact_layer
	else:
		exact_layer.free()
	var source: Variant = _json("res://data/districts.json")
	var places: Variant = _json("res://data/monbijou_route.json")
	if not source is Array or source.size() != 12 or not places is Dictionary:
		return _fail("Die Ortsdaten fehlen.")
	for row: Dictionary in source:
		districts.append({"id": row.id, "name": row.name, "position": Vector3(row.x, 0, row.z)})
	route = places.get("checkpoints", [])
	if route.size() != 9:
		return _fail("Die Monbijouroute fehlt.")
	for row: Dictionary in route:
		if row.kind == "ground":
			row.y = _ground_at(float(row.x), float(row.z))
	_make_atmosphere()
	player = PLAYER_SCENE.instantiate()
	player.controls_enabled = false
	player.water_surface_at = water.surface_at
	add_child(player)
	player.camera.far = 7400.0
	hud = HUD_SCENE.instantiate()
	add_child(hud)
	var overview := load(OVERVIEW_PATH) as Texture2D
	var objectives := [_objective("sued_mitte", "Südlicher Brückenbogen"),
		_objective("museumsinsel", "Museumsinsel"),
		_objective("nord_mitte", "Nördlicher Überbau"),
		_objective("monbijoupark", "Monbijoupark")]
	hud.configure(districts, objectives, overview, BOUNDS)
	hud.enable_water_access(true)
	player.swimming_changed.connect(hud.update_swimming)
	player.underwater_changed.connect(hud.update_underwater)
	_make_markers(objectives)
	hud.objective_reached.connect(func(id):
		var marker: Node3D = markers.get(id)
		if is_instance_valid(marker):
			marker.hide())
	hud.travel_requested.connect(_travel)
	hud.reset_requested.connect(_reset)
	hud.menu_toggled.connect(func(open): player.set_controls_enabled(ready_for_input and not open))
	player.reset_requested.connect(_reset)

	var entrance := _point(route[0])
	var first := _point(route[1])
	spawn_yaw = _heading(entrance, first)
	if not _move_to(entrance, spawn_yaw):
		return _fail("Der Spielstart an der Monbijoubrücke ist blockiert.")
	ready_for_input = true
	player.set_controls_enabled(true)
	if OS.get_cmdline_user_args().has("--self-test"):
		_self_test()
	else:
		for argument: String in OS.get_cmdline_user_args():
			if argument.begins_with("--capture="):
				_capture(argument.trim_prefix("--capture="))
			elif argument.begins_with("--capture-spree="):
				_travel("spreeufer")
				player.rotation.y = _heading(player.position, water.cross_section + Vector3(-72, 0, -12))
				player.head.rotation.x = deg_to_rad(-4.0)
				_capture(argument.trim_prefix("--capture-spree="))


func _point(row: Dictionary) -> Vector3:
	return Vector3(float(row.x), float(row.y), float(row.z))


func _objective(id: String, title: String) -> Dictionary:
	for row: Dictionary in route:
		if row.id == id:
			return {"id": id, "name": title, "position": _point(row), "radius": 4.0}
	return {}


func _heading(a: Vector3, b: Vector3) -> float:
	var delta := b - a
	return atan2(-delta.x, -delta.z)


func _make_atmosphere() -> void:
	var sky_material := ProceduralSkyMaterial.new()
	sky_material.sky_top_color = Color("#6a98b4")
	sky_material.sky_horizon_color = Color("#cbd6d6")
	sky_material.ground_bottom_color = Color("#5e6762")
	sky_material.ground_horizon_color = Color("#a5b2ae")
	var sky := Sky.new()
	sky.sky_material = sky_material
	var environment := Environment.new()
	environment.background_mode = Environment.BG_SKY
	environment.sky = sky
	environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.ambient_light_color = Color("#ced9dd")
	environment.ambient_light_energy = 0.42
	environment.ambient_light_sky_contribution = 0.0
	environment.fog_enabled = true
	environment.fog_mode = Environment.FOG_MODE_DEPTH
	environment.fog_depth_begin = 1920
	environment.fog_depth_end = 6900
	environment.fog_density = 0.7
	environment.fog_light_color = Color("#b9c9cd")
	var world_environment := WorldEnvironment.new()
	world_environment.environment = environment
	add_child(world_environment)
	var sunlight := DirectionalLight3D.new()
	sunlight.rotation_degrees = Vector3(-48, -47, 0)
	sunlight.light_color = Color("#fff2df")
	sunlight.light_energy = 0.82
	sunlight.shadow_enabled = true
	sunlight.directional_shadow_max_distance = 145
	add_child(sunlight)


func _make_markers(objectives: Array) -> void:
	var material := StandardMaterial3D.new()
	material.albedo_color = Color("#f0dc9e")
	material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	for item: Dictionary in objectives:
		var marker := MeshInstance3D.new()
		var diamond := PrismMesh.new()
		diamond.size = Vector3(0.58, 0.9, 0.58)
		marker.mesh = diamond
		marker.material_override = material
		marker.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		marker.position = item.position + Vector3(0, 2.45, 0)
		marker.rotation.y = PI / 4
		add_child(marker)
		markers[item.id] = marker


func _process(_delta: float) -> void:
	if not ready_for_input:
		return
	var position: Vector3 = player.global_position
	if not BOUNDS.grow(-1.0).has_point(Vector2(position.x, position.z)):
		_reset()
		return
	terrain.update_at(position)
	city.update_at(position)
	if exact_city:
		exact_city.update_at(position)
	hud.update_frame(_nearest_district(position), position, player.rotation.y)


func _nearest_district(position: Vector3) -> String:
	var name := ""
	var distance := INF
	for district: Dictionary in districts:
		var center: Vector3 = district.position
		var candidate := Vector2(position.x, position.z).distance_squared_to(Vector2(center.x, center.z))
		if candidate < distance:
			distance = candidate
			name = district.name
	return name


func _safe_spawn(desired: Vector3) -> Vector3:
	for offset in [0, 3, 6, 12, 21, 33, 54, 72]:
		var steps := 1 if offset == 0 else 16
		for i in range(steps):
			var angle := TAU * float(i) / float(steps)
			var pos := Vector2(desired.x, desired.z) + Vector2.from_angle(angle) * float(offset)
			if (not BOUNDS.grow(-2.0).has_point(pos) or city.blocked_at(pos.x, pos.y, 0.52)
					or details.exclude_building(pos.x, pos.y, 1.04, 1.04, 0.0)
					or is_finite(water.surface_at(pos.x, pos.y))):
				continue
			return Vector3(pos.x, _ground_at(pos.x, pos.y) + SPAWN_OFFSET, pos.y)
	return Vector3.INF


func _ground_at(x: float, z: float) -> float:
	return maxf(terrain.height_at(x, z), details.approach_height_at(x, z))


func _move_to(desired: Vector3, yaw: float) -> bool:
	terrain.sync_at(desired)
	city.sync_at(desired)
	if exact_city:
		exact_city.sync_at(desired)
	var clear := _safe_spawn(desired)
	if not clear.is_finite():
		return false
	spawn = clear
	spawn_yaw = yaw
	player.teleport_to(spawn, yaw)
	return true


func _travel(id: String) -> void:
	if id == "spreeufer":
		var shore := water.bank_spawn()
		_move_to(shore, _heading(shore, water.cross_section))
		return
	for district: Dictionary in districts:
		if district.id == id:
			ready_for_input = false
			_move_to(district.position, 0.0)
			ready_for_input = true
			return


func _reset() -> void:
	player.teleport_to(spawn, spawn_yaw)


func _fail(message: String) -> void:
	push_error(message)
	get_tree().quit(1)


func _settle(frames: int) -> void:
	for i in range(frames):
		await get_tree().physics_frame


func _bridge_matches(checkpoint: Dictionary) -> bool:
	var path := _point(checkpoint)
	var query := PhysicsRayQueryParameters3D.create(path + Vector3(0, 0.33, 0), path - Vector3(0, 0.20, 0), 1)
	var hit := get_world_3d().direct_space_state.intersect_ray(query)
	return not hit.is_empty() and str(hit.collider.name) == str(checkpoint.model) and absf(hit.position.y - path.y) < 0.12


func _walk(checkpoints: Array) -> bool:
	Input.action_press("berlin_forward")
	for checkpoint: Dictionary in checkpoints:
		var goal := _point(checkpoint)
		var reached := false
		for step in range(520):
			await get_tree().physics_frame
			var current: Vector3 = player.global_position
			var delta := Vector2(current.x - goal.x, current.z - goal.z).length()
			if delta < minf(0.58, float(checkpoint.radius)):
				reached = absf(current.y - goal.y) < 0.7
				break
			player.rotation.y = _heading(current, goal)
		if not reached:
			Input.action_release("berlin_forward")
			push_error("Fußroute blockiert bei %s, Spieler %s, Ziel %s" % [checkpoint.id, player.global_position, goal])
			return false
	Input.action_release("berlin_forward")
	await _settle(16)
	return true


func _self_test() -> void:
	await _settle(24)
	if not player.is_on_floor():
		return _fail("Der Startpunkt liegt nicht auf einer Kollisionsfläche.")
	for checkpoint: Dictionary in route:
		if checkpoint.kind == "deck" and not _bridge_matches(checkpoint):
			return _fail("Brückenkollision fehlt bei " + str(checkpoint.id))
	if not await _walk(route.slice(1)):
		return _fail("Hinweg über beide Monbijoubrücken fehlgeschlagen.")
	var reverse := route.duplicate()
	reverse.reverse()
	if not await _walk(reverse.slice(1)):
		return _fail("Rückweg über beide Monbijoubrücken fehlgeschlagen.")
	if not exact_city:
		return _fail("Der Katalog für die LoD2-Gebäude in Mitte fehlt.")
	for i in range(120):
		if exact_city.stats().active_tiles == 9:
			break
		await get_tree().create_timer(0.03).timeout
	var detail_stats := exact_city.stats()
	if detail_stats.active_tiles != 9 or detail_stats.exact_buildings != 9909 or detail_stats.failed_tiles:
		return _fail("Die neun LoD2-Kacheln konnten nicht vollständig geladen werden: %s" % detail_stats)
	print("BERLIN LOD2 TEST OK: 9 official Mitte tiles, 9909 buildings.")
	for district: Dictionary in districts:
		if not _move_to(district.position, 0):
			return _fail("Kein freier Startpunkt in " + str(district.name))
		await _settle(20)
		if not player.is_on_floor():
			return _fail("Keine Geländekollision in " + str(district.name))
	print("BERLIN SELF-TEST OK: both Monbijou crossings in both directions; all 12 districts ground-tested.")
	if not await _spree_test():
		return _fail("Schwimmroute an der Spree fehlgeschlagen.")
	print("BERLIN SPREE TEST OK: swimming, diving and shore exit.")
	get_tree().quit(0)


func _advance_to(goal: Vector3, frames: int) -> bool:
	Input.action_press("berlin_forward")
	for i in range(frames):
		var current: Vector3 = player.global_position
		if Vector2(current.x - goal.x, current.z - goal.z).length() < 0.45:
			Input.action_release("berlin_forward")
			return true
		player.rotation.y = _heading(current, goal)
		await get_tree().physics_frame
	Input.action_release("berlin_forward")
	push_error("Wegpunkt blockiert, Spieler %s, Ziel %s" % [player.global_position, goal])
	return false


func _spree_test() -> bool:
	_travel("spreeufer")
	await _settle(24)
	var center := water.cross_section
	var bottom := PhysicsRayQueryParameters3D.create(center, center - Vector3(0, 5, 0), 1)
	var hit := get_world_3d().direct_space_state.intersect_ray(bottom)
	if (not player.is_on_floor() or player.is_swimming or hit.is_empty()
			or center.y - hit.position.y < 2.5):
		return false
	if not await _advance_to(center, 950) or not player.is_swimming:
		return false
	Input.action_press("berlin_dive")
	await _settle(68)
	Input.action_release("berlin_dive")
	if not player.is_underwater:
		return false
	Input.action_press("berlin_jump")
	await _settle(85)
	Input.action_release("berlin_jump")
	if not player.is_swimming or player.is_underwater:
		return false
	var wet: Vector2 = water.ramps[1].wet
	if not await _advance_to(Vector3(wet.x, center.y, wet.y), 220):
		return false
	if not await _advance_to(water.bank_spawn(1), 900):
		return false
	await _settle(22)
	return player.is_on_floor() and not player.is_swimming


func _capture(path: String) -> void:
	await _settle(45)
	await RenderingServer.frame_post_draw
	var image := get_viewport().get_texture().get_image()
	if image == null or image.is_empty() or image.save_png(path) != OK:
		return _fail("Die Spielansicht konnte nicht gespeichert werden.")
	print("Berlin Spielaufnahme " + path)
	get_tree().quit(0)
