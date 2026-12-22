"""Application configuration persistence and packaging-safe paths (Linux & Windows)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import sys
from typing import Optional


def is_packaged() -> bool:
    """Return True when running from a PyInstaller executable or Linux AppImage."""
    return bool(getattr(sys, "frozen", False) or os.environ.get("APPIMAGE"))


def get_bundle_dir() -> Path:
    """Return the read-only directory containing bundled resources/assets."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass).resolve()
    return Path(__file__).resolve().parent.parent


def get_executable_dir() -> Path:
    """Return the directory where the executable / AppImage / repo root resides."""
    appimage = os.environ.get("APPIMAGE")
    if appimage:
        return Path(appimage).resolve().parent
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_user_data_dir() -> Path:
    """Return a writable persistent directory for config.json and macros/.

    - Running from source: keeps using the project root directory.
    - Running as Windows .exe: uses `%APPDATA%/AndroidMacroCreator`.
    - Running as Linux AppImage / frozen binary: uses `$XDG_DATA_HOME/AndroidMacroCreator`
      (defaults to `~/.local/share/AndroidMacroCreator`).
    """
    if not is_packaged():
        return Path(__file__).resolve().parent.parent

    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else Path.home()
        return (root / "AndroidMacroCreator").resolve()

    xdg_data = os.environ.get("XDG_DATA_HOME", "").strip()
    root = Path(xdg_data).expanduser() if xdg_data else (Path.home() / ".local" / "share")
    return (root / "AndroidMacroCreator").resolve()


DEFAULT_APP_DIR = get_user_data_dir()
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
        return get_user_data_dir() / "macros"

    def save(self, path: Optional[Path] = None) -> None:
        target = path or (get_user_data_dir() / "config.json")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as fh:
            json.dump(asdict(self), fh, indent=2)

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "AppConfig":
        target = path or (get_user_data_dir() / "config.json")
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
