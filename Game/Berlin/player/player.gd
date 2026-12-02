extends CharacterBody3D

signal reset_requested

const MOVE_SPEED := 5.0
const SPRINT_SPEED := 8.0
const JUMP_SPEED := 5.4
const GRAVITY := 18.0
const ACCELERATION := 32.0
const MOUSE_SENSITIVITY := 0.00225
const PITCH_LIMIT := deg_to_rad(87.0)
const RESET_HEIGHT := -55.0

const INPUT_KEYS := {
	"berlin_forward": [KEY_W, KEY_UP],
	"berlin_backward": [KEY_S, KEY_DOWN],
	"berlin_left": [KEY_A, KEY_LEFT],
	"berlin_right": [KEY_D, KEY_RIGHT],
	"berlin_sprint": [KEY_SHIFT],
	"berlin_jump": [KEY_SPACE],
	"berlin_reset": [KEY_R],
}

@export var controls_enabled := true
@onready var head: Node3D = $Head
@onready var camera: Camera3D = $Head/Camera3D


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
	velocity = Vector3.ZERO
	reset_physics_interpolation()


func get_frame() -> Dictionary:
	return {
		"position": global_position,
		"yaw": rotation.y,
		"pitch": head.rotation.x,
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

	var input := Vector2.ZERO
	if controls_enabled:
		input = Input.get_vector("berlin_left", "berlin_right", "berlin_forward", "berlin_backward")
	var target := transform.basis * Vector3(input.x, 0.0, input.y)
	var sprint := controls_enabled and Input.is_action_pressed("berlin_sprint")
	target *= SPRINT_SPEED if sprint else MOVE_SPEED
	var acceleration := ACCELERATION if is_on_floor() else ACCELERATION * 0.38
	velocity.x = move_toward(velocity.x, target.x, acceleration * delta)
	velocity.z = move_toward(velocity.z, target.z, acceleration * delta)

	if not is_on_floor():
		velocity.y -= GRAVITY * delta
	elif controls_enabled and Input.is_action_just_pressed("berlin_jump"):
		velocity.y = JUMP_SPEED

	move_and_slide()
