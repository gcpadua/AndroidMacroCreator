"""Application configuration persistence (cross-platform Linux & Windows)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Optional


DEFAULT_APP_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = DEFAULT_APP_DIR / "config.json"
DEFAULT_MACROS_DIR = DEFAULT_APP_DIR / "macros"


@dataclass
class AppConfig:
    """User-configurable settings persisted locally."""

    adb_path: str = ""
    scrcpy_server_path: str = ""
    ffmpeg_path: str = ""
    capture_mode: str = "scrcpy"  # "scrcpy" (auto fallback to ADB), "adb_auto", "png", or "raw"
    scrcpy_max_size: int = 960
    scrcpy_max_fps: int = 30
    stream_interval_ms: int = 150  # Target delay for ADB fallback polling
    default_threshold: float = 0.88
    default_post_delay: float = 0.8
    default_check_timeout: float = 2.5
    macros_dir: str = ""

    def resolved_macros_dir(self) -> Path:
        if self.macros_dir.strip():
            return Path(self.macros_dir).expanduser().resolve()
        return DEFAULT_MACROS_DIR

    def save(self, path: Optional[Path] = None) -> None:
        target = path or DEFAULT_CONFIG_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as fh:
            json.dump(asdict(self), fh, indent=2)

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "AppConfig":
        target = path or DEFAULT_CONFIG_PATH
        if not target.exists():
            return cls()
        try:
            with target.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                return cls()
            valid_fields = {f for f in cls.__dataclass_fields__}
            filtered = {k: v for k, v in data.items() if k in valid_fields}
            # Migrate old default "auto" to "scrcpy" so existing configs get low latency automatically
            if filtered.get("capture_mode") == "auto":
                filtered["capture_mode"] = "scrcpy"
            return cls(**filtered)
        except (OSError, ValueError, TypeError):
            return cls()
