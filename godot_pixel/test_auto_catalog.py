from pathlib import Path

import pytest

from auto_catalog import catalog, choose

LIB = Path(__file__).resolve().parent/"library"


@pytest.mark.parametrize("theme,people,locations,expected", [
    ("urban", ["周远","老许"], ["办公室","走廊","雪后的街道","教室","咖啡馆","街道","海边公路"],
     ["office_open_day","corridor_office","snow_street","classroom_day","cafe_interior","street_shops_day","seaside_road_day"]),
    ("ming", ["信使","船夫"], ["雨巷","城门","码头"],
     ["ming_street_night","ming_city_wall_rain","ming_river_dock"]),
    ("apocalypse", ["司机","守卫"], ["哨站","荒漠公路","废墟街道"],
     ["apoc_highway_outpost","desert_grand_highway","apoc_ruined_street"]),
])
def test_story(theme,people,locations,expected):
    result=choose(LIB,"",theme,people,locations)
    assert result["places"]==expected
    assert len(set(m["char"] for m in result["cast"].values()))==len(people)
    assert [m["name"] for m in result["cast"].values()]==people


def test_prefer_named_actor_and_night():
    result=choose(LIB,"午夜","urban",["安文","林默"],["办公室","公寓"])
    assert result["cast"]["p1"]["char"]=="lin_mo"
    assert result["places"]==["office_night","apartment_room_night"]


def test_missing_or_unlicensed(tmp_path):
    root=tmp_path/"scenes"/"office_night"
    root.mkdir(parents=True)
    (root/"scene.json").write_bytes((LIB/"scenes"/"office_night"/"scene.json").read_bytes())
    (root/"source.json").write_text('{"license":"unknown"}')
    assert not catalog(tmp_path)["scenes"]
    with pytest.raises(ValueError):
        choose(LIB,"","ming",["传令兵"],["空间站"])
    with pytest.raises(ValueError):
        choose(LIB,"","apocalypse",["甲","乙","丙"],["哨站"])
