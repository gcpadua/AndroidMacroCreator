"""Low-latency scrcpy-server streaming (H.264 -> ffmpeg PPM) and binary control injection.

Supports scrcpy-server 2.x, 3.x, 4.x, and 5.x on both Linux and Windows by:
  - Auto-detecting the exact server version directly from the `scrcpy-server` archive.
  - Launching with `raw_stream=true send_dummy_byte=true send_frame_meta=true` so video
    packets use the version-independent 12-byte frame header + raw Annex-B H.264 NAL units.
  - Appending a 6-byte H.264 Access Unit Delimiter (AUD) after each video frame so ffmpeg
    decodes and emits even static screens immediately (~2-15ms decode latency).
  - Detecting SPS changes on portrait/landscape rotation and seamlessly respawning ffmpeg.
  - Injecting touches, swipes, and key events over scrcpy's persistent TCP control socket
    (~5-25ms latency instead of ~800ms+ for `adb shell input tap`).
"""

from __future__ import annotations

import os
from pathlib import Path
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from typing import Callable, List, Optional, Tuple
import zipfile

from PIL import Image

from .client import AdbClient, AdbError, _subprocess_kwargs


# H.264 Access Unit Delimiter (forces immediate flush in ffmpeg's H.264 parser)
H264_AUD_NAL = b"\x00\x00\x00\x01\x09\xf0"
_START_CODE_RE = re.compile(rb"\x00\x00\x00?\x01")
_SERVER_VERSION_RE = re.compile(rb"The server version \(([^)]+)\) does not match")

# scrcpy ControlMessage types (stable across scrcpy 2.x - 5.x)
CTRL_TYPE_INJECT_KEYCODE = 0
CTRL_TYPE_INJECT_TOUCH_EVENT = 2

# Android MotionEvent & KeyEvent actions
ACTION_DOWN = 0
ACTION_UP = 1
ACTION_MOVE = 2

POINTER_ID_GENERIC_FINGER = -2
PRESSURE_MAX = 0xFFFF

REMOTE_SERVER_PATH = "/data/local/tmp/scrcpy-server.jar"


def is_pyav_available() -> bool:
    """Return True if PyAV (in-process FFmpeg libavcodec) is importable and functional."""
    try:
        import av  # type: ignore[import-not-found]
        return hasattr(av, "CodecContext")
    except Exception:
        return False


