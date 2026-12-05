# MuseTag 宣传片（1.6.9）

- 成片：`out/MuseTag-promo-1080p.mp4`（1920×1080 / 30fps / 56 秒 / H.264 + AAC）
- 轻量版：`out/MuseTag-promo-720p.mp4`
- 封面图：`out/MuseTag-poster.jpg`
- 开发者：**大肥鱼**

## 分镜

| 时间 | 内容 |
|---|---|
| 0–5s | 片头：MuseTag / 音乐标签工坊 / 五音源 · 歌单同步 · 双语歌词 · 待匹配窗口 / 开发者：大肥鱼 |
| 5–10.5s | 痛点：几百首歌，标签一片空白 |
| 10.5–18s | 主界面：只解析文件名，五音源并发搜索，一键写回 |
| 18–25s | 歌词：双语 LRC、逐句时间轴，直接写进音频 |
| 25–34s | 歌单同步：酷狗（含概念版短链）/ 网易云 / QQ，粘贴链接一键读取，按平台 ID 精确匹配 |
| 34–43s | 待匹配窗口：左边歌曲，右边封面/标题/专辑/歌词，窗口内自动匹配、独立进度条、直接「写入全部」 |
| 43–50s | 多选：Shift 连选、Ctrl 加选、右键拖动框选，多选后批量在线搜索/写入 |
| 50–56s | 片尾：免费 · 绿色 · 无广告 / 开发者：大肥鱼 / v1.6.9 |

## 重新生成

```powershell
# 只用仓库内的 imageio-ffmpeg 提供 ffmpeg
python promo/make_promo_169.py --preview 2 8 14 21 29 38 46 52
python promo/make_promo_169.py --render
```

- 画面截图来自 `docs/screenshot-main.png`、`docs/screenshot-playlist.png`、`docs/screenshot-unmatched.png`；
- 背景音乐由脚本用 numpy 合成（和弦铺底 + 低频脉冲 + 琶音 + 转场噪声），不依赖外部素材；
- 字体使用系统「微软雅黑」（msyh.ttc / msyhbd.ttc）。
