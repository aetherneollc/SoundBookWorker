"""Shared metre model for exterior vehicles and the apocalypse lead.

Side-view logical pixels use the packed survivor body height: 75 px = 1.75 m.
Orthographic shots at the same depth use this scale. Cockpit and three-quarter
views must trace back to the same metres; they must not reuse this pixel ratio
when the camera is perspective.

``door_anchor`` is the feet-waiting point beside the driver door (same y as the
tyre contact). ``door_handle`` is the hand target and is never that ground point.
"""

from __future__ import annotations

import math
from typing import Iterable

PERSON_ID = "apoc_survivor"
PERSON_HEIGHT_M = 1.75
PERSON_HEIGHT_PX = 75
PERSON_HEAD_PX = 12

# Nissan Silvia S15 brochure figures (1999): L 4445, W 1695, H 1285, WB 2525 mm.
# Front tyre 205/55R16 overall diameter 631.9 mm.
# Honda CBR600RR (2021 published): L 2030, W 685, H 1140, WB 1370 mm.
# Front tyre 120/70ZR17 overall diameter 599.8 mm.
# Honda Rebel 500 (published, cockpit-only in this film): L 2205, W 830,
# H 1090, WB 1490 mm, front tyre 130/90-16 overall diameter 640.4 mm.

MODELS: dict[str, dict] = {
    "wasteland_compact_suv": {
        "prop_id": "offroad_suv_side",
        "title": "越野SUV侧视",
        "kind": "suv",
        "era": "post_apoc",
        "world": "apocalypse",
        "source": "虚构紧凑型SUV，尺寸落在任务给定区间内，前后悬与轴距在米和像素上同时闭合",
        "length_m": 4.50,
        "width_m": 1.80,
        "height_m": 1.70,
        "wheelbase_m": 2.65,
        "front_overhang_m": 0.89,
        "rear_overhang_m": 0.96,
        "tire_diameter_m": 0.724,
        "tire_note": "225/65R17 外径 2*0.225*0.65+17*0.0254=0.7243 m，取 0.724 m",
        "door_opening_m": 1.00,
        "sill_m": 0.40,
        "frame_top_m": 1.45,
        "handle_m": 0.98,
        "seat_m": 0.68,
        "eye_m": 1.22,
        "steer_m": 0.80,
        "steer_forward_m": 0.42,
        "hinge_behind_front_axle_m": 0.23,
    },
    "nissan_silvia_s15": {
        "prop_id": "jdm_coupe_side",
        "title": "JDM轿跑侧视",
        "kind": "coupe",
        "era": "modern",
        "world": "modern",
        "source": "Nissan Silvia S15 1999 宣传尺寸；胎径按 205/55R16",
        "length_m": 4.445,
        "width_m": 1.695,
        "height_m": 1.285,
        "wheelbase_m": 2.525,
        "front_overhang_m": 0.905,
        "rear_overhang_m": 1.015,
        "tire_diameter_m": 0.6319,
        "tire_note": "205/55R16 外径 0.2255+0.4064=0.6319 m",
        "door_opening_m": 0.92,
        "sill_m": 0.30,
        "frame_top_m": 1.08,
        "handle_m": 0.78,
        "seat_m": 0.42,
        "eye_m": 1.05,
        "steer_m": 0.72,
        "steer_forward_m": 0.40,
        "hinge_behind_front_axle_m": 0.18,
    },
    "honda_cbr600rr_2021": {
        "prop_id": "sport_moto",
        "title": "运动摩托",
        "kind": "moto",
        "era": "modern",
        "world": "apocalypse",
        "source": "Honda CBR600RR 2021 公开尺寸；前胎 120/70ZR17",
        "length_m": 2.030,
        "width_m": 0.685,
        "height_m": 1.140,
        "wheelbase_m": 1.370,
        "front_overhang_m": 0.0,
        "rear_overhang_m": 0.0,
        "tire_diameter_m": 0.600,
        "tire_note": "120/70ZR17 外径 0.168+0.4318=0.5998 m，取 0.600 m",
        "side_sprite": False,
    },
    "honda_rebel_500": {
        "prop_id": "cruiser_moto",
        "title": "巡航摩托",
        "kind": "moto",
        "era": "modern",
        "world": "apocalypse",
        "source": "Honda Rebel 500 公开尺寸；本片只有驾驶舱，没有侧视道具",
        "length_m": 2.205,
        "width_m": 0.830,
        "height_m": 1.090,
        "wheelbase_m": 1.490,
        "front_overhang_m": 0.0,
        "rear_overhang_m": 0.0,
        "tire_diameter_m": 0.640,
        "tire_note": "130/90-16 外径 0.234+0.4064=0.6404 m，取 0.640 m",
        "side_sprite": False,
    },
}


def px_per_m() -> float:
    return PERSON_HEIGHT_PX / PERSON_HEIGHT_M


def meters_to_px(meters: float) -> int:
    """Half-up rounding onto the shared side-view pixel scale."""
    return int(math.floor(float(meters) * px_per_m() + 0.5))


