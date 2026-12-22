# Godot Pixel Engine (`godot_pixel`) 开发者接手指南

本文档面向后续接手维护或扩展像素动态漫系统的工程师与 Agent，说明目录结构、资产流水线、Godot 渲染器、故事语法编译、音视频混音及质检体系。

---

## 1. 核心规范与红线（必读）

1. **只出横屏（Landscape ONLY）**：主画布逻辑分辨率固定为 `320×180`，经 Godot + FFmpeg `4×` 最近邻放大输出 **`1280×720` @ 24fps H.264 MP4**（`render_pixel_story.py` 中 `V2_SCALE["landscape"] = 4`）。
2. **写实像素美学（Photo-Pixelized Realism）**：
   - 驾驶舱、交通车流与摩托追尾来自实拍，经 `pixelize.py` 自适应调色板量化。`iso_wasteland_stronghold` 是红警 2 风格像素化炼油厂与环城公路（PIL 几何方块城已退出这条流水线）。
   - **人物与武器**（`gen_lpc_characters.py`）：角色格 **`64×76`**，脚底锚点 `[32, 72]`。明军 `ming_soldier` 为绯红甲钉 **布面甲** + **铁臂手** + **钵胄**（红缨、顿项）；清军 `qing_bannerman` 为镶黄旗分体 **马褂马裙** + **骁骑胄**。每件武器逐帧烘进 `variants/<prop_id>.png`（与 `sheet.png` 同网格）。步枪动作为双手抵肩的 `aim_rifle` / `shoot_rifle`，每帧写入 `muzzle`。
   - **轿车驾驶舱（`car_fpv`）**：`windshield`、`left_window`、`right_window` 全部挖空（`alpha = 0`）。车顶必须封住：`cockpit.png` 的 `y=0..3` 整行 `alpha = 255`（实色顶棚）。挡风玻璃若顶到裁切上沿，用 A 柱/顶棚采样色补一条深色顶衬，禁止假绘引擎盖（`hood_color` 禁用）。禁止 AI 生成的 `wheel_sheet.png`：方向盘只用照片本轮裁出的 `wheel_rot_sheet.png`，在 **`-10°..+10°`** 间旋转。双手是独立的 `hands_rot_sheet.png`（同角度，握在轮缘 9:30 与 2:30），前臂落到画面底边 `y=179` 的固定肩锚点，不烘进照片方向盘。表针用 `dial_mask.png` 裁在原车表盘上。
   - **摩托车**：`sport_moto` 把速度数字直接画进原屏幕的 `tft_digits_rect_px`，不叠加 `tft_rect` 盒子；`cruiser_moto` 只驱动车把上方并排的 **2** 块镀铬机械表（转速 + 速度）。油箱盖不是第三块表。`rear_sheet.png` 为 **7** 帧、倾角 **`±22°`**（`-22,-15,-7.5,0,7.5,15,22`），绕后轮接地点转。直立帧左右轮廓 `qc_symmetry >= 0.85`、后轮轴线倾角 **`< 1°`**、内部 RGB 镜像相关 **`>= 0.85`**（左右颜色取平均，不保留单侧高光）。
   - **针孔公路**（`v2/drive_fpv.gd`）：真实米制。车道宽 `3.5m`，自车只在外道 **`+5.25m`** 与内道 **`+1.75m`** 之间，不越过 `x=0` 双黄线。透视由 `focal_px`、`camera_height_m` 与照片 `vp` 决定，地平线取该车 `vehicle.json` 的 `horizon_y`。
3. **沙盒与网络运行分工（Windows）**：
   - 仅联网生图/视觉质检脚本（`gen_vehicles.py --force`、`gen_iso_tilemap.py`、`gen_dramatic_plates.py`、`qc/vision_qc.py`）需要关闭沙盒（外网访问 SiliconFlow）。
   - Godot 渲染、FFmpeg 编码、`gen_lpc_characters.py`、`gen_audio_library.py`、`pytest` 全程可在标准沙盒内无网运行。

---

## 2. 目录结构速览

