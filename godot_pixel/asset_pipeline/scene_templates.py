"""Scene-pack templates and the first twelve pixel-story locations.

Geometry lives here so ``scene.json`` anchors, state layers and the painter
agree. Master canvas is 320×320. The safe overlap of the landscape crop
(``y = 80..260``) and the portrait crop (``x = 70..250``) is ``x 70..250``,
``y 80..260``. Feet stand on three lanes: far 204, mid 222, near 240.
"""

from __future__ import annotations

TEMPLATES = (
    "street_storefront",
    "room_interior",
    "office",
    "corridor",
    "waterfront_road",
    "open_street",
)

LANES = {"far": 204, "mid": 222, "near": 240}
CAMERA = {"landscape": {"y": 80}, "portrait": {"x": 70}}

# Foreground ground shared by street-facing templates.
# far 204 sits in the sidewalk, mid 222 on the curb face, near 240 on asphalt.
GROUND = {
    "sidewalk": (188, 212),
    "curb": (212, 228),
    "road": (228, 320),
}

# Convenience store shared by the night and dusk plates.
KONBINI = {
    "store": (60, 64, 200, 124),       # x, y, w, h → bottom 188
    "sign": (100, 82, 120, 16),
    "awning": (64, 100, 192, 12),
    "window_l": (76, 118, 56, 60),
    "door": (142, 114, 36, 74),        # center x = 160, bottom = 188
    "window_r": (188, 118, 54, 60),
    "ac": (242, 70),
    "pole": {"file": "occ_pole.png", "pos": (248, 150), "base_y": 216, "size": (18, 67)},
}

SHOPS = {
    "shops": (
        {"x": 18, "w": 90, "kind": "bakery", "awning": 0},
        {"x": 116, "w": 88, "kind": "books", "awning": 1},
        {"x": 212, "w": 92, "kind": "florist", "awning": 2},
    ),
    "sign_y": 86,
    "awning_y": 104,
    "window_y": 120,
    "door": (148, 124, 28, 64),        # center shop door, bottom 188
    "tree": {"file": "occ_tree.png", "pos": (6, 150), "base_y": 214, "size": (34, 65)},
}

SNOW = {
    "canyon": {"y0": 46, "y1": 188, "far_left": 148, "far_right": 176, "near_left": 88, "near_right": 228},
    "lamp": {"file": "occ_lamp.png", "pos": (78, 128), "base_y": 216, "size": (22, 89)},
}

SEA = {
    "horizon": 108,
    "wall": (128, 176),
    "rail": {"file": "occ_rail.png", "pos": (188, 164), "base_y": 216, "size": (78, 53)},
}

ROOM = {
    "ceiling": 36,
    "wall": 180,
    "board": (180, 188),
    "window": (118, 68, 72, 70),
    "door": (74, 104, 34, 76),         # bottom 180
    "bed": (108, 150, 60, 44),
    "desk": {"file": "occ_desk.png", "pos": (176, 164), "base_y": 232, "size": (96, 69)},
    "lamp": (210, 102, 16, 28),
    "rug": (108, 236, 120, 58),
}

CAFE = {
    "ceiling": 34,
    "wall": 176,
    "board": (176, 186),
    "window": (196, 68, 62, 70),
    "door": (74, 100, 32, 76),
    "counter": (108, 112, 132, 48),
    "steam": (168, 90, 26, 20),
    "table": {"file": "occ_table.png", "pos": (118, 178), "base_y": 236, "size": (84, 59)},
    "rug": (96, 214, 140, 78),
}

OFFICE = {
    "ceiling": 34,
    "wall": 168,
    "windows": (118, 46, 124, 50),
    "door": (72, 96, 30, 72),
    "partition": {"file": "occ_partition.png", "pos": (232, 158), "base_y": 230, "size": (22, 73)},
    "monitors": (
        (124, 108, 26, 14), (168, 106, 28, 14), (214, 108, 24, 14),
        (116, 148, 32, 16), (178, 146, 34, 16),
        (142, 186, 40, 18),
    ),
}

OFFICE_NIGHT = {
    "ceiling": 34,
    "wall": 168,
    "windows": (118, 50, 124, 48),
    "door": (72, 98, 30, 70),
    "desk": {"file": "occ_desk.png", "pos": (132, 162), "base_y": 230, "size": (88, 69)},
    "lamp": (168, 148, 20, 22),
    "glow": (118, 50, 124, 48),
}

