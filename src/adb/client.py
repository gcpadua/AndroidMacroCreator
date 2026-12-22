"""Cross-platform ADB client supporting Linux and Windows."""

from __future__ import annotations

from dataclasses import dataclass
import io
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from typing import Dict, List, Optional, Sequence, Tuple

from PIL import Image


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class AdbError(RuntimeError):
    """Raised when an ADB command fails."""


class AdbNotFoundError(AdbError):
    """Raised when the ADB executable cannot be located."""


@dataclass(frozen=True)
class DeviceInfo:
    """Represents an Android device reported by `adb devices -l`."""

    serial: str
    state: str  # "device", "unauthorized", "offline", etc.
    model: str = ""
    product: str = ""
    device_name: str = ""

    @property
    def is_authorized(self) -> bool:
        return self.state == "device"

    @property
    def is_unauthorized(self) -> bool:
        return self.state == "unauthorized"

    @property
    def is_offline(self) -> bool:
        return self.state == "offline"

    @property
    def display_name(self) -> str:
        label = self.model.replace("_", " ").strip() if self.model else ""
        if label:
            return f"{label} ({self.serial})"
        return self.serial


def _subprocess_kwargs() -> dict:
    """Return cross-platform subprocess options (hides console window on Windows)."""
    kwargs: dict = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "stdin": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return kwargs


def find_adb_executable(custom_path: str = "") -> Optional[str]:
    """Locate the ADB executable on Linux or Windows (system PATH or bundled plug-and-play binary)."""
    if custom_path:
        candidate = Path(custom_path).expanduser()
        if candidate.is_file():
            return str(candidate)

    which_adb = shutil.which("adb")
    if which_adb:
        return which_adb

    from src.config import ensure_bundled_tools_extracted, get_bundle_dir, get_executable_dir

    candidates: List[Path] = []
    extracted = ensure_bundled_tools_extracted()
    if extracted is not None:
        candidates.append(extracted / ("adb.exe" if sys.platform == "win32" else "adb"))

    search_roots = [get_executable_dir(), get_bundle_dir()]
    if sys.platform == "win32":
        for root in search_roots:
            candidates.extend([
                root / "vendor" / "windows" / "adb.exe",
                root / "vendor" / "adb.exe",
                root / "platform-tools" / "adb.exe",
                root / "scrcpy" / "adb.exe",
                root / "adb.exe",
            ])
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        user_profile = os.environ.get("USERPROFILE", "")
        if local_app_data:
            candidates.append(Path(local_app_data) / "Android" / "Sdk" / "platform-tools" / "adb.exe")
        if user_profile:
            candidates.append(Path(user_profile) / "Android" / "Sdk" / "platform-tools" / "adb.exe")
            candidates.append(Path(user_profile) / "platform-tools" / "adb.exe")
            candidates.append(Path(user_profile) / "scrcpy" / "adb.exe")
        candidates.extend([
            Path("C:/platform-tools/adb.exe"),
            Path("C:/Android/platform-tools/adb.exe"),
            Path("C:/scrcpy/adb.exe"),
        ])
    else:
        for root in search_roots:
            candidates.extend([
                root / "vendor" / "linux" / "adb",
                root / "vendor" / "adb",
                root / "platform-tools" / "adb",
                root / "adb",
            ])
        appdir = os.environ.get("APPDIR", "").strip()
        if appdir:
            candidates.append(Path(appdir) / "usr" / "bin" / "adb")
        home = Path.home()
        candidates.extend([
            home / "Android" / "Sdk" / "platform-tools" / "adb",
            Path("/usr/bin/adb"),
            Path("/usr/local/bin/adb"),
            Path("/opt/android-sdk/platform-tools/adb"),
        ])

    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def parse_raw_screencap(data: bytes) -> Image.Image:
    """Decode raw Android `screencap` output into an RGB PIL Image.

    Supports both Android < 8 (12-byte header) and Android >= 8 (16-byte header).
    """
    if len(data) < 16:
        raise AdbError("Raw screencap payload is too small.")

    width, height, pixel_format = struct.unpack_from("<III", data, 0)
    if width <= 0 or height <= 0 or width > 10000 or height > 10000:
        raise AdbError(f"Invalid raw screencap dimensions: {width}x{height}")

    # Pixel formats from Android system/graphics.h:
    # 1 = RGBA_8888, 2 = RGBX_8888, 3 = RGB_888, 5 = BGRA_8888
    if pixel_format in (1, 2):
        bpp = 4
        mode = "RGBA"
        raw_mode = "RGBA"
    elif pixel_format == 3:
        bpp = 3
        mode = "RGB"
        raw_mode = "RGB"
    elif pixel_format == 5:
        bpp = 4
        mode = "RGBA"
        raw_mode = "BGRA"
    else:
        raise AdbError(f"Unsupported raw screencap pixel format: {pixel_format}")

    expected_pixels = width * height * bpp
    if len(data) == 16 + expected_pixels:
        header_size = 16
    elif len(data) == 12 + expected_pixels:
        header_size = 12
    else:
        raise AdbError(
            f"Unexpected raw screencap size: got {len(data)} bytes "
            f"for {width}x{height} (bpp={bpp})."
        )

    pixel_bytes = data[header_size : header_size + expected_pixels]
    image = Image.frombytes(mode, (width, height), pixel_bytes, "raw", raw_mode)
    return image.convert("RGB") if image.mode != "RGB" else image