```text
godot_pixel/
├── asset_pipeline/                  # 资产生成与像素化流水线
│   ├── pixelize.py                  # 核心下采样、绿幕/白底抠图、描边与调色板量化
│   ├── providers/
│   │   ├── siliconflow_client.py    # 多 Key 轮询与 429 冷却；按 (model, key) 隔离 403 状态
│   │   └── gemini_client.py
│   ├── gen_lpc_characters.py        # 64×76 明/清甲胄、variants/<prop_id>.png 与抵肩 aim_rifle
│   ├── gen_vehicles.py              # 4 款驾驶舱、封顶、hands_rot_sheet、wheel ±10°、摩托追尾 7 帧 ±22°
│   ├── gen_iso_tilemap.py           # 红警像素化炼油厂公路图与 6 向 [NE, SE, SW, NW, N, S] 单位
│   ├── gen_dramatic_plates.py       # 多帧炉火/压弹手特写、正对峙动态围巾主角及前景刺刀枪口
│   ├── gen_audio_library.py         # 48kHz 16-bit Mono BGM 循环曲目与载具/炮火/拟音 DSP 合成
│   └── qc_pixels.py                 # 网格纯度、人物比例、去背与左右对称率 qc_symmetry 检查
├── v2/                              # Godot 4 无头渲染核心脚本
│   ├── story_player_v2.gd           # 主播放器：镜头追踪、角色/手持道具合成、径向炉火闪烁 _shift_radial
│   ├── drive_fpv.gd                 # 米制针孔公路、玻璃挖空驾驶舱、原车表针、±10° 方向盘
│   └── iso_battlefield.gd           # 红警斜 45° 战略路网（6 向单位贴图）、火炮抛物线与烟火
├── library/                         # 成品像素库（场景、角色、道具、载具、音频、署名）
│   ├── vehicles/                    # jdm_coupe, offroad_suv, sport_moto, cruiser_moto, traffic/, iso_units/
│   ├── sfx/                         # BGM 循环 + 引擎/雨刮/转向灯/炮火/炉火/枪械 WAV
│   └── THIRD_PARTY_ASSETS.md        # 开源角色、字体与音频 CC0/OGA-BY 署名清册
├── themes/                          # 主题配色、默认 BGM 与环境音配置（ming, apocalypse）
├── qc/                              # 视觉审片与自动体检（vision_qc.py, auto_qc.py）
├── story_grammar.py                 # 高层分镜剧本编译器 -> validated v2 stage.json
├── combat_choreo.py                 # 因果交火与受击反馈编译器（枪口闪光/击退/受击顿帧）
├── render_pixel_story.py            # stage_v2 验证器、FFmpeg 音频混音（含 end_ms 截断）与导出管线
├── make_stage5_drive_sample.py      # 阶段 5 四车型多机位样片（读 vehicle.json horizon_y）
├── make_stage6_short_films.py       # 阶段 6 南明旧事 & 末日生存完整短片
└── test_*.py                        # pytest 单元测试与架构防线
```

---

## 3. 资产生成与复用命令

在 `D:\wordk\动态漫\SoundBookWorker\godot_pixel` 下运行：

```powershell
# 1. 重建 64x76 人物精灵表（明/清甲胄、武器变体与抵肩步枪；无网本地运行）
python asset_pipeline/gen_lpc_characters.py

# 2. 重建载具驾驶舱、wheel_rot_sheet.png、对称摩托尾随表与 0° 交通车
# （--force 联网重新生图；不带 --force 仅重跑本地 16:9 预裁剪/抠图与元数据）
python asset_pipeline/gen_vehicles.py [--force]

# 3. 生成红警像素化废土要塞图及 6 向 tank_sheet / humvee_sheet
python asset_pipeline/gen_iso_tilemap.py [--force]

# 4. 生成动画化戏剧分镜板块及多帧炉火/压弹/正对峙主角道具
python asset_pipeline/gen_dramatic_plates.py [--force]

# 5. 纯 Python/NumPy 合成 48kHz 16-bit Mono BGM 与载具/战斗音效
python asset_pipeline/gen_audio_library.py
```

---

## 4. 关键渲染与音频设计说明

### 4.1 公路驾驶 (`v2/drive_fpv.gd`)
- **针孔米制公路**：车道宽 `3.5m`。自车 `veh_x_m` 只在外道 `+5.25m` 与内道 `+1.75m` 之间平滑变道（180 帧超车周期），双黄线在 `x=0`，车身中心距黄线保持在 `1.2m` 以外。屏幕高度 `y = horizon + focal_px * camera_height_m / d`，`horizon` 来自该车照片的 `vp` / `vehicle.json` 的 `horizon_y`（Stage 5 写场景时直接读这个字段）。
- **轿车玻璃**：`windshield`、`left_window`、`right_window` 在驾驶舱贴图上 `alpha = 0`，路景从三扇玻璃里透出。假绘引擎盖禁用（`hood_color` 不得出现）。
- **方向盘与手**：运行时先叠 `wheel_rot_sheet.png`（5 帧：`-10°,-5°,0°,+5°,+10°`，从照片原方向盘旋转而来），再叠同角度的 `hands_rot_sheet.png`。手套在轮缘上，前臂接到画面底边的固定肩点，转向时不会从底边撕开。AI `wheel_sheet.png` 不参与渲染。转向角夹在 `±10°`。
- **车顶**：驾驶舱顶缘是实色顶棚，挡风玻璃开口不到 `y=0`。侧窗和挡风玻璃仍是 `alpha = 0`。
- **仪表**：`dial_mask.png` 把扫针限制在原车表盘圆内。`jdm_coupe` 为原车双圆红表；`offroad_suv` 为原车表盘；`cruiser_moto` 只有车把上方并排的两块镀铬表（转速与速度），油箱上的盖子不是表。`sport_moto` 没有表针，速度数字画在原屏幕的 `tft_digits_rect_px` 里，不盖一层 `tft_rect`。
- **雨刮**：只在 `urban_night` 的 `car_fpv` 上画。`desert_day` 不画雨，也不画雨刮。
- **追尾摩托**：`moto_chase` 把 `rear_sheet.png`（7 帧，`rear_angles` 为 `±22°`）按跟随距离贴在右车道地面上，完成 `+5.25m → +1.75m` 的超车。中间帧直立：轮廓对称 `>= 0.85`，后轮轴线倾角 `< 1°`，左右内部颜色镜像相关 `>= 0.85`。轮胎绕接地点转，不离开地面。

