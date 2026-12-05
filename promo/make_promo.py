"""MuseTag 宣传片生成脚本（1920x1080 / 30fps / 46s）。

用法：
    python promo/make_promo.py --preview 2 8 14 20 26 31 36 42
    python promo/make_promo.py --render

视频输出到 promo/out/MuseTag-promo-1080p.mp4，音频由脚本内部合成。
"""

from __future__ import annotations

import argparse
import math
import subprocess
import sys
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
PROMO = ROOT / "promo"
OUT_DIR = PROMO / "out"
TOOLS = PROMO / "tools"
DOCS = ROOT / "docs"

W, H = 1920, 1080
FPS = 30
DURATION = 46.0

FONT_BOLD = Path(r"C:\Windows\Fonts\msyhbd.ttc")
FONT_REG = Path(r"C:\Windows\Fonts\msyh.ttc")

BG_TOP = (9, 11, 19)
BG_BOTTOM = (17, 20, 38)
TEXT = (238, 240, 247)
MUTED = (151, 158, 182)
DIM = (99, 106, 132)
ACCENT = (124, 92, 255)
ACCENT_SOFT = (167, 139, 250)
CYAN = (34, 211, 238)
CARD = (23, 26, 41)
BORDER = (54, 59, 88)
GREEN = (52, 211, 153)
ROSE = (244, 114, 182)


# ------------------------------------------------------------------ 基础工具
def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def ease_out(value: float) -> float:
    value = clamp(value)
    return 1 - (1 - value) ** 3


def ease_in_out(value: float) -> float:
    value = clamp(value)
    return value * value * (3 - 2 * value)


def fade(t: float, start: float, duration: float = 0.5) -> float:
    return ease_in_out(clamp((t - start) / max(duration, 0.001)))


def font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_BOLD if bold else FONT_REG), size)


@lru_cache(maxsize=512)
def text_image(text: str, size: int, color: tuple, bold: bool = True) -> Image.Image:
    fnt = font(size, bold)
    probe = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    left, top, right, bottom = probe.multiline_textbbox((0, 0), text, font=fnt, spacing=8)
    width = max(1, right - left)
    height = max(1, bottom - top)
    image = Image.new("RGBA", (width + 8, height + 8), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.multiline_text((4 - left, 4 - top), text, font=fnt, fill=color, spacing=8)
    return image


def wrap_text(text: str, size: int, max_width: int, bold: bool = False) -> str:
    fnt = font(size, bold)
    probe = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    lines: list[str] = []
    for paragraph in text.split("\n"):
        current = ""
        for char in paragraph:
            trial = current + char
            if probe.textlength(trial, font=fnt) > max_width and current:
                lines.append(current)
                current = char
            else:
                current = trial
        lines.append(current)
    return "\n".join(lines)


def paste_text(
    canvas: Image.Image,
    text: str,
    size: int,
    color: tuple,
    xy: tuple[int, int],
    anchor: str = "cc",
    alpha: float = 1.0,
    bold: bool = True,
) -> None:
    """anchor 用两个字母表示水平/垂直：l/c/r + t/c/b，例如 ``lt``、``cc``。"""
    if alpha <= 0.01:
        return
    layer = text_image(text, size, color, bold)
    if alpha < 0.999:
        layer = layer.copy()
        layer.putalpha(layer.getchannel("A").point(lambda value: int(value * alpha)))
    x, y = xy
    horizontal = anchor[0] if len(anchor) >= 2 else "c"
    vertical = anchor[1] if len(anchor) >= 2 else "c"
    if horizontal == "l":
        pass
    elif horizontal == "r":
        x -= layer.width
    else:
        x -= layer.width // 2
    if vertical == "t":
        pass
    elif vertical == "b":
        y -= layer.height
    else:
        y -= layer.height // 2
    canvas.alpha_composite(layer, (int(x), int(y)))


def rounded_mask(size: tuple[int, int], radius: int) -> Image.Image:
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=radius, fill=255)
    return mask


