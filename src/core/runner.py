"""Background macro execution engine supporting recorded & scripted (if-else) macros."""

from __future__ import annotations

from dataclasses import dataclass, replace
import threading
import time
from typing import Callable, List, Optional, Tuple

from PIL import Image

from src.adb.client import AdbClient, AdbError
from src.adb.stream import ScreenFrame, ScreenStream

from .matcher import ReferenceImageCache, is_screen_match
from .models import (
    MACRO_MODE_RECORDED,
    MACRO_MODE_SCRIPTED,
    MATCH_SOURCE_STATIC,
    OCR_MODE_NUMBER,
    STEP_DELAY,
    STEP_IF_ELSE,
    STEP_IF_OCR,
    STEP_STOP_MACRO,
    STEP_TAP,
    STEP_WAIT_AND_TAP,
    STEP_WHILE,
    Macro,
    RecordedStep,
    ScriptStep,
)
from .ocr import evaluate_ocr_condition, read_region_text
from .storage import MacroStorage


@dataclass(frozen=True)
class TapEventInfo:
    """Describes a completed (last) or upcoming (next) tap/action for the timeline UI."""

    step_name: str
    action: str  # "tap", "swipe", "if_check", "delay"
    x_norm: Optional[float] = None
    y_norm: Optional[float] = None
    px: Optional[int] = None
    py: Optional[int] = None
    timestamp: Optional[float] = None
    detail: str = ""

    @property
    def coords_label(self) -> str:
        if self.px is not None and self.py is not None:
            return f"({self.px}, {self.py})"
        if self.x_norm is not None and self.y_norm is not None:
            return f"({self.x_norm * 100:.0f}%, {self.y_norm * 100:.0f}%)"
        return ""


@dataclass(frozen=True)
class RunnerStatus:
    """Immutable snapshot of runner state polled by the Tkinter UI."""

    state: str = "idle"  # idle, running, paused, stopping, completed, stopped, error
    macro_id: str = ""
    macro_name: str = ""
    current_loop: int = 0
    total_loops: Optional[int] = None  # None means infinite
    status_message: str = "Ready"
    match_score: Optional[float] = None
    match_threshold: Optional[float] = None
    wait_progress: Optional[float] = None
    last_tap: Optional[TapEventInfo] = None
    next_tap: Optional[TapEventInfo] = None
    started_at: float = 0.0
    error_message: str = ""

    @property
    def is_active(self) -> bool:
        return self.state in ("running", "paused", "stopping")


