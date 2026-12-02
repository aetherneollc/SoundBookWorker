# 第三方素材登记

本文件记录 `godot_pixel/library` 里来自项目外部的字体和图片。登记内容包括来源、作者和许可证。`library/props/` 下的道具由 `asset_pipeline/gen_props.py` 原创绘制，不是第三方素材。

## 字体

- 名称：Fusion Pixel 12px Proportional zh_hans（缝合像素字体，12 像素，比例宽度，简体中文）
- 文件：`fonts/default.ttf`
- 作者：TakWolf（https://takwolf.com）
- 上游项目：https://github.com/TakWolf/fusion-pixel-font
- 获取地址：https://registry.npmmirror.com/@fontsource/fusion-pixel-12px-proportional-sc/-/fusion-pixel-12px-proportional-sc-5.3.0.tgz
- 发行包：`@fontsource/fusion-pixel-12px-proportional-sc@5.3.0`（Fontsource 再分发；包内字体版本号 v2024.05.12）
- 包内文件：`package/files/fusion-pixel-12px-proportional-sc-latin-400-normal.woff2`
- 许可证：SIL Open Font License 1.1（OFL-1.1）
- 许可证链接：https://openfontlicense.org
- 保留字体名：Fusion Pixel
- 许可证全文：`fonts/LICENSE.txt`（发行包内原文，未改写）
- 说明：直连 `api.github.com` 不稳定，因此从 npmmirror 上的 Fontsource 包取得字体。包内文件名含 latin，但名称表写明 Fusion Pixel 12px Proportional zh_hans，cmap 含 17573 个汉字，字符串「深夜便利店·请于今日办理离职 0123456789」可以逐字绘制。已用 fontTools 去掉 WOFF2 压缩，没有改字形、字距或名称表。容器仍是 OpenType CFF（文件头 `OTTO`），按契约要求的路径保存为 `fonts/default.ttf`。Pillow 的 `ImageFont.truetype` 可直接读取。

## 其他第三方图片

无。