def card_layer(image: Image.Image, width: int, radius: int = 18, border: tuple = BORDER) -> Image.Image:
    """截图卡片：缩放 + 圆角 + 边框 + 投影，返回带 padding 的 RGBA。"""
    image = image.convert("RGB")
    height = round(image.height * width / image.width)
    image = image.resize((width, height), Image.LANCZOS)

    body = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    body.paste(image, (0, 0))
    body.putalpha(rounded_mask((width, height), radius))

    outline = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(outline).rounded_rectangle(
        (0, 0, width - 1, height - 1), radius=radius, outline=border + (255,), width=2
    )
    body = Image.alpha_composite(body, outline)

    pad = 46
    canvas = Image.new("RGBA", (width + pad * 2, height + pad * 2), (0, 0, 0, 0))
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        (pad, pad + 16, pad + width, pad + height + 16), radius=radius, fill=(0, 0, 0, 170)
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(22))
    canvas = Image.alpha_composite(canvas, shadow)
    canvas.alpha_composite(body, (pad, pad))
    return canvas


@lru_cache(maxsize=8)
def background() -> Image.Image:
    base = Image.new("RGB", (W, H))
    top = np.array(BG_TOP, dtype=np.float32)
    bottom = np.array(BG_BOTTOM, dtype=np.float32)
    rows = np.linspace(0, 1, H, dtype=np.float32)[:, None]
    gradient = top[None, :] * (1 - rows) + bottom[None, :] * rows
    arr = np.repeat(gradient[:, None, :], W, axis=1).astype(np.uint8)
    base = Image.fromarray(arr, "RGB")

    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    glow_specs = [
        (0.18, 0.12, 0.50, (86, 60, 200), 0.55),
        (0.85, 0.25, 0.42, (34, 120, 180), 0.40),
        (0.62, 0.95, 0.55, (90, 50, 160), 0.35),
    ]
    for cx, cy, radius, color, strength in glow_specs:
        distance = np.sqrt(((xx / W - cx) * 1.6) ** 2 + (yy / H - cy) ** 2) / radius
        falloff = np.clip(1 - distance, 0, 1) ** 2
        layer = np.zeros((H, W, 3), dtype=np.float32)
        for channel, value in enumerate(color):
            layer[:, :, channel] = falloff * value * strength
        arr = np.clip(arr.astype(np.float32) + layer, 0, 255).astype(np.uint8)
        base = Image.fromarray(arr, "RGB")

    grid = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    grid_draw = ImageDraw.Draw(grid)
    for x in range(0, W, 96):
        grid_draw.line((x, 0, x, H), fill=(255, 255, 255, 5))
    for y in range(0, H, 96):
        grid_draw.line((0, y, W, y), fill=(255, 255, 255, 5))
    base = Image.alpha_composite(base.convert("RGBA"), grid)

    vignette = Image.new("L", (W, H), 0)
    vd = ImageDraw.Draw(vignette)
    vd.ellipse((-W * 0.25, -H * 0.25, W * 1.25, H * 1.25), fill=255)
    vignette = vignette.filter(ImageFilter.GaussianBlur(220))
    dark = Image.new("RGBA", (W, H), (0, 0, 0, 210))
    dark.putalpha(Image.eval(vignette, lambda value: 210 - int(value * 0.78)))
    base = Image.alpha_composite(base, dark)
    return base.convert("RGB")


def base_canvas() -> Image.Image:
    return background().convert("RGBA")


def vignette_overlay(alpha: int = 120) -> Image.Image:
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rectangle((0, 0, W, H), fill=(5, 6, 12, alpha))
    return overlay


