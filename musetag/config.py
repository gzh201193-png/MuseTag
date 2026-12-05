"""配置与持久化。"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .version import APP_NAME


def _candidate_config_dirs() -> list[Path]:
    candidates: list[Path] = []
    base = os.environ.get("APPDATA") or os.environ.get("XDG_CONFIG_HOME")
    if base:
        candidates.append(Path(base) / APP_NAME)
    try:
        candidates.append(Path.home() / f".{APP_NAME.lower()}")
    except Exception:
        pass
    try:
        candidates.append(Path(tempfile.gettempdir()) / APP_NAME)
    except Exception:
        pass
    return candidates


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _existing_configs() -> list[Path]:
    paths: list[Path] = []
    for directory in _candidate_config_dirs():
        candidate = directory / "config.json"
        if candidate.exists():
            paths.append(candidate)
    return paths


def _primary_dir() -> Path | None:
    base = os.environ.get("APPDATA") or os.environ.get("XDG_CONFIG_HOME")
    return Path(base) / APP_NAME if base else None


def config_dir() -> Path:
    # 首选 %APPDATA%\MuseTag；只有它不可用时才考虑旧目录/临时目录。
    # 不能在所有候选目录里挑“最新文件”，否则临时目录里的旧配置会覆盖正式配置。
    primary = _primary_dir()
    if primary is not None:
        if (primary / "config.json").exists() or _writable(primary):
            return primary
    for path in _candidate_config_dirs():
        if primary is not None and path == primary:
            continue
        if (path / "config.json").exists() or _writable(path):
            return path
    raise OSError("无法创建配置目录")


def config_path() -> Path:
    return config_dir() / "config.json"


def log_dir() -> Path:
    try:
        path = config_dir() / "logs"
        path.mkdir(parents=True, exist_ok=True)
        return path
    except OSError:
        path = Path(tempfile.gettempdir()) / APP_NAME / "logs"
        path.mkdir(parents=True, exist_ok=True)
        return path


@dataclass
class Settings:
    schema_version: int = 3
    enabled_sources: list[str] = field(
        default_factory=lambda: ["netease", "kugou", "qq", "kuwo", "itunes"]
    )
    threshold: float = 0.30
    search_concurrency: int = 4
    max_results: int = 25
    write_cover: bool = True
    write_lyrics: bool = True
    write_title: bool = True
    write_artist: bool = True
    write_album: bool = True
    write_extra: bool = True
    write_lrc: bool = False
    write_cover_file: bool = False
    lrc_bilingual: bool = True
    lyrics_embed_translation: bool = True
    safe_write: bool = True
    translation_fallback: bool = True
    enrich_any_source: bool = True
    machine_translation: bool = True
    machine_translation_budget: int = 4500
    skip_instrumental_lyrics: bool = True
    compress_cover: bool = True
    cover_max_size: int = 1200
    proxy: str = ""
    timeout: int = 12
    last_dir: str = ""
    window_geometry: str = "1380x900"
    window_state: str = "normal"
    tutorial_seen: bool = False

    def is_enabled(self, source_key: str) -> bool:
        return source_key in self.enabled_sources

    def source_list(self) -> list[str]:
        allowed = ["netease", "kugou", "qq", "kuwo", "itunes"]
        return [key for key in allowed if key in self.enabled_sources]

    def normalized(self) -> "Settings":
        try:
            self.threshold = float(self.threshold or 0.30)
        except (TypeError, ValueError):
            self.threshold = 0.30
        self.threshold = max(0.30, min(0.98, self.threshold))
        try:
            concurrency = int(self.search_concurrency)
        except (TypeError, ValueError):
            concurrency = 4
        self.search_concurrency = max(1, min(32, concurrency))
        self.machine_translation_budget = max(
            0, min(20000, int(self.machine_translation_budget or 4500))
        )
        self.max_results = max(5, min(100, int(self.max_results or 25)))
        self.cover_max_size = max(300, min(3000, int(self.cover_max_size or 1200)))
        self.timeout = max(5, min(60, int(self.timeout or 12)))
        valid = {"netease", "kugou", "qq", "kuwo", "itunes"}
        self.enabled_sources = [s for s in self.enabled_sources if s in valid] or [
            "netease", "kugou", "qq", "kuwo", "itunes"
        ]
        if not isinstance(self.proxy, str):
            self.proxy = ""
        return self

    @classmethod
    def from_dict(cls, data: dict) -> "Settings":
        known = {f.name for f in fields(cls)}
        settings = cls()
        for key, value in (data or {}).items():
            if key in known:
                setattr(settings, key, value)
        # 1.2.0 新增酷我 / iTunes：旧配置升级时自动启用，避免用户找不到新音源
        try:
            old_schema = int((data or {}).get("schema_version", 1) or 1)
        except (TypeError, ValueError):
            old_schema = 1
        if old_schema < 2:
            for key in ("kuwo", "itunes"):
                if key not in settings.enabled_sources:
                    settings.enabled_sources.append(key)
        if old_schema < 3:
            # 1.5.0 起默认全部内嵌：不再为每首歌生成 .lrc / 封面图片
            settings.write_lrc = False
            settings.write_cover_file = False
        settings.schema_version = 3
        return settings.normalized()

    def to_dict(self) -> dict:
        return asdict(self)


def load_settings() -> Settings:
    path = config_path()
    if not path.exists():
        return Settings().normalized()
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return Settings.from_dict(data)
    except (OSError, ValueError, TypeError):
        return Settings().normalized()


def save_settings(settings: Settings) -> bool:
    settings.normalized()
    primary = _primary_dir()
    target = config_path()
    # 正式配置已存在时不要再静默写到临时目录，否则下次仍会读回旧配置
    if primary is not None and (primary / "config.json").exists():
        candidates = [primary]
    else:
        candidates = [target.parent]
        if primary is not None and primary != target.parent:
            candidates.append(primary)
        for directory in _candidate_config_dirs():
            if directory not in candidates:
                candidates.append(directory)
    for directory in candidates:
        if not _writable(directory):
            continue
        path = directory / "config.json"
        tmp = path.with_suffix(".json.tmp")
        try:
            with tmp.open("w", encoding="utf-8") as handle:
                json.dump(settings.to_dict(), handle, ensure_ascii=False, indent=2)
            tmp.replace(path)
            return True
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
    return False