### 4.2 战略俯瞰 (`iso_wasteland_stronghold`)
- 底图是 AI 生成后再像素化的红警 2 风格炼油厂与环城公路。
- 车队单位为 6 向贴图 `[NE, SE, SW, NW, N, S]`，沿 `iso_battlefield.routes` 的道路折线选向，不穿建筑。
- `iso_ming_walled_city` 保持空队列（`convoys: []`，`routes: []`），只留城墙烽火与烟。

### 4.3 人物 (`asset_pipeline/gen_lpc_characters.py`)
- 明军 `ming_soldier`：绯红甲钉布面甲、铁臂手、钵胄（红缨、顿项），近战全程持 `ming_saber`（雁翎刀）。
- 清军 `qing_bannerman`：镶黄旗分体马褂马裙、骁骑胄，鸟铳用双手抵肩的 `aim_rifle` / `shoot_rifle`。`ming_raider` 仍留在明主题的 `characters` 列表里，供旧测试引用。
- 武器逐帧烘进 `variants/<prop_id>.png`，与 `sheet.png` 同网格。步枪每一帧记录 `muzzle`，枪口闪光从这里发出。

### 4.4 音频系统与分镜作用域 (`story_grammar.py` + `render_pixel_story.py`)
- `audio_tracks` 支持可选整数字段 **`end_ms`**：当配置 `"loop": True` 且带 `end_ms` 时，`render_pixel_story.py` 的 `audio_mix` 使用 `atrim` 将循环引擎/雨刮/炉火音效精确截断在对应镜头结束时刻，避免引擎声串入下一镜头；而主题 BGM（音量压低至 `0.26`）无缝贯穿全片。
- `story_grammar.py` 会自动为 `drive_fpv` 镜头按 `vehicle_id` 挂载对应引擎循环（`jdm_turbo_loop.wav`、`suv_v8_loop.wav`、`moto_sport_loop.wav`、`moto_cruiser_loop.wav`）并在 `urban_night` `car_fpv` 下挂载 `wiper_loop.wav`。

---

## 5. 渲染、视觉核查与测试流程

```powershell
# 渲染 Stage 5 / 6 横屏样片（output/*.mp4）
python make_stage5_drive_sample.py
python make_stage6_short_films.py

# 运行全量单元测试（需 100% 通过）
python -m pytest

# 运行视觉审片模型评分（需外网调用 Qwen-VL）
python qc/vision_qc.py
```

### 常见排错提示
- **SiliconFlow 免费 Key 报 403**：免费 Key 仅开通 `Kwai-Kolors/Kolors`，不支持 `FLUX.1-schnell`。`siliconflow_client.py` 已将 `_dead` 改为按 `(model, key)` 隔离并缓存 `_flux_disabled`，不会再因探测 FLUX 而误杀 Kolors Key；注意 Kolors 输出固定为 `1024×1024` 时，`_preframe_16_9` 会先将其水平裁切为无拉伸的 `16:9` 区域后再传入 `pixelize(..., mode="scene")`，切勿直接将未裁剪方图传给 `mode="scene"` 否则竖向被截半。
- **剧场光效矩形硬边**：所有炉火/灯影局部提亮效果务必通过 `story_player_v2.gd` 的 `_shift_radial` 渲染，严禁直接调用硬边 `_shift_rect` 做大面积闪烁。

## 动作场景与镜头验收

以 `screenplays/urban_pilot_ep1.json` 为例，横屏编译会按人物轨迹对威胁转身、快速撤离、使用道具和双人交锋选景。已有特殊摄影机和显式全景优先。单个节拍设置 `"wide": true` 可保留全景，整集设置 `"cinematic_camera": false` 可关闭自动选景。