def zoom_screenshot(
    shot: Image.Image,
    center: tuple[float, float],
    scale: float,
    dim: int = 110,
) -> Image.Image:
    """把截图按比例放大后取 1920x1080 视口，模拟镜头推近。"""
    big = shot.resize((round(shot.width * scale), round(shot.height * scale)), Image.LANCZOS)
    cx, cy = int(big.width * center[0]), int(big.height * center[1])
    left = min(max(0, cx - W // 2), max(0, big.width - W))
    top = min(max(0, cy - H // 2), max(0, big.height - H))
    canvas = big.crop((left, top, left + W, top + H)).convert("RGBA")
    if dim:
        canvas = Image.alpha_composite(canvas, vignette_overlay(dim))
    return canvas


def side_panel(canvas: Image.Image, x: int, y: int, width: int, height: int, alpha: float = 0.92) -> None:
    panel = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(panel)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=26, fill=(13, 15, 26, int(255 * alpha)))
    draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=26, outline=(70, 76, 112, 200), width=2)
    canvas.alpha_composite(panel, (x, y))


def chip(
    canvas: Image.Image,
    text: str,
    xy: tuple[int, int],
    size: int = 30,
    color: tuple = TEXT,
    bg: tuple = (36, 40, 62, 235),
    border: tuple = (78, 84, 122, 255),
    pad_x: int = 22,
    pad_y: int = 12,
    alpha: float = 1.0,
    accent: tuple | None = None,
    height: int | None = None,
) -> tuple[int, int]:
    label = text_image(text, size, color, bold=True)
    extra = 12 if accent is not None else 0
    width = label.width + pad_x * 2 + extra
    height = height or (label.height + pad_y * 2)
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=height // 2, fill=bg, outline=border, width=2)
    if accent is not None:
        draw.ellipse((pad_x - 6, height // 2 - 5, pad_x + 4, height // 2 + 5), fill=accent)
    layer.alpha_composite(label, (pad_x + extra, (height - label.height) // 2))
    if alpha < 0.999:
        layer = layer.copy()
        layer.putalpha(layer.getchannel("A").point(lambda value: int(value * alpha)))
    canvas.alpha_composite(layer, (int(xy[0]), int(xy[1])))
    return width, height


def chip_size(text: str, size: int = 30, pad_x: int = 22, pad_y: int = 12, accent: bool = False) -> tuple[int, int]:
    label = text_image(text, size, TEXT, bold=True)
    return label.width + pad_x * 2 + (12 if accent else 0), label.height + pad_y * 2


def bullet_list(canvas: Image.Image, items: list[str], x: int, y: int, width: int, t: float, start: float = 0.0) -> int:
    cursor = y
    for index, item in enumerate(items):
        alpha = fade(t, start + index * 0.18, 0.45)
        if alpha <= 0:
            cursor += 64
            continue
        dot_x = x + 12
        dot_y = cursor + 22
        dot = Image.new("RGBA", (26, 26), (0, 0, 0, 0))
        ImageDraw.Draw(dot).ellipse((4, 4, 21, 21), fill=ACCENT + (int(255 * alpha),))
        canvas.alpha_composite(dot, (dot_x - 8, dot_y - 8))
        wrapped = wrap_text(item, 29, width - 54, bold=False)
        paste_text(canvas, wrapped, 29, TEXT, (x + 42, cursor + 7), anchor="lt", alpha=alpha, bold=False)
        lines = wrapped.count("\n") + 1
        cursor += 34 + lines * 38
    return cursor


# ------------------------------------------------------------------ 素材
@lru_cache(maxsize=4)
def shot(name: str) -> Image.Image:
    return Image.open(DOCS / name).convert("RGB")


@lru_cache(maxsize=4)
def card(name: str, width: int) -> Image.Image:
    return card_layer(shot(name), width)


@lru_cache(maxsize=2)
def icon(size: int) -> Image.Image:
    image = Image.open(ROOT / "assets" / "icon.png").convert("RGBA")
    return image.resize((size, size), Image.LANCZOS)


# ------------------------------------------------------------------ 场景
S1_END = 5.0
S2_END = 10.5
S3_END = 18.0
S4_END = 24.0
S5_END = 29.0
S6_END = 34.5
S7_END = 39.0
END = 46.0


def scene_intro(t: float) -> Image.Image:
    canvas = base_canvas()
    # 轻微移动的光斑
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for index, (cx, cy, radius, color) in enumerate(
        [(0.5, 0.34, 420, (124, 92, 255)), (0.42, 0.62, 300, (34, 211, 238))]
    ):
        offset = math.sin(t * 0.5 + index) * 30
        gd.ellipse(
            (W * cx - radius + offset, H * cy - radius, W * cx + radius + offset, H * cy + radius),
            fill=color + (18,),
        )
    glow = glow.filter(ImageFilter.GaussianBlur(90))
    canvas = Image.alpha_composite(canvas, glow)

    scale = 0.72 + 0.28 * ease_out(t / 0.9)
    logo_size = int(150 * scale)
    logo = icon(logo_size)
    logo_alpha = fade(t, 0.0, 0.7)
    if logo_alpha < 1:
        logo = logo.copy()
        logo.putalpha(logo.getchannel("A").point(lambda v: int(v * logo_alpha)))
    canvas.alpha_composite(logo, ((W - logo_size) // 2, 250))

    paste_text(canvas, "MuseTag", 150, TEXT, (W // 2, 500), alpha=fade(t, 0.25, 0.6))
    paste_text(canvas, "音 乐 标 签 工 坊", 44, ACCENT_SOFT, (W // 2, 620), alpha=fade(t, 0.5, 0.6))
    paste_text(
        canvas,
        "从文件名出发，一键补全标签、封面与双语歌词",
        32,
        MUTED,
        (W // 2, 700),
        alpha=fade(t, 0.8, 0.6),
        bold=False,
    )

    credit_alpha = fade(t, 2.4, 0.6)
    if credit_alpha > 0:
        line_w = int(90 * credit_alpha)
        ImageDraw.Draw(canvas).line((W // 2 - line_w, 806, W // 2 + line_w, 806), fill=ACCENT + (int(200 * credit_alpha),), width=2)
    paste_text(canvas, "开发者：大肥鱼", 34, TEXT, (W // 2, 850), alpha=credit_alpha)
    paste_text(canvas, "Windows · v1.5.4", 24, DIM, (W // 2, 912), alpha=fade(t, 3.2, 0.6), bold=False)

    if t > 4.3:
        canvas = Image.blend(canvas.convert("RGB"), Image.new("RGB", (W, H), (5, 6, 12)), clamp((t - 4.3) / 0.7) * 0.55).convert("RGBA")
    return canvas


def scene_problem(t: float) -> Image.Image:
    canvas = base_canvas()
    paste_text(canvas, "几百首歌，标签却是一片空白？", 56, TEXT, (W // 2, 180), alpha=fade(t, 0.0, 0.6))

    card_w, card_h = 1100, 590
    x0, y0 = (W - card_w) // 2, 280
    panel = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(panel)
    draw.rounded_rectangle((0, 0, card_w - 1, card_h - 1), radius=28, fill=(20, 23, 37, 245), outline=(60, 66, 98, 255), width=2)
    canvas.alpha_composite(panel, (x0, y0))

    # 封面占位
    alpha = fade(t, 0.3, 0.5)
    ph = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    ph_draw = ImageDraw.Draw(ph)
    ph_draw.rounded_rectangle((0, 0, 199, 199), radius=20, fill=(31, 35, 54, 255), outline=(70, 76, 110, 255), width=2)
    ph_draw.text((100, 86), "?", font=font(76), fill=(120, 126, 155, 255), anchor="mm")
    if alpha < 1:
        ph = ph.copy()
        ph.putalpha(ph.getchannel("A").point(lambda v: int(v * alpha)))
    canvas.alpha_composite(ph, (x0 + 60, y0 + 70))
    paste_text(canvas, "封面缺失", 24, ROSE, (x0 + 160, y0 + 300), anchor="ct", alpha=fade(t, 0.5, 0.5))

    rows = ["标题", "艺术家", "专辑", "歌词"]
    for index, label in enumerate(rows):
        row_y = y0 + 68 + index * 118
        row_alpha = fade(t, 0.6 + index * 0.24, 0.5)
        paste_text(canvas, label, 26, DIM, (x0 + 330, row_y), anchor="lt", alpha=row_alpha, bold=False)
        value = "缺失" if label == "歌词" else "—"
        color = ROSE if label == "歌词" else (112, 118, 146)
        paste_text(canvas, value, 34, color, (x0 + 330, row_y + 38), anchor="lt", alpha=row_alpha)
        ImageDraw.Draw(canvas).line(
            (x0 + 330, row_y + 92, x0 + card_w - 60, row_y + 92),
            fill=(52, 57, 84, int(130 * row_alpha)),
            width=1,
        )

    paste_text(canvas, "手动一首首补？一下午就没了。", 32, MUTED, (W // 2, 915), alpha=fade(t, 2.8, 0.6), bold=False)
    chip(canvas, "368 首待整理", (W // 2 - 100, 968), size=22, alpha=fade(t, 3.3, 0.5), accent=ROSE)
    return canvas


def scene_main(t: float) -> Image.Image:
    canvas = base_canvas()
    slide = ease_out(clamp((t - 0.35) / 1.1))
    card_img = card("screenshot-main.png", 1020)
    # 进入时从右侧滑入
    x = int(780 + (1 - slide) * 320)
    y = int(160 + (1 - slide) * 40)
    zoom = 1.0 + 0.035 * clamp((t - 0.4) / 7.2)
    scaled = card_img.resize((int(card_img.width * zoom), int(card_img.height * zoom)), Image.LANCZOS)
    if slide < 1:
        scaled = scaled.copy()
        scaled.putalpha(scaled.getchannel("A").point(lambda v: int(v * slide)))
    canvas.alpha_composite(scaled, (x - 40, y - 40))

    paste_text(canvas, "只要文件名，", 54, TEXT, (110, 220), anchor="lc", alpha=fade(t, 0.15, 0.6))
    paste_text(canvas, "剩下的交给 MuseTag", 54, ACCENT_SOFT, (110, 284), anchor="lc", alpha=fade(t, 0.3, 0.6))
    paste_text(canvas, "不读旧标签，避免用错误信息搜到错误结果", 25, MUTED, (112, 352), anchor="lc", alpha=fade(t, 0.5, 0.6), bold=False)

    items = [
        "① 解析「作者 - 歌名」",
        "② 五音源并发搜索",
        "③ 一键写回音频标签",
    ]
    cursor = 420
    for index, item in enumerate(items):
        alpha = fade(t, 1.0 + index * 0.3, 0.5)
        width, height = chip(canvas, item, (112, cursor), size=26, alpha=alpha, height=66, accent=ACCENT if index == 0 else CYAN if index == 1 else GREEN)
        cursor += height + 18

    paste_text(canvas, "网易云 · 酷狗 · QQ · 酷我 · iTunes", 22, DIM, (114, 690), anchor="lc", alpha=fade(t, 2.4, 0.6), bold=False)
    return canvas


def scene_lyrics(t: float) -> Image.Image:
    canvas = zoom_screenshot(shot("screenshot-main.png"), (0.83, 0.735), 2.35 + 0.05 * clamp(t / 6), dim=120)
    # 左侧渐变，保证文字可读
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for x in range(0, 980):
        alpha = int(215 * (1 - x / 980) ** 1.6)
        ImageDraw.Draw(shade).line((x, 0, x, H), fill=(5, 6, 12, alpha))
    canvas = Image.alpha_composite(canvas, shade)
    side_panel(canvas, 0, 110, 744, 880, alpha=1.0)

    paste_text(canvas, "双语 LRC，", 64, TEXT, (120, 250), anchor="lc", alpha=fade(t, 0.1, 0.6))
    paste_text(canvas, "直接写进音频", 64, ACCENT_SOFT, (120, 334), anchor="lc", alpha=fade(t, 0.25, 0.6))
    bullet_list(
        canvas,
        [
            "原文 + 译文，逐句时间轴",
            "椒盐音乐 / Salt Player 可直接读",
            "需要时再另存同名 .lrc",
        ],
        132,
        430,
        620,
        t,
        start=0.5,
    )
    width, _ = chip(canvas, "ID3v2.3 · USLT · UTF-8", (132, 760), size=22, alpha=fade(t, 1.8, 0.5), accent=CYAN, height=54)
    return canvas


def scene_cover(t: float) -> Image.Image:
    canvas = zoom_screenshot(shot("screenshot-main.png"), (0.70, 0.22), 2.7 + 0.06 * clamp(t / 5), dim=110)
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for x in range(0, 980):
        alpha = int(220 * (1 - x / 980) ** 1.6)
        ImageDraw.Draw(shade).line((x, 0, x, H), fill=(5, 6, 12, alpha))
    canvas = Image.alpha_composite(canvas, shade)
    side_panel(canvas, 0, 110, 856, 880, alpha=1.0)

    paste_text(canvas, "封面、专辑、年份，", 58, TEXT, (120, 240), anchor="lc", alpha=fade(t, 0.1, 0.6))
    paste_text(canvas, "自动补齐", 58, ACCENT_SOFT, (120, 316), anchor="lc", alpha=fade(t, 0.25, 0.6))
    bullet_list(
        canvas,
        [
            "QQ 没封面？自动借酷狗 / 网易云",
            "排除合辑、精选集与派生版本",
            "清理标题里的 .flac / .mp3 后缀",
        ],
        132,
        420,
        650,
        t,
        start=0.5,
    )
    chip(canvas, "跨音源封面校正", (132, 760), size=22, alpha=fade(t, 1.7, 0.5), accent=GREEN, height=54)
    return canvas


def scene_batch(t: float) -> Image.Image:
    canvas = base_canvas()
    card_img = card("screenshot-search.png", 900)
    slide = ease_out(clamp((t - 0.25) / 0.9))
    scaled = card_img
    if slide < 1:
        scaled = scaled.copy()
        scaled.putalpha(scaled.getchannel("A").point(lambda v: int(v * slide)))
    canvas.alpha_composite(scaled, (70 - int((1 - slide) * 240), 170))

    paste_text(canvas, "多选、批量、", 56, TEXT, (1120, 230), anchor="lc", alpha=fade(t, 0.15, 0.6))
    paste_text(canvas, "更聪明", 56, ACCENT_SOFT, (1120, 306), anchor="lc", alpha=fade(t, 0.3, 0.6))
    bullet_list(
        canvas,
        [
            "Ctrl / Shift 多选，只匹配选中的",
            "批量写入，进度一目了然",
            "默认 30% 阈值，小众歌也能搜到",
            "纯音乐、AI 凑词、制作名单自动跳过",
        ],
        1132,
        400,
        680,
        t,
        start=0.5,
    )
    return canvas


def scene_formats(t: float) -> Image.Image:
    canvas = base_canvas()
    paste_text(canvas, "你常用的格式，都支持", 62, TEXT, (W // 2, 300), alpha=fade(t, 0.0, 0.6))
    paste_text(
        canvas,
        "封面、歌词、翻译全部内嵌 · 安全写入（临时副本 + 校验）",
        28,
        MUTED,
        (W // 2, 380),
        alpha=fade(t, 0.3, 0.6),
        bold=False,
    )

    formats = ["MP3", "FLAC", "M4A", "OGG", "Opus", "WAV", "AIFF"]
    sizes = [chip_size(name, size=34, pad_x=34, pad_y=18, accent=True) for name in formats]
    total = sum(w for w, _ in sizes) + 24 * (len(formats) - 1)
    x = (W - total) // 2
    for index, name in enumerate(formats):
        alpha = fade(t, 0.7 + index * 0.12, 0.4)
        chip(canvas, name, (x, 470), size=34, pad_x=34, pad_y=18, alpha=alpha, accent=[ACCENT, CYAN, GREEN][index % 3], height=92)
        x += sizes[index][0] + 24

    paste_text(canvas, "ID3v2.3 · 兼容更多播放器", 26, DIM, (W // 2, 650), alpha=fade(t, 1.8, 0.6), bold=False)
    return canvas


def scene_outro(t: float) -> Image.Image:
    canvas = base_canvas()
    logo = icon(120)
    canvas.alpha_composite(logo, ((W - 120) // 2, 210))
    paste_text(canvas, "MuseTag", 116, TEXT, (W // 2, 410), alpha=fade(t, 0.1, 0.6))
    paste_text(canvas, "音 乐 标 签 工 坊", 34, ACCENT_SOFT, (W // 2, 500), alpha=fade(t, 0.3, 0.6))
    paste_text(canvas, "免费 · 绿色 · 无广告", 28, MUTED, (W // 2, 570), alpha=fade(t, 0.5, 0.6), bold=False)

    alpha = fade(t, 1.2, 0.7)
    ImageDraw.Draw(canvas).line((W // 2 - 260, 650, W // 2 + 260, 650), fill=(70, 76, 112, int(220 * alpha)), width=2)
    paste_text(canvas, "开发者：大肥鱼", 64, ACCENT_SOFT, (W // 2, 740), alpha=alpha)
    paste_text(canvas, "从文件名出发，让每一首歌都完整", 28, MUTED, (W // 2, 830), alpha=fade(t, 2.0, 0.7), bold=False)
    paste_text(canvas, "v1.5.4", 24, DIM, (W // 2, 900), alpha=fade(t, 2.4, 0.6), bold=False)

    if t > 6.0:
        canvas = Image.blend(canvas.convert("RGB"), Image.new("RGB", (W, H), (3, 4, 8)), clamp((t - 6.0) / 1.0)).convert("RGBA")
    return canvas


SCENES = [
    (0.0, S1_END, scene_intro),
    (S1_END, S2_END, scene_problem),
    (S2_END, S3_END, scene_main),
    (S3_END, S4_END, scene_lyrics),
    (S4_END, S5_END, scene_cover),
    (S5_END, S6_END, scene_batch),
    (S6_END, S7_END, scene_formats),
    (S7_END, END, scene_outro),
]
TRANSITION = 0.45


BOUNDARIES = [boundary for _start, boundary, _func in SCENES[:-1]]


def render_frame(t: float) -> Image.Image:
    frame = None
    for start, end, func in SCENES:
        if start <= t < end:
            frame = func(t - start)
            break
    if frame is None:
        frame = SCENES[-1][2](END - SCENES[-1][0])

    # 场景切换用快速压黑过渡，避免两屏文字叠在一起
    nearest = min(abs(t - boundary) for boundary in BOUNDARIES)
    if nearest < TRANSITION:
        factor = 0.10 + 0.90 * (nearest / TRANSITION)
        rgb = frame.convert("RGB")
        frame = Image.eval(rgb, lambda value: int(value * factor)).convert("RGBA")
    return frame


# ------------------------------------------------------------------ 音频
def build_audio(path: Path, duration: float = DURATION) -> None:
    sample_rate = 44100
    total = int(duration * sample_rate)
    t = np.arange(total, dtype=np.float32) / sample_rate

    def midi(note: int) -> float:
        return 440.0 * 2 ** ((note - 69) / 12)

    chords = [
        (57, 60, 64, 69),  # Am
        (53, 57, 60, 65),  # F
        (48, 52, 55, 60),  # C
        (55, 59, 62, 67),  # G
    ]
    audio = np.zeros((total, 2), dtype=np.float32)

    def add(signal: np.ndarray, pan: float = 0.0, gain: float = 1.0) -> None:
        left = np.sqrt((1 - pan) / 2)
        right = np.sqrt((1 + pan) / 2)
        audio[:, 0] += signal * left * gain
        audio[:, 1] += signal * right * gain

    # 和弦铺底
    chord_length = duration / len(chords) / 3
    for index in range(int(duration / chord_length) + 1):
        chord = chords[index % len(chords)]
        start = index * chord_length
        if start >= duration:
            break
        length = min(chord_length * 1.35, duration - start)
        local = np.arange(int(length * sample_rate)) / sample_rate
        env = np.minimum(local / 0.9, 1.0) * np.exp(-np.maximum(local - chord_length * 0.75, 0) * 1.4)
        for note in chord:
            freq = midi(note)
            for detune, pan in ((0.998, -0.35), (1.002, 0.35)):
                wave_ = (
                    np.sin(2 * np.pi * freq * detune * local)
                    + 0.30 * np.sin(4 * np.pi * freq * detune * local)
                    + 0.12 * np.sin(6 * np.pi * freq * detune * local)
                )
                signal = (wave_ * env * 0.045).astype(np.float32)
                pad = np.zeros(total, dtype=np.float32)
                begin = int(start * sample_rate)
                pad[begin:begin + len(signal)] = signal
                add(pad, pan=pan)

    # 低音脉冲
    beat = 0.72
    for index in range(int(duration / beat)):
        start = index * beat
        length = 0.9
        local = np.arange(int(length * sample_rate)) / sample_rate
        env = np.exp(-local * 4.2) * (1 - np.exp(-local * 40))
        freq = midi(chords[int(start / chord_length) % len(chords)][0] - 12)
        signal = (np.sin(2 * np.pi * freq * local) * env * 0.16).astype(np.float32)
        pad = np.zeros(total, dtype=np.float32)
        begin = int(start * sample_rate)
        pad[begin:begin + len(signal)] = signal
        add(pad, pan=0.0)

    # 琶音
    scale = [0, 4, 7, 11, 14, 19]
    step = 0.36
    for index in range(int(duration / step)):
        start = index * step
        chord = chords[int(start / chord_length) % len(chords)]
        note = chord[index % len(chord)] + 12 + (0 if index % 8 < 4 else 12)
        freq = midi(note)
        local = np.arange(int(0.5 * sample_rate)) / sample_rate
        env = np.exp(-local * 7) * (1 - np.exp(-local * 200))
        signal = (np.sin(2 * np.pi * freq * local) * env * 0.035).astype(np.float32)
        pad = np.zeros(total, dtype=np.float32)
        begin = int(start * sample_rate)
        pad[begin:begin + len(signal)] = signal
        add(pad, pan=(-0.3 if index % 2 else 0.3))

    # 场景切换的噪声扫频
    for moment in (S1_END, S2_END, S3_END, S4_END, S5_END, S6_END, S7_END):
        length = 0.7
        local = np.arange(int(length * sample_rate)) / sample_rate
        env = np.sin(np.pi * np.clip(local / length, 0, 1)) ** 2
        noise = np.random.default_rng(int(moment * 100)).normal(0, 1, len(local)).astype(np.float32)
        kernel = np.ones(24) / 24
        noise = np.convolve(noise, kernel, mode="same")
        signal = (noise * env * 0.028).astype(np.float32)
        pad = np.zeros(total, dtype=np.float32)
        begin = int((moment - length * 0.5) * sample_rate)
        if begin >= 0:
            pad[begin:begin + len(signal)] = signal
            add(pad, pan=0.0)

    # 母带：淡入淡出 + 限幅
    fade_in = np.ones(total, dtype=np.float32)
    fade_in[: int(1.2 * sample_rate)] = np.linspace(0, 1, int(1.2 * sample_rate))
    audio *= fade_in[:, None]
    fade_out = np.ones(total, dtype=np.float32)
    fade_len = int(2.4 * sample_rate)
    fade_out[-fade_len:] = np.linspace(1, 0, fade_len)
    audio *= fade_out[:, None]
    audio /= max(1e-6, np.max(np.abs(audio))) / 0.55
    audio = np.tanh(audio * 1.1) * 0.9

    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())


# ------------------------------------------------------------------ 编码
def find_ffmpeg() -> Path:
    for candidate in (
        TOOLS / "ffmpeg.exe",
        TOOLS / "ffmpeg" / "bin" / "ffmpeg.exe",
        TOOLS / "ffmpeg-master-latest-win64-gpl-shared" / "bin" / "ffmpeg.exe",
    ):
        if candidate.exists():
            return candidate
    for candidate in sorted((TOOLS / "py" / "imageio_ffmpeg" / "binaries").glob("ffmpeg-*.exe")):
        return candidate
    raise SystemExit("找不到 ffmpeg.exe，请把解压后的 ffmpeg/bin 放到 promo/tools/")


def preview(times: list[float]) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for moment in times:
        frame = render_frame(moment)
        path = OUT_DIR / f"preview-{moment:05.1f}.png"
        frame.convert("RGB").save(path)
        print("saved", path)


def render() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    audio_path = OUT_DIR / "promo_audio.wav"
    build_audio(audio_path)
    ffmpeg = find_ffmpeg()
    output = OUT_DIR / "MuseTag-promo-1080p.mp4"
    command = [
        str(ffmpeg),
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{W}x{H}",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-i",
        str(audio_path),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "19",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-shortest",
        "-movflags",
        "+faststart",
        str(output),
    ]
    process = subprocess.Popen(command, stdin=subprocess.PIPE)
    total = int(DURATION * FPS)
    try:
        for index in range(total):
            frame = render_frame(index / FPS)
            process.stdin.write(frame.convert("RGB").tobytes())
            if index % 90 == 0:
                print(f"frame {index}/{total}", flush=True)
    finally:
        if process.stdin:
            process.stdin.close()
        process.wait()
    print("video ->", output)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--preview", nargs="*", type=float)
    parser.add_argument("--render", action="store_true")
    args = parser.parse_args()
    if args.preview is not None:
        preview(args.preview or [1, 6, 12, 20, 26, 31, 36, 42])
    if args.render:
        render()


if __name__ == "__main__":
    main()