def parse_png_screencap(data: bytes) -> Image.Image:
    """Decode PNG output from `adb exec-out screencap -p` into an RGB PIL Image."""
    if not data:
        raise AdbError("Empty PNG screencap response.")

    idx = data.find(PNG_SIGNATURE)
    if idx == -1:
        raise AdbError("Screencap response does not contain a valid PNG image.")

    payload = data[idx:]
    try:
        with Image.open(io.BytesIO(payload)) as img:
            return img.convert("RGB")
    except Exception as exc:
        raise AdbError(f"Failed to decode PNG screencap: {exc}") from exc


def parse_adb_devices_output(stdout: str) -> List[DeviceInfo]:
    """Parse `adb devices -l` text output into DeviceInfo records."""
    devices: List[DeviceInfo] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial = parts[0]
        state = parts[1]
        meta: Dict[str, str] = {}
        for token in parts[2:]:
            if ":" in token:
                key, value = token.split(":", 1)
                meta[key] = value
        devices.append(
            DeviceInfo(
                serial=serial,
                state=state,
                model=meta.get("model", ""),
                product=meta.get("product", ""),
                device_name=meta.get("device", ""),
            )
        )
    return devices


class AdbClient:
    """Thread-safe wrapper around the `adb` command-line tool."""

    def __init__(self, custom_adb_path: str = "") -> None:
        self._custom_adb_path = custom_adb_path
        self._resolved_path: Optional[str] = find_adb_executable(custom_adb_path)
        self._preferred_capture_mode: Dict[str, str] = {}
        self._mode_lock = threading.Lock()

    @property
    def adb_path(self) -> Optional[str]:
        if not self._resolved_path or not Path(self._resolved_path).is_file():
            self._resolved_path = find_adb_executable(self._custom_adb_path)
        return self._resolved_path

    def set_adb_path(self, custom_path: str) -> Optional[str]:
        self._custom_adb_path = custom_path
        self._resolved_path = find_adb_executable(custom_path)
        return self._resolved_path

    def is_available(self) -> bool:
        return self.adb_path is not None

    def _build_cmd(self, args: Sequence[str], serial: Optional[str] = None) -> List[str]:
        exe = self.adb_path
        if not exe:
            raise AdbNotFoundError(
                "ADB executable was not found. Install Android Platform Tools or set the ADB path."
            )
        cmd = [exe]
        if serial:
            cmd.extend(["-s", serial])
        cmd.extend(args)
        return cmd

    def run(
        self,
        args: Sequence[str],
        serial: Optional[str] = None,
        timeout: float = 10.0,
    ) -> bytes:
        cmd = self._build_cmd(args, serial=serial)
        try:
            proc = subprocess.run(cmd, timeout=timeout, **_subprocess_kwargs())
        except FileNotFoundError as exc:
            self._resolved_path = None
            raise AdbNotFoundError(f"ADB executable not found: {cmd[0]}") from exc
        except subprocess.TimeoutExpired as exc:
            raise AdbError(f"ADB command timed out after {timeout:.1f}s: {' '.join(args)}") from exc
        except OSError as exc:
            raise AdbError(f"Failed to execute ADB: {exc}") from exc

        if proc.returncode != 0:
            err_msg = proc.stderr.decode("utf-8", errors="replace").strip()
            out_msg = proc.stdout.decode("utf-8", errors="replace").strip()
            detail = err_msg or out_msg or f"exit code {proc.returncode}"
            raise AdbError(f"ADB error ({' '.join(args)}): {detail}")
        return proc.stdout

    def get_version(self) -> str:
        out = self.run(["version"], timeout=5.0)
        text = out.decode("utf-8", errors="replace").strip()
        return text.splitlines()[0] if text else "Unknown ADB version"

    def start_server(self) -> None:
        self.run(["start-server"], timeout=15.0)

    def restart_server(self) -> None:
        try:
            self.run(["kill-server"], timeout=10.0)
        except AdbError:
            pass
        self.run(["start-server"], timeout=15.0)

    def list_devices(self) -> List[DeviceInfo]:
        out = self.run(["devices", "-l"], timeout=5.0)
        return parse_adb_devices_output(out.decode("utf-8", errors="replace"))

    def get_screen_size(self, serial: str) -> Optional[Tuple[int, int]]:
        out = self.run(["shell", "wm", "size"], serial=serial, timeout=5.0)
        text = out.decode("utf-8", errors="replace")
        # Prefer override size if present, else physical size
        override_match = re.search(r"Override size:\s*(\d+)x(\d+)", text)
        if override_match:
            return int(override_match.group(1)), int(override_match.group(2))
        phys_match = re.search(r"Physical size:\s*(\d+)x(\d+)", text)
        if phys_match:
            return int(phys_match.group(1)), int(phys_match.group(2))
        return None

    def capture_screen_raw(self, serial: str, timeout: float = 8.0) -> Image.Image:
        data = self.run(["exec-out", "screencap"], serial=serial, timeout=timeout)
        return parse_raw_screencap(data)

    def capture_screen_png(self, serial: str, timeout: float = 8.0) -> Image.Image:
        data = self.run(["exec-out", "screencap", "-p"], serial=serial, timeout=timeout)
        return parse_png_screencap(data)

    def _choose_auto_mode(self, serial: str) -> Tuple[str, Image.Image]:
        """Benchmark raw vs PNG capture once for this device and return faster mode + image."""
        raw_img: Optional[Image.Image] = None
        raw_dt = float("inf")
        png_img: Optional[Image.Image] = None
        png_dt = float("inf")

        try:
            t0 = time.perf_counter()
            raw_img = self.capture_screen_raw(serial)
            raw_dt = time.perf_counter() - t0
        except AdbError:
            raw_img = None

        try:
            t0 = time.perf_counter()
            png_img = self.capture_screen_png(serial)
            png_dt = time.perf_counter() - t0
        except AdbError:
            png_img = None

        if raw_img is not None and (png_img is None or raw_dt <= png_dt):
            with self._mode_lock:
                self._preferred_capture_mode[serial] = "raw"
            return "raw", raw_img
        if png_img is not None:
            with self._mode_lock:
                self._preferred_capture_mode[serial] = "png"
            return "png", png_img

        raise AdbError("Failed to capture device screen with both raw and PNG modes.")

    def capture_screen(self, serial: str, mode: str = "auto") -> Image.Image:
        """Capture the current device screen as an RGB PIL Image."""
        normalized_mode = mode.lower().strip()
        if normalized_mode == "png":
            return self.capture_screen_png(serial)
        if normalized_mode == "raw":
            try:
                return self.capture_screen_raw(serial)
            except AdbError:
                return self.capture_screen_png(serial)

        # Auto mode: pick cached fastest method, or benchmark once
        with self._mode_lock:
            cached = self._preferred_capture_mode.get(serial)

        if cached == "raw":
            try:
                return self.capture_screen_raw(serial)
            except AdbError:
                with self._mode_lock:
                    self._preferred_capture_mode[serial] = "png"
                return self.capture_screen_png(serial)
        if cached == "png":
            try:
                return self.capture_screen_png(serial)
            except AdbError:
                with self._mode_lock:
                    self._preferred_capture_mode.pop(serial, None)
                return self.capture_screen_raw(serial)

        _, img = self._choose_auto_mode(serial)
        return img

    def tap(self, serial: str, x: int, y: int) -> None:
        self.run(["shell", "input", "tap", str(int(round(x))), str(int(round(y)))], serial=serial, timeout=5.0)

    def swipe(
        self,
        serial: str,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        duration_ms: int = 300,
    ) -> None:
        self.run(
            [
                "shell",
                "input",
                "swipe",
                str(int(round(x1))),
                str(int(round(y1))),
                str(int(round(x2))),
                str(int(round(y2))),
                str(max(10, int(duration_ms))),
            ],
            serial=serial,
            timeout=8.0,
        )

    def keyevent(self, serial: str, keycode: str | int) -> None:
        self.run(["shell", "input", "keyevent", str(keycode)], serial=serial, timeout=5.0)
