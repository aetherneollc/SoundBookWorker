"""Offline casting and location scouting from the installed production art."""
import json
import re
from functools import lru_cache
from pathlib import Path

from asset_era_gate import PRODUCTION_PROFILES, infer_asset_tags, validate_asset_for_theme

LICENSES = {"CC0-1.0", "generated", "generated_internal", "project-original"}
ERAS = {"urban":"modern", "apocalypse":"post_apoc", "ming":"ming_1644"}
ROLES = {
    "lin_mo":"年轻 青年 学生 店员 快递员 学徒",
    "elias_dao":"年长 大叔 父亲 老师 老板 店主 经理 记者",
    "tao_xuanqing":"道长 道士 师父 玄清",
    "faceless_clerk":"无脸 怪物 妖怪 非人",
    "ming_courier_r2":"书生 读书人 信使 传令 少年 学徒",
    "ming_ferryman_r2":"船夫 渔夫 船家 老人",
    "ming_soldier_v3":"将军 守军 守卫 明军",
    "qing_bannerman_v3":"清兵 清军 敌军",
    "apoc_survivor_v3":"幸存者 司机 领队",
    "apoc_raider_v3":"掠夺者 守卫 哨兵",
    "moto_rider":"骑手 骑士 车手",
}
PLACES = {
    "ming_city_wall_rain":"城门 城墙 城楼",
    "ming_river_dock":"江边 河岸 码头 渡口 船坞",
    "ming_street_night":"街道 雨巷 小巷 街巷 闹市",
    "apoc_highway_outpost":"公路 哨所 关卡 营地 加油站 哨站",
    "apoc_ruined_street":"废墟 街道 废城 旧城 街区",
    "urban_konbini_night":"雨夜 便利店",
    "office_open_day":"公司 写字楼 工位 办公室",
    "office_night":"公司 写字楼 工位 办公室",
    "classroom_day":"学校 教室 校园",
    "apartment_room_day":"家中 卧室 客厅 家里",
    "apartment_room_night":"家中 卧室 客厅 家里",
    "street_shops_day":"街道 商业街 商店街 街角 街头",
    "snow_street":"雪地 雪街 雪后",
    "desert_grand_highway":"荒漠公路 沙漠公路 荒漠 峡谷",
    "seaside_road_day":"沿海 海岸 海滩 海边",
}
SPECIAL = {"faceless_clerk","tao_xuanqing","moto_rider","qing_bannerman_v3"}
NIGHT = re.compile("凌晨|午夜|深夜|夜晚|夜里|夜间|晚上|雨夜|半夜")


def _read(path):
    try:
        value=json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):
        return {}


def catalog(library: Path) -> dict:
    result={"characters":{}, "scenes":{}}
    for kind in ("character","scene"):
        for path in sorted((Path(library)/(kind+"s")).glob("*/"+kind+".json")):
            folder=path.parent
            key=folder.name
            data=_read(path)
            license_id=_read(folder/"source.json").get("license")
            if not data or license_id not in LICENSES:
                continue
            tags=infer_asset_tags(kind,key,data)
            if tags.get("deprecated"):
                continue
            themes=[theme for theme,era in ERAS.items() if tags["era"] in (era,"universal")
                    and key not in PRODUCTION_PROFILES.get(theme,{}).get("retired",{})
                    and not validate_asset_for_theme(theme,kind,key,data)]
            if kind=="scene" and key=="desert_grand_highway" and not validate_asset_for_theme("apocalypse",kind,key,data):
                themes.append("apocalypse")
            if not themes:
                continue
            base=dict(themes=themes,era=tags["era"],license=license_id,
                      title=data.get("title") or data.get("name") or key,tags=data.get("tags",[]))
            if kind=="character":
                actions=data.get("actions",{})
                if not (folder/"sheet.png").is_file() or not {"idle","walk"}<=actions.keys():
                    continue
                if any(t in PRODUCTION_PROFILES for t in themes):
                    if data.get("style_tier")!="traced_v1" or actions["walk"].get("frames",0)<4 or not actions["walk"].get("stride_px"):
                        continue
                base.update(actions=sorted(actions),gender=data.get("persona",{}).get("gender"),
                            age=data.get("persona",{}).get("age"),name=data.get("name"))
            else:
                if key.startswith(("dramatic_","iso_")) or key.endswith("_departure") or data.get("drive_fpv"):
                    continue
                layers=data.get("layers",[])
                if not layers or any(not (folder/l.get("file","")).is_file() for l in layers):
                    continue
                if not data.get("lanes") or len(data.get("walk_x",[]))!=2:
                    continue
                base.update(time=data.get("time_of_day"),walk_x=data["walk_x"],lanes=data["lanes"],size=data.get("size"))
            result[kind+"s"][key]=base
    return result