- 剧本设置 `"narration": "selective"` 后，编译器在配音前跳过 strike、duel、throw_prop、draw_blade、dodge、fight 的动作旁白。节拍用 `"narrate": true` 保留关键叙事，用 false 省去可见动作的解说。角色对白不受影响。旧剧本默认保留原旁白。
- 场景可选 `"atmosphere": "rain_neon"` 或 `"cold_interior"`。像素模式先压暗背景再画人物。雨夜模式适用于露天街道，自带细雨和水纹。已有雨层的场景需避免重复叠加。
- `wide_y` 以逻辑像素指定横屏全景顶边。节拍的 `scene_state` 对应场景自带状态图层，`pulse_state` 用 target、off、period 指定切换目标、关闭状态和周期帧数。至少 12 帧一个周期。片尾的 `end_card.delay_frames` 从最后一镜起算，给线索留出展示时间。
- 渲染后运行 `python qc/performance_audit.py <影片.mp4> --out performance.json`。默认读取同目录 stage.json。尺度变化仅统计能可靠配准的镜头，雨点和特效会干扰运动检测。复核时另看角色轮廓、手中物件、接触、倒地和片尾字幕遮挡。

### 角色姿势与场景反馈

- 角色有独立正面待机行时，无台词且没有指定朝向的威胁转身可以切到正面近景。缺少正面行时保留侧面。镜头时点记在 `face_insert`，可见性检查也按这个时点取景。
- `v2/combat_pose.gd` 使用同一角色图集的步幅、衣摆和袖口。内置参数仅为本集三名角色校准。扩充角色时先确认侧身行走和动作行的腰线与脚底对齐，在 character.json 配置 `combat_pose`，用 join 指定腰线，wide 与 brace 指定行走行中的迈步帧和支撑帧。逐帧检查手部重影、鞋底和衣摆边缘。
- 雨夜街道用 `wet_ground_y` 指定湿路起点。玻璃用 `glass_panels` 指定世界坐标矩形数组，每项为左、上、宽、高。闪避时弧线扫过标记区域才触发碎裂，碎片落点取 `glass_base_y`。切镜后保留破损，切换场景段后清空。
- `scene_interactions.py` 编排落水、碎裂和爆燃。每个事件记录绝对帧与世界坐标，画面和拟音共用事件。重新编译 stage 后渲染才能带入新增事件，旧 stage 不会自动补齐。像素版场景反馈在逻辑画布绘制。

### V7 长片编排与特写

- 在 godot_pixel 目录运行 `python make_stage7_10min_voiced.py --out output/screenplays/north_new --voice moss --render-mode pixel`。导出器先分配 120 个 5 秒镜头。实际片长由录音、走位和事件时长决定。只编译会得到配音剪辑前的时间线。
- `opening=bridge_escape` 使用废土驾驶素材制作闪回。需要已有同车种的驾驶段。设置 `edit_to_voice` 可控制是否按台词缩短空白，保留上车、下车及片尾卡等已编排事件。
- `insert_style=wasteland` 在最终帧号确定后启用 `story_inserts.py`。中文台词触发电台、路线、门锁和公路特写。其他故事默认不插入。新题材要单独定义触发条件和美术，避免沿用本集地标。镜头锁定或有非字幕卡事件时保留原构图。
- 特写以镜头局部帧运行。灯光与声音使用同一组 `pulses`。片头电台沿用刹车段原有信号，避免重复混音。增改画面脚本时记得注册到 `PLAYER_FILES_V2`，保证打包和缓存失效同步。
- 大地图使用 `map_direction.py` 计算全图构图和单位走位。检查人物身高相对车辆和路宽的比例，并确认特写前后角色没有跳位。质检读到的是场景轨迹，仍应抽看实际特写画面。
- 运行 `python -m pytest -q test_story_inserts.py test_voice_edit.py test_map_direction.py test_manifest_direction.py test_manifest_drive.py` 检查剪辑、音效时点、移动和驾驶前提。

### V8 废土据点

- `map_direction.activate_settlement` 对废土大地图启用据点调度。底图使用 `library/scenes/iso_wasteland_stronghold/oasis.png`，640×360，原创新生成的聚落。该媒体按项目规则在本地管理，换机器前需同时带上底图。缺少底图、人物或车辆精灵时使用原来的地图。
- `v2/settlement.gd` 按相对第一镜的时间绘制集市、诊所搬运工、车队和飞鸟。每 624 帧为一个调度周期。车队在周期第 172 至 352 帧停靠。调整时同步更新 `settlement_audio` 的到站和搬运时间。
- 玩家视角为横屏像素模式时，`render_pixel_story._map_project` 单独用 640×360 绘制据点，其他镜头维持原分辨率。最终统一最近邻放大至 1280×720。改图后需要重新编译并检查队伍是否在路面上，角色、居民和建筑的坐标依赖该图布局。