def px_to_m(pixels: int) -> float:
    return float(pixels) * PERSON_HEIGHT_M / PERSON_HEIGHT_PX


def ratio_error(measured: float, design: float) -> float:
    if design == 0:
        raise ZeroDivisionError("design ratio is 0")
    return abs(float(measured) - float(design)) / abs(float(design))


def _xy(value) -> tuple[int, int]:
    if isinstance(value, dict):
        return int(value["x"]), int(value["y"])
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return int(value[0]), int(value[1])
    raise TypeError(f"expected a point, got {value!r}")


def project_cell_to_world(foot, point, vehicle_x: int, ground_y: int) -> tuple[int, int]:
    """Cell origin is top-left, y grows down. ``foot`` sits on (vehicle_x, ground_y)."""
    fx, fy = _xy(foot)
    px, py = _xy(point)
    return int(vehicle_x) - fx + px, int(ground_y) - fy + py


def moto_side_layout(model_id: str = "honda_cbr600rr_2021") -> dict:
    """Parked sportbike side view. Overhangs split the rounded length so the axle span matches."""
    model = MODELS[model_id]
    if model.get("kind") != "moto":
        raise KeyError(model_id)
    length = meters_to_px(model["length_m"])
    height = meters_to_px(model["height_m"])
    wheelbase = meters_to_px(model["wheelbase_m"])
    rear_oh = max(8, (length - wheelbase) // 2)
    front_oh = length - wheelbase - rear_oh
    diameter = meters_to_px(model["tire_diameter_m"])
    if diameter % 2 == 0:
        diameter -= 1
    pad_x, pad_y = 4, 2
    rear_x = pad_x
    front_x = pad_x + length - 1
    ground_y = pad_y + height - 1
    roof_y = pad_y
    rear_axle = rear_x + rear_oh
    front_axle = rear_axle + wheelbase
    foot = ((rear_axle + front_axle) // 2, ground_y)
    cell = (front_x + 4, ground_y + 3)
    return {
        "model_id": model_id,
        "prop_id": model["prop_id"],
        "title": model["title"],
        "kind": "moto",
        "era": model["era"],
        "world": model["world"],
        "source": model["source"],
        "cell": [cell[0], cell[1]],
        "foot": [foot[0], foot[1]],
        "length_px": length,
        "height_px": height,
        "wheelbase_px": wheelbase,
        "rear_overhang_px": rear_oh,
        "front_overhang_px": front_oh,
        "tire_diameter_px": diameter,
        "wheel_radius": diameter // 2,
        "rear_x": rear_x,
        "front_x": front_x,
        "roof_y": roof_y,
        "ground_y": ground_y,
        "rear_contact": [rear_axle, ground_y],
        "front_contact": [front_axle, ground_y],
        "roof": [(rear_axle + front_axle) // 2, roof_y],
        "shadow_w": max(24, length - 12),
        "design_m": {
            "length_m": model["length_m"],
            "width_m": model["width_m"],
            "height_m": model["height_m"],
            "wheelbase_m": model["wheelbase_m"],
            "tire_diameter_m": model["tire_diameter_m"],
        },
        "tire_note": model.get("tire_note", ""),
    }


def side_layout(model_id: str) -> dict:
    """Integer cell layout. Bumper span, roof-to-contact and axle span match the rounded metres."""
    model = MODELS[model_id]
    if model.get("side_sprite") is False:
        raise KeyError(f"{model_id} has no side-view sprite")
    length = meters_to_px(model["length_m"])
    height = meters_to_px(model["height_m"])
    wheelbase = meters_to_px(model["wheelbase_m"])
    rear_oh = meters_to_px(model["rear_overhang_m"])
    front_oh = length - wheelbase - rear_oh
    if front_oh < 8:
        raise RuntimeError(f"{model_id} front overhang collapsed to {front_oh}px")
    diameter = meters_to_px(model["tire_diameter_m"])
    if diameter % 2 == 0:
        diameter -= 1
    radius = diameter // 2
    pad_x, pad_y = 8, 2
    rear_x = pad_x
    front_x = pad_x + length - 1
    ground_y = pad_y + height - 1
    roof_y = pad_y
    rear_axle = rear_x + rear_oh
    front_axle = rear_axle + wheelbase
    foot = ((rear_axle + front_axle) // 2, ground_y)
    opening = meters_to_px(model["door_opening_m"])
    hinge_x = front_axle - meters_to_px(model["hinge_behind_front_axle_m"])
    latch_x = hinge_x - opening
    frame_top_y = ground_y - meters_to_px(model["frame_top_m"])
    sill_y = ground_y - meters_to_px(model["sill_m"])
    handle = (latch_x + 4, ground_y - meters_to_px(model["handle_m"]))
    stand_x = (latch_x + hinge_x) // 2
    stand = (stand_x, ground_y)
    seat = (stand_x + 4, ground_y - meters_to_px(model["seat_m"]))
    eye = (seat[0], ground_y - meters_to_px(model["eye_m"]))
    steer = (seat[0] + meters_to_px(model["steer_forward_m"]), ground_y - meters_to_px(model["steer_m"]))
    belt_y = roof_y + (26 if model["kind"] == "suv" else 16)
    cell = (front_x + 16, ground_y + 4)
    for name, point in {
        "handle": handle,
        "stand": stand,
        "seat": seat,
        "eye": eye,
        "steer": steer,
        "rear": (rear_axle, ground_y),
        "front": (front_axle, ground_y),
    }.items():
        if not (0 <= point[0] < cell[0] and 0 <= point[1] < cell[1]):
            raise RuntimeError(f"{model_id} {name} {point} outside cell {cell}")
    if handle[1] == stand[1]:
        raise RuntimeError(f"{model_id} handle and stand share a ground y")
    return {
        "model_id": model_id,
        "prop_id": model["prop_id"],
        "title": model["title"],
        "kind": model["kind"],
        "era": model["era"],
        "world": model["world"],
        "source": model["source"],
        "cell": [cell[0], cell[1]],
        "foot": [foot[0], foot[1]],
        "length_px": length,
        "height_px": height,
        "wheelbase_px": wheelbase,
        "front_overhang_px": front_oh,
        "rear_overhang_px": rear_oh,
        "tire_diameter_px": diameter,
        "wheel_radius": radius,
        "rear_x": rear_x,
        "front_x": front_x,
        "roof_y": roof_y,
        "ground_y": ground_y,
        "rear_contact": [rear_axle, ground_y],
        "front_contact": [front_axle, ground_y],
        "roof": [(rear_axle + front_axle) // 2, roof_y],
        "door_hinge": [hinge_x, frame_top_y + 6],
        "door_handle": [handle[0], handle[1]],
        "sill": [stand_x, sill_y],
        "door_frame_top": [stand_x, frame_top_y],
        "seat": [seat[0], seat[1]],
        "driver_eye": [eye[0], eye[1]],
        "steering_center": [steer[0], steer[1]],
        "stand_point": [stand[0], stand[1]],
        "latch_x": latch_x,
        "hinge_x": hinge_x,
        "frame_top_y": frame_top_y,
        "sill_y": sill_y,
        "belt_y": belt_y,
        "shadow_w": max(24, length - 18),
        "design_m": {key: model[key] for key in (
            "length_m", "width_m", "height_m", "wheelbase_m", "tire_diameter_m",
            "front_overhang_m", "rear_overhang_m",
        ) if key in model},
        "tire_note": model.get("tire_note", ""),
    }


def packed_prop_fields(layout: dict) -> dict:
    """Fields merged into prop.json. Points are cell-space, y down."""
    return {
        "cell": list(layout["cell"]),
        "foot": list(layout["foot"]),
        "shadow_w": int(layout["shadow_w"]),
        "seat_space": "cell",
        "seat": {"x": int(layout["seat"][0]), "y": int(layout["seat"][1])},
        "door_anchor": {"x": int(layout["stand_point"][0]), "y": int(layout["stand_point"][1])},
        "door_anchor_role": "feet_beside_driver_door",
        "stand_point": {"x": int(layout["stand_point"][0]), "y": int(layout["stand_point"][1]),
                        "role": "feet_beside_driver_door"},
        "door_handle": {"x": int(layout["door_handle"][0]), "y": int(layout["door_handle"][1]),
                        "role": "hand_on_handle"},
        "landmarks": {
            "space": "cell",
            "origin": "top_left",
            "y_axis": "down",
            "model_id": layout["model_id"],
            "rear_contact": list(layout["rear_contact"]),
            "front_contact": list(layout["front_contact"]),
            "roof": list(layout["roof"]),
            "door_hinge": list(layout["door_hinge"]),
            "door_handle": list(layout["door_handle"]),
            "sill": list(layout["sill"]),
            "door_frame_top": list(layout["door_frame_top"]),
            "seat_surface": list(layout["seat"]),
            "driver_eye": list(layout["driver_eye"]),
            "steering_center": list(layout["steering_center"]),
            "stand_point": list(layout["stand_point"]),
        },
        "realism": {
            "model_id": layout["model_id"],
            "source": layout["source"],
            "person_id": PERSON_ID,
            "person_height_m": PERSON_HEIGHT_M,
            "person_height_px": PERSON_HEIGHT_PX,
            "px_per_m": px_per_m(),
            **layout["design_m"],
            "length_px": layout["length_px"],
            "height_px": layout["height_px"],
            "wheelbase_px": layout["wheelbase_px"],
            "tire_diameter_px": layout["tire_diameter_px"],
            "tire_note": layout["tire_note"],
        },
    }


def design_height_ratio(model_id: str) -> float:
    return PERSON_HEIGHT_M / MODELS[model_id]["height_m"]


def iter_side_models() -> Iterable[str]:
    for model_id, model in MODELS.items():
        if model.get("side_sprite") is not False and model["kind"] in {"suv", "coupe"}:
            yield model_id
