"""Background screen capture stream and async touch input dispatcher."""

from __future__ import annotations

from dataclasses import dataclass
import queue
import threading
import time
from typing import Callable, Optional

from PIL import Image

from .client import AdbClient, AdbError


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
    """Continuously captures frames from an Android device via ADB in a background thread."""

    def __init__(
        self,
        adb_client: AdbClient,
        interval_ms: int = 250,
        capture_mode: str = "auto",
        on_disconnect: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._adb = adb_client
        self._interval_sec = max(0.05, interval_ms / 1000.0)
        self._capture_mode = capture_mode
        self._on_disconnect = on_disconnect

        self._lock = threading.Lock()
        self._frame_cond = threading.Condition(self._lock)
        self._serial: Optional[str] = None
        self._latest_frame: Optional[ScreenFrame] = None
        self._frame_counter = 0
        self._last_error: Optional[str] = None
        self._consecutive_errors = 0
        self._paused = False

        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="ScreenStream", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        with self._frame_cond:
            self._frame_cond.notify_all()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def set_device(self, serial: Optional[str]) -> None:
        with self._frame_cond:
            changed = self._serial != serial
            self._serial = serial
            if changed:
                self._latest_frame = None
                self._consecutive_errors = 0
                self._last_error = None
            self._frame_cond.notify_all()
        self._wake_event.set()

    def get_device(self) -> Optional[str]:
        with self._lock:
            return self._serial

    def set_interval_ms(self, interval_ms: int) -> None:
        with self._lock:
            self._interval_sec = max(0.05, interval_ms / 1000.0)

    def set_capture_mode(self, mode: str) -> None:
        with self._lock:
            self._capture_mode = mode

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = paused
        if not paused:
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
                self._frame_cond.wait(timeout=min(remaining, 0.2))
        return None

    def capture_fresh_frame(self) -> ScreenFrame:
        """Immediately capture a fresh frame on demand and update the latest cached frame."""
        with self._lock:
            serial = self._serial
            mode = self._capture_mode
        if not serial:
            raise AdbError("No connected device.")

        t0 = time.perf_counter()
        img = self._adb.capture_screen(serial, mode=mode)
        capture_ms = (time.perf_counter() - t0) * 1000.0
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
            self._latest_frame = frame
            self._consecutive_errors = 0
            self._last_error = None
            self._frame_cond.notify_all()
        return frame

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            with self._lock:
                serial = self._serial
                paused = self._paused
                interval = self._interval_sec
                mode = self._capture_mode

            if not serial or paused:
                self._wake_event.wait(timeout=0.3)
                self._wake_event.clear()
                continue

            t0 = time.perf_counter()
            try:
                img = self._adb.capture_screen(serial, mode=mode)
                capture_ms = (time.perf_counter() - t0) * 1000.0
                now = time.time()
                with self._frame_cond:
                    # Only commit if the device hasn't changed mid-capture
                    if self._serial == serial:
                        self._frame_counter += 1
                        self._latest_frame = ScreenFrame(
                            image=img,
                            timestamp=now,
                            width=img.width,
                            height=img.height,
                            capture_ms=capture_ms,
                            frame_id=self._frame_counter,
                        )
                        self._consecutive_errors = 0
                        self._last_error = None
                        self._frame_cond.notify_all()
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
    """Serializes ADB tap/swipe actions on a background worker thread so GUI clicks stay smooth."""

    def __init__(self, adb_client: AdbClient, on_error: Optional[Callable[[str], None]] = None) -> None:
        self._adb = adb_client
        self._on_error = on_error
        self._queue: "queue.Queue[Optional[Callable[[], None]]]" = queue.Queue()
        self._thread = threading.Thread(target=self._worker, name="InputDispatcher", daemon=True)
        self._running = True
        self._thread.start()

    def send_tap(self, serial: str, x: int, y: int) -> None:
        self._queue.put(lambda: self._adb.tap(serial, x, y))

    def send_swipe(self, serial: str, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> None:
        self._queue.put(lambda: self._adb.swipe(serial, x1, y1, x2, y2, duration_ms))

    def send_keyevent(self, serial: str, keycode: str | int) -> None:
        self._queue.put(lambda: self._adb.keyevent(serial, keycode))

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