def find_scrcpy_server(custom_path: str = "") -> Optional[str]:
    """Locate the `scrcpy-server` jar on Linux or Windows (bundled plug-and-play or system)."""
    if custom_path:
        candidate = Path(custom_path).expanduser()
        if candidate.is_file():
            return str(candidate)

    env_path = os.environ.get("SCRCPY_SERVER_PATH", "").strip()
    if env_path and Path(env_path).is_file():
        return env_path

    from src.config import ensure_bundled_tools_extracted, get_bundle_dir, get_executable_dir

    candidates: List[Path] = []

    # Prefer bundled scrcpy-server when present (guarantees plug-and-play tested version)
    extracted = ensure_bundled_tools_extracted()
    if extracted is not None:
        candidates.extend([
            extracted / "scrcpy-server",
            extracted / "scrcpy-server.jar",
        ])

    for root in (get_executable_dir(), get_bundle_dir()):
        plat_sub = "windows" if sys.platform == "win32" else "linux"
        candidates.extend([
            root / "vendor" / plat_sub / "scrcpy-server",
            root / "vendor" / "scrcpy-server",
            root / "scrcpy" / "scrcpy-server",
            root / "scrcpy-server",
            root / "scrcpy-server.jar",
        ])

    which_scrcpy = shutil.which("scrcpy")
    if which_scrcpy:
        scrcpy_dir = Path(which_scrcpy).resolve().parent
        candidates.extend([
            scrcpy_dir / "scrcpy-server",
            scrcpy_dir / "scrcpy-server.jar",
            scrcpy_dir.parent / "share" / "scrcpy" / "scrcpy-server",
        ])

    if sys.platform == "win32":
        user_profile = os.environ.get("USERPROFILE", "")
        local_app = os.environ.get("LOCALAPPDATA", "")
        program_files = os.environ.get("ProgramFiles", "")
        for base in (user_profile, local_app, program_files):
            if base:
                candidates.append(Path(base) / "scrcpy" / "scrcpy-server")
        candidates.append(Path("C:/scrcpy/scrcpy-server"))
    else:
        appdir = os.environ.get("APPDIR", "").strip()
        if appdir:
            candidates.append(Path(appdir) / "usr" / "share" / "scrcpy" / "scrcpy-server")
        candidates.extend([
            Path("/usr/share/scrcpy/scrcpy-server"),
            Path("/usr/local/share/scrcpy/scrcpy-server"),
            Path("/opt/scrcpy/scrcpy-server"),
        ])

    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def find_ffmpeg_executable(custom_path: str = "") -> Optional[str]:
    """Locate the `ffmpeg` executable on Linux or Windows (fallback when PyAV is not installed)."""
    if custom_path:
        candidate = Path(custom_path).expanduser()
        if candidate.is_file():
            return str(candidate)

    which_ff = shutil.which("ffmpeg")
    if which_ff:
        return which_ff

    from src.config import ensure_bundled_tools_extracted, get_bundle_dir, get_executable_dir

    candidates: List[Path] = []
    extracted = ensure_bundled_tools_extracted()
    if extracted is not None:
        candidates.append(extracted / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"))

    if sys.platform == "win32":
        for root in (get_executable_dir(), get_bundle_dir()):
            candidates.extend([
                root / "vendor" / "windows" / "ffmpeg.exe",
                root / "vendor" / "ffmpeg.exe",
                root / "ffmpeg" / "bin" / "ffmpeg.exe",
                root / "ffmpeg.exe",
            ])
        candidates.append(Path("C:/ffmpeg/bin/ffmpeg.exe"))
    else:
        for root in (get_executable_dir(), get_bundle_dir()):
            candidates.extend([
                root / "vendor" / "linux" / "ffmpeg",
                root / "vendor" / "ffmpeg",
                root / "ffmpeg" / "ffmpeg",
                root / "ffmpeg",
            ])
        appdir = os.environ.get("APPDIR", "").strip()
        if appdir:
            candidates.append(Path(appdir) / "usr" / "bin" / "ffmpeg")
        candidates.extend([
            Path("/usr/bin/ffmpeg"),
            Path("/usr/local/bin/ffmpeg"),
        ])

    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def detect_scrcpy_server_version(server_path: str) -> str:
    """Extract the exact server version string embedded in `scrcpy-server`."""
    try:
        with zipfile.ZipFile(server_path, "r") as zf:
            if "classes.dex" in zf.namelist():
                dex = zf.read("classes.dex")
                match = _SERVER_VERSION_RE.search(dex)
                if match:
                    return match.group(1).decode("ascii", errors="ignore").strip()
    except (OSError, zipfile.BadZipFile):
        pass

    # Fallback: query `scrcpy --version` if CLI is installed
    scrcpy_bin = shutil.which("scrcpy")
    if scrcpy_bin:
        try:
            proc = subprocess.run([scrcpy_bin, "--version"], timeout=4.0, **_subprocess_kwargs())
            if proc.returncode == 0:
                first_line = proc.stdout.decode("utf-8", errors="replace").splitlines()[0]
                m = re.search(r"scrcpy\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)", first_line)
                if m:
                    return m.group(1)
        except (OSError, subprocess.SubprocessError):
            pass

    raise AdbError(f"Could not detect scrcpy-server version from {server_path}")


def split_annex_b_nals(data: bytes) -> List[bytes]:
    """Split an Annex-B H.264 byte buffer into individual NAL units (preserving start codes)."""
    starts = [m.start() for m in _START_CODE_RE.finditer(data)]
    if not starts:
        return []
    nals: List[bytes] = []
    for idx, start in enumerate(starts):
        end = starts[idx + 1] if idx + 1 < len(starts) else len(data)
        nals.append(data[start:end])
    return nals


def nal_unit_type(nal: bytes) -> int:
    """Return the 5-bit H.264 NAL unit type from an Annex-B NAL unit."""
    offset = 4 if nal.startswith(b"\x00\x00\x00\x01") else 3
    if len(nal) <= offset:
        return 0
    return nal[offset] & 0x1F


def inspect_h264_packet(packet: bytes) -> Tuple[Optional[bytes], bool]:
    """Inspect an H.264 packet and return `(sps_bytes_or_none, has_video_slice)`."""
    sps: Optional[bytes] = None
    has_slice = False
    for nal in split_annex_b_nals(packet):
        ntype = nal_unit_type(nal)
        if ntype == 7:  # SPS
            sps = nal
        elif ntype in (1, 5):  # Coded slice (non-IDR or IDR)
            has_slice = True
    return sps, has_slice


def build_touch_packet(
    action: int,
    x: int,
    y: int,
    screen_w: int,
    screen_h: int,
    pointer_id: int = POINTER_ID_GENERIC_FINGER,
    pressure: int = PRESSURE_MAX,
    action_button: int = 0,
    buttons: int = 0,
) -> bytes:
    """Build a 32-byte scrcpy `TYPE_INJECT_TOUCH_EVENT` control message."""
    clamped_x = max(0, min(max(0, screen_w - 1), int(round(x))))
    clamped_y = max(0, min(max(0, screen_h - 1), int(round(y))))
    return struct.pack(
        ">BBqiiHHHII",
        CTRL_TYPE_INJECT_TOUCH_EVENT,
        action & 0xFF,
        pointer_id,
        clamped_x,
        clamped_y,
        max(1, int(screen_w)) & 0xFFFF,
        max(1, int(screen_h)) & 0xFFFF,
        pressure & 0xFFFF,
        action_button & 0xFFFFFFFF,
        buttons & 0xFFFFFFFF,
    )


def build_keycode_packet(action: int, keycode: int, repeat: int = 0, metastate: int = 0) -> bytes:
    """Build a 14-byte scrcpy `TYPE_INJECT_KEYCODE` control message."""
    return struct.pack(
        ">BBiii",
        CTRL_TYPE_INJECT_KEYCODE,
        action & 0xFF,
        int(keycode),
        int(repeat),
        int(metastate),
    )


def read_ppm_frame(stream) -> Optional[Image.Image]:
    """Read one binary P6 PPM image frame from a byte stream (blocks until complete or EOF)."""
    magic = stream.read(2)
    if len(magic) < 2:
        return None
    if magic != b"P6":
        return None

    tokens: List[bytes] = []
    buf = bytearray()
    while len(tokens) < 3:
        ch = stream.read(1)
        if not ch:
            return None
        if ch in b" \t\r\n":
            if buf:
                tokens.append(bytes(buf))
                buf.clear()
        elif ch == b"#":
            while stream.read(1) not in (b"\n", b""):
                pass
        else:
            buf.extend(ch)

    try:
        width = int(tokens[0])
        height = int(tokens[1])
    except ValueError:
        return None
    if width <= 0 or height <= 0 or width > 10000 or height > 10000:
        return None

    expected = width * height * 3
    payload = bytearray(expected)
    mv = memoryview(payload)
    received = 0
    while received < expected:
        chunk = stream.read(expected - received)
        if not chunk:
            return None
        n = len(chunk)
        mv[received : received + n] = chunk
        received += n

    return Image.frombytes("RGB", (width, height), bytes(payload))


def _recv_exact(sock: socket.socket, n: int, stop_event: threading.Event) -> Optional[bytes]:
    buf = bytearray(n)
    mv = memoryview(buf)
    received = 0
    while received < n:
        if stop_event.is_set():
            return None
        try:
            chunk = sock.recv(n - received)
        except socket.timeout:
            continue
        except OSError:
            return None
        if not chunk:
            return None
        c_len = len(chunk)
        mv[received : received + c_len] = chunk
        received += c_len
    return bytes(buf)


def _find_free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class PyAvH264Decoder:
    """In-process zero-subprocess H.264 decoder powered by PyAV (bundled FFmpeg libavcodec)."""

    def __init__(self) -> None:
        import av  # type: ignore[import-not-found]

        self._av = av
        self._codec = self._create_codec()
        self._pending_config: bytes = b""

    def _create_codec(self):
        codec = self._av.CodecContext.create("h264", "r")
        codec.thread_count = 1
        return codec

    def reset(self) -> None:
        self._codec = self._create_codec()
        self._pending_config = b""

    def feed_config(self, config_packet: bytes) -> None:
        self._pending_config = config_packet

    def decode_frame(self, frame_packet: bytes) -> List[Image.Image]:
        payload = self._pending_config + frame_packet if self._pending_config else frame_packet
        self._pending_config = b""
        try:
            av_pkt = self._av.Packet(payload)
            frames = self._codec.decode(av_pkt)
        except Exception:
            return []
        images: List[Image.Image] = []
        for frame in frames:
            try:
                img = frame.to_image()
                if img.mode != "RGB":
                    img = img.convert("RGB")
                images.append(img)
            except Exception:
                continue
        return images


class ScrcpySession:
    """Manages one live scrcpy-server session (H.264 video stream + binary touch control)."""

    _pushed_cache_lock = threading.Lock()
    _pushed_cache: dict[str, tuple[str, int, float]] = {}

    def __init__(
        self,
        adb_client: AdbClient,
        serial: str,
        server_path: str,
        ffmpeg_path: Optional[str],
        on_frame: Callable[[Image.Image, float], None],
        on_closed: Optional[Callable[[str], None]] = None,
        max_size: int = 960,
        max_fps: int = 30,
        bit_rate: int = 4_000_000,
        prefer_pyav: bool = True,
    ) -> None:
        self._adb = adb_client
        self.serial = serial
        self._server_path = server_path
        self._ffmpeg_path = ffmpeg_path
        self._on_frame = on_frame
        self._on_closed = on_closed
        self._max_size = max(320, int(max_size))
        self._max_fps = max(5, min(60, int(max_fps)))
        self._bit_rate = max(500_000, int(bit_rate))

        self._use_pyav = bool(prefer_pyav and is_pyav_available())
        self._pyav_decoder: Optional[PyAvH264Decoder] = None
        if not self._use_pyav and not self._ffmpeg_path:
            raise AdbError("Neither PyAV nor FFmpeg is available to decode H.264 video.")

        self._local_port: Optional[int] = None
        self._server_proc: Optional[subprocess.Popen] = None
        self._server_stderr_lines: List[str] = []
        self._video_sock: Optional[socket.socket] = None
        self._control_sock: Optional[socket.socket] = None
        self._ctrl_lock = threading.Lock()

        self._ffmpeg_lock = threading.Lock()
        self._ffmpeg_proc: Optional[subprocess.Popen] = None
        self._last_sps: Optional[bytes] = None
        self._last_config: Optional[bytes] = None
        self._last_pkt_ts: float = 0.0

        self._size_lock = threading.Lock()
        self._video_size: Tuple[int, int] = (0, 0)

        self._stop_event = threading.Event()
        self._running = False
        self._video_thread: Optional[threading.Thread] = None
        self._ctrl_drain_thread: Optional[threading.Thread] = None

    @property
    def decoder_name(self) -> str:
        return "PyAV" if self._use_pyav else "FFmpeg"

    @property
    def is_running(self) -> bool:
        return self._running and not self._stop_event.is_set()

    def get_video_size(self) -> Tuple[int, int]:
        with self._size_lock:
            return self._video_size

    def start(self) -> None:
        """Push scrcpy-server, establish ADB forward tunnel, and connect video + control sockets."""
        server_version = detect_scrcpy_server_version(self._server_path)
        self._push_server_if_needed()

        scid = random.randint(1, 0x7FFFFFFF)
        scid_hex = f"{scid:08x}"
        socket_name = f"scrcpy_{scid_hex}"
        local_port = _find_free_local_port()
        self._local_port = local_port

        self._adb.run(
            ["forward", f"tcp:{local_port}", f"localabstract:{socket_name}"],
            serial=self.serial,
            timeout=5.0,
        )

        adb_exe = self._adb.adb_path
        if not adb_exe:
            self._cleanup_forward()
            raise AdbError("ADB executable unavailable.")

        cmd = [
            adb_exe,
            "-s",
            self.serial,
            "shell",
            f"CLASSPATH={REMOTE_SERVER_PATH}",
            "app_process",
            "/",
            "com.genymobile.scrcpy.Server",
            server_version,
            f"scid={scid_hex}",
            "log_level=warn",
            "video=true",
            "audio=false",
            "control=true",
            "video_codec=h264",
            f"max_size={self._max_size}",
            f"max_fps={self._max_fps}",
            f"video_bit_rate={self._bit_rate}",
            "tunnel_forward=true",
            "raw_stream=true",
            "send_dummy_byte=true",
            "send_frame_meta=true",
            "cleanup=true",
            "clipboard_autosync=false",
        ]

        try:
            self._server_proc = subprocess.Popen(cmd, **_subprocess_kwargs())
        except OSError as exc:
            self._cleanup_forward()
            raise AdbError(f"Failed to start scrcpy-server: {exc}") from exc

        # Drain server stdout/stderr in background so pipe never stalls
        threading.Thread(target=self._drain_server_output, name="ScrcpyServerLog", daemon=True).start()

        try:
            self._video_sock = self._connect_video_socket(local_port)
            self._control_sock = self._connect_control_socket(local_port)
        except Exception:
            self.stop()
            raise

        self._running = True
        self._ctrl_drain_thread = threading.Thread(
            target=self._drain_control_socket,
            name="ScrcpyCtrlDrain",
            daemon=True,
        )
        self._ctrl_drain_thread.start()

        self._video_thread = threading.Thread(
            target=self._video_loop,
            name="ScrcpyVideo",
            daemon=True,
        )
        self._video_thread.start()

    def stop(self) -> None:
        if self._stop_event.is_set() and not self._running:
            return
        self._stop_event.set()
        self._running = False

        for sock in (self._video_sock, self._control_sock):
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    sock.close()
                except OSError:
                    pass
        self._video_sock = None
        self._control_sock = None

        self._stop_ffmpeg()

        if self._server_proc is not None:
            try:
                self._server_proc.terminate()
                self._server_proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._server_proc.kill()
                except Exception:
                    pass
            self._server_proc = None

        self._cleanup_forward()

    def _push_server_if_needed(self) -> None:
        stat = Path(self._server_path).stat()
        sig = (self._server_path, stat.st_size, stat.st_mtime)
        with self._pushed_cache_lock:
            if self._pushed_cache.get(self.serial) == sig:
                # Quick check whether remote file still exists (scrcpy cleanup unlinks it!)
                pass
        # scrcpy-server with cleanup=true unlinks itself after start, so push before each launch (~30ms)
        self._adb.run(["push", self._server_path, REMOTE_SERVER_PATH], serial=self.serial, timeout=10.0)
        with self._pushed_cache_lock:
            self._pushed_cache[self.serial] = sig

    def _cleanup_forward(self) -> None:
        port = self._local_port
        self._local_port = None
        if port is not None:
            try:
                self._adb.run(["forward", "--remove", f"tcp:{port}"], serial=self.serial, timeout=3.0)
            except AdbError:
                pass

    def _drain_server_output(self) -> None:
        proc = self._server_proc
        if proc is None:
            return
        for pipe in (proc.stderr, proc.stdout):
            if pipe is None:
                continue
            try:
                for raw in iter(pipe.readline, b""):
                    line = raw.decode("utf-8", errors="replace").strip()
                    if line:
                        self._server_stderr_lines.append(line)
                        if len(self._server_stderr_lines) > 20:
                            self._server_stderr_lines.pop(0)
            except OSError:
                pass

    def _connect_video_socket(self, port: int, timeout: float = 4.5) -> socket.socket:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self._stop_event.is_set():
            if self._server_proc is not None and self._server_proc.poll() is not None:
                detail = " | ".join(self._server_stderr_lines[-3:]) or f"exit code {self._server_proc.returncode}"
                raise AdbError(f"scrcpy-server exited during startup: {detail}")

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(0.5)
            try:
                sock.connect(("127.0.0.1", port))
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                dummy = sock.recv(1)
                if len(dummy) == 1:
                    sock.settimeout(0.5)
                    return sock
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
            time.sleep(0.06)

        detail = " | ".join(self._server_stderr_lines[-3:]) or "timed out waiting for scrcpy-server socket"
        raise AdbError(f"Could not connect to scrcpy-server video socket: {detail}")

    def _connect_control_socket(self, port: int, timeout: float = 2.5) -> socket.socket:
        deadline = time.monotonic() + timeout
        last_err: Optional[Exception] = None
        while time.monotonic() < deadline and not self._stop_event.is_set():
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(1.0)
            try:
                sock.connect(("127.0.0.1", port))
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.settimeout(0.5)
                return sock
            except OSError as exc:
                last_err = exc
                try:
                    sock.close()
                except OSError:
                    pass
                time.sleep(0.05)
        raise AdbError(f"Could not connect to scrcpy-server control socket: {last_err}")

    def _drain_control_socket(self) -> None:
        """Read and discard unsolicited device messages (e.g., clipboard) so socket buffer stays clear."""
        while not self._stop_event.is_set():
            sock = self._control_sock
            if sock is None:
                break
            try:
                data = sock.recv(4096)
                if not data:
                    break
            except socket.timeout:
                continue
            except OSError:
                break

    def _start_ffmpeg(self) -> subprocess.Popen:
        if not self._ffmpeg_path:
            raise AdbError("FFmpeg executable is unavailable.")
        cmd = [
            self._ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            "1",
            "-flags",
            "low_delay",
            "-probesize",
            "512",
            "-analyzeduration",
            "0",
            "-fpsprobesize",
            "0",
            "-f",
            "h264",
            "-i",
            "pipe:0",
            "-f",
            "image2pipe",
            "-vcodec",
            "ppm",
            "pipe:1",
        ]
        kwargs = _subprocess_kwargs()
        kwargs["stdin"] = subprocess.PIPE
        kwargs["stderr"] = subprocess.DEVNULL
        proc = subprocess.Popen(cmd, **kwargs)
        with self._ffmpeg_lock:
            self._ffmpeg_proc = proc
        threading.Thread(
            target=self._ffmpeg_reader_loop,
            args=(proc,),
            name="ScrcpyFfmpegReader",
            daemon=True,
        ).start()
        return proc

    def _stop_ffmpeg(self) -> None:
        with self._ffmpeg_lock:
            proc = self._ffmpeg_proc
            self._ffmpeg_proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.kill()
            proc.wait(timeout=1.0)
        except Exception:
            pass

    def _ensure_ffmpeg(self) -> subprocess.Popen:
        with self._ffmpeg_lock:
            proc = self._ffmpeg_proc
        if proc is not None and proc.poll() is None:
            return proc
        self._stop_ffmpeg()
        return self._start_ffmpeg()

    def _ffmpeg_reader_loop(self, proc: subprocess.Popen) -> None:
        stdout = proc.stdout
        if stdout is None:
            return
        while not self._stop_event.is_set():
            try:
                img = read_ppm_frame(stdout)
            except OSError:
                break
            if img is None:
                break
            with self._size_lock:
                self._video_size = img.size
            pkt_ts = self._last_pkt_ts
            decode_ms = max(0.5, (time.perf_counter() - pkt_ts) * 1000.0) if pkt_ts > 0 else 1.0
            try:
                self._on_frame(img, decode_ms)
            except Exception:
                pass

    def _video_loop(self) -> None:
        close_reason = ""
        sock = self._video_sock
        try:
            if self._use_pyav:
                self._pyav_decoder = PyAvH264Decoder()

            while not self._stop_event.is_set() and sock is not None:
                hdr = _recv_exact(sock, 12, self._stop_event)
                if hdr is None:
                    close_reason = "Video stream ended"
                    break
                _pts_flags, pkt_size = struct.unpack(">QI", hdr)
                if pkt_size <= 0 or pkt_size > 32 * 1024 * 1024:
                    close_reason = f"Invalid scrcpy packet size: {pkt_size}"
                    break

                packet = _recv_exact(sock, pkt_size, self._stop_event)
                if packet is None:
                    close_reason = "Video stream interrupted"
                    break

                sps, has_slice = inspect_h264_packet(packet)
                rotated = sps is not None and self._last_sps is not None and sps != self._last_sps
                if sps is not None:
                    self._last_sps = sps
                    if not has_slice:
                        self._last_config = packet

                if self._use_pyav and self._pyav_decoder is not None:
                    if rotated:
                        self._pyav_decoder.reset()
                    if not has_slice:
                        self._pyav_decoder.feed_config(packet)
                        continue
                    t0 = time.perf_counter()
                    for img in self._pyav_decoder.decode_frame(packet):
                        decode_ms = max(0.3, (time.perf_counter() - t0) * 1000.0)
                        with self._size_lock:
                            self._video_size = img.size
                        try:
                            self._on_frame(img, decode_ms)
                        except Exception:
                            pass
                    continue

                # FFmpeg CLI pipe fallback
                if rotated:
                    self._stop_ffmpeg()

                payload = packet + H264_AUD_NAL if has_slice else packet
                if has_slice:
                    self._last_pkt_ts = time.perf_counter()

                self._write_to_ffmpeg(payload, is_config_only=(sps is not None and not has_slice))
        except Exception as exc:
            close_reason = str(exc)
        finally:
            was_running = self._running
            self._running = False
            self._pyav_decoder = None
            self._stop_ffmpeg()
            if was_running and not self._stop_event.is_set() and self._on_closed:
                try:
                    self._on_closed(close_reason or "scrcpy session closed")
                except Exception:
                    pass

    def _write_to_ffmpeg(self, payload: bytes, is_config_only: bool) -> None:
        for attempt in range(2):
            proc = self._ensure_ffmpeg()
            if proc.stdin is None:
                return
            try:
                proc.stdin.write(payload)
                proc.stdin.flush()
                return
            except (BrokenPipeError, OSError):
                self._stop_ffmpeg()
                if attempt == 0 and not is_config_only and self._last_config:
                    # Re-seed new ffmpeg instance with cached SPS/PPS before retrying frame
                    proc = self._ensure_ffmpeg()
                    if proc.stdin:
                        try:
                            proc.stdin.write(self._last_config)
                        except OSError:
                            pass

    # ------------------------------------------------------------------
    # Binary Control Injection (~5-25ms latency)
    # ------------------------------------------------------------------

    def _send_control(self, data: bytes) -> None:
        if not self.is_running:
            raise AdbError("scrcpy control socket is not active.")
        with self._ctrl_lock:
            sock = self._control_sock
            if sock is None:
                raise AdbError("scrcpy control socket is closed.")
            try:
                sock.sendall(data)
            except OSError as exc:
                raise AdbError(f"Failed to send scrcpy control message: {exc}") from exc

    def _resolve_target_coords(
        self,
        x: int,
        y: int,
        screen_w: Optional[int] = None,
        screen_h: Optional[int] = None,
    ) -> Tuple[int, int, int, int]:
        """Map caller coordinates onto the exact `videoSize` required by scrcpy's PositionMapper."""
        vw, vh = self.get_video_size()
        if vw <= 0 or vh <= 0:
            if screen_w and screen_h:
                return int(round(x)), int(round(y)), int(screen_w), int(screen_h)
            raise AdbError("Video resolution not yet available for scrcpy touch injection.")
        if screen_w and screen_h and (screen_w != vw or screen_h != vh):
            sx = int(round((x / float(screen_w)) * vw))
            sy = int(round((y / float(screen_h)) * vh))
            return sx, sy, vw, vh
        return int(round(x)), int(round(y)), vw, vh

    def tap(self, x: int, y: int, screen_w: Optional[int] = None, screen_h: Optional[int] = None) -> None:
        tx, ty, vw, vh = self._resolve_target_coords(x, y, screen_w, screen_h)
        down = build_touch_packet(ACTION_DOWN, tx, ty, vw, vh, pressure=PRESSURE_MAX)
        up = build_touch_packet(ACTION_UP, tx, ty, vw, vh, pressure=0)
        self._send_control(down)
        time.sleep(0.025)
        self._send_control(up)

    def swipe(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        duration_ms: int = 300,
        screen_w: Optional[int] = None,
        screen_h: Optional[int] = None,
    ) -> None:
        sx1, sy1, vw, vh = self._resolve_target_coords(x1, y1, screen_w, screen_h)
        sx2, sy2, _, _ = self._resolve_target_coords(x2, y2, screen_w, screen_h)

        steps = max(4, min(40, int(duration_ms // 16)))
        step_sleep = max(0.008, (duration_ms / 1000.0) / float(steps))

        self._send_control(build_touch_packet(ACTION_DOWN, sx1, sy1, vw, vh, pressure=PRESSURE_MAX))
        for i in range(1, steps):
            frac = i / float(steps)
            cx = int(round(sx1 + (sx2 - sx1) * frac))
            cy = int(round(sy1 + (sy2 - sy1) * frac))
            time.sleep(step_sleep)
            self._send_control(build_touch_packet(ACTION_MOVE, cx, cy, vw, vh, pressure=PRESSURE_MAX))
        time.sleep(step_sleep)
        self._send_control(build_touch_packet(ACTION_UP, sx2, sy2, vw, vh, pressure=0))

    def keyevent(self, keycode: int) -> None:
        self._send_control(build_keycode_packet(ACTION_DOWN, keycode))
        time.sleep(0.02)
        self._send_control(build_keycode_packet(ACTION_UP, keycode))