class MacroRunner:
    """Executes recorded and scripted macros in a background thread with pause/stop/looping."""

    def __init__(
        self,
        adb_client: AdbClient,
        screen_stream: ScreenStream,
        storage: MacroStorage,
        on_status: Optional[Callable[[RunnerStatus], None]] = None,
    ) -> None:
        self._adb = adb_client
        self._stream = screen_stream
        self._storage = storage
        self._on_status = on_status

        self._img_cache = ReferenceImageCache()
        self._lock = threading.Lock()
        self._status = RunnerStatus()

        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_consumed_frame_id = 0
        self._stopped_by_step = False
        self._stop_step_name = ""

    def get_status(self) -> RunnerStatus:
        with self._lock:
            return self._status

    def is_running(self) -> bool:
        return self.get_status().is_active

    def start(
        self,
        macro: Macro,
        serial: str,
        infinite: bool = False,
        repeat_count: int = 1,
    ) -> None:
        if self.is_running():
            raise RuntimeError("A macro is already running.")
        if macro.step_count == 0:
            raise ValueError("Selected macro has no steps.")

        total_loops = None if infinite else max(1, int(repeat_count))
        self._stop_event.clear()
        self._pause_event.clear()
        self._stopped_by_step = False
        self._stop_step_name = ""
        self._img_cache.clear()

        latest = self._stream.get_latest_frame()
        self._last_consumed_frame_id = 0 if latest is None else max(0, latest.frame_id - 1)

        self._update_status(
            RunnerStatus(
                state="running",
                macro_id=macro.id,
                macro_name=macro.name,
                current_loop=1,
                total_loops=total_loops,
                status_message="Starting macro...",
                started_at=time.time(),
            )
        )

        self._thread = threading.Thread(
            target=self._run_worker,
            args=(macro, serial, total_loops),
            name="MacroRunner",
            daemon=True,
        )
        self._thread.start()

    def pause(self) -> None:
        if not self.is_running():
            return
        self._pause_event.set()
        self._patch_status(state="paused", status_message="Paused")

    def resume(self) -> None:
        if self.get_status().state != "paused":
            return
        self._pause_event.clear()
        self._patch_status(state="running", status_message="Resuming...")

    def toggle_pause(self) -> None:
        if self.get_status().state == "paused":
            self.resume()
        elif self.get_status().state == "running":
            self.pause()

    def stop(self, wait_timeout: float = 0.0) -> None:
        self._stop_event.set()
        self._pause_event.clear()
        if self.is_running():
            self._patch_status(state="stopping", status_message="Stopping...")
        if wait_timeout > 0.0 and self._thread and self._thread.is_alive():
            self._thread.join(timeout=wait_timeout)

    def _update_status(self, new_status: RunnerStatus) -> None:
        with self._lock:
            self._status = new_status
        if self._on_status:
            try:
                self._on_status(new_status)
            except Exception:
                pass

    def _patch_status(self, **changes) -> None:
        with self._lock:
            updated = replace(self._status, **changes)
            self._status = updated
        if self._on_status:
            try:
                self._on_status(updated)
            except Exception:
                pass

    def _wait_if_paused(self) -> bool:
        """Block while paused. Returns False if stopped."""
        while self._pause_event.is_set():
            if self._stop_event.is_set():
                return False
            time.sleep(0.05)
        return not self._stop_event.is_set()

    def _sleep_interruptible(self, seconds: float, label: str = "") -> bool:
        """Sleep for `seconds` while honoring pause (freezes countdown) and stop."""
        if seconds <= 0.0:
            return self._wait_if_paused()

        remaining = float(seconds)
        total = float(seconds)
        while remaining > 0.0:
            if self._stop_event.is_set():
                return False
            if self._pause_event.is_set():
                if not self._wait_if_paused():
                    return False
                continue

            progress = max(0.0, min(1.0, 1.0 - (remaining / total)))
            if label:
                self._patch_status(
                    state="running",
                    status_message=f"{label} ({remaining:.1f}s)",
                    wait_progress=progress,
                    match_score=None,
                    match_threshold=None,
                )
            chunk = min(0.05, remaining)
            time.sleep(chunk)
            remaining -= chunk

        self._patch_status(wait_progress=None)
        return not self._stop_event.is_set()

    def _resolve_device_size(self, macro: Macro, serial: str) -> Tuple[int, int]:
        frame = self._stream.get_latest_frame()
        if frame is not None and frame.width > 0 and frame.height > 0:
            return frame.width, frame.height
        if macro.ref_width > 0 and macro.ref_height > 0:
            return macro.ref_width, macro.ref_height
        size = self._adb.get_screen_size(serial)
        if size is not None:
            return size
        raise AdbError("Unable to determine device screen resolution.")

    def _norm_to_px(self, x_norm: float, y_norm: float, width: int, height: int) -> Tuple[int, int]:
        px = max(0, min(width - 1, int(round(x_norm * width))))
        py = max(0, min(height - 1, int(round(y_norm * height))))
        return px, py

    def _preview_recorded_step(self, step: Optional[RecordedStep], width: int, height: int) -> Optional[TapEventInfo]:
        if step is None:
            return None
        px, py = self._norm_to_px(step.x, step.y, width, height)
        detail = f"after {step.delay_before:.1f}s" if step.delay_before > 0 else "immediate"
        return TapEventInfo(
            step_name=step.name,
            action=step.action,
            x_norm=step.x,
            y_norm=step.y,
            px=px,
            py=py,
            detail=detail,
        )

    def _preview_script_step(self, step: Optional[ScriptStep], width: int, height: int) -> Optional[TapEventInfo]:
        if step is None:
            return None
        if step.step_type in (STEP_WAIT_AND_TAP, STEP_TAP):
            px, py = self._norm_to_px(step.tap_x, step.tap_y, width, height)
            detail = (
                f"when match >= {step.threshold * 100:.0f}%"
                if step.step_type == STEP_WAIT_AND_TAP
                else "direct tap"
            )
            return TapEventInfo(
                step_name=step.name,
                action="tap",
                x_norm=step.tap_x,
                y_norm=step.tap_y,
                px=px,
                py=py,
                detail=detail,
            )
        if step.step_type == STEP_IF_ELSE:
            if step.match_source == MATCH_SOURCE_STATIC:
                hold = max(0.1, step.hold_duration)
                detail = f"static hold {hold:.1f}s (>= {step.threshold * 100:.0f}%)"
            elif step.hold_duration > 0.0:
                detail = f"hold {step.hold_duration:.1f}s (>= {step.threshold * 100:.0f}%)"
            else:
                detail = f"check {step.check_timeout:.1f}s (>= {step.threshold * 100:.0f}%)"
            return TapEventInfo(
                step_name=f"If: {step.name}",
                action="if_check",
                detail=detail,
            )
        if step.step_type == STEP_WHILE:
            if step.match_source == MATCH_SOURCE_STATIC:
                hold = max(0.1, step.hold_duration)
                detail = f"while static {hold:.1f}s"
            elif step.hold_duration > 0.0:
                detail = f"while held {step.hold_duration:.1f}s"
            else:
                detail = f"while >= {step.threshold * 100:.0f}%"
            return TapEventInfo(
                step_name=f"While: {step.name}",
                action="while_check",
                detail=detail,
            )
        if step.step_type == STEP_IF_OCR:
            return TapEventInfo(
                step_name=f"OCR: {step.name}",
                action="if_ocr",
                detail=f"{step.ocr_mode} {step.ocr_operator} '{step.ocr_target}'",
            )
        if step.step_type == STEP_DELAY:
            return TapEventInfo(
                step_name=step.name,
                action="delay",
                detail=f"wait {step.delay_seconds:.1f}s",
            )
        if step.step_type == STEP_STOP_MACRO:
            return TapEventInfo(
                step_name=step.name,
                action="stop",
                detail="stop macro",
            )
        return None

    def _load_step_reference(self, macro: Macro, step: ScriptStep) -> Image.Image:
        if step.pending_image is not None:
            return step.pending_image
        img_path = self._storage.resolve_image_path(macro.id, step.reference_image)
        if img_path is None:
            raise ValueError(f"Step '{step.name}' is missing a reference screenshot.")
        img = self._img_cache.get(img_path)
        if img is None:
            raise ValueError(f"Failed to load reference screenshot for step '{step.name}'.")
        return img

    def _get_fresh_frame(self, require_newer_than: int, timeout: float = 0.2) -> Optional[ScreenFrame]:
        frame = self._stream.wait_for_new_frame(require_newer_than, timeout=timeout)
        if frame is not None and frame.frame_id > require_newer_than:
            return frame
        # Fallback to latest frame (important when scrcpy stream is idle on a static screen)
        return self._stream.get_latest_frame()

    def _inject_tap(self, serial: str, px: int, py: int, width: int, height: int) -> None:
        getter = getattr(self._stream, "get_active_scrcpy", None)
        sess = getter(serial) if callable(getter) else None
        if sess is not None:
            try:
                sess.tap(px, py, screen_w=width, screen_h=height)
                return
            except AdbError:
                pass
        self._adb.tap(serial, px, py)

    def _inject_swipe(
        self,
        serial: str,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        duration_ms: int,
        width: int,
        height: int,
    ) -> None:
        getter = getattr(self._stream, "get_active_scrcpy", None)
        sess = getter(serial) if callable(getter) else None
        if sess is not None:
            try:
                sess.swipe(x1, y1, x2, y2, duration_ms=duration_ms, screen_w=width, screen_h=height)
                return
            except AdbError:
                pass
        self._adb.swipe(serial, x1, y1, x2, y2, duration_ms)

    def _run_worker(self, macro: Macro, serial: str, total_loops: Optional[int]) -> None:
        loop_num = 0
        try:
            while not self._stop_event.is_set():
                loop_num += 1
                if total_loops is not None and loop_num > total_loops:
                    break

                has_next_loop = total_loops is None or loop_num < total_loops
                self._patch_status(
                    current_loop=loop_num,
                    state="paused" if self._pause_event.is_set() else "running",
                )

                if macro.mode == MACRO_MODE_RECORDED:
                    ok = self._run_recorded_iteration(macro, serial, has_next_loop)
                elif macro.mode == MACRO_MODE_SCRIPTED:
                    next_loop_step = macro.script_steps[0] if (has_next_loop and macro.script_steps) else None
                    ok = self._run_script_steps(macro, serial, macro.script_steps, upcoming_after=next_loop_step)
                else:
                    raise ValueError(f"Unknown macro mode: {macro.mode}")

                if not ok:
                    break

            if self._stopped_by_step:
                self._patch_status(
                    state="completed",
                    status_message=f"Completed — stopped by '{self._stop_step_name}'",
                    next_tap=None,
                    match_score=None,
                    match_threshold=None,
                    wait_progress=None,
                )
            elif self._stop_event.is_set():
                self._patch_status(
                    state="stopped",
                    status_message="Stopped by user",
                    match_score=None,
                    match_threshold=None,
                    wait_progress=None,
                )
            else:
                completed_loops = total_loops if total_loops is not None else loop_num
                self._patch_status(
                    state="completed",
                    status_message=f"Completed {completed_loops} loop(s)",
                    next_tap=None,
                    match_score=None,
                    match_threshold=None,
                    wait_progress=None,
                )
        except Exception as exc:
            self._patch_status(
                state="error",
                status_message=f"Error: {exc}",
                error_message=str(exc),
                match_score=None,
                match_threshold=None,
                wait_progress=None,
            )

    def _run_recorded_iteration(self, macro: Macro, serial: str, has_next_loop: bool) -> bool:
        steps = macro.recorded_steps
        for idx, step in enumerate(steps):
            if not self._wait_if_paused():
                return False

            width, height = self._resolve_device_size(macro, serial)
            next_info = self._preview_recorded_step(step, width, height)
            self._patch_status(next_tap=next_info)

            if step.delay_before > 0:
                if not self._sleep_interruptible(step.delay_before, label=f"Waiting for {step.name}"):
                    return False

            if not self._wait_if_paused():
                return False

            width, height = self._resolve_device_size(macro, serial)
            px, py = self._norm_to_px(step.x, step.y, width, height)

            if step.action == "swipe" and step.end_x is not None and step.end_y is not None:
                ex, ey = self._norm_to_px(step.end_x, step.end_y, width, height)
                self._patch_status(status_message=f"Swiping {step.name} ({px},{py}) -> ({ex},{ey})")
                self._inject_swipe(serial, px, py, ex, ey, step.duration_ms, width, height)
            else:
                self._patch_status(status_message=f"Tapping {step.name} ({px}, {py})")
                self._inject_tap(serial, px, py, width, height)

            completed = TapEventInfo(
                step_name=step.name,
                action=step.action,
                x_norm=step.x,
                y_norm=step.y,
                px=px,
                py=py,
                timestamp=time.time(),
            )
            upcoming_step: Optional[RecordedStep] = None
            if idx + 1 < len(steps):
                upcoming_step = steps[idx + 1]
            elif has_next_loop and steps:
                upcoming_step = steps[0]

            self._patch_status(
                last_tap=completed,
                next_tap=self._preview_recorded_step(upcoming_step, width, height),
            )
        return True

    def _run_script_steps(
        self,
        macro: Macro,
        serial: str,
        steps: List[ScriptStep],
        upcoming_after: Optional[ScriptStep],
    ) -> bool:
        for idx, step in enumerate(steps):
            if not self._wait_if_paused():
                return False

            following = steps[idx + 1] if (idx + 1 < len(steps)) else upcoming_after

            if step.step_type == STEP_WAIT_AND_TAP:
                if not self._exec_wait_and_tap(macro, serial, step, following):
                    return False
            elif step.step_type == STEP_IF_ELSE:
                if not self._exec_if_else(macro, serial, step, following):
                    return False
            elif step.step_type == STEP_IF_OCR:
                if not self._exec_if_ocr(macro, serial, step, following):
                    return False
            elif step.step_type == STEP_WHILE:
                if not self._exec_while(macro, serial, step, following):
                    return False
            elif step.step_type == STEP_TAP:
                if not self._exec_direct_tap(macro, serial, step, following):
                    return False
            elif step.step_type == STEP_DELAY:
                width, height = self._resolve_device_size(macro, serial)
                self._patch_status(next_tap=self._preview_script_step(following, width, height))
                if not self._sleep_interruptible(step.delay_seconds, label=f"Delay: {step.name}"):
                    return False
            elif step.step_type == STEP_STOP_MACRO:
                self._stopped_by_step = True
                self._stop_step_name = step.name
                self._patch_status(status_message=f"Stopping macro: {step.name}")
                return False
        return True

    def _exec_direct_tap(
        self,
        macro: Macro,
        serial: str,
        step: ScriptStep,
        following: Optional[ScriptStep],
    ) -> bool:
        width, height = self._resolve_device_size(macro, serial)
        self._patch_status(
            next_tap=self._preview_script_step(step, width, height),
            match_score=None,
            match_threshold=None,
            wait_progress=None,
        )
        if not self._wait_if_paused():
            return False

        px, py = self._norm_to_px(step.tap_x, step.tap_y, width, height)
        self._patch_status(status_message=f"Tapping {step.name} ({px}, {py})")
        self._inject_tap(serial, px, py, width, height)

        latest = self._stream.get_latest_frame()
        if latest is not None:
            self._last_consumed_frame_id = latest.frame_id

        completed = TapEventInfo(
            step_name=step.name,
            action="tap",
            x_norm=step.tap_x,
            y_norm=step.tap_y,
            px=px,
            py=py,
            timestamp=time.time(),
        )
        self._patch_status(
            last_tap=completed,
            next_tap=self._preview_script_step(following, width, height),
        )

        if step.post_delay > 0:
            if not self._sleep_interruptible(step.post_delay, label=f"Post-tap wait ({step.name})"):
                return False
            latest_after = self._stream.get_latest_frame()
            if latest_after is not None:
                self._last_consumed_frame_id = latest_after.frame_id
        return True

    def _exec_wait_and_tap(
        self,
        macro: Macro,
        serial: str,
        step: ScriptStep,
        following: Optional[ScriptStep],
    ) -> bool:
        ref_img = self._load_step_reference(macro, step)
        width, height = self._resolve_device_size(macro, serial)
        self._patch_status(
            next_tap=self._preview_script_step(step, width, height),
            match_threshold=step.threshold,
            wait_progress=None,
        )

        active_elapsed = 0.0
        last_tick = time.monotonic()

        while not self._stop_event.is_set():
            if self._pause_event.is_set():
                if not self._wait_if_paused():
                    return False
                last_tick = time.monotonic()
                continue

            frame = self._get_fresh_frame(self._last_consumed_frame_id, timeout=0.15)
            now_tick = time.monotonic()
            active_elapsed += now_tick - last_tick
            last_tick = now_tick

            if frame is not None:
                self._last_consumed_frame_id = frame.frame_id
                matched, score = is_screen_match(frame.image, ref_img, threshold=step.threshold, roi=step.roi)
                width, height = frame.width, frame.height
                self._patch_status(
                    state="running",
                    status_message=(
                        f"Waiting for '{step.name}' "
                        f"({score * 100:.0f}% / {step.threshold * 100:.0f}%)"
                    ),
                    match_score=score,
                    match_threshold=step.threshold,
                    next_tap=self._preview_script_step(step, width, height),
                )

                if matched:
                    if not self._wait_if_paused():
                        return False
                    px, py = self._norm_to_px(step.tap_x, step.tap_y, width, height)
                    self._patch_status(
                        status_message=f"Matched '{step.name}' ({score * 100:.0f}%) -> Tap ({px}, {py})",
                        match_score=score,
                    )
                    self._inject_tap(serial, px, py, width, height)

                    latest = self._stream.get_latest_frame()
                    if latest is not None:
                        self._last_consumed_frame_id = latest.frame_id

                    completed = TapEventInfo(
                        step_name=step.name,
                        action="tap",
                        x_norm=step.tap_x,
                        y_norm=step.tap_y,
                        px=px,
                        py=py,
                        timestamp=time.time(),
                        detail=f"match {score * 100:.0f}%",
                    )
                    self._patch_status(
                        last_tap=completed,
                        next_tap=self._preview_script_step(following, width, height),
                        match_score=None,
                        match_threshold=None,
                    )

                    if step.post_delay > 0:
                        if not self._sleep_interruptible(step.post_delay, label=f"Post-tap wait ({step.name})"):
                            return False
                        latest_after = self._stream.get_latest_frame()
                        if latest_after is not None:
                            self._last_consumed_frame_id = latest_after.frame_id
                    return True

            if step.timeout > 0.0 and active_elapsed >= step.timeout:
                self._patch_status(
                    status_message=f"Timed out waiting for '{step.name}' ({step.timeout:.1f}s) - continuing",
                    match_score=None,
                    match_threshold=None,
                    next_tap=self._preview_script_step(following, width, height),
                )
                return True

        return False

    def _evaluate_condition(
        self,
        macro: Macro,
        serial: str,
        step: ScriptStep,
        label: str,
    ) -> Tuple[bool, float]:
        """Evaluate a screen-match condition (reference or static-hold, instant or held for `hold_duration`)."""
        is_static = step.match_source == MATCH_SOURCE_STATIC
        ref_img: Optional[Image.Image] = None
        if not is_static:
            ref_img = self._load_step_reference(macro, step)

        required_hold = max(0.1, step.hold_duration) if is_static else max(0.0, step.hold_duration)
        width, height = self._resolve_device_size(macro, serial)
        self._patch_status(
            next_tap=self._preview_script_step(step, width, height),
            match_threshold=step.threshold,
        )

        active_elapsed = 0.0
        last_tick = time.monotonic()
        evaluated_once = False
        matched = False
        best_score = 0.0
        hold_started_at: Optional[float] = None
        baseline_img: Optional[Image.Image] = None

        while not self._stop_event.is_set():
            if self._pause_event.is_set():
                if not self._wait_if_paused():
                    return False, best_score
                last_tick = time.monotonic()
                continue

            frame = self._get_fresh_frame(self._last_consumed_frame_id, timeout=0.15)
            now_tick = time.monotonic()
            active_elapsed += now_tick - last_tick
            last_tick = now_tick

            if frame is not None:
                self._last_consumed_frame_id = frame.frame_id
                evaluated_once = True

                if is_static:
                    if baseline_img is None:
                        baseline_img = frame.image
                        hold_started_at = active_elapsed
                        score = 1.0
                        best_score = max(best_score, score)
                        self._patch_status(
                            state="running",
                            status_message=f"{label} '{step.name}' holding static 0.0s / {required_hold:.1f}s",
                            match_score=score,
                            match_threshold=step.threshold,
                            wait_progress=0.0,
                        )
                        # Wait briefly so we don't spin tightly when frames arrive instantaneously
                        time.sleep(0.03)
                        continue

                    is_hit, score = is_screen_match(frame.image, baseline_img, threshold=step.threshold, roi=step.roi)
                    best_score = max(best_score, score)
                    if is_hit:
                        if hold_started_at is None:
                            hold_started_at = active_elapsed
                        held = active_elapsed - hold_started_at
                        progress = min(1.0, held / required_hold)
                        self._patch_status(
                            state="running",
                            status_message=(
                                f"{label} '{step.name}' static hold "
                                f"{held:.1f}s / {required_hold:.1f}s ({score * 100:.0f}%)"
                            ),
                            match_score=score,
                            match_threshold=step.threshold,
                            wait_progress=progress,
                        )
                        if held >= required_hold:
                            matched = True
                            break
                        time.sleep(0.03)
                        continue
                    else:
                        # Screen changed: reset baseline and check if check_timeout already passed
                        baseline_img = frame.image
                        hold_started_at = active_elapsed
                        self._patch_status(
                            state="running",
                            status_message=(
                                f"{label} '{step.name}' screen changed ({score * 100:.0f}%) - resetting hold"
                            ),
                            match_score=score,
                            match_threshold=step.threshold,
                            wait_progress=0.0,
                        )
                        if active_elapsed >= step.check_timeout:
                            break
                        time.sleep(0.03)
                        continue
                else:
                    assert ref_img is not None
                    is_hit, score = is_screen_match(frame.image, ref_img, threshold=step.threshold, roi=step.roi)
                    best_score = max(best_score, score)

                    if is_hit:
                        if required_hold <= 0.0:
                            matched = True
                            self._patch_status(
                                state="running",
                                status_message=f"{label} '{step.name}' matched ({score * 100:.0f}%)",
                                match_score=score,
                                match_threshold=step.threshold,
                                wait_progress=1.0,
                            )
                            break

                        if hold_started_at is None:
                            hold_started_at = active_elapsed
                        held = active_elapsed - hold_started_at
                        progress = min(1.0, held / required_hold)
                        self._patch_status(
                            state="running",
                            status_message=(
                                f"{label} '{step.name}' holding "
                                f"{held:.1f}s / {required_hold:.1f}s ({score * 100:.0f}%)"
                            ),
                            match_score=score,
                            match_threshold=step.threshold,
                            wait_progress=progress,
                        )
                        if held >= required_hold:
                            matched = True
                            break
                        time.sleep(0.03)
                        continue
                    else:
                        hold_started_at = None
                        progress = (
                            min(1.0, active_elapsed / step.check_timeout)
                            if step.check_timeout > 0.0
                            else 1.0
                        )
                        self._patch_status(
                            state="running",
                            status_message=(
                                f"Checking {label} '{step.name}' "
                                f"({score * 100:.0f}% / {step.threshold * 100:.0f}%)"
                            ),
                            match_score=score,
                            match_threshold=step.threshold,
                            wait_progress=progress,
                        )

            # Timeout check when not currently holding a valid match
            if evaluated_once and hold_started_at is None and active_elapsed >= step.check_timeout:
                break
            # Guard against missing stream forever when check_timeout == 0
            if not evaluated_once and active_elapsed >= max(2.0, step.check_timeout + 1.0):
                break

        self._patch_status(match_score=None, match_threshold=None, wait_progress=None)
        return matched, best_score

    def _exec_if_else(
        self,
        macro: Macro,
        serial: str,
        step: ScriptStep,
        following: Optional[ScriptStep],
    ) -> bool:
        matched, best_score = self._evaluate_condition(macro, serial, step, label="IF")
        if self._stop_event.is_set():
            return False

        if matched:
            self._patch_status(status_message=f"IF '{step.name}' MATCHED ({best_score * 100:.0f}%) -> running IF branch")
            return self._run_script_steps(macro, serial, step.then_steps, upcoming_after=following)

        self._patch_status(status_message=f"IF '{step.name}' NOT matched ({best_score * 100:.0f}%) -> running ELSE branch")
        return self._run_script_steps(macro, serial, step.else_steps, upcoming_after=following)

    def _exec_if_ocr(
        self,
        macro: Macro,
        serial: str,
        step: ScriptStep,
        following: Optional[ScriptStep],
    ) -> bool:
        width, height = self._resolve_device_size(macro, serial)
        self._patch_status(
            next_tap=self._preview_script_step(step, width, height),
            match_score=None,
            match_threshold=None,
        )

        active_elapsed = 0.0
        last_tick = time.monotonic()
        evaluated_once = False
        matched = False
        last_detail = ""
        numeric_hint = step.ocr_mode == OCR_MODE_NUMBER

        while not self._stop_event.is_set():
            if self._pause_event.is_set():
                if not self._wait_if_paused():
                    return False
                last_tick = time.monotonic()
                continue

            frame = self._get_fresh_frame(self._last_consumed_frame_id, timeout=0.15)
            now_tick = time.monotonic()
            active_elapsed += now_tick - last_tick
            last_tick = now_tick

            if frame is not None:
                self._last_consumed_frame_id = frame.frame_id
                evaluated_once = True
                raw_text = read_region_text(frame.image, roi=step.roi, numeric_hint=numeric_hint)
                is_hit, detail = evaluate_ocr_condition(
                    raw_text=raw_text,
                    mode=step.ocr_mode,
                    operator=step.ocr_operator,
                    target=step.ocr_target,
                    case_sensitive=step.ocr_case_sensitive,
                )
                last_detail = detail
                progress = (
                    min(1.0, active_elapsed / step.check_timeout)
                    if step.check_timeout > 0.0
                    else 1.0
                )
                self._patch_status(
                    state="running",
                    status_message=f"OCR '{step.name}': {detail}",
                    wait_progress=1.0 if is_hit else progress,
                )
                if is_hit:
                    matched = True
                    break

            if evaluated_once and active_elapsed >= step.check_timeout:
                break
            if not evaluated_once and active_elapsed >= max(2.0, step.check_timeout + 1.0):
                break
            time.sleep(0.10)

        if self._stop_event.is_set():
            return False

        self._patch_status(wait_progress=None)
        if matched:
            self._patch_status(status_message=f"OCR '{step.name}' MATCHED ({last_detail}) -> running IF branch")
            return self._run_script_steps(macro, serial, step.then_steps, upcoming_after=following)

        self._patch_status(status_message=f"OCR '{step.name}' NOT matched ({last_detail}) -> running ELSE branch")
        return self._run_script_steps(macro, serial, step.else_steps, upcoming_after=following)

    def _exec_while(
        self,
        macro: Macro,
        serial: str,
        step: ScriptStep,
        following: Optional[ScriptStep],
    ) -> bool:
        iteration = 0
        while not self._stop_event.is_set():
            if not self._wait_if_paused():
                return False

            if step.max_iterations > 0 and iteration >= step.max_iterations:
                self._patch_status(
                    status_message=f"WHILE '{step.name}' reached max {step.max_iterations} iteration(s) -> continuing"
                )
                break

            label = f"WHILE #{iteration + 1}" if iteration > 0 else "WHILE"
            matched, best_score = self._evaluate_condition(macro, serial, step, label=label)
            if self._stop_event.is_set():
                return False

            if not matched:
                self._patch_status(
                    status_message=f"WHILE '{step.name}' condition false ({best_score * 100:.0f}%) -> exiting loop"
                )
                break

            iteration += 1
            self._patch_status(status_message=f"WHILE '{step.name}' matched -> running iteration #{iteration}")
            if step.body_steps:
                if not self._run_script_steps(macro, serial, step.body_steps, upcoming_after=step):
                    return False
            else:
                # Empty body acts as a graceful "wait while screen holds/matches"
                if not self._sleep_interruptible(0.15, label=f"Waiting while '{step.name}'"):
                    return False

        return not self._stop_event.is_set()