CLASSROOM = {
    "ceiling": 32,
    "wall": 172,
    "board": (88, 84, 124, 58),
    "door": (220, 100, 30, 72),
    "windows": (16, 62, 52, 86),
    "desk": {"file": "occ_desk.png", "pos": (118, 176), "base_y": 234, "size": (78, 59)},
}

CORRIDOR = {
    "back_y": 176,
    "back_l": 112,
    "back_r": 208,
    "front_l": 0,
    "front_r": 319,
    "elevator": (134, 98, 52, 76),
    "indicator": (148, 84, 24, 12),
    "reader": (214, 126, 14, 20),
    "plant": {"file": "occ_plant.png", "pos": (108, 196), "base_y": 238, "size": (22, 43)},
}


def _anchor(x: int, lane: str, desc: str) -> dict:
    return {"x": x, "lane": lane, "desc": desc}


def _occ(spec: dict) -> dict:
    return {
        "file": spec["file"],
        "kind": spec["file"].removeprefix("occ_").removesuffix(".png"),
        "pos": [int(spec["pos"][0]), int(spec["pos"][1])],
        "base_y": int(spec["base_y"]),
        "size": [int(spec["size"][0]), int(spec["size"][1])],
    }


def _state(key: str, default: str, values: dict, pos: dict) -> dict:
    return {"key": key, "default": default, "values": values, "pos": pos}


def _effect(kind: str, rect=None, period=None) -> dict:
    item = {"type": "effect", "kind": kind}
    if rect is not None:
        item["rect"] = [int(v) for v in rect]
    if period is not None:
        item["period"] = [int(v) for v in period]
    return item


def _konbini(scene_id: str, title: str, time_of_day: str, palette: str, tags: tuple, seed: int) -> dict:
    sign = KONBINI["sign"]
    door = KONBINI["door"]
    return {
        "scene_id": scene_id,
        "title": title,
        "template": "street_storefront",
        "time_of_day": time_of_day,
        "palette": palette,
        "tags": list(tags),
        "variant": "konbini",
        "seed": seed,
        "walk_x": [16, 304],
        "anchors": {
            "door": _anchor(160, "far", "店门口"),
            "window": _anchor(104, "far", "左侧橱窗"),
            "curb": _anchor(120, "mid", "路牙，可以坐"),
            "road_center": _anchor(160, "near", "车道中间"),
            "sidewalk_left": _anchor(86, "far", "左侧人行道"),
            "sidewalk_right": _anchor(214, "far", "右侧人行道"),
        },
        "occluders": [_occ(KONBINI["pole"])],
        "states": [_state("door", "closed", {"closed": None, "open": "state_door_open.png"},
                          {"open": [door[0], door[1]]})],
        "ambient": [_effect("flicker", sign, (40, 160))],
        "layout": KONBINI,
    }


