# Antigravity 交接 · 纯代码 3D 片场

2026-12-17 ｜ 先读本文，再按 NEXT_STEPS.md 验收。请保留现有工作区，先做本机验证，再接云端。尚未提交、推送或部署。

## 两个工程

- D:\wordk\动态漫\SoundBookWorker 基线 77e5a18。入口 pure_code/Studio.cmd 或在仓库根执行 npm.cmd run studio:pure-code。package.json 另有 render:west 和 render:pure-code。pure_code 整个目录目前未跟踪，普通 git diff 会漏掉它。先执行 git status --short --untracked-files=all -- pure_code package.json，审阅后按文件暂存。保留其他渲染器和 godot_pixel 改动。
- D:\wordk\动态漫\SoundBookCF 基线 f28106b。本次入口仅 public/index.html 和 public/app.js。保留其他脚本与文件。分集页 pure-local 按钮在同机浏览器打开 http://127.0.0.1:18754/ ，通过 URL 片段传 title、idea、style。标题最多 19 字，概念、梗概和单句介绍合计最多 8000 字。关键词选择 west、sea，默认 stage。URL 片段可能留在浏览器历史，禁止传密钥。
- 本机已有改动，无需再应用补丁。迁移到干净基线时，从压缩包复制 SoundBookWorker/pure_code 到 Worker 仓库，在两个仓库分别用 git apply --check <对应补丁路径> 检查，再用 git apply 应用。压缩包不含完整 CF 仓库、模型、环境变量、历史任务或缓存。
- 目前只传创作内容。未传 storyId / episodeId，未接云端派单、回传、视频库或排期。浏览器和本机服务须在同一台机器。不要把端口映射到公网。

## 代码入口和实际能力

panel.html 负责分题材会话草稿、导入保护、预检、任务轮询与断线恢复、可用文件、复用统计和续拍。panel.py 负责 HTTP、任务去重、单队列、子进程和启动恢复。episode.py 拆分长对白，交接只执行一次。director.py 记录场地、站位和道具归属。sets.json 配置室内场地和角色。stage 支持仓库、诊所和沈砾、林遥、老周，west 和 sea 受模板约束。新增人物和动作仍需渲染代码支持。

### 本机接口

固定 Host 为 127.0.0.1:18754。POST 从本机页面同源发出，带 Origin 和 application/json，请求体上限 100000 字节。云端页面不能直接跨域调队列。

| 请求 | 约定 |
| --- | --- |
| GET /templates | templates、cast、cache_only、gemini。最后一项只表示配置存在 |
| POST /preview | 下方示例。返回 count、seconds、shots、final。时长为估计值，不合成语音或写任务 |
| POST /plan | style、title、idea，调用可选 Gemini，返回 text。手写对白可跳过 |
| POST /jobs | 与预检共用输入，返回 202 和任务对象。相同构建与编译结果共用 24 位小写十六进制 id |
| GET /jobs | 按时间倒序。stage 字段表示 queued、running、done、failed，style 表示题材。files 为实际文件，reuse 如有则为 [命中镜头数,总镜头数] |
| GET /jobs/{id}/{文件名} | input.json、plan.json、continuity.json、film.reuse.json、render.log、film.mp4。非视频按文本返回。视频仅 done 可播，支持单段 Range，非法范围返回 416 |

```json
{"style":"stage","title":"西巷急件","text":"[depot]沈砾：半桶。够孩子们撑到天黑。\n[handoff]林遥：滤芯给我。你去开车。"}
```

预检应看到 final.owner 为林遥。续拍时附加 continue_from，值为已完成 stage 任务 id，读取最后一镜的 after。失败可修正后重新提交，当前没有取消或删除接口。重启只恢复构建匹配且未开启仅缓存模式的 queued。中断的 running、失配或损坏输入标记失败，避免静默重跑。仅运行一个实例。

## 环境与复用

Windows x64、Python 3.12、requirements.txt、OpenGL 3.3 兼容上下文、微软雅黑粗体、imageio-ffmpeg。MOSS_REPO 指向 D:\wordk\moss-tts-nano，核对 onnx_tts_runtime.py 和本地权重。只用本地 MOSS。MOSS_CACHE_ONLY=1 缺音频就失败，不能据此断定环境没有网络活动。换模型需更新 MOSS_VERSION。Gemini 仅在本机配置 GEMINI_API_KEY 和 GEMINI_MODEL，启用前先轮换曾公开的密钥。

output/jobs 保存任务，output/clips 和 output/moss 跨任务共享。reuse.py 根据渲染代码、着色器、JSON 和 MOSS_VERSION 计算版本，排除面板、测试和编剧入口等文件。素材有校验，音轨重新混合。渲染代码变化后首次生成可能全冷。详细见 REUSE.md。

历史对照任务 18bbbecb00bb2b985aa23ffd 和 3ec437c9883b18fd0e725c80 改一句后命中 4/5 镜，使用已有语音 4/4。仅是旧版证据。93d248d203b521e7b8db8e2c 和 8e022dbe28098e0e9376d22e 曾中断，先查日志，勿自动重放。

## 本轮验收

在 pure_code 目录运行以下命令。Python 20 项通过，含 AMD Radeon 780M 上西巷每镜三个时间点的尺寸、深度、GL 错误及亮度检查。Node 模拟 DOM 和请求通过，覆盖导入、草稿、复用、缺失文件、续拍和预检。CF 脚本语法和差异空白检查通过。

```powershell
python -m unittest discover -p 'test*.py'
node test_panel_ui.cjs
node --check ../../SoundBookCF/public/app.js
git -C ../../SoundBookCF diff --check -- public
```

此前自动审批两次拒绝启动本机面板验证，提示未经确认的 Visual Studio 遥测，来源和载荷未确认。本轮没有重启 HTTP 服务、调用真实 Gemini 或重新跑完整 MOSS 成片。模拟测试未覆盖真实浏览器、网络和长时间队列。下一步先排查环境，禁止绕过审批。
