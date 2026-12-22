"""Background screen capture stream (scrcpy H.264 primary + ADB screencap fallback) and fast input dispatcher."""

from __future__ import annotations

from dataclasses import dataclass
import queue
import threading
import time
from typing import Callable, Optional

from PIL import Image

from .client import AdbClient, AdbError
from .scrcpy import ScrcpySession, find_ffmpeg_executable, find_scrcpy_server, is_pyav_available


@dataclass(frozen=True)
class ScreenFrame:
    """Single captured device screen frame."""

    image: Image.Image
    timestamp: float
    width: int
    height: int
    capture_ms: float
    frame_id: int


class ScreenStream:
    """Continuously streams frames from an Android device via scrcpy-server (low latency) or ADB screencap fallback."""

    def __init__(
        self,
        adb_client: AdbClient,
        interval_ms: int = 150,
        capture_mode: str = "scrcpy",
        scrcpy_server_path: str = "",
        ffmpeg_path: str = "",
        scrcpy_max_size: int = 960,
        scrcpy_max_fps: int = 30,
        on_disconnect: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._adb = adb_client
        self._interval_sec = max(0.05, interval_ms / 1000.0)
        self._capture_mode = capture_mode
        self._custom_scrcpy_path = scrcpy_server_path
        self._custom_ffmpeg_path = ffmpeg_path
        self._scrcpy_max_size = scrcpy_max_size
        self._scrcpy_max_fps = scrcpy_max_fps
        self._on_disconnect = on_disconnect

        self._lock = threading.Lock()
        self._frame_cond = threading.Condition(self._lock)
        self._serial: Optional[str] = None
        self._latest_frame: Optional[ScreenFrame] = None
        self._frame_counter = 0
        self._last_error: Optional[str] = None
        self._consecutive_errors = 0
        self._paused = False

        # Active scrcpy session management
        self._scrcpy_session: Optional[ScrcpySession] = None
        self._scrcpy_failed_for_serial: Optional[str] = None
        self._active_backend: str = "idle"  # "idle", "scrcpy", "adb"
        self._backend_detail: str = "Idle"
        self._restart_requested = False

        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def active_backend(self) -> str:
        with self._lock:
            return self._active_backend

    @property
    def backend_detail(self) -> str:
        with self._lock:
            return self._backend_detail

    def get_active_scrcpy(self, serial: Optional[str] = None) -> Optional[ScrcpySession]:
        """Return the live ScrcpySession if running for `serial`, enabling ~10ms binary touch injection."""
        with self._lock:
            sess = self._scrcpy_session
            if sess is None or not sess.is_running:
                return None
            if serial is not None and sess.serial != serial:
                return None
            return sess

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="ScreenStream", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._stop_scrcpy_session()
        self._wake_event.set()
        with self._frame_cond:
            self._frame_cond.notify_all()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.5)

    def set_device(self, serial: Optional[str]) -> None:
        changed = False
        with self._frame_cond:
            changed = self._serial != serial
            self._serial = serial
            if changed:
                self._latest_frame = None
                self._consecutive_errors = 0
                self._last_error = None
                self._scrcpy_failed_for_serial = None
                self._restart_requested = True
                if serial is None:
                    self._active_backend = "idle"
                    self._backend_detail = "Idle"
            self._frame_cond.notify_all()
        if changed:
            self._stop_scrcpy_session()
            self._wake_event.set()

    def get_device(self) -> Optional[str]:
        with self._lock:
            return self._serial

    def set_interval_ms(self, interval_ms: int) -> None:
        with self._lock:
            self._interval_sec = max(0.05, interval_ms / 1000.0)

    def set_scrcpy_fps(self, max_fps: int) -> None:
        with self._lock:
            new_fps = max(5, min(60, int(max_fps)))
            if new_fps != self._scrcpy_max_fps:
                self._scrcpy_max_fps = new_fps
                if self._active_backend == "scrcpy":
                    self._restart_requested = True
        if self._restart_requested:
            self._stop_scrcpy_session()
            self._wake_event.set()

    def set_capture_mode(self, mode: str) -> None:
        with self._lock:
            changed = self._capture_mode != mode
            self._capture_mode = mode
            if changed:
                self._scrcpy_failed_for_serial = None
                self._restart_requested = True
        if changed:
            self._stop_scrcpy_session()
            self._wake_event.set()

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = paused
        if paused:
            self._stop_scrcpy_session()
        else:
            self._wake_event.set()

    def get_latest_frame(self) -> Optional[ScreenFrame]:
        with self._lock:
            return self._latest_frame

    def get_last_error(self) -> Optional[str]:
        with self._lock:
            return self._last_error

    def wait_for_new_frame(self, after_frame_id: int, timeout: float = 3.0) -> Optional[ScreenFrame]:
        """Block until a frame newer than `after_frame_id` arrives, or timeout expires."""
        deadline = time.monotonic() + max(0.0, timeout)
        with self._frame_cond:
            while not self._stop_event.is_set():
                if self._latest_frame is not None and self._latest_frame.frame_id > after_frame_id:
                    return self._latest_frame
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return self._latest_frame
                self._frame_cond.wait(timeout=min(remaining, 0.1))
        return None

    def capture_fresh_frame(self) -> ScreenFrame:
        """Immediately return a fresh frame (instant if scrcpy is active, else live ADB capture)."""
        with self._lock:
            serial = self._serial
            mode = self._capture_mode
            sess = self._scrcpy_session
            latest = self._latest_frame

        if not serial:
            raise AdbError("No connected device.")

        if sess is not None and sess.is_running:
            # Wait briefly for a brand-new video frame if one is in flight; otherwise use latest live frame
            base_id = latest.frame_id if latest is not None else 0
            fresh = self.wait_for_new_frame(base_id, timeout=0.2)
            if fresh is not None:
                return fresh

        adb_mode = "auto" if mode in ("scrcpy", "adb_auto", "auto") else mode
        t0 = time.perf_counter()
        img = self._adb.capture_screen(serial, mode=adb_mode)
        capture_ms = (time.perf_counter() - t0) * 1000.0
        return self._publish_frame(serial, img, capture_ms)

    def _publish_frame(self, serial: str, img: Image.Image, capture_ms: float) -> ScreenFrame:
        now = time.time()
        with self._frame_cond:
            self._frame_counter += 1
            frame = ScreenFrame(
                image=img,
                timestamp=now,
                width=img.width,
                height=img.height,
                capture_ms=capture_ms,
                frame_id=self._frame_counter,
            )
            if self._serial == serial:
                self._latest_frame = frame
                self._consecutive_errors = 0
                self._last_error = None
                self._frame_cond.notify_all()
            return frame

    def _stop_scrcpy_session(self) -> None:
        with self._lock:
            sess = self._scrcpy_session
            self._scrcpy_session = None
        if sess is not None:
            try:
                sess.stop()
            except Exception:
                pass

    def _try_start_scrcpy(self, serial: str) -> bool:
        server_path = find_scrcpy_server(self._custom_scrcpy_path)
        has_pyav = is_pyav_available()
        ffmpeg_path = None if has_pyav else find_ffmpeg_executable(self._custom_ffmpeg_path)
        if not server_path or (not has_pyav and not ffmpeg_path):
            missing = []
            if not server_path:
                missing.append("scrcpy-server")
            if not has_pyav and not ffmpeg_path:
                missing.append("PyAV/ffmpeg")
            with self._lock:
                self._scrcpy_failed_for_serial = serial
                self._active_backend = "adb"
                self._backend_detail = f"ADB Fallback (missing {', '.join(missing)})"
            return False

        def _on_frame(img: Image.Image, decode_ms: float) -> None:
            self._publish_frame(serial, img, decode_ms)

        def _on_closed(reason: str) -> None:
            with self._lock:
                if self._scrcpy_session is not None and self._scrcpy_session.serial == serial:
                    self._last_error = reason
            self._wake_event.set()

        session = ScrcpySession(
            adb_client=self._adb,
            serial=serial,
            server_path=server_path,
            ffmpeg_path=ffmpeg_path,
            on_frame=_on_frame,
            on_closed=_on_closed,
            max_size=self._scrcpy_max_size,
            max_fps=self._scrcpy_max_fps,
        )
        try:
            session.start()
        except Exception as exc:
            with self._lock:
                self._scrcpy_failed_for_serial = serial
                self._last_error = str(exc)
                self._active_backend = "adb"
                self._backend_detail = "ADB Fallback (scrcpy unavailable)"
            return False

        with self._lock:
            if self._serial != serial or self._stop_event.is_set() or self._paused:
                session.stop()
                return False
            self._scrcpy_session = session
            self._active_backend = "scrcpy"
            self._backend_detail = f"scrcpy H.264 ({self._scrcpy_max_fps} FPS • {session.decoder_name})"
            self._consecutive_errors = 0
            self._last_error = None
        return True

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            with self._lock:
                serial = self._serial
                paused = self._paused
                interval = self._interval_sec
                mode = self._capture_mode
                sess = self._scrcpy_session
                failed_serial = self._scrcpy_failed_for_serial
                self._restart_requested = False

            if not serial or paused:
                if sess is not None:
                    self._stop_scrcpy_session()
                self._wake_event.wait(timeout=0.25)
                self._wake_event.clear()
                continue

            want_scrcpy = mode == "scrcpy" and failed_serial != serial

            # If scrcpy is desired and running smoothly, simply idle until wake/stop/disconnect
            if want_scrcpy:
                if sess is not None and sess.is_running and sess.serial == serial:
                    self._wake_event.wait(timeout=0.3)
                    self._wake_event.clear()
                    continue

                # Session ended or hasn't started yet
                if sess is not None:
                    self._stop_scrcpy_session()
                    # Brief pause before deciding whether to retry or fallback
                    if self._stop_event.is_set():
                        break
                    with self._lock:
                        if self._serial != serial:
                            continue

                if self._try_start_scrcpy(serial):
                    continue
                # Otherwise fall through immediately to ADB screencap fallback!

            # ADB screencap polling fallback (or explicit ADB mode)
            if sess is not None:
                self._stop_scrcpy_session()

            with self._lock:
                if self._active_backend != "adb":
                    self._active_backend = "adb"
                    if mode != "scrcpy":
                        self._backend_detail = f"ADB Polling ({mode.replace('adb_', '')})"

            adb_mode = "auto" if mode in ("scrcpy", "adb_auto", "auto") else mode
            t0 = time.perf_counter()
            try:
                img = self._adb.capture_screen(serial, mode=adb_mode)
                capture_ms = (time.perf_counter() - t0) * 1000.0
                self._publish_frame(serial, img, capture_ms)
            except AdbError as exc:
                should_notify = False
                with self._lock:
                    if self._serial == serial:
                        self._consecutive_errors += 1
                        self._last_error = str(exc)
                        if self._consecutive_errors == 3:
                            should_notify = True
                if should_notify and self._on_disconnect:
                    try:
                        self._on_disconnect(str(exc))
                    except Exception:
                        pass
                self._wake_event.wait(timeout=0.5)
                self._wake_event.clear()
                continue

            elapsed = time.perf_counter() - t0
            sleep_time = max(0.03, interval - elapsed)
            self._wake_event.wait(timeout=sleep_time)
            self._wake_event.clear()


