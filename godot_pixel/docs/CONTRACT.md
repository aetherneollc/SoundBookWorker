# 像素故事模式 · 接口契约

所有并行开发的人和代理都按这份文件对接。改契约要先改这里，再改代码。
标识符、文件名、JSON 字段一律用这里写的拼写。

## 1. 画布和坐标

| 名称 | 逻辑尺寸 | 输出 | 说明 |
| --- | --- | --- | --- |
| 场景母版 master | 320×320 | 不直接输出 | 所有场景图、站位、锚点都用母版坐标，原点在左上角 |
| 横版 landscape | 320×180 | 1280×720（4 倍） | 从母版裁一个 320×180 的窗口，默认 `y=80` |
| 竖版 portrait | 180×320 | 1080×1920（6 倍） | 从母版裁一个 180×320 的窗口，默认 `x=70` |

- 关键内容安全区：母版 `x 70..250`、`y 80..260`，横竖两版都能看到。
- 放大只用最近邻、整数倍。逻辑画布里不允许抗锯齿、半透明边缘、非整数缩放和子像素位置。
- 帧率 24 fps。帧区间一律 `[start_frame, end_frame)`。
- 近景用 2 倍相机：窗口大小减半（横版 160×90，竖版 90×160），整数坐标，夹在母版范围内。

## 2. 深度车道

人物和道具用脚底坐标 `(x, y)` 定位。场景给出三条车道的脚底 y 值，默认：

| 车道 | 默认脚底 y | 含义（街景） | 含义（室内） |
| --- | --- | --- | --- |
| `far` | 204 | 人行道，贴着建筑 | 靠墙 |
| `mid` | 222 | 路牙外侧 | 房间中间 |
| `near` | 240 | 路中间 | 靠近镜头 |

- 三条车道的精灵都是原尺寸。绘制顺序按脚底 y 从小到大（y 排序），y 相同按 x。
- 角色可以在车道之间斜着走，y 取车道之间的任意整数值。
- 可选车道 `distant`（远处路人）用半尺寸精灵，只给环境路人用，不参与剧情。

## 3. 目录结构（SoundBookWorker 仓库）

```
godot_pixel/
  docs/CONTRACT.md            本文件
  docs/STYLE_BIBLE.md         风格规范（调色板、比例、节奏）
  palettes/<name>.json        调色板
  library/
    scenes/<scene_id>/        scene.json bg.png [fg.png] [occ_*.png] [state_*.png] preview.png source.json
    characters/<char_id>/     character.json sheet.png preview.png source.json
    props/<prop_id>/          prop.json sheet.png source.json
    fonts/default.ttf         中文像素字体（含授权文件）
    catalog.json              由 build_catalog.py 生成
  asset_pipeline/             Python 工具
    providers/                生图客户端
  v2/                         Godot 工程（播放器）
  render_pixel_story.py       渲染入口（v1 和 v2）
renderer/prepare_pixel_story.py   清单 → 舞台 的编译器（v1 和 v2）
```

`source.json`（每个资产一份来源记录）：

```json
{"origin": "generated|authored|third_party", "provider": "", "model": "", "prompt": "",
 "seed": 0, "cost_usd": 0, "license": "", "author": "", "source_url": "",
 "input_hash": "", "created_at": "2026-12-02T00:00:00Z"}
```

## 4. 调色板

`godot_pixel/palettes/<name>.json`：

```json
{"name": "night", "colors": ["#1a1c2c", "..."],
 "roles": {"outline": "#1a1c2c", "shadow": "#00000066", "actor_tint": "#ffffff"}}
```

- 名称固定为：`day`、`dusk`、`night`、`snow`、`indoor_warm`、`indoor_cool`、`character`。
- 场景图只能用所属调色板里的颜色。角色和道具用 `character` 调色板。
- 每个场景调色板 32 到 48 色，`character` 调色板不超过 48 色。

## 5. 场景包

`library/scenes/<scene_id>/scene.json`：

