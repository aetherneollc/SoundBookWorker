# Anime Studio (`gflow_anime`)

`gflow_anime` 是以 Google Flow (`gflow-cli` MCP) 为主产、Gemini 为导演/视觉质检/配音/配乐引擎的动画剧集与动画电影生产管线。

## 管线流程

```mermaid
flowchart LR
  A["剧本 / Manifest"] --> B["Director (Gemini 4 Hydrogen)"]
  B --> C["Bible 资产 (nano3 设定图/场景原画)"]
  C --> D["Voice 先行 (Gemini 3.8 TTS / Edge 兜底)"]
  D --> E["Keyframes (参考图梯子 + 视觉 QC)"]
  E --> F["Animate (veo-lite cap=0 / Hero omni-1.2-flash)"]
  F --> G["Music (Lyria 3.5)"]
  G --> H["Conform (24fps / twos / 调色 / 辉光 / ASS字幕 / Ducking)"]
  H --> I["final.mp4 + srt + contact_sheet + report.json"]
```

## 质量与预算原则

- **视觉圣经优先**：先用 `nano3` 生成角色四视图/表情设定表、特写肖像与场景空镜原画，并在同一 Flow Project 中以 UUID 引用保持一致性。
- **对白驱动时长**：配音先于视频生成，实测音频时长自动反推镜头时长；超过单段上限自动拆为反打镜头。
- **严格预算阶梯**：常规镜头优先使用 `veo-lite-lp`（低优先级，免费、较慢）+ `max_credits=0`。仅当 `veo-lite-lp` 不可用/被拒时才自动回退至 `veo-lite`（实测约 5 credits/段）。仅标记 `hero: true` 的情绪高潮镜头使用 `omni-1.2-flash`。所有付费花费均计入每片 `max_credits`（默认 `1500`）总上限；剩余额度低于 5 时立即停机并报告，绝不超支。
- **自动对账、绝不重发**：当 `wait=false` 任务返回 `charged=maybe/yes` 或 `next_action=reconcile`（如响应体不可读 `bOKtO`）时，自动调用免费的 `gflow_reconcile_task`（必要时配合 `gflow_download_media`）找回已生成片段；仅在 `failed`/`unknown` 时标记 `needs_reconcile` 并停机，绝不重新提交。
- **配音与配乐**：`GEMINI_API_KEY` 若为 Vertex AI Express 密钥（`AQ.` 开头），TTS 使用 `gemini-3.8-flash-tts`（回退 `gemini-2.5-flash-preview-tts` 与 Edge TTS）；Lyria 在 Vertex Express 下不可用，因此自动跳过 AI 配乐，仅混音人声 + Veo 原生环境音（更换为 AI Studio 密钥后将自动启用 Lyria）。
- **导演/质检弹性回退**：导演分镜与视觉 QC 优先使用 Vertex Express（`gemini-4-hydrogen` → `gemini-3.5-flash-lite`，对偶发 403 自动重试）；全部失败时自动回退至 ModelHub（`MODELHUB_BASE_URL` / `MODELHUB_API_KEY`，固定 `auto/vision`）。
- **电影语言与调色**：导演规则包含空镜（pillow shots）、180° 轴线与视线匹配、景别交替、特写插入、静帧表演 `twos`（12fps→24fps）、运镜 `ones`、克制曲线调色、低强度辉光、胶片颗粒、可选 `2.39:1` 电影黑边、人声侧链压低配乐与 `-14 LUFS` 响度标准化。
- **提示词规范**：禁止在提示词中出现任何在世艺术家/导演姓名；只描述画面光线、线条、色阶与镜头语言。

## 本地运行

1. 在已 gitignore 的 `SoundBookWorker/.env` 中配置 `GFLOW_MCP_TOKEN`（及可选 `GFLOW_MCP_URL`）。`GEMINI_API_KEY` 会自动从环境变量或 `SoundBookCF/.dev.vars` 读取。
2. 能力探针（门禁检查）：
   ```powershell
   python -m anime_studio probe --spend-free --out outputs/anime_probe
   ```
3. 试映短片《雨后的光》：
   ```powershell
   python -m anime_studio pilot --out outputs/anime_pilot
   ```
4. 自定义项目：
   ```powershell
   python -m anime_studio make path/to/manifest.json --out outputs/my_film --max-credits 1500
   ```

## 云端运行器与所需 Secrets

### GitHub Actions（默认，支持自动续跑）
- 在仓库 Actions Secrets 中确保存在：
  - `GFLOW_MCP_URL`
  - `GFLOW_MCP_TOKEN`
  - `GEMINI_API_KEY`（**新增必填**，可复用 Vertex Express 密钥）
  - `MODELHUB_BASE_URL` / `MODELHUB_API_KEY`（可选，Vertex 偶发 403 时的 `auto/vision` 备选）
  - 既有 R2 与 CALLBACK secrets
- `render.yml` 单次时间预算为 `270` 分钟。超时会同步进度到 `anime_jobs/<job_id>/` 并以退出码 `75` 退出，由 workflow 自动派发下一次 `workflow_dispatch` 续跑。

### Google Colab（长片/电影推荐）
- 入口：`colab/anime_studio.ipynb`
- 在 Colab Secrets 中配置 `GFLOW_MCP_TOKEN`、`GEMINI_API_KEY`、`R2_*`、`AWS_*`、`CALLBACK_*`，填入 `JOB_ID` 与 `MANIFEST_KEY` 后依次运行即可。

## 已知限制

- Veo 对白镜头为配音后制（ADR 风格），不保证逐音节精准口型同步。
- 角色跨镜头一致性受限于 Flow 参考图与视频生成模型，属尽力约束而非逐像素锁定。
- 单浏览器 profile 下生成串行，约每 1–2 分钟产出 1 条候选片段；90 分钟动画长片需多日断点续跑。