class InputDispatcher:
    """Dispatches taps, swipes, and key events asynchronously via scrcpy control socket (~10ms) or ADB fallback."""

    def __init__(
        self,
        adb_client: AdbClient,
        screen_stream: Optional[ScreenStream] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._adb = adb_client
        self._stream = screen_stream
        self._on_error = on_error
        self._queue: "queue.Queue[Optional[Callable[[], None]]]" = queue.Queue()
        self._thread = threading.Thread(target=self._worker, name="InputDispatcher", daemon=True)
        self._running = True
        self._thread.start()

    def _get_scrcpy(self, serial: str) -> Optional[ScrcpySession]:
        if self._stream is None:
            return None
        return self._stream.get_active_scrcpy(serial)

    def send_tap(
        self,
        serial: str,
        x: int,
        y: int,
        screen_w: Optional[int] = None,
        screen_h: Optional[int] = None,
    ) -> None:
        def _do() -> None:
            sess = self._get_scrcpy(serial)
            if sess is not None:
                try:
                    sess.tap(x, y, screen_w=screen_w, screen_h=screen_h)
                    return
                except AdbError:
                    pass
            self._adb.tap(serial, x, y)

        self._queue.put(_do)

    def send_swipe(
        self,
        serial: str,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        duration_ms: int = 300,
        screen_w: Optional[int] = None,
        screen_h: Optional[int] = None,
    ) -> None:
        def _do() -> None:
            sess = self._get_scrcpy(serial)
            if sess is not None:
                try:
                    sess.swipe(x1, y1, x2, y2, duration_ms=duration_ms, screen_w=screen_w, screen_h=screen_h)
                    return
                except AdbError:
                    pass
            self._adb.swipe(serial, x1, y1, x2, y2, duration_ms)

        self._queue.put(_do)

    def send_keyevent(self, serial: str, keycode: str | int) -> None:
        def _do() -> None:
            sess = self._get_scrcpy(serial)
            if sess is not None and isinstance(keycode, int):
                try:
                    sess.keyevent(keycode)
                    return
                except AdbError:
                    pass
            self._adb.keyevent(serial, keycode)

        self._queue.put(_do)

    def stop(self) -> None:
        self._running = False
        self._queue.put(None)
        if self._thread.is_alive():
            self._thread.join(timeout=1.5)

    def _worker(self) -> None:
        while self._running:
            task = self._queue.get()
            if task is None:
                break
            try:
                task()
            except AdbError as exc:
                if self._on_error:
                    try:
                        self._on_error(str(exc))
                    except Exception:
                        pass
            finally:
                self._queue.task_done()