```json
{
  "schema_version": 1,
  "scene_id": "konbini_night",
  "title": "深夜便利店门口",
  "template": "street_storefront",
  "time_of_day": "night",
  "palette": "night",
  "tags": ["街道", "便利店", "夜晚"],
  "size": [320, 320],
  "layers": [
    {"file": "bg.png", "z": "back"},
    {"file": "fg.png", "z": "front"}
  ],
  "occluders": [{"file": "occ_pole.png", "pos": [248, 150], "base_y": 214}],
  "lanes": {"far": 204, "mid": 222, "near": 240},
  "walk_x": [16, 304],
  "camera_default": {"landscape": {"y": 80}, "portrait": {"x": 70}},
  "anchors": {
    "door": {"x": 160, "lane": "far", "desc": "店门口"},
    "curb": {"x": 120, "lane": "mid", "desc": "路牙，可以坐"}
  },
  "states": {
    "door": {"default": "closed", "values": {"closed": null, "open": {"file": "state_door_open.png", "pos": [146, 150]}}}
  },
  "ambient": [
    {"type": "effect", "kind": "flicker", "rect": [96, 96, 128, 14], "period": [40, 160]},
    {"type": "prop", "prop_id": "cat", "x": 96, "lane": "far", "state": "default"}
  ],
  "light": {"shadow": "#00000066", "actor_tint": "#ffffff"}
}
```

- `bg.png` 是 320×320 不透明图，画面里没有人物。`fg.png` 可选，320×320 带透明，永远盖在人物上面。
- `occluders` 是参与 y 排序的遮挡物（电线杆、栏杆、桌子），`base_y` 是它的“脚底”。
- `states` 的值是盖在背景上的状态图层，`null` 表示不画。
- 模板 ID：`street_storefront`、`room_interior`、`office`、`corridor`、`waterfront_road`、`open_street`。
- 招牌上的字不许出现真实品牌。

## 6. 角色包

`library/characters/<char_id>/character.json`：

```json
{
  "schema_version": 1,
  "char_id": "p_3fa9c1d2e0",
  "name": "林岚",
  "tags": ["女", "青年", "连帽衫"],
  "persona": {},
  "cell": [72, 96],
  "foot": [36, 95],
  "height_px": 90,
  "shadow_w": 20,
  "actions": {
    "idle":  {"row": 0, "frames": 2, "fps": 2, "loop": true},
    "walk":  {"row": 1, "frames": 6, "fps": 8, "loop": true, "stride_px": 4},
    "reach": {"row": 2, "frames": 2, "fps": 6, "loop": false, "hand": [[38, 34], [40, 32]]},
    "use":   {"row": 3, "frames": 2, "fps": 6, "loop": false, "hand": [[40, 32], [40, 30]]},
    "react": {"row": 4, "frames": 2, "fps": 6, "loop": false},
    "sit":   {"row": 5, "frames": 1, "fps": 1, "loop": false}
  }
}
```

- `sheet.png`：每格 72×96，每个动作视角占一行，原始侧面朝右，透明背景，alpha 只有 0 和 255。
- 脚底锚点在每格的 `(36, 95)`。同一个动作里着地脚的最低像素必须都落在第 95 行。
- 人物身高 88 到 92 像素（成人），带 1 像素深色描边。
- 必备动作：`idle`、`walk`、`reach`、`use`、`react`、`sit`。可选动作：`talk`、`phone`、`drink`、`wave`、`sad`、`run`、`ride`。缺可选动作时播放器和编译器回退到 `idle`。
- 每个动作除正面 `row` 外，还有 `directions.front`、`directions.side`、`directions.back`。侧面朝左由播放器水平翻转。轨道 `dir`：水平移动为 `side`，朝镜头为 `front`，离开镜头为 `back`。
- 载具事件 `vehicle_mount`（`prop`、`actor`，载具在本场景地面）和 `vehicle_dismount`（再加 `pos`）。骑上后动作用 `ride`，载具跟着脚底移动。
- `walk.stride_px` 是每个动画帧走过的地面像素，行走速度 = `stride_px × fps` 像素每秒。
- `directions.<视角>.hand` 按帧存放格内手部锚点。旧角色包可用动作级 `hand`，缺省时使用 `[36, 38]`。镜像侧面时，手与脚的横坐标统一按 `cell_width - 1 - x` 换算。

人设 `persona`（用于按需生成角色，`char_id = "p_" + sha1(规范化 JSON)[:10]`）：

