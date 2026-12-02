extends SceneTree
## Load packaged atlases and assert the actions declared in the asset lock.

func _initialize() -> void:
	var requirements: Variant = JSON.parse_string(FileAccess.get_file_as_string("res://verify.json"))
	if not requirements is Array or requirements.is_empty():
		_fail("Missing SpriteFrames requirements")
		return
	for requirement in requirements:
		var frames := ResourceLoader.load("res://" + String(requirement["path"]), "SpriteFrames") as SpriteFrames
		if frames == null:
			_fail("Cannot load SpriteFrames " + String(requirement["path"]))
			return
		for action: String in requirement["animations"]:
			var expected := int(requirement["animations"][action])
			if not frames.has_animation(action) or frames.get_frame_count(action) != expected:
				_fail("Wrong frame count for " + action + " in " + String(requirement["path"]))
				return
			for index in range(expected):
				var atlas_frame := frames.get_frame_texture(action, index) as AtlasTexture
				if atlas_frame == null or atlas_frame.atlas == null or atlas_frame.get_size().x <= 0:
					_fail("Invalid atlas frame for " + action)
					return
	print("PIXEL_ASSET_VERIFY_OK")
	quit()


func _fail(message: String) -> void:
	printerr(message)
	quit(1)
