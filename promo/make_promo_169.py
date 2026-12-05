"""MuseTag 1.6.9 宣传片（1920x1080 / 30fps / 56s）。

用法：
    python promo/make_promo_169.py --preview 2 8 14 21 29 38 46 52
    python promo/make_promo_169.py --render
"""

from __future__ import annotations

import argparse
import math
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_promo as B  # noqa: E402

W, H, FPS = B.W, B.H, B.FPS
DURATION = 56.0
OUT_DIR = B.OUT_DIR
TEXT, MUTED, DIM = B.TEXT, B.MUTED, B.DIM
ACCENT, ACCENT_SOFT, CYAN, GREEN, ROSE = B.ACCENT, B.ACCENT_SOFT, B.CYAN, B.GREEN, B.ROSE
CARD, BORDER = B.CARD, B.BORDER


def fade(t, start, duration=0.6):
    return B.fade(t, start, duration)


def intro(t):
    canvas = B.base_canvas()
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for index, (cx, cy, radius, color) in enumerate(
        [(0.5, 0.32, 430, (124, 92, 255)), (0.4, 0.64, 320, (34, 211, 238))]
    ):
        offset = math.sin(t * 0.5 + index) * 30
        gd.ellipse(
            (W * cx - radius + offset, H * cy - radius, W * cx + radius + offset, H * cy + radius),
            fill=color + (20,),
        )
    glow = glow.filter(ImageFilter.GaussianBlur(90))
    canvas = Image.alpha_composite(canvas, glow)

    scale = 0.72 + 0.28 * B.ease_out(t / 0.9)
    logo_size = int(150 * scale)
    logo = B.icon(logo_size)
    logo_alpha = fade(t, 0.0, 0.7)
    if logo_alpha < 1:
        logo = logo.copy()
        logo.putalpha(logo.getchannel("A").point(lambda v: int(v * logo_alpha)))
    canvas.alpha_composite(logo, ((W - logo_size) // 2, 230))

    B.paste_text(canvas, "MuseTag", 150, TEXT, (W // 2, 480), alpha=fade(t, 0.25, 0.6))
    B.paste_text(canvas, "音 乐 标 签 工 坊", 44, ACCENT_SOFT, (W // 2, 600), alpha=fade(t, 0.5, 0.6))
    B.paste_text(
        canvas,
        "五音源搜索 · 歌单同步 · 双语歌词 · 待匹配窗口",
        30,
        MUTED,
        (W // 2, 680),
        alpha=fade(t, 0.8, 0.6),
        bold=False,
    )

    credit_alpha = fade(t, 2.0, 0.6)
    if credit_alpha > 0:
        line_w = int(110 * credit_alpha)
        ImageDraw.Draw(canvas).line(
            (W // 2 - line_w, 780, W // 2 + line_w, 780),
            fill=ACCENT + (int(200 * credit_alpha),),
            width=2,
        )
    B.paste_text(canvas, "开发者：大肥鱼", 36, TEXT, (W // 2, 830), alpha=credit_alpha)
    B.paste_text(canvas, "Windows · v1.6.9", 24, DIM, (W // 2, 900), alpha=fade(t, 3.0, 0.6), bold=False)

    if t > 4.2:
        canvas = Image.blend(
            canvas.convert("RGB"), Image.new("RGB", (W, H), (5, 6, 12)), B.clamp((t - 4.2) / 0.8) * 0.55
        ).convert("RGBA")
    return canvas


def playlist(t):
    canvas = B.base_canvas()
    slide = B.ease_out(B.clamp((t - 0.25) / 1.0))
    card = B.card("screenshot-playlist.png", 900)
    x = 34 - int((1 - slide) * 220)
    y = 150
    if slide < 1:
        card = card.copy()
        card.putalpha(card.getchannel("A").point(lambda v: int(v * slide)))
    canvas.alpha_composite(card, (x, y - 30))

    B.paste_text(canvas, "歌单同步，", 58, TEXT, (1000, 210), anchor="lc", alpha=fade(t, 0.15, 0.6))
    B.paste_text(canvas, "一键对齐", 58, ACCENT_SOFT, (1000, 286), anchor="lc", alpha=fade(t, 0.3, 0.6))
    B.paste_text(
        canvas,
        "整库都是从同一个平台下载？直接按歌单里的原始 ID 取标签。",
        25,
        MUTED,
        (1002, 350),
        anchor="lc",
        alpha=fade(t, 0.5, 0.6),
        bold=False,
    )
    B.bullet_list(
        canvas,
        [
            "酷狗（含概念版短链）/ 网易云 / QQ 音乐",
            "粘贴分享链接或歌单 ID，一键读取",
            "按平台 ID 精确匹配，标题封面歌词一致",
            "私有歌单可填浏览器 Cookie",
        ],
        1012,
        410,
        760,
        t,
        start=0.5,
    )
    B.chip(canvas, "酷狗概念版短链已支持", (1012, 780), size=23, alpha=fade(t, 2.0, 0.5), accent=GREEN, height=56)
    B.chip(canvas, "v1.6.9", (1012, 850), size=21, alpha=fade(t, 2.3, 0.5), accent=CYAN, height=50)
    return canvas


def pending(t):
    canvas = B.base_canvas()
    slide = B.ease_out(B.clamp((t - 0.25) / 1.0))
    card = B.card("screenshot-unmatched.png", 1020)
    x = 30 - int((1 - slide) * 220)
    y = 140
    if slide < 1:
        card = card.copy()
        card.putalpha(card.getchannel("A").point(lambda v: int(v * slide)))
    canvas.alpha_composite(card, (x, y - 20))

    B.paste_text(canvas, "待匹配，", 58, TEXT, (1130, 200), anchor="lc", alpha=fade(t, 0.15, 0.6))
    B.paste_text(canvas, "不再翻文件夹", 58, ACCENT_SOFT, (1130, 276), anchor="lc", alpha=fade(t, 0.3, 0.6))
    B.paste_text(
        canvas,
        "自动匹配结束后，没匹配上的歌集中到一个窗口。",
        25,
        MUTED,
        (1132, 342),
        anchor="lc",
        alpha=fade(t, 0.5, 0.6),
        bold=False,
    )
    B.bullet_list(
        canvas,
        [
            "左边歌曲，右边封面 / 标题 / 专辑 / 歌词",
            "窗口内自动匹配，独立进度条",
            "双击或在线搜索，应用后自动下一首",
            "处理完直接点「写入全部」",
        ],
        1140,
        400,
        660,
        t,
        start=0.5,
    )
    B.chip(canvas, "自动匹配 + 写入全部，都在这里", (1140, 790), size=22, alpha=fade(t, 2.2, 0.5), accent=GREEN, height=54)
    return canvas


def select(t):
    canvas = B.base_canvas()
    slide = B.ease_out(B.clamp((t - 0.2) / 0.9))
    card = B.card("screenshot-main.png", 1040)
    x = 60 - int((1 - slide) * 220)
    y = 150
    if slide < 1:
        card = card.copy()
        card.putalpha(card.getchannel("A").point(lambda v: int(v * slide)))
    canvas.alpha_composite(card, (x, y - 20))

    # 在卡片上叠加多选高亮（框住三行歌曲）
    left = x + 56
    top = y + 46 + 145
    row_h = 36
    alpha = fade(t, 0.8, 0.4)
    if alpha > 0:
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        od.rounded_rectangle(
            (left, top, left + 660, top + row_h * 3 - 4),
            radius=8,
            fill=ACCENT + (int(26 * alpha),),
            outline=ACCENT + (int(190 * alpha),),
            width=2,
        )
        canvas = Image.alpha_composite(canvas, overlay)

    B.paste_text(canvas, "选歌，也可以", 56, TEXT, (1200, 210), anchor="lc", alpha=fade(t, 0.15, 0.6))
    B.paste_text(canvas, "很轻松", 56, ACCENT_SOFT, (1200, 286), anchor="lc", alpha=fade(t, 0.3, 0.6))
    B.bullet_list(
        canvas,
        [
            "Shift + 点击：连选一段",
            "Ctrl + 点击：加选单首",
            "右键拖动：框选一片",
            "多选后批量在线搜索 / 写入",
        ],
        1212,
        400,
        620,
        t,
        start=0.5,
    )
    B.chip(canvas, "Shift", (1212, 760), size=24, alpha=fade(t, 1.8, 0.5), accent=CYAN, height=58)
    B.chip(canvas, "支持框选", (1370, 760), size=24, alpha=fade(t, 2.0, 0.5), accent=GREEN, height=58)
    return canvas


def outro(t):
    canvas = B.base_canvas()
    logo = B.icon(118)
    canvas.alpha_composite(logo, ((W - 118) // 2, 170))
    B.paste_text(canvas, "MuseTag", 112, TEXT, (W // 2, 360), alpha=fade(t, 0.1, 0.6))
    B.paste_text(canvas, "音 乐 标 签 工 坊", 34, ACCENT_SOFT, (W // 2, 446), alpha=fade(t, 0.3, 0.6))
    B.paste_text(canvas, "免费 · 绿色 · 无广告", 28, MUTED, (W // 2, 510), alpha=fade(t, 0.5, 0.6), bold=False)

    specs = ["五音源", "歌单同步", "双语歌词", "待匹配窗口", "多格式写入"]
    total = 0
    sizes = []
    for index, text in enumerate(specs):
        w, h = B.chip_size(text, size=22, pad_x=20, pad_y=10, accent=True)
        sizes.append((w, h))
        total += w + 14
    x = (W - total + 14) // 2
    for index, text in enumerate(specs):
        B.chip(
            canvas,
            text,
            (x, 580),
            size=22,
            pad_x=20,
            pad_y=10,
            alpha=fade(t, 0.8 + index * 0.1, 0.4),
            accent=[ACCENT, CYAN, GREEN, ACCENT_SOFT, ROSE][index],
            height=54,
        )
        x += sizes[index][0] + 14

    alpha = fade(t, 1.6, 0.6)
    ImageDraw.Draw(canvas).line((W // 2 - 260, 720, W // 2 + 260, 720), fill=(70, 76, 112, int(220 * alpha)), width=2)
    B.paste_text(canvas, "开发者：大肥鱼", 60, ACCENT_SOFT, (W // 2, 810), alpha=alpha)
    B.paste_text(canvas, "从文件名出发，让每一首歌都完整", 28, MUTED, (W // 2, 886), alpha=fade(t, 2.0, 0.6), bold=False)
    B.paste_text(canvas, "v1.6.9", 22, DIM, (W // 2, 944), alpha=fade(t, 2.3, 0.6), bold=False)

    if t > 4.8:
        canvas = Image.blend(
            canvas.convert("RGB"), Image.new("RGB", (W, H), (3, 4, 8)), B.clamp((t - 4.8) / 1.0)
        ).convert("RGBA")
    return canvas


S1_END = 5.0
S2_END = 10.5
S3_END = 18.0
S4_END = 25.0
S5_END = 34.0
S6_END = 43.0
S7_END = 50.0
END = DURATION

SCENES = [
    (0.0, S1_END, intro),
    (S1_END, S2_END, B.scene_problem),
    (S2_END, S3_END, B.scene_main),
    (S3_END, S4_END, B.scene_lyrics),
    (S4_END, S5_END, playlist),
    (S5_END, S6_END, pending),
    (S6_END, S7_END, select),
    (S7_END, END, outro),
]
BOUNDARIES = [boundary for _start, boundary, _func in SCENES[:-1]]
TRANSITION = 0.45


def render_frame(t: float) -> Image.Image:
    frame = None
    for start, end, func in SCENES:
        if start <= t < end:
            frame = func(t - start)
            break
    if frame is None:
        frame = SCENES[-1][2](END - SCENES[-1][0])
    nearest = min(abs(t - boundary) for boundary in BOUNDARIES)
    if nearest < TRANSITION:
        factor = 0.10 + 0.90 * (nearest / TRANSITION)
        frame = Image.eval(frame.convert("RGB"), lambda value: int(value * factor)).convert("RGBA")
    return frame


def preview(times):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for moment in times:
        frame = render_frame(moment)
        path = OUT_DIR / f"preview169-{moment:05.1f}.png"
        frame.convert("RGB").save(path)
        print("saved", path)


def render():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    audio = OUT_DIR / "promo169_audio.wav"
    B.build_audio(audio, DURATION)
    ffmpeg = B.find_ffmpeg()
    output = OUT_DIR / "MuseTag-promo-1080p.mp4"
    command = [
        str(ffmpeg), "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
        "-r", str(FPS), "-i", "-", "-i", str(audio),
        "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(output),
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--preview", nargs="*", type=float)
    parser.add_argument("--render", action="store_true")
    args = parser.parse_args()
    if args.preview is not None:
        preview(args.preview or [2, 8, 14, 21, 29, 38, 46, 52])
    if args.render:
        render()


if __name__ == "__main__":
    main()
