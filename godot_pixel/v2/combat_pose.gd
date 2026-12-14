extends RefCounted
# Each profile describes existing full-colour drawings, not replacement art.
# New character.json files can supply the same combat_pose dictionary when
# walk and combat rows share a costume, a waist and a ground registration.
const PROFILES := {
	"tao_xuanqing": {"join": 56, "wide": 0, "brace": 1, "arm": 4,
		"arm_rect": [65, 40, 17, 12], "palm": [77, 44],
		"coat_patch": [[56, 61, 4, 5], [60, 61, 3, 5]]},
	"faceless_clerk": {"join": 60, "wide": 4, "brace": 5,
		"exclude": [66, 60, 10, 16], "ink": ["c4bcb2", "f2eade", "e62036"],
		"plant_early": true},
	"lin_mo": {"join": 65, "wide": 0, "brace": 1},
}

static func _waist(image: Image, y: int) -> int:
	# Midpoint of the contiguous strip crossing the pelvis. Ignore isolated
	# hands / props at either side and reject a damaged or misaligned donor.
	var center := image.get_width() >> 1
	var left := center - 16
	var best := -1
	var width := 4
	for x in range(left, center + 17):
		if image.get_pixel(x, y).a8 != 0:
			continue
		if x - left > width:
			width = x - left
			best = (left + x - 1) >> 1
		left = x + 1
	return best

static func _stance(source: Image, profile: Dictionary, step: int) -> Image:
	if profile.has("coat_patch"):
		# The walk's hanging hand belongs to the donor's torso. Match the
		# surrounding hem texture rather than carrying a second wrist across.
		var cloth := source.duplicate()
		var patch: Array = profile.coat_patch[step]
		var dst := Vector2i(patch[0], patch[1])
		cloth.blit_rect(source, Rect2i(dst + Vector2i(0, 6), Vector2i(patch[2], patch[3])), dst)
		return cloth
	if not profile.has("exclude"):
		return source
	# The hanging fingers on a walk frame are not part of the trouser leg.
	var img := source.duplicate()
	var r: Array = profile.exclude
	for y in range(r[1], r[1] + r[3]):
		for x in range(r[0], r[0] + r[2]):
			if img.get_pixel(x, y).to_html(false) in profile.ink:
				img.set_pixel(x, y, Color.TRANSPARENT)
	return img

static func _palm(original: Image, variant: Image, y: int) -> Vector2i:
	# Legacy atlas hand metadata sometimes points to the hanging off-hand.
	# Measure the actual junction of the two drawings in canonical side view.
	var center := original.get_width() >> 1
	var best := Vector2i(-1, -1)
	var nearest := 10000
	for row in range(30, y):
		for x in range(center - 2, center + 20):
			var pixel := variant.get_pixel(x, row)
			if pixel.a8 == 0 or pixel == original.get_pixel(x, row):
				continue
			var distance := Vector2i(x, row).distance_squared_to(Vector2i(center, 48))
			if distance < nearest:
				best = Vector2i(x, row)
				nearest = distance
	return best

static func _redraw(cell: Dictionary, original: Image, donor: Image, walk: Array,
		profile: Dictionary, drop: int, raised: bool) -> void:
	var src: Image = cell.image
	var join := int(profile.join)
	var body := _waist(original, join - 1)
	var hip := _waist(donor, join + drop)
	if body < 0 or hip < 0 or absi(body - hip) > 10:
		return
	var out := Image.create_empty(src.get_width(), src.get_height(), false, Image.FORMAT_RGBA8)
	# Copy native pixels at full resolution. Hide the extra pelvis rows behind
	# the lowered torso, keeping both shoes on their original ground line.
	out.blit_rect(src, Rect2i(0, 0, src.get_width(), join), Vector2i(0, drop))
	var lower := Rect2i(0, join + drop, src.get_width(), src.get_height() - join - drop)
	out.blit_rect(donor, lower, Vector2i(body - hip, join + drop))
	# Keep the authored accessory where it extends below the waist.
	if src != original:
		for y in range(join, src.get_height() - drop):
			for x in src.get_width():
				var c := src.get_pixel(x, y)
				if c.a8 > 0 and c != original.get_pixel(x, y):
					out.set_pixel(x, y + drop, c)
	if raised and profile.has("arm") and int(profile.arm) < walk.size():
		var palm := _palm(original, src, join)
		if palm.x >= 0:
			var rect: Array = profile.arm_rect
			var grip: Array = profile.palm
			var target := palm + Vector2i(int(rect[0]) - int(grip[0]), int(rect[1]) - int(grip[1]) + drop)
			var source := Rect2i(rect[0], rect[1], rect[2], rect[3])
			var sleeve: Image = walk[int(profile.arm)].image
			# An upraised elbow should follow the shoulder outline. The leftmost
			# edge of the donor swatch includes a little of its original coat.
			for row in source.size.y:
				var inset := maxi(0, 4 - mini(row, source.size.y - 1 - row))
				out.blend_rect(sleeve, Rect2i(source.position.x + inset, source.position.y + row,
					source.size.x - inset, 1), target + Vector2i(inset, row))
	var flip := out.duplicate()
	flip.flip_x()
	cell.image = out
	cell.flip = flip

static func prepare(actor: Dictionary, data: Dictionary) -> void:
	var profile: Dictionary = data.get("combat_pose", PROFILES.get(actor.id, {}))
	if profile.is_empty() or not actor.frames.has("walk"):
		return
	if not data.has("combat_pose") and (data.get("style_tier") != "traced_v1" or actor.cell.y != 96):
		return
	var walk: Array = actor.frames.walk.side
	var join := int(profile.get("join", -1))
	if join < 32 or join + 6 >= actor.foot.y or actor.cell.x < 48:
		return
	var stances := {}
	for key in ["brace", "wide"]:
		if int(profile.get(key, -1)) < 0 or int(profile[key]) >= walk.size():
			return
		stances[key] = _stance(walk[int(profile[key])].image, profile, 0 if key == "wide" else 1)
	# Combat rows only. Faces, turns, walking, held utility poses, and the
	# grounded end of a fall must use the original sheet.
	for action in ["aim", "slash", "parry", "hit", "dodge_back", "stagger"]:
		if not actor.frames.has(action):
			continue
		if profile.has("ink") and action in ["hit", "dodge_back", "stagger"]:
			continue # the resting fingers extend across the cut line
		var base: Array = actor.frames[action].side
		var contact := int(actor.actions[action].get("contact", 0))
		for i in base.size():
			var original: Image = base[i].image
			var wide: bool = action == "slash" and absi(i - contact) <= 1
			wide = wide or (action in ["dodge_back", "hit"] and i > 0 and i < base.size() - 1)
			var drop := 5 if wide else (3 if action == "parry" else 1)
			var planted: bool = profile.get("plant_early", false) and action == "slash"
			if planted:
				drop = 7 if wide else 3
			var donor: Image = stances.wide if wide or planted else stances.brace
			for variant in actor.variant_frames:
				if not action in actor.variant_actions.get(variant, []) or str(variant).begins_with("grip_"):
					continue
				var cells: Array = actor.variant_frames[variant][action].side
				if i < cells.size():
					_redraw(cells[i], original, donor, walk, profile, drop, action in ["aim", "slash", "parry"])
			if action == "dodge_back" or not actor.natural_weapons.is_empty():
				_redraw(base[i], original, donor, walk, profile, drop, false)