| 字段 | 取值 |
| --- | --- |
| `gender` | `m` `f` |
| `age` | `child` `teen` `adult` `senior` |
| `build` | `slim` `regular` `heavy`（默认 `regular`） |
| `skin` | `light` `tan` `dark`（默认 `light`） |
| `hair_style` | `short` `bob` `long` `ponytail` `bun` `spiky` `bald` |
| `hair_color` | 颜色名 |
| `top` | `tshirt` `shirt` `hoodie` `jacket` `suit` `coat` `sweater` `uniform` `dress` `vest` |
| `top_color` `bottom_color` `shoes_color` | 颜色名 |
| `bottom` | `pants` `jeans` `shorts` `skirt` `long_skirt` |
| `accessory` | `none` `glasses` `cap` `scarf` `backpack` `headphones` `mask` `helmet` |

颜色名：`black` `white` `gray` `navy` `blue` `sky` `teal` `green` `olive` `yellow` `orange` `red` `pink` `purple` `brown` `beige` `silver` `blonde`，也接受 `#rrggbb`。

## 7. 道具包

`library/props/<prop_id>/prop.json`：

```json
{"schema_version": 1, "prop_id": "cardboard_box", "title": "纸箱", "tags": ["办公"],
 "cell": [20, 16], "foot": [10, 15], "holdable": true, "shadow_w": 16,
 "states": {"default": {"row": 0, "frames": 1, "fps": 1, "loop": false}}}
```

- 放在地上时 `foot` 对齐脚底坐标并参与 y 排序。被人拿着时 `foot` 对齐角色当前帧的 `hand`。

## 8. 舞台 v2（播放器的输入）

编译器输出、播放器读取。全部是绝对帧号和母版像素坐标，不含任何语义推断。

```json
{
  "renderer": "godot_pixel", "schema_version": 2, "fps": 24, "total_frames": 240,
  "library": "pixel_library",
  "cast": {"lin": {"char_id": "p_3fa9c1d2e0"}},
  "props": {"box": {"prop_id": "cardboard_box"}},
  "shots": [{
    "id": "S001", "start_frame": 0, "end_frame": 120,
    "scene_id": "konbini_night",
    "scene_state": {"door": "closed"},
    "camera": {
      "landscape": {"zoom": 1, "x": 0, "y": 80},
      "portrait": {"zoom": 1, "x": 70, "y": 0, "follow": "lin"}
    },
    "actors": [{
      "id": "lin",
      "tracks": [
        {"start_frame": 0, "end_frame": 72, "action": "walk", "facing": 1, "from": [150, 204], "to": [190, 240]},
        {"start_frame": 72, "end_frame": 120, "action": "sit", "facing": 1, "from": [190, 240], "to": [190, 240]}
      ]
    }],
    "props": [{"id": "box", "holder": "lin", "state": "default"}],
    "events": [
      {"frame": 72, "op": "prop_place", "prop": "box", "at": [206, 240]},
      {"frame": 90, "op": "scene_state", "target": "door", "state": "open"},
      {"frame": 96, "op": "card", "kind": "phone", "title": "人事部", "text": "请于今日办理离职", "frames": 72}
    ]
  }],
  "captions": [{"start_frame": 0, "end_frame": 60, "text": "那天晚上很冷。"}],
  "audio_tracks": [{"file": "audio/line-01.wav", "start_ms": 0, "volume": 1}]
}
```

- `library` 是相对 `stage.json` 的目录，里面有 `scenes/` `characters/` `props/` `fonts/`。
- `camera.x/y` 是窗口左上角在母版里的坐标。带 `follow` 时播放器每帧把窗口中心对准该角色（横版只动 x，竖版只动 x），取整并夹在母版范围内。
- 每个角色的 `tracks` 首尾相接，覆盖整个镜头。`walk`/`run` 的位移和动画帧必须对得上：`距离 ≈ stride_px × fps × 时长`，误差超过 25% 算编译错误。
- `shots[].props` 是镜头开始时每个道具的状态：`{"id","holder"}` 或 `{"id","at":[x,y]}`，可带 `state`。不在这个列表里的道具本镜头不出现。
- 事件 `op`：

| op | 字段 | 效果 |
| --- | --- | --- |
| `prop_give` | `prop` `to` | 道具换到另一个角色手里 |
| `prop_take` | `prop` `actor` | 角色拿起地上的道具 |
| `prop_place` | `prop` `at` | 道具放到地上 |
| `prop_state` | `prop` `state` | 切换道具状态 |
| `scene_state` | `target` `state` | 切换场景状态图层 |
| `effect` | `kind` `frames`，可选 `rect` | 播放特效 |
| `card` | `kind` `title` `text` `frames` | 显示界面卡片 |