def _score_place(key,meta,location,text):
    keywords=set(PLACES.get(key,"").split())|set(meta["tags"])
    title=meta["title"]
    keywords.update(title[i:i+2] for i in range(len(title)-1))
    matched=[k for k in keywords if len(k)>=2 and k in location]
    exact=location in (title,key)
    if not matched and not exact:
        return 0
    night=bool(NIGHT.search(location) or not re.search("白天|早上|清晨|中午|下午",location) and NIGHT.search(text))
    return 5*(location in PLACES.get(key,"").split())+6*("雨夜" in location and "雨夜" in title)+100*exact+10*max(map(len,matched),default=1)+len(matched)+3*(night==(meta["time"]=="night" or key.endswith("_night")))


def choose(library: Path, text: str, theme: str, people: list[str], locations: list[str]) -> dict:
    if theme not in ERAS or len(set(people))!=len(people) or any(not n.strip() for n in people):
        raise ValueError("不支持的题材或角色名重复、为空")
    data=catalog(library)
    warnings=[]
    chars={k:m for k,m in data["characters"].items() if theme in m["themes"]}
    places={k:m for k,m in data["scenes"].items() if theme in m["themes"]}
    choices=[]
    for i,name in enumerate(people):
        context=name+" "+" ".join(re.findall(r"[^，。！？、；\n]{0,5}"+re.escape(name)+r"[^，。！？、；\n]{0,6}",text))
        titles=" ".join(re.findall(r"[^，。！？、；和与及\s]{1,6}(?="+re.escape(name)+")",text))
        female=bool(re.search("女主|女孩|女士|少女|姐姐|母亲|妹妹|婆婆|女儿",context))
        options={}
        for key,m in chars.items():
            known=name in (key,m["name"],m["title"])
            role=any(k in context for k in ROLES.get(key,"").split())
            if key in SPECIAL and not (known or role):
                continue
            if female and m["gender"]!="f":
                continue
            explicit=any(titles.endswith(k) or k in titles.split() for k in ROLES.get(key,"").split())
            score=100*known+50*explicit+25*role+4*("talk" in m["actions"])+2*("look_around" in m["actions"])
            score+=3*(key=="lin_mo" and i==0)+5*(key=="elias_dao" and name.startswith("老"))
            options[key]=score
        choices.append(options)
    @lru_cache(None)
    def assign(i,used):
        if i==len(people):
            return 0,()
        best=(-1,())
        for key,score in choices[i].items():
            if key not in used:
                subtotal,rest=assign(i+1,used|{key})
                if subtotal>=0 and subtotal+score>best[0]:
                    best=(subtotal+score,(key,)+rest)
        return best
    score,selected=assign(0,frozenset())
    if score<0:
        raise ValueError(f"{theme} 缺少合适且不重复的角色素材，需补充或调整角色 {people}")
    cast={}
    for i,key in enumerate(selected):
        person=chars[key]
        voice="Meiyin" if person["gender"]=="f" else ("Junhao","Zhiming","Weiguo")[i%3]
        cast[f"p{i}"]=dict(name=people[i],char=key,voice=voice)
        if choices[i][key]<25:
            warnings.append(f"{people[i]} 按题材试配 {person['title']}")
        if "talk" not in person["actions"]:
            warnings.append(f"{people[i]} 缺少 talk 动作")
    selected_places=[]
    for location in locations:
        best=max(places,key=lambda k:_score_place(k,places[k],location,text),default=None)
        if not best or not _score_place(best,places[best],location,text):
            raise ValueError(f"{theme} 无匹配场景素材 {location}")
        selected_places.append(best)
        if location not in (best,places[best]["title"]):
            warnings.append(f"{location} 使用 {places[best]['title']}")
    return dict(cast=cast,places=selected_places,warnings=warnings)
