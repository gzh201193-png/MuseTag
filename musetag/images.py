"""封面图片识别、缩放与压缩（Pillow 可选）。"""

from __future__ import annotations

import io
import logging

log = logging.getLogger(__name__)

try:  # Pillow 为可选依赖：打包版自带，源码运行没有也能写标签
    from PIL import Image

    HAS_PIL = True
except Exception:  # pragma: no cover - 取决于运行环境
    Image = None  # type: ignore
    HAS_PIL = False


def image_mime(data: bytes) -> str:
    if not data:
        return ""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"BM"):
        return "image/bmp"
    return ""


def is_image(data: bytes) -> bool:
    return bool(image_mime(data))


def open_image(data: bytes):
    if not HAS_PIL or not data:
        return None
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
        return image
    except Exception as exc:
        log.debug("无法解码图片：%s", exc)
        return None


def make_thumbnail(data: bytes, size: int = 160):
    """返回缩略图 PIL.Image，失败返回 None。"""
    image = open_image(data)
    if image is None:
        return None
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    image.thumbnail((size, size), Image.LANCZOS)
    return image


def prepare_cover(
    data: bytes,
    mime: str = "",
    max_size: int = 1200,
    compress: bool = True,
) -> tuple[bytes, str]:
    """把封面统一成适合写入标签的格式。

    有 Pillow 时转为 JPEG 并限制边长；没有 Pillow 时原样返回可识别的图片。
    """
    if not data:
        return b"", ""
    mime = mime or image_mime(data)
    if not mime:
        return b"", ""
    if not HAS_PIL or not compress:
        return data, mime
    image = open_image(data)
    if image is None:
        return data, mime
    try:
        if image.mode in ("RGBA", "LA", "P"):
            rgba = image.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[-1])
            image = background
        elif image.mode != "RGB":
            image = image.convert("RGB")
        if max(image.size) > max_size:
            image.thumbnail((max_size, max_size), Image.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=90, optimize=True)
        result = buffer.getvalue()
        if len(result) < 300:
            return data, mime
        return result, "image/jpeg"
    except Exception as exc:
        log.debug("封面压缩失败，使用原图：%s", exc)
        return data, mime