SCENES: list[dict] = [
    _konbini("konbini_night", "深夜便利店门口", "night", "night", ("街道", "便利店", "夜晚"), 11),
    _konbini("konbini_dusk", "黄昏便利店门口", "dusk", "dusk", ("街道", "便利店", "黄昏"), 12),
    {
        "scene_id": "street_shops_day",
        "title": "白昼商店街",
        "template": "street_storefront",
        "time_of_day": "day",
        "palette": "day",
        "tags": ["街道", "店铺", "白天"],
        "variant": "shops",
        "seed": 21,
        "walk_x": [16, 304],
        "anchors": {
            "door": _anchor(162, "far", "书店门口"),
            "window": _anchor(70, "far", "面包店橱窗"),
            "curb": _anchor(140, "mid", "路牙"),
            "road_center": _anchor(160, "near", "车道中间"),
            "sidewalk_left": _anchor(64, "far", "左侧人行道"),
            "sidewalk_right": _anchor(240, "far", "右侧人行道"),
        },
        "occluders": [_occ(SHOPS["tree"])],
        "states": [_state("door", "closed", {"closed": None, "open": "state_door_open.png"},
                          {"open": [SHOPS["door"][0], SHOPS["door"][1]]})],
        "ambient": [],
        "layout": SHOPS,
    },
    {
        "scene_id": "snow_street",
        "title": "雪后的街道",
        "template": "open_street",
        "time_of_day": "day",
        "palette": "snow",
        "tags": ["街道", "雪", "路灯"],
        "variant": "snow",
        "seed": 31,
        "walk_x": [16, 304],
        "anchors": {
            "lamp": _anchor(96, "far", "路灯下"),
            "curb": _anchor(130, "mid", "积雪路牙"),
            "road_center": _anchor(160, "near", "车道中间"),
            "sidewalk_left": _anchor(72, "far", "左侧人行道"),
            "sidewalk_right": _anchor(236, "far", "右侧人行道"),
        },
        "occluders": [_occ(SNOW["lamp"])],
        "states": [],
        "ambient": [_effect("snow", (0, 0, 320, 188))],
        "layout": SNOW,
    },
    {
        "scene_id": "seaside_road_day",
        "title": "海边公路",
        "template": "waterfront_road",
        "time_of_day": "day",
        "palette": "day",
        "tags": ["海边", "公路", "白天"],
        "variant": "sea",
        "seed": 41,
        "walk_x": [16, 304],
        "anchors": {
            "rail": _anchor(200, "mid", "海堤栏杆旁"),
            "curb": _anchor(120, "mid", "路牙"),
            "road_center": _anchor(160, "near", "公路中间"),
            "sidewalk_left": _anchor(80, "far", "堤岸步道"),
            "sidewalk_right": _anchor(250, "far", "堤岸步道右侧"),
        },
        "occluders": [_occ(SEA["rail"])],
        "states": [],
        "ambient": [],
        "layout": SEA,
    },
    {
        "scene_id": "apartment_room_night",
        "title": "夜里的公寓房间",
        "template": "room_interior",
        "time_of_day": "night",
        "palette": "indoor_warm",
        "tags": ["公寓", "室内", "夜晚"],
        "variant": "apartment",
        "seed": 51,
        "walk_x": [28, 292],
        "anchors": {
            "door": _anchor(90, "far", "房门"),
            "window": _anchor(170, "far", "夜窗前"),
            "bed": _anchor(150, "far", "床尾"),
            "desk": _anchor(210, "mid", "书桌前"),
            "center": _anchor(160, "near", "房间中央"),
        },
        "occluders": [_occ(ROOM["desk"])],
        "states": [
            _state("door", "closed", {"closed": None, "open": "state_door_open.png"},
                   {"open": [ROOM["door"][0], ROOM["door"][1]]}),
            _state("lamp", "on", {"on": None, "off": "state_lamp_off.png"},
                   {"off": [ROOM["lamp"][0], ROOM["lamp"][1]]}),
        ],
        "ambient": [_effect("window_glow", ROOM["window"])],
        "layout": ROOM,
    },
    {
        "scene_id": "apartment_room_day",
        "title": "白天的公寓房间",
        "template": "room_interior",
        "time_of_day": "day",
        "palette": "day",
        "tags": ["公寓", "室内", "白天"],
        "variant": "apartment",
        "seed": 52,
        "walk_x": [28, 292],
        "anchors": {
            "door": _anchor(90, "far", "房门"),
            "window": _anchor(170, "far", "窗前"),
            "bed": _anchor(150, "far", "床尾"),
            "desk": _anchor(210, "mid", "书桌前"),
            "center": _anchor(160, "near", "房间中央"),
        },
        "occluders": [_occ(ROOM["desk"])],
        "states": [_state("door", "closed", {"closed": None, "open": "state_door_open.png"},
                          {"open": [ROOM["door"][0], ROOM["door"][1]]})],
        "ambient": [],
        "layout": ROOM,
    },
    {
        "scene_id": "office_open_day",
        "title": "白天的开放办公区",
        "template": "office",
        "time_of_day": "day",
        "palette": "indoor_cool",
        "tags": ["办公室", "工位", "白天"],
        "variant": "office",
        "seed": 61,
        "walk_x": [24, 300],
        "anchors": {
            "door": _anchor(86, "far", "办公室门"),
            "desk_left": _anchor(96, "mid", "左侧工位"),
            "desk_right": _anchor(168, "mid", "中间工位"),
            "screen": _anchor(160, "near", "前排显示器前"),
            "aisle": _anchor(160, "near", "过道"),
        },
        "occluders": [_occ(OFFICE["partition"])],
        "states": [_state("screen", "on", {"on": None, "off": "state_screen_off.png"},
                          {"off": [0, 0]})],
        "ambient": [],
        "layout": OFFICE,
    },
    {
        "scene_id": "office_night",
        "title": "深夜的办公位",
        "template": "office",
        "time_of_day": "night",
        "palette": "night",
        "tags": ["办公室", "夜晚", "台灯"],
        "variant": "office_night",
        "seed": 62,
        "walk_x": [24, 300],
        "anchors": {
            "door": _anchor(86, "far", "办公室门"),
            "desk": _anchor(176, "mid", "亮灯的工位"),
            "window": _anchor(160, "far", "夜窗"),
            "aisle": _anchor(100, "near", "暗过道"),
            "center": _anchor(160, "near", "房间中央"),
        },
        "occluders": [_occ(OFFICE_NIGHT["desk"])],
        "states": [
            _state("door", "closed", {"closed": None, "open": "state_door_open.png"},
                   {"open": [OFFICE_NIGHT["door"][0], OFFICE_NIGHT["door"][1]]}),
            _state("window_glow", "on", {"on": None, "off": "state_window_dim.png"},
                   {"off": list(OFFICE_NIGHT["windows"])[:2]}),
        ],
        "ambient": [_effect("window_glow", OFFICE_NIGHT["glow"])],
        "layout": OFFICE_NIGHT,
    },
    {
        "scene_id": "corridor_office",
        "title": "办公楼电梯走廊",
        "template": "corridor",
        "time_of_day": "day",
        "palette": "indoor_cool",
        "tags": ["走廊", "电梯", "门禁"],
        "variant": "corridor",
        "seed": 71,
        "walk_x": [96, 224],
        "anchors": {
            "elevator": _anchor(160, "far", "电梯门前"),
            "reader": _anchor(196, "mid", "读卡器前"),
            "hall_left": _anchor(118, "far", "走廊左侧"),
            "hall_right": _anchor(202, "far", "走廊右侧"),
            "center": _anchor(160, "mid", "走廊中央"),
        },
        "occluders": [_occ(CORRIDOR["plant"])],
        "states": [
            _state("door", "closed", {"closed": None, "open": "state_door_open.png"},
                   {"open": [CORRIDOR["elevator"][0], CORRIDOR["elevator"][1]]}),
            _state("indicator", "normal", {"normal": None, "alert": "state_indicator_alert.png"},
                   {"alert": [CORRIDOR["indicator"][0], CORRIDOR["indicator"][1]]}),
        ],
        "ambient": [_effect("flicker", CORRIDOR["indicator"], (48, 96))],
        "layout": CORRIDOR,
    },
    {
        "scene_id": "cafe_interior",
        "title": "暖色咖啡馆",
        "template": "room_interior",
        "time_of_day": "day",
        "palette": "indoor_warm",
        "tags": ["咖啡馆", "室内", "吧台"],
        "variant": "cafe",
        "seed": 81,
        "walk_x": [28, 292],
        "anchors": {
            "door": _anchor(90, "far", "咖啡馆门"),
            "counter": _anchor(160, "far", "吧台前"),
            "table": _anchor(156, "near", "卡座桌"),
            "window": _anchor(220, "mid", "窗边"),
            "center": _anchor(150, "mid", "店堂中央"),
        },
        "occluders": [_occ(CAFE["table"])],
        "states": [_state("door", "closed", {"closed": None, "open": "state_door_open.png"},
                          {"open": [CAFE["door"][0], CAFE["door"][1]]})],
        "ambient": [_effect("steam", CAFE["steam"])],
        "layout": CAFE,
    },
    {
        "scene_id": "classroom_day",
        "title": "白天的教室",
        "template": "office",
        "time_of_day": "day",
        "palette": "day",
        "tags": ["教室", "黑板", "白天"],
        "variant": "classroom",
        "seed": 91,
        "walk_x": [24, 300],
        "anchors": {
            "door": _anchor(235, "far", "教室门"),
            "board": _anchor(160, "far", "讲台前"),
            "desk": _anchor(150, "mid", "前排课桌"),
            "window": _anchor(40, "mid", "靠窗"),
            "aisle": _anchor(200, "near", "过道"),
        },
        "occluders": [_occ(CLASSROOM["desk"])],
        "states": [_state("door", "closed", {"closed": None, "open": "state_door_open.png"},
                          {"open": [CLASSROOM["door"][0], CLASSROOM["door"][1]]})],
        "ambient": [],
        "layout": CLASSROOM,
    },
]

