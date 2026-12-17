# 纯代码海上短剧

在 SoundBookWorker 下运行 npm.cmd run render:pure-code。独立解压源码包时进入包含 main.py 的目录直接运行以下命令。

    python -m pip install -r requirements.txt
    python main.py --preview
    python main.py
    python -m unittest test_story

使用 Windows x64、Python 3.12、OpenGL 3.3 compatibility、微软雅黑和本地 MOSS-TTS-Nano ONNX。仅测试了本机 Windows。默认输出 output/ThirdFlash.jpg 和 output/ThirdFlash.mp4。视频以 1280×720、24 fps、双声道导出。图形来自 stage.frag 的三维距离场与程序化海面，音乐音效由 sound.py 合成。默认流程不联网。

## 换故事

复制 story.json 为 next.json。改写对白与事件，先预览镜头，再生成视频。每个镜头取三分之一时刻预览。片头固定为北海七号灯塔，片名在最后一镜出现。

    python main.py --story next.json --title 夜航 --out output/Night.mp4 --preview
    python main.py --story next.json --title 夜航 --out output/Night.mp4

每个数组依次填写秒数、镜头名、说话人、对白、灯的电量、闪光强度、船靠近程度、黎明程度、雨量和音效。秒数为 1 到 30 的整数，五个强度值为 0 到 1，推荐对白每秒不超过四字，避免自动加速过快。单镜最多 32 字，最多 240 镜。说话人和对白都留空即可设置无对白镜头。

镜头可用 wide 全景、face 近景、back 背影、radio 侧脸、ship 船、high 俯视、rescue 救援、dark 低机位、two 船和浮标同框、end 拉远。声音支持 bell、off、knock、static、horn、low、alarm、pulse、rope、engine、warm。rescue 有闪光时显示落水者，无闪光时收绳。rope 镜头结束后船长回到甲板。模型和动作固定在这一套海上场景，新增角色与地点需扩展 stage.frag 和 main.py 的状态映射。

## 可选 Gemini 分镜

在本机设置 GEMINI_API_KEY 环境变量，指定账号实际支持的模型 ID。以下命令只发送创意、分镜格式和示例行，不发送视频。会产生接口费用。生成后仍须检查情节连续性与时长。脚本只解析 JSON，不执行模型输出。

    python plan.py "船长听见海上敲门声" --model YOUR_MODEL_ID --out next.json

默认样片由手写分镜驱动。Gemini 请求仅经过模拟响应测试。
 
## 末日生存 · 送水的人

在 SoundBookWorker 下执行 npm.cmd run render:west，或在源码包内执行以下命令。

    python west.py --preview
    python west.py
    python -m unittest test_story test_west test_local_voice

成片为 output/WestAlley-V3.mp4。单独使用三维网格和 OpenGL 光栅化，复用 main.py 的时间线、字幕、配音和封装。不要与海上渲染器在同一 Python 进程切换图形上下文。

west.json 驱动这集的 23 个镜头、配音和音效，第 5 至 9 列是兼容海上时间线的保留值。可以直接改对白。west.py 里的奔跑、车速和闸门动画绑定本片秒数，调整时长或顺序需同步修改动作。cast3d.py 定义人物与车辆，city.py 定义街道、车内和水泵，raster.py 提供绘图接口。这一场景没有接入 Gemini 自动编排。

剧情改编自 godot_pixel/screenplays/apocalypse_ch1.json。为展示双人动作和追逐，新增搭档林遥和追车情节，角色采用程序化卡通造型。车内中央后视镜单独渲染街道和追车，侧镜为示意造型。登车和下车通过剪辑交代。


## V2 离线音轨与街景

两种场景都使用 local_voice.py，按角色映射本地 MOSS 内置音色。林遥用 Xiaoyu，沈砾用 Zhiming，守闸人用 Weiguo。没有 Windows 语音或远程语音回退。首次运行或改台词前，安装本地 MOSS-TTS-Nano 依赖，设置 MOSS_REPO 指向包含 onnx_tts_runtime.py 和 models 的目录。准备 MOSS-TTS-Nano-100M-ONNX 及 MOSS-Audio-Tokenizer-Nano-ONNX 两套权重。本机默认可从项目祖先目录找到该仓库。只预览无需载入权重。

运行 python local_voice.py 可预生成西巷对白。音频缓存在 output/moss，缓存按模型版本、音色、台词区分，改音色和台词会重新合成。压缩包附本集 17 句缓存，不含权重。若更换模型权重，请更改缓存版本号。混音中仅对超过镜头时长的句子使用 FFmpeg atempo，避免改变音高。

signage.py 生成中文门牌、商店横招、竖招和通告，烘焙到三维平面上。东平路号码按街区和两侧生成。station.py 负责西巷 17 号水站与路标。end_scene.py 负责守闸人接水。west.py 控制各镜头；west.json 控制对白与时长。默认导出 87 秒，1280×720，24 fps。


## V3 分镜内动作与光照

faces.py 按合成语音短时能量驱动嘴部开合，预览模式使用近似表情。角色由几何体建模，视线与眨眼由时钟驱动。车身俯仰和侧倾为程序动画，轮胎贴地。守闸人摇轮和林遥的特写通过分镜内切换完成。lighting.py 与 film.frag 提供地面投影和屏幕空间调色、轮廓、辉光及接触阴影。需要 OpenGL 3.3 兼容上下文。
