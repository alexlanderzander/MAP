extends CharacterBody3D

signal reset_requested
signal swimming_changed(swimming: bool)
signal underwater_changed(underwater: bool)

const MOVE_SPEED := 5.0
const SPRINT_SPEED := 8.0
const JUMP_SPEED := 5.4
const GRAVITY := 18.0
const ACCELERATION := 32.0
const MOUSE_SENSITIVITY := 0.00225
const PITCH_LIMIT := deg_to_rad(87.0)
const RESET_HEIGHT := -55.0
const SWIM_ENTER_DEPTH := 0.55
const SWIM_EXIT_DEPTH := 0.32
const SWIM_SPEED := 2.9
const SWIM_ACCELERATION := 13.0
const SWIM_FLOAT_DEPTH := 1.36
const SWIM_ASCEND_DEPTH := 0.70
const SWIM_DIVE_DEPTH := 2.75
const SWIM_VERTICAL_SPEED := 2.6

const INPUT_KEYS := {
	"berlin_forward": [KEY_W, KEY_UP],
	"berlin_backward": [KEY_S, KEY_DOWN],
	"berlin_left": [KEY_A, KEY_LEFT],
	"berlin_right": [KEY_D, KEY_RIGHT],
	"berlin_sprint": [KEY_SHIFT],
	"berlin_jump": [KEY_SPACE],
	"berlin_dive": [KEY_C],
	"berlin_reset": [KEY_R],
}

@export var controls_enabled := true
@onready var head: Node3D = $Head
@onready var camera: Camera3D = $Head/Camera3D
var water_surface_at: Callable
var is_swimming := false
var is_underwater := false


func _ready() -> void:
	for action in INPUT_KEYS:
		if InputMap.has_action(action):
			continue
		InputMap.add_action(action)
		for physical_key in INPUT_KEYS[action]:
			var event := InputEventKey.new()
			event.physical_keycode = physical_key
			InputMap.action_add_event(action, event)
	set_controls_enabled(controls_enabled)


func set_controls_enabled(enabled: bool) -> void:
	controls_enabled = enabled
	if not enabled:
		velocity.x = 0.0
		velocity.z = 0.0
	if DisplayServer.get_name() != "headless":
		Input.mouse_mode = Input.MOUSE_MODE_CAPTURED if enabled else Input.MOUSE_MODE_VISIBLE


func teleport_to(world_position: Vector3, yaw_radians := 0.0) -> void:
	global_position = world_position
	rotation.y = yaw_radians
	if is_node_ready():
		head.rotation.x = 0.0
	_set_swimming(false)
	_set_underwater(false)
	velocity = Vector3.ZERO
	reset_physics_interpolation()


func get_frame() -> Dictionary:
	return {
		"position": global_position,
		"yaw": rotation.y,
		"pitch": head.rotation.x,
		"swimming": is_swimming,
		"underwater": is_underwater,
	}


func _unhandled_input(event: InputEvent) -> void:
	if not controls_enabled:
		return
	if event is InputEventMouseMotion and Input.mouse_mode == Input.MOUSE_MODE_CAPTURED:
		rotation.y = wrapf(rotation.y - event.relative.x * MOUSE_SENSITIVITY, -PI, PI)
		head.rotation.x = clampf(head.rotation.x - event.relative.y * MOUSE_SENSITIVITY, -PITCH_LIMIT, PITCH_LIMIT)
	elif event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT and event.pressed:
		if Input.mouse_mode != Input.MOUSE_MODE_CAPTURED:
			set_controls_enabled(true)


func _physics_process(delta: float) -> void:
	if global_position.y < RESET_HEIGHT:
		reset_requested.emit()
		return
	if controls_enabled and Input.is_action_just_pressed("berlin_reset"):
		reset_requested.emit()
		return
	var water_level := _surface_height()
	var swim_threshold := SWIM_EXIT_DEPTH if is_swimming else SWIM_ENTER_DEPTH
	_set_swimming(is_finite(water_level) and water_level - global_position.y >= swim_threshold)

	var input := Vector2.ZERO
	if controls_enabled:
		input = Input.get_vector("berlin_left", "berlin_right", "berlin_forward", "berlin_backward")
	var direction := transform.basis * Vector3(input.x, 0.0, input.y)
	if is_swimming:
		_swim(direction, water_level, delta)
	else:
		_walk(direction, delta)
	move_and_slide()
	_set_underwater(is_swimming and head.global_position.y < water_level - 0.05)


func _walk(direction: Vector3, delta: float) -> void:
	var sprint := controls_enabled and Input.is_action_pressed("berlin_sprint")
	var target := direction * (SPRINT_SPEED if sprint else MOVE_SPEED)
	var acceleration := ACCELERATION if is_on_floor() else ACCELERATION * 0.38
	_move_horizontal(target, acceleration * delta)

	if not is_on_floor():
		velocity.y -= GRAVITY * delta
	elif controls_enabled and Input.is_action_just_pressed("berlin_jump"):
		velocity.y = JUMP_SPEED


func _swim(direction: Vector3, water_level: float, delta: float) -> void:
	_move_horizontal(direction * SWIM_SPEED, SWIM_ACCELERATION * delta)
	var depth := SWIM_FLOAT_DEPTH
	if controls_enabled and Input.is_action_pressed("berlin_jump"):
		depth = SWIM_ASCEND_DEPTH
	elif controls_enabled and Input.is_action_pressed("berlin_dive"):
		depth = SWIM_DIVE_DEPTH
	var error := water_level - depth - global_position.y
	var target_speed := clampf(error * 4.0, -SWIM_VERTICAL_SPEED, SWIM_VERTICAL_SPEED)
	velocity.y = move_toward(velocity.y, target_speed, SWIM_ACCELERATION * delta)


func _move_horizontal(target: Vector3, step: float) -> void:
	velocity.x = move_toward(velocity.x, target.x, step)
	velocity.z = move_toward(velocity.z, target.z, step)


func _surface_height() -> float:
	if water_surface_at.is_valid():
		return float(water_surface_at.call(global_position.x, global_position.z))
	return -INF


func _set_swimming(swimming: bool) -> void:
	if is_swimming == swimming:
		return
	is_swimming = swimming
	motion_mode = MOTION_MODE_FLOATING if swimming else MOTION_MODE_GROUNDED
	if swimming:
		velocity.y = clampf(velocity.y, -SWIM_VERTICAL_SPEED, SWIM_VERTICAL_SPEED)
	swimming_changed.emit(swimming)


func _set_underwater(underwater: bool) -> void:
	if is_underwater == underwater:
		return
	is_underwater = underwater
	underwater_changed.emit(underwater)