- 特效 `kind`：`snow` `rain` `petals` `steam` `flicker` `neon_blink` `window_glow`。
- 卡片 `kind`：`phone` `sms` `notice` `title`。卡片画在屏幕坐标里，字体用 `library/fonts/default.ttf`。
- `captions` 和 `audio_tracks` 与 v1 相同。字幕由 ffmpeg 在放大后烧录，播放器不画字幕。

## 9. 分镜指令 v2（CF 清单里每个镜头的 `pixel` 字段）

CF 产出、Worker 编译器读取。语义化，用锚点和车道，时间用镜头内的比例。

清单顶层新增：

```json
{
  "renderer": "godot_pixel", "pixel_stage_version": 2,
  "orientation": "portrait", "width": 1080, "height": 1920, "fps": 24,
  "pixel_cast": [
    {"id": "lin", "name": "林满", "char_id": "lin_raincoat"}
  ],
  "pixel_props": [{"id": "box", "prop_id": "cardboard_box", "holder": "lin"}]
}
```

每个镜头：

```json
{"pixel": {
  "scene_id": "konbini_night",
  "camera": {"landscape": "wide", "portrait": "close"},
  "focus": "lin",
  "actors": [
    {"id": "lin", "facing": 1, "action": "walk", "from": {"anchor": "door"}, "to": {"x": 190, "lane": "near"}, "then": "idle"}
  ],
  "events": [
    {"at": 0.6, "op": "prop_place", "prop": "box", "pos": {"x": 206, "lane": "near"}},
    {"at": 0.8, "op": "card", "kind": "phone", "title": "人事部", "text": "请于今日办理离职", "seconds": 3}
  ]
}}
```

- `pixel_cast[].id` 是剧内角色 ID（小写字母、数字、下划线）。给 `persona` 就按需生成，给 `char_id` 就用库里的角色。
- `camera`：`wide` 是 1 倍，`close` 是 2 倍。`focus` 是角色 ID、`anchor:<名字>` 或 `prop:<ID>`。
- 位置写 `{"anchor": "名字"}` 或 `{"x": 数字, "lane": "far|mid|near"}`。
- `actors[].action` 是到达前的动作，有 `to` 时必须是 `walk` 或 `run`；`then` 是到达后的动作，默认 `idle`。没有 `to` 就原地做 `action`。
- 事件的 `at` 是镜头内 0 到小于 1 的位置。`prop_place` 用 `pos`，`card` 用 `seconds`，`effect` 可用 `anchor` 或不给位置。
- 道具只在第一次出现时由 `pixel_props` 给初始持有者或位置，之后的归属由事件推出来。
- 编译器按行走速度算到达时间。到不了就把终点截短到走得到的位置，不加速超过 1.25 倍。

可选 `pixel.sound` 按镜头放置拟音。每条填写事件位置 `at` 和 `cue`，可选 `volume`（0 到 1）。现有音型为 `recorder_button`、`recorder_handoff`、`light_switch`、`door_knock`。音效与画面帧对齐，统一混入一条音轨。

## 10. 素材目录 catalog.json

`build_catalog.py` 从 `library/` 生成。CF 侧保存一份快照，给模型选 ID 用。

```json
{
  "schema_version": 1,
  "canvas": {"master": [320, 320], "landscape": [320, 180], "portrait": [180, 320]},
  "scenes": [{"scene_id": "konbini_night", "title": "深夜便利店门口", "template": "street_storefront",
    "time_of_day": "night", "tags": [], "lanes": {"far": 204, "mid": 222, "near": 240}, "walk_x": [16, 304],
    "anchors": {"door": {"x": 160, "lane": "far", "desc": "店门口"}}, "states": {"door": ["closed", "open"]}}],
  "characters": [{"char_id": "lin_raincoat", "name": "林满", "tags": [], "actions": ["idle", "walk"]}],
  "props": [{"prop_id": "cardboard_box", "title": "纸箱", "tags": [], "states": ["default"], "holdable": true}],
  "actions": {"required": ["idle", "walk", "reach", "use", "react", "sit"],
    "optional": ["talk", "phone", "drink", "wave", "sad", "run"]},
  "effects": ["snow", "rain", "petals", "steam", "flicker", "neon_blink", "window_glow"],
  "cards": ["phone", "sms", "notice", "title"]
}
```

