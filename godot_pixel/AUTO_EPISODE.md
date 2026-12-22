# 从中文梗概生成像素短片

在 SoundBookWorker/godot_pixel 目录运行。需要 Python 项目依赖、Godot、FFmpeg、Ollama 和本地 qwen3:4b-instruct，正式导出还需 MOSS-TTS-Nano 权重。可用环境变量 MOSS_REPO 指定模型仓库。程序只访问本机 Ollama，默认端口 11434，无服务时尝试启动临时进程。

```powershell
python -X utf8 auto_episode.py --brief "废土故事。幸存者阿川和哨兵老梁从公路哨站赶往废墟街道，发现每晚重复的求救声来自一段旧录音。" --scenes 2
```

也可以从 UTF-8 文本批量制作，每份文件单独执行。省略 --out 时输出到 output/screenplays 下由梗概、场数、模型和种子计算的子目录。不同任务请使用独立目录。

```powershell
python -X utf8 auto_episode.py --file examples/briefs/letter.txt --scenes 3
python -X utf8 auto_episode.py --file examples/briefs/lantern.txt --scenes 2
python -X utf8 auto_episode.py --file examples/briefs/radio.txt --scenes 2 --plan-only
python -X utf8 auto_episode.py --file examples/briefs/radio.txt --scenes 2 --resume
```

## 输入与质量范围

- 当前面向两人中文短剧，2 至 6 场，题材为现代、南明、废土。请在梗概写清姓名、人物关系、地点、冲突和结局。分场时使用“第一场”“第二场”等，并匹配 --scenes。可用“最后小叶喊回来。”指定收尾。
- --plan-only 只编剧和排演。--resume 使用同参数的 plan.json 重做排演、合成和渲染。更换 --seed 可另起一版。正式导出要求 MOSS，无法使用时停止。
- 分场输入会重新组织全剧对白，普通梗概会做局部校对。最多尝试三版计划，每版最多尝试三种站位和动作组合。系统会检查部分时间冲突、重复台词、演员、动作和成片技术指标，无法保证每个剧情事实正确。
- 只匹配已有许可和动作符合条件的资产。城门和哨站出发的跨场故事可自动插入俯瞰。没有合适的场地或人物可能停止。部分动作会退回说话。缺少专门的道具、表情、群演和音效时，台词可能描述画面没有表现的事件。
- 以 result.json 的 status 为准。planned 仅排演，rendered 表示本次成片通过检查，failed 记录错误。使用旧目录时请勿仅以 MP4 存在判断成功。attempts.json 是失败和重试原因，warnings 在 result.json。检查 plan.json 中的对白、screenplay.json 中的调度和 episode.mp4。技术检查详见 render_qc.json、picture.json、episode.performance.json。

## 云端编剧

默认仍在本机编剧。明确指定平台时会将梗概、创作要求和输出格式发往该平台，可能按平台定价计费。每次任务最多调用一次云端编剧。场面调度、MOSS、渲染和质检仍在本机。接口失败或剧本不合格时转到本地 Ollama，不会轮询其他账户。使用 --resume 时沿用原参数，无需再次请求平台。

```powershell
python -X utf8 auto_episode.py --provider siliconflow --file examples/briefs/radio.txt --scenes 2
python -X utf8 auto_episode.py --provider gemini --file examples/briefs/letter.txt --scenes 3 --plan-only
```

--cloud-model 只接受各平台许可名单中的型号。硅基流动只允许 XingChenAGI/Xing4.1-Preview，付费只允许明确选择的 Gemini。价格变动后需重新核对名单。，--model 指定本地备用模型。硅基流动仅从本机 DPAPI 的 sf3 至 sf7 中随机选一个，不使用环境变量或 Cursor 项。Gemini 优先使用 GEMINI_API_KEY。更换 Windows 用户或机器后需重新配置。Cursor 专用项不会用于制作。planner.json 记录实际编剧来源，attempts.json 记录回退原因。结尾校验只覆盖部分明确用词，不等于人工剧情审校。

## 离线预览

已有 stage.json 和本地音频时，在本目录运行 python offline_preview.py output/screenplays/cloud18。新任务可给 auto_episode.py 增加 --offline-preview。输出为 offline.mp4 和 offline_qc.json。此模式使用 CPU 合成单层背景、人物动作、地图行人、字幕与本地音轨，不需要启动 Godot。适用于双人对白试片，复杂道具、遮挡层和特效可能缺失。预览状态为 preview，独立于正式制作状态。

## 废土动作预览

在含 apoc_survivor_v3 的分镜里，梗概提到感染者追赶或尸潮突围可触发开场追逐。梗概包含驾车意图并存在废土商镇空镜时，在空镜后加入车内视角。跨越剪辑点的对白会禁止插入驾驶段。启用方式为 auto_episode.py 的 --offline-preview。已有分镜可以直接测试另一版动作调度。

```powershell
python -X utf8 offline_preview.py output/screenplays/cloud18 examples/briefs/radio_action.txt
```

新增的事件记录在 action_qc.json，每项依次为原时间线插入帧、类型和时长帧数。生成 action.mp4，保留原 offline.mp4。额外梗概仅选择动作，不改变原对白和选角。当前为固定时长动作段，沿用现有角色跑步精灵和驾驶舱素材。没有逐镜头自由编排或完整格斗动作库。