SCENE_BY_ID = {scene["scene_id"]: scene for scene in SCENES}

# Kolors is only asked for distant sky / water. People, letters and brands are banned.
AI_PLATES = {
    "konbini_night": {
        "seed": 12031,
        "prompt": (
            "matte painting of a clear night sky over a quiet city, deep indigo to muted purple gradient, "
            "a handful of sharp stars, low distant rooftop silhouettes only along the bottom edge, "
            "no people, no faces, no text, no letters, no logos, no shop signs, no watermark"
        ),
    },
    "seaside_road_day": {
        "seed": 12041,
        "prompt": (
            "matte painting of a bright daytime ocean horizon, clear blue sky with soft cumulus clouds, "
            "sparkling blue water, a thin distant island, no people, no boats with names, "
            "no text, no letters, no logos, no watermark"
        ),
    },
    "snow_street": {
        "seed": 12051,
        "prompt": (
            "matte painting of an overcast winter sky, pale blue-gray clouds, soft snow haze, "
            "distant snow-covered rooftops only along the bottom edge, "
            "no people, no faces, no text, no letters, no logos, no watermark"
        ),
    },
}

AI_NEGATIVE = (
    "person, people, human, face, crowd, animal, text, letter, word, logo, watermark, "
    "brand, signage, subtitle, frame, border, blurry"
)


