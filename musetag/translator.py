"""小语种歌词机器翻译回退（MyMemory 公开接口）。

官方翻译缺失时，把原文歌词按行分块翻译成中文，并保持原时间轴。
这是“兜底”，界面和标签里会明确标注“机器翻译”。
"""

from __future__ import annotations

import html
import logging
import re
import time

from .http import HttpClient
from .lyrics import LyricDoc, format_timestamp

log = logging.getLogger(__name__)

_CYRILLIC = re.compile(r"[\u0400-\u04FF]")
_HIRAGANA_KATAKANA = re.compile(r"[\u3040-\u30FF]")
_HANGUL = re.compile(r"[\uAC00-\uD7AF]")
_CJK = re.compile(r"[\u3400-\u9FFF]")
_LATIN = re.compile(r"[A-Za-z]")


def detect_language(text: str) -> str:
    if not text:
        return ""
    length = max(1, len(text))
    if len(_CYRILLIC.findall(text)) / length > 0.12:
        return "ru"
    if len(_HIRAGANA_KATAKANA.findall(text)) / length > 0.03:
        return "ja"
    if len(_HANGUL.findall(text)) / length > 0.05:
        return "ko"
    if len(_CJK.findall(text)) / length > 0.15:
        return "zh"
    if len(_LATIN.findall(text)) / length > 0.10:
        return "en"
    return ""


class MachineTranslator:
    ENDPOINT = "https://api.mymemory.translated.net/get"

    def __init__(self, http: HttpClient, budget_chars: int = 4500):
        self.http = http
        self.budget = max(0, int(budget_chars))
        self._used = 0
        self._cache: dict[str, str] = {}

    @property
    def remaining(self) -> int:
        return max(0, self.budget - self._used)

    def translate(self, text: str, target: str = "zh-CN") -> str:
        text = (text or "").strip()
        if not text or self.remaining <= 0:
            return ""
        language = detect_language(text)
        if not language or language == "zh":
            return ""
        key = f"{language}\x00{target}\x00{text}"
        if key in self._cache:
            return self._cache[key]

        chunks = self._split_chunks(text, 420)
        translated_chunks: list[str] = []
        for chunk in chunks:
            if self.remaining <= 0:
                return ""
            translated = self._translate_chunk(chunk, language, target)
            if not translated:
                return ""
            translated_chunks.append(translated)
        result = "\n".join(translated_chunks).strip()
        if result:
            self._cache[key] = result
        return result

    def _translate_chunk(self, text: str, source: str, target: str) -> str:
        if self.remaining <= 0:
            return ""
        self._used += len(text)
        last_error = ""
        for attempt in range(2):
            try:
                data = self.http.get_json(
                    self.ENDPOINT,
                    params={"q": text, "langpair": f"{source}|{target}"},
                    headers={"Accept": "application/json"},
                    cache_ttl=86400,
                )
                if data.get("quotaFinished"):
                    log.info("MyMemory 机器翻译额度已用完")
                    return ""
                payload = data.get("responseData") or {}
                translated = html.unescape(str(payload.get("translatedText") or "")).strip()
                if translated and "MYMEMORY WARNING" not in translated.upper():
                    return translated
                last_error = str(data.get("responseDetails") or "")
            except Exception as exc:
                last_error = str(exc)
                time.sleep(0.35 * (attempt + 1))
        log.debug("机器翻译失败：%s", last_error)
        return ""

    @staticmethod
    def _split_chunks(text: str, limit: int) -> list[str]:
        lines = text.splitlines()
        chunks: list[str] = []
        current: list[str] = []
        current_len = 0
        for line in lines:
            if current and current_len + len(line) + 1 > limit:
                chunks.append("\n".join(current))
                current = []
                current_len = 0
            current.append(line)
            current_len += len(line) + 1
        if current:
            chunks.append("\n".join(current))
        return chunks

    def translate_doc(self, doc: LyricDoc, target: str = "zh-CN") -> str:
        """把歌词文档翻译为带原时间轴的 LRC；行数对不上时放弃，避免错位。"""
        lines = [line for line in doc.lines if line.text.strip()]
        if not lines:
            return ""
        original_text = "\n".join(line.text.strip() for line in lines)
        translated_text = self.translate(original_text, target=target)
        if not translated_text:
            return ""
        translated_lines = translated_text.splitlines()
        if len(translated_lines) != len(lines):
            log.debug(
                "机器翻译行数不一致：原文 %d，译文 %d，放弃",
                len(lines),
                len(translated_lines),
            )
            return ""
        output: list[str] = []
        for line, translated in zip(lines, translated_lines):
            translated = translated.strip()
            if not translated:
                continue
            if line.time is not None:
                output.append(f"{format_timestamp(line.time)}{translated}")
            else:
                output.append(translated)
        return "\n".join(output) + ("\n" if output else "")