## 11. Python 接口

`godot_pixel/asset_pipeline/pixelize.py`

```python
class Palette:  # .name: str  .colors: list[tuple[int,int,int]]  .roles: dict
def load_palette(name_or_path) -> Palette
def quantize(image, palette, *, alpha_threshold=128) -> Image          # 不改尺寸，颜色落到调色板，alpha 只有 0/255
def pixelize(image, size, palette, *, despeckle=True, alpha_threshold=128) -> Image   # 缩到逻辑尺寸再量化
def remove_background(image, key="auto", tolerance=40) -> Image        # 纯色底转透明
# CLI: python pixelize.py in.png out.png --size 320x320 --palette night
```

`godot_pixel/asset_pipeline/qc_pixels.py`

```python
def qc_image(path, palette=None) -> dict
def qc_scene(scene_dir) -> dict
def qc_character(char_dir) -> dict
def qc_prop(prop_dir) -> dict
def qc_video(video_path, scale) -> dict
# 返回 {"ok": bool, "issues": [str], "metrics": {...}}
# CLI: python qc_pixels.py scene|character|prop|image|video <path> [--palette night] [--scale 6]
```

`godot_pixel/asset_pipeline/build_catalog.py`

```python
def build_catalog(library_dir) -> dict
# CLI: python build_catalog.py [--library godot_pixel/library] [--out godot_pixel/library/catalog.json]
```

`godot_pixel/asset_pipeline/gen_character.py`（确定性，不联网）

```python
def persona_char_id(persona: dict) -> str
def build_character(persona: dict, out_dir, *, name: str = "") -> dict   # 写出角色包，返回 character.json 内容
# CLI: python gen_character.py --persona persona.json --out <dir> [--name 林岚]
```

`godot_pixel/asset_pipeline/providers/siliconflow_client.py`

```python
def kolors(prompt, *, negative="", size=(1024, 1024), seed=None, steps=20, guidance=7.5, out) -> Path
```

`godot_pixel/asset_pipeline/providers/fal_client.py`

```python
def klein_edit(prompt, images, *, size=(1024, 1024), seed=None, out, tag="") -> Path
def klein_t2i(prompt, *, size=(1024, 1024), seed=None, out, tag="") -> Path
# 账本 godot_pixel/asset_pipeline/ledger.json，总预算由环境变量 PIXEL_FAL_BUDGET_USD 控制，默认 2.0 美元，超了就拒绝
```

`godot_pixel/render_pixel_story.py`

```
python godot_pixel/render_pixel_story.py <stage.json> <output.mp4> --aspect landscape|portrait [--qc qc.json]
```

按 `schema_version` 分流，v1 行为不变。

`renderer/prepare_pixel_story.py`

```
python renderer/prepare_pixel_story.py <manifest.json> <stage.json>
```

按 `pixel_stage_version` 分流，v1 行为不变。v2 会在 `stage.json` 旁边建 `pixel_library/`，放本片用到的场景、角色、道具和字体。

## 12. CF 侧 TypeScript 接口（`src/pixel_direction.ts`）

```ts
export const PIXEL_STAGE_VERSION = 2;
export function pixelDirectionBrief(catalog?: PixelCatalog): string;
export function pixelCast(characters: unknown, catalog?: PixelCatalog): { cast: PixelCastMember[]; issues: string[] };
export function pixelDirection(shot: Record<string, unknown>, scene: Record<string, unknown>, index: number, ctx: PixelContext): PixelShot;
export function pixelSequenceIssue(shots: Array<{ pixel?: PixelShot }>, ctx: PixelContext): string | null;
export function pixelManifestFields(ctx: PixelContext): { pixel_stage_version: 2; pixel_cast: PixelCastMember[]; pixel_props: PixelPropSlot[] };
```

素材目录快照放在 `src/pixel_catalog.ts`，导出 `PIXEL_CATALOG`。

## 13. 协作规则

- 只改自己负责的文件。需要别人文件里的东西，按本契约的接口用，不要自己另写一份。
- 不运行会改动 git 状态的命令（commit、stash、checkout、reset、clean）。
- 密钥只从环境变量或 `.env`、`.dev.vars` 读取，不打印、不写进任何文件和日志。
- 生图先用免费的，付费调用必须走账本。
- 不照抄参考视频的画面，不使用真实品牌和真实人物形象。
