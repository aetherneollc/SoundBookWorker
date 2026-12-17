# 纯代码 3D 漫剧交接 · 2026-12-18

## 交接结论

本机两集可生成，未发布本轮改动。已用浏览器登录 https://soundbook-cf.hero-30b.workers.dev/ 跳转到的 https://soundbook-studio.pages.dev/ ，确认线上分集有本机与云端入口，派单开关关闭。未改生产故事、开关或密钥，未创建线上任务。已登录并不意味着本机 Python 能连到同一接口。本环境 Python 访问 /api/health 返回 403，Windows curl 报证书吊销检查离线。不要关闭 TLS 验证。本机两仓库 Git push 预检遇到 MSYS 0xC0000022 导致 Credential Manager 无法启动。GitHub 连接器未列出仓库，读取 CF 提交返回 404。尚未验证线上 D1、R2 和部署版本。

| 工程 | 上次已推基线 | 本地改动，按先后顺序 |
| --- | --- | --- |
| SoundBookCF | ce880dc | 6ee803d、e374394 |
| SoundBookWorker | 0da82b6 | 2ed6d7c、a637648，另附本文 |

路径为 D:\wordk\动态漫 下两个并列仓库。现有工作区直接用本地提交，勿重复打补丁。迁移到新机器时用相应基线，在每个仓库先 git apply --check 对应的 .patch 再 git apply，之后审阅提交。迁移包只包含基线之后的差异，不含项目全量、成片、权重、密钥和缓存。保留其他未提交修改，避免全仓暂存。既有 0024_pure_code_jobs.sql 由上一轮报告已迁移，本轮无需新增迁移。

## 已解决的实际问题

- 线上 Pages 与 API 分域。配对命令改用 API 地址，PowerShell 隐藏输入令牌。Worker 仅显示最近联系状态，令牌有效不代表在线。
- 82 集故事原先逐集拉取续拍记录。现由 GET /api/stories/:id/pure-code-parents 单次查询最近的候选，最多 500 条，按集号倒序。关闭派单时跳过此查询和周期轮询，暂停领取新任务，已领取任务继续。切集清空授权和播放器，按分集暂存本页草稿。刷新浏览器不保证保留。
- 校验角色和动作后才入队。stage 支持沈砾、林遥、老周。西巷和灯塔各有固定演员。阿拓等其他角色没有模型，不能直接将任意故事派给此渲染器。禁止静默替换人物。手写 [bucket] 或 [kit] 切换水桶或医药箱，[handoff] 交接，续集继承 prop、owner、room、left、right。旧数据没有 prop 时沿用箱子。水桶复用西巷的几何模型，交接前先安排接收者出场。
- 重复派单使用数据库唯一约束。租约绑定 Worker，缺 upload 权限的实例跳过需上传任务。仅 queued 和 failed 可改上传授权。断网轮询退避，分片停滞有限重试，最终应答丢失可查进度，重拍写独立对象。成片只有摘要、帧数、语音及必要的连续性记录齐全才可复用。渲染超时默认 3600 秒。

## 本地实测与复现

云端代码测试 222 项，tsc --noEmit 通过，Worker pure_code 测试 33 项及面板 Node 模拟测试通过。跨仓库验收使用真实 Hono 路由、Python Worker、渲染器及 FFmpeg。通信使用进程管道，D1 由内存 SQLite 适配，MEDIA 为内存存储。两集分片传输后逐个比对本地和存储对象 SHA-256，视频库共两条。新构建首次生成 9 镜，7 句本地 MOSS 全命中，未做新台词合成。复跑可能直接复用整片，此时清单仍反映首次渲染统计。

| 文件 | 本地任务目录名 | 时长 | 字节 |
| --- | --- | --- | --- |
| WestAlley-Dispatch.mp4 | 44cebc6d9ca3aa53d5f44aed | 21 秒 | 6934975 |
| CleanWater-Dispatch.mp4 | aca294e55becb86c82180f07 | 16 秒 | 5087205 |

位置为 SoundBookWorker/pure_code/output/acceptance。每个目录含 input.json、plan.json、continuity.json、film.reuse.json、film.mp4 和 render.log。第一集诊所末镜归林遥，第二集首镜继承后换水桶，最终老周持桶。抽查确认画面道具和片尾。两段为短验收样片，未验收十分钟连续叙事或复杂肢体动作。

从 D:\wordk\动态漫 打开 PowerShell，使用 Node 24、Python 3.12、现有 npm 依赖和 pure_code/requirements.txt。以下 opt-in 测试依赖本机已有的 7 句音频，缺失时会停止。

```powershell
Set-Location .\SoundBookCF
npm.cmd test
npm.cmd run typecheck
$env:PURE_CODE_ACCEPTANCE='1'
try { node --experimental-strip-types --import ./test/register_cf.mjs --test test/pure_code_jobs.test.ts } finally { Remove-Item Env:PURE_CODE_ACCEPTANCE }
Set-Location ..\SoundBookWorker\pure_code
python -m unittest discover -p 'test*.py'
node test_panel_ui.cjs
```

## Antigravity 上线顺序

1. 在有原仓库权限的正常终端对两仓库分别执行 git fetch origin 和 git log --oneline origin/main..main，确认没有分叉、不夹带其他改动。先发布 SoundBookCF 后端和 Pages，再更新 Worker，避免旧 API 拒绝新 prop。按现有部署流程执行 git push origin main，分别核实发布状态。检查 Pages 实际加载 app.js?v=pure-studio-20261218b，确认配对命令指向 workers.dev，分集续拍请求返回 200。单看 git 成功不足以确认部署完成。
2. 确认旧任务没有意外待领项。先检查本地 MOSS_REPO 指向 D:\wordk\moss-tts-nano，目录含 models 和 onnx_tts_runtime.py。只用本机 MOSS，替换权重更新 MOSS_VERSION。此前有未确认的 Visual Studio 遥测告警，来源未定位，先核查依赖和出站记录再验证新台词。勿使用聊天中的旧凭据，轮换后由本机输入。
3. 新建独立测试故事和两个短分集，勿在原 82 集故事派单。用短期令牌配对，在 SoundBookWorker 根目录运行新版面板生成的 PowerShell 命令。先查近期在线，再开启派单。首集选择 stage，提交 [depot]沈砾：半桶。够孩子们撑到天黑。 和 [handoff]林遥：滤芯给我。你去开车。 每句独占一行。勾选回传，检查视频库、首尾拖动和本地文件摘要。第二集选择首集做续拍，依次提交 [bucket]林遥：第一桶，先送给摇闸的老伯。 和 [handoff]老周：这桶水……是给我的？ 核查道具、演员、语音和结尾。再改一句新台词验证真实合成及未变镜头复用。结束后吊销测试令牌，恢复开关原值。
4. 失败先关派单，再在任务列表明确取消仍活跃的测试任务，查看本机 output/jobs/<本机哈希>/render.log。先回退 Worker，再回退 Pages 和 API 至原基线部署，保留数据库、原始对象及缓存。勿强推、删表或批量清库。若需要从源码回退，仅对本次提交按逆序 git revert。

## 仍需解决

生产网络和真实 R2 回传尚待确认。当前上传上限 150 MiB，服务端仍整片拼装，长片存在内存风险。放量前改为流式校验和分段写入，做超过 100 MiB 的压力测试。重拍旧对象应先核对引用再按保留期回收。续拍候选超过 500 条时需分页。角色库扩充前需要显式角色映射、外形和音色设定。