def get_scene(scene_id: str) -> dict:
    try:
        return SCENE_BY_ID[scene_id]
    except KeyError:
        known = ", ".join(SCENE_BY_ID)
        raise KeyError(f"unknown scene {scene_id!r}; known: {known}") from None


def scene_document(spec: dict, roles: dict) -> dict:
    """Build ``scene.json`` from a template spec and palette role strings."""
    states = {}
    for state in spec["states"]:
        values = {}
        for name, filename in state["values"].items():
            if filename is None:
                values[name] = None
            else:
                values[name] = {"file": filename, "pos": [int(v) for v in state["pos"][name]]}
        states[state["key"]] = {"default": state["default"], "values": values}
    return {
        "schema_version": 1,
        "scene_id": spec["scene_id"],
        "title": spec["title"],
        "template": spec["template"],
        "time_of_day": spec["time_of_day"],
        "palette": spec["palette"],
        "tags": list(spec["tags"]),
        "size": [320, 320],
        "layers": [{"file": "bg.png", "z": "back"}],
        "occluders": [
            {"file": item["file"], "pos": list(item["pos"]), "base_y": int(item["base_y"])}
            for item in spec["occluders"]
        ],
        "lanes": dict(LANES),
        "walk_x": [int(spec["walk_x"][0]), int(spec["walk_x"][1])],
        "camera_default": {"landscape": dict(CAMERA["landscape"]), "portrait": dict(CAMERA["portrait"])},
        "anchors": {
            name: {"x": int(anchor["x"]), "lane": anchor["lane"], "desc": anchor["desc"]}
            for name, anchor in spec["anchors"].items()
        },
        "states": states,
        "ambient": [dict(item) for item in spec["ambient"]],
        "light": {
            "shadow": roles.get("shadow", "#00000066"),
            "actor_tint": roles.get("actor_tint", "#ffffff"),
        },
    }


def _validate() -> None:
    if len(SCENES) != 12 or len(SCENE_BY_ID) != 12:
        raise RuntimeError("expected 12 unique scenes")
    for spec in SCENES:
        if spec["template"] not in TEMPLATES:
            raise RuntimeError(f"{spec['scene_id']} template {spec['template']}")
        lo, hi = spec["walk_x"]
        if not (0 <= lo < hi <= 320):
            raise RuntimeError(f"{spec['scene_id']} walk_x")
        for name, anchor in spec["anchors"].items():
            if anchor["lane"] not in LANES:
                raise RuntimeError(f"{spec['scene_id']} anchor {name} lane")
            if not lo <= anchor["x"] <= hi:
                raise RuntimeError(f"{spec['scene_id']} anchor {name} x {anchor['x']} outside walk_x")
        for occ in spec["occluders"]:
            top, base = occ["pos"][1], occ["base_y"]
            height = occ["size"][1]
            if top + height - 1 != base:
                raise RuntimeError(
                    f"{spec['scene_id']} {occ['file']} foot {top + height - 1} != base_y {base}"
                )
            if not 0 <= base <= 320:
                raise RuntimeError(f"{spec['scene_id']} base_y")


_validate()
