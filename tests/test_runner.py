"""Unit tests for the MacroRunner execution engine."""

from __future__ import annotations

from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw

from src.adb.stream import ScreenFrame
from src.core.models import (
    MACRO_MODE_RECORDED,
    MACRO_MODE_SCRIPTED,
    MATCH_SOURCE_STATIC,
    OCR_MODE_NUMBER,
    OCR_MODE_STRING,
    ROI,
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
from src.core.runner import MacroRunner
from src.core.storage import MacroStorage


def _make_screen(tag: str) -> Image.Image:
    img = Image.new("RGB", (200, 100), (20, 25, 35))
    draw = ImageDraw.Draw(img)
    if tag == "lobby":
        draw.rectangle([10, 10, 190, 40], fill=(40, 120, 220))
        draw.rectangle([130, 60, 190, 90], fill=(240, 190, 30))
    elif tag == "popup":
        draw.rectangle([40, 15, 160, 85], fill=(235, 235, 225), outline=(220, 40, 40), width=4)
        draw.rectangle([70, 50, 130, 75], fill=(40, 200, 90))
    elif tag == "victory":
        draw.rectangle([20, 20, 180, 80], fill=(230, 180, 40))
        draw.ellipse([75, 25, 125, 75], fill=(60, 40, 120))
    return img


class FakeScreenStream:
    """Deterministic frame feeder for testing MacroRunner without a real phone."""

    def __init__(self, initial_img: Image.Image) -> None:
        self._lock = threading.Lock()
        self._frame_id = 1
        self._img = initial_img

    def set_image(self, img: Image.Image) -> None:
        with self._lock:
            self._frame_id += 1
            self._img = img

    def get_latest_frame(self) -> ScreenFrame:
        with self._lock:
            return ScreenFrame(
                image=self._img,
                timestamp=time.time(),
                width=self._img.width,
                height=self._img.height,
                capture_ms=1.0,
                frame_id=self._frame_id,
            )

    def wait_for_new_frame(self, after_frame_id: int, timeout: float = 0.4) -> ScreenFrame:
        with self._lock:
            self._frame_id = max(self._frame_id + 1, after_frame_id + 1)
            return ScreenFrame(
                image=self._img,
                timestamp=time.time(),
                width=self._img.width,
                height=self._img.height,
                capture_ms=1.0,
                frame_id=self._frame_id,
            )


class TestMacroRunner(unittest.TestCase):
    def _wait_until_done(self, runner: MacroRunner, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while runner.is_running() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(runner.is_running(), f"Runner did not finish; status={runner.get_status()}")

    def test_recorded_macro_finite_loops_and_timeline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            adb = MagicMock()
            stream = FakeScreenStream(_make_screen("lobby"))
            runner = MacroRunner(adb, stream, storage)

            macro = Macro(
                name="Tap Loop",
                mode=MACRO_MODE_RECORDED,
                recorded_steps=[
                    RecordedStep(name="First", x=0.25, y=0.50, delay_before=0.02),
                    RecordedStep(name="Second", x=0.75, y=0.80, delay_before=0.02),
                ],
            )
            runner.start(macro, serial="DEV1", infinite=False, repeat_count=2)
            self._wait_until_done(runner)

            status = runner.get_status()
            self.assertEqual(status.state, "completed")
            self.assertEqual(adb.tap.call_count, 4)
            self.assertEqual(adb.tap.call_args_list[0].args, ("DEV1", 50, 50))
            self.assertEqual(adb.tap.call_args_list[1].args, ("DEV1", 150, 80))
            self.assertIsNotNone(status.last_tap)
            assert status.last_tap is not None
            self.assertEqual(status.last_tap.step_name, "Second")

    def test_scripted_wait_and_if_else_branches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            lobby_img = _make_screen("lobby")
            popup_img = _make_screen("popup")
            victory_img = _make_screen("victory")

            adb = MagicMock()
            stream = FakeScreenStream(lobby_img)

            # Sequence: starts on lobby -> tap Start -> popup appears on loop 1,
            # then victory -> loop 2 starts on lobby -> NO popup (victory directly)!
            taps_log = []

            def fake_tap(serial, x, y):
                taps_log.append((x, y))
                if len(taps_log) == 1:
                    # After lobby tap #1 -> show popup!
                    stream.set_image(popup_img)
                elif len(taps_log) == 2:
                    # After closing popup -> show victory
                    stream.set_image(victory_img)
                elif len(taps_log) == 3:
                    # After victory tap -> back to lobby for loop 2
                    stream.set_image(lobby_img)
                elif len(taps_log) == 4:
                    # Loop 2 lobby tap -> skip popup straight to victory!
                    stream.set_image(victory_img)

            adb.tap.side_effect = fake_tap

            macro = Macro(
                name="Farm With Optional Popup",
                mode=MACRO_MODE_SCRIPTED,
                script_steps=[
                    ScriptStep(
                        step_type=STEP_WAIT_AND_TAP,
                        name="Start Battle",
                        tap_x=0.80,
                        tap_y=0.75,
                        post_delay=0.0,
                        pending_image=lobby_img,
                    ),
                    ScriptStep(
                        step_type=STEP_IF_ELSE,
                        name="Optional Popup",
                        check_timeout=0.08,
                        threshold=0.88,
                        pending_image=popup_img,
                        then_steps=[
                            ScriptStep(step_type=STEP_TAP, name="Claim Popup", tap_x=0.50, tap_y=0.60, post_delay=0.0)
                        ],
                        else_steps=[
                            ScriptStep(step_type=STEP_TAP, name="Skip Fallback", tap_x=0.10, tap_y=0.10, post_delay=0.0)
                        ],
                    ),
                    ScriptStep(
                        step_type=STEP_WAIT_AND_TAP,
                        name="Replay",
                        tap_x=0.50,
                        tap_y=0.50,
                        post_delay=0.0,
                        pending_image=victory_img,
                    ),
                ],
            )
            storage.save_macro(macro)
            loaded = storage.load_macro(macro.id)

            runner = MacroRunner(adb, stream, storage)
            runner.start(loaded, serial="DEV1", infinite=False, repeat_count=2)
            self._wait_until_done(runner)

            self.assertEqual(runner.get_status().state, "completed")
            # Loop 1: Start (160,75) -> IF Claim Popup (100,60) -> Replay (100,50)
            # Loop 2: Start (160,75) -> ELSE Skip Fallback (20,10) -> Replay (100,50)
            self.assertEqual(
                taps_log,
                [
                    (160, 75),
                    (100, 60),
                    (100, 50),
                    (160, 75),
                    (20, 10),
                    (100, 50),
                ],
            )

    def test_infinite_loop_pause_resume_and_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            adb = MagicMock()
            stream = FakeScreenStream(_make_screen("lobby"))
            runner = MacroRunner(adb, stream, storage)

            macro = Macro(
                name="Infinite Tap",
                mode=MACRO_MODE_RECORDED,
                recorded_steps=[RecordedStep(name="Hit", x=0.5, y=0.5, delay_before=0.05)],
            )
            runner.start(macro, serial="DEV1", infinite=True)
            time.sleep(0.16)
            runner.pause()
            time.sleep(0.06)
            self.assertEqual(runner.get_status().state, "paused")
            taps_while_paused = adb.tap.call_count
            time.sleep(0.16)
            self.assertEqual(adb.tap.call_count, taps_while_paused)

            runner.resume()
            time.sleep(0.16)
            self.assertGreater(adb.tap.call_count, taps_while_paused)

            runner.stop(wait_timeout=2.0)
            self.assertEqual(runner.get_status().state, "stopped")

    def test_recorded_swipe_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            adb = MagicMock()
            stream = FakeScreenStream(_make_screen("lobby"))
            runner = MacroRunner(adb, stream, storage)

            macro = Macro(
                name="Swipe Action",
                mode=MACRO_MODE_RECORDED,
                recorded_steps=[
                    RecordedStep(
                        name="Scroll",
                        action="swipe",
                        x=0.5,
                        y=0.8,
                        end_x=0.5,
                        end_y=0.2,
                        duration_ms=250,
                        delay_before=0.0,
                    )
                ],
            )
            runner.start(macro, serial="DEV1", infinite=False, repeat_count=1)
            self._wait_until_done(runner)

            self.assertEqual(runner.get_status().state, "completed")
            adb.swipe.assert_called_once_with("DEV1", 100, 80, 100, 20, 250)

    def test_wait_and_tap_timeout_and_nested_if_else_instant_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            lobby_img = _make_screen("lobby")
            popup_img = _make_screen("popup")
            victory_img = _make_screen("victory")

            adb = MagicMock()
            stream = FakeScreenStream(lobby_img)

            macro = Macro(
                name="Timeout + Nested If",
                mode=MACRO_MODE_SCRIPTED,
                script_steps=[
                    ScriptStep(
                        step_type=STEP_WAIT_AND_TAP,
                        name="Never Appears",
                        tap_x=0.1,
                        tap_y=0.1,
                        timeout=0.08,
                        post_delay=0.0,
                        pending_image=victory_img,
                    ),
                    ScriptStep(
                        step_type=STEP_IF_ELSE,
                        name="Check Lobby Instant",
                        check_timeout=0.0,
                        pending_image=lobby_img,
                        then_steps=[
                            ScriptStep(step_type=STEP_DELAY, name="Pause", delay_seconds=0.02),
                            ScriptStep(
                                step_type=STEP_IF_ELSE,
                                name="Nested Popup",
                                check_timeout=0.0,
                                pending_image=popup_img,
                                then_steps=[
                                    ScriptStep(step_type=STEP_TAP, name="Wrong Tap", tap_x=0.9, tap_y=0.9, post_delay=0.0)
                                ],
                                else_steps=[
                                    ScriptStep(step_type=STEP_TAP, name="Nested Else Tap", tap_x=0.3, tap_y=0.4, post_delay=0.0)
                                ],
                            ),
                        ],
                    ),
                ],
            )
            runner = MacroRunner(adb, stream, storage)
            runner.start(macro, serial="DEV1", infinite=False, repeat_count=1)
            self._wait_until_done(runner)

            self.assertEqual(runner.get_status().state, "completed")
            adb.tap.assert_called_once_with("DEV1", 60, 40)

    def test_missing_reference_image_sets_error_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            adb = MagicMock()
            stream = FakeScreenStream(_make_screen("lobby"))
            runner = MacroRunner(adb, stream, storage)

            macro = Macro(
                name="Broken Script",
                mode=MACRO_MODE_SCRIPTED,
                script_steps=[ScriptStep(step_type=STEP_WAIT_AND_TAP, name="Unassigned")],
            )
            runner.start(macro, serial="DEV1", infinite=False, repeat_count=1)
            self._wait_until_done(runner)

            status = runner.get_status()
            self.assertEqual(status.state, "error")
            self.assertIn("missing a reference screenshot", status.error_message.lower())

    def test_while_loop_repeats_until_condition_turns_false_then_continues(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            lobby_img = _make_screen("lobby")
            victory_img = _make_screen("victory")
            adb = MagicMock()
            stream = FakeScreenStream(lobby_img)

            taps = []

            def fake_tap(serial, x, y):
                taps.append((x, y))
                # After 3 attacks inside the while loop, switch to victory screen so loop exits
                if len(taps) == 3:
                    stream.set_image(victory_img)

            adb.tap.side_effect = fake_tap

            macro = Macro(
                name="While Attack Loop",
                mode=MACRO_MODE_SCRIPTED,
                script_steps=[
                    ScriptStep(
                        step_type=STEP_WHILE,
                        name="While In Battle",
                        check_timeout=0.05,
                        pending_image=lobby_img,
                        body_steps=[
                            ScriptStep(step_type=STEP_TAP, name="Attack", tap_x=0.8, tap_y=0.8, post_delay=0.0)
                        ],
                    ),
                    ScriptStep(step_type=STEP_TAP, name="After Loop", tap_x=0.5, tap_y=0.5, post_delay=0.0),
                ],
            )
            runner = MacroRunner(adb, stream, storage)
            runner.start(macro, serial="DEV1", infinite=False, repeat_count=1)
            self._wait_until_done(runner)

            self.assertEqual(runner.get_status().state, "completed")
            # 3 Attack taps inside while + 1 After Loop tap
            self.assertEqual(taps, [(160, 80), (160, 80), (160, 80), (100, 50)])

    def test_while_loop_skips_when_initially_false_and_respects_max_iterations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            lobby_img = _make_screen("lobby")
            victory_img = _make_screen("victory")
            adb = MagicMock()
            stream = FakeScreenStream(lobby_img)

            macro = Macro(
                name="While Skip & Cap",
                mode=MACRO_MODE_SCRIPTED,
                script_steps=[
                    # Initially false (victory != lobby) -> 0 iterations
                    ScriptStep(
                        step_type=STEP_WHILE,
                        name="Skipped While",
                        check_timeout=0.04,
                        pending_image=victory_img,
                        body_steps=[ScriptStep(step_type=STEP_TAP, name="Never", tap_x=0.1, tap_y=0.1, post_delay=0.0)],
                    ),
                    # Always true, capped at 2 iterations
                    ScriptStep(
                        step_type=STEP_WHILE,
                        name="Capped While",
                        check_timeout=0.04,
                        max_iterations=2,
                        pending_image=lobby_img,
                        body_steps=[ScriptStep(step_type=STEP_TAP, name="Capped Tap", tap_x=0.25, tap_y=0.5, post_delay=0.0)],
                    ),
                ],
            )
            runner = MacroRunner(adb, stream, storage)
            runner.start(macro, serial="DEV1", infinite=False, repeat_count=1)
            self._wait_until_done(runner)

            self.assertEqual(runner.get_status().state, "completed")
            self.assertEqual(adb.tap.call_count, 2)
            self.assertEqual(adb.tap.call_args_list[0].args, ("DEV1", 50, 50))

    def test_if_held_reference_accepts_steady_and_rejects_brief_flash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            lobby_img = _make_screen("lobby")
            victory_img = _make_screen("victory")

            # Case 1: Steady hold -> enters IF branch
            adb1 = MagicMock()
            stream1 = FakeScreenStream(victory_img)
            macro = Macro(
                name="If Victory Held",
                mode=MACRO_MODE_SCRIPTED,
                script_steps=[
                    ScriptStep(
                        step_type=STEP_IF_ELSE,
                        name="Victory Held",
                        hold_duration=0.15,
                        check_timeout=0.2,
                        pending_image=victory_img,
                        then_steps=[ScriptStep(step_type=STEP_TAP, name="Claim", tap_x=0.5, tap_y=0.5, post_delay=0.0)],
                        else_steps=[ScriptStep(step_type=STEP_TAP, name="Fallback", tap_x=0.1, tap_y=0.1, post_delay=0.0)],
                    )
                ],
            )
            runner1 = MacroRunner(adb1, stream1, storage)
            runner1.start(macro, serial="DEV1", infinite=False, repeat_count=1)
            self._wait_until_done(runner1)
            adb1.tap.assert_called_once_with("DEV1", 100, 50)

            # Case 2: Screen flashes victory for 60ms then switches away before 180ms hold completes -> ELSE branch
            adb2 = MagicMock()
            stream2 = FakeScreenStream(victory_img)
            macro_flash = Macro(
                name="Flash Reject",
                mode=MACRO_MODE_SCRIPTED,
                script_steps=[
                    ScriptStep(
                        step_type=STEP_IF_ELSE,
                        name="Victory Held",
                        hold_duration=0.20,
                        check_timeout=0.18,
                        pending_image=victory_img,
                        then_steps=[ScriptStep(step_type=STEP_TAP, name="Claim", tap_x=0.5, tap_y=0.5, post_delay=0.0)],
                        else_steps=[ScriptStep(step_type=STEP_TAP, name="Fallback", tap_x=0.1, tap_y=0.1, post_delay=0.0)],
                    )
                ],
            )
            runner2 = MacroRunner(adb2, stream2, storage)
            runner2.start(macro_flash, serial="DEV1", infinite=False, repeat_count=1)
            time.sleep(0.06)
            stream2.set_image(lobby_img)
            self._wait_until_done(runner2)
            adb2.tap.assert_called_once_with("DEV1", 20, 10)

    def test_if_held_static_mode_detects_frozen_vs_changing_screen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            lobby_img = _make_screen("lobby")
            popup_img = _make_screen("popup")
            victory_img = _make_screen("victory")

            macro = Macro(
                name="Static Screen Detector",
                mode=MACRO_MODE_SCRIPTED,
                script_steps=[
                    ScriptStep(
                        step_type=STEP_IF_ELSE,
                        name="End Screen Static",
                        match_source=MATCH_SOURCE_STATIC,
                        hold_duration=0.15,
                        check_timeout=0.22,
                        threshold=0.90,
                        then_steps=[ScriptStep(step_type=STEP_TAP, name="End Tap", tap_x=0.6, tap_y=0.5, post_delay=0.0)],
                        else_steps=[ScriptStep(step_type=STEP_TAP, name="Still Moving", tap_x=0.2, tap_y=0.2, post_delay=0.0)],
                    )
                ],
            )

            # Case 1: Screen stays completely unchanged -> enters IF
            adb1 = MagicMock()
            stream1 = FakeScreenStream(victory_img)
            runner1 = MacroRunner(adb1, stream1, storage)
            runner1.start(macro, serial="DEV1", infinite=False, repeat_count=1)
            self._wait_until_done(runner1)
            adb1.tap.assert_called_once_with("DEV1", 120, 50)

            # Case 2: Screen keeps alternating every 40ms -> enters ELSE
            adb2 = MagicMock()
            stream2 = FakeScreenStream(lobby_img)
            stop_anim = threading.Event()

            def animate():
                imgs = [lobby_img, popup_img, victory_img]
                idx = 0
                while not stop_anim.is_set():
                    idx = (idx + 1) % len(imgs)
                    stream2.set_image(imgs[idx])
                    time.sleep(0.04)

            anim_t = threading.Thread(target=animate, daemon=True)
            anim_t.start()
            try:
                runner2 = MacroRunner(adb2, stream2, storage)
                runner2.start(macro, serial="DEV1", infinite=False, repeat_count=1)
                self._wait_until_done(runner2)
            finally:
                stop_anim.set()
                anim_t.join(timeout=1.0)
            adb2.tap.assert_called_once_with("DEV1", 40, 20)

    def test_if_ocr_number_and_stop_macro_breaks_infinite_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            adb = MagicMock()
            stream = FakeScreenStream(_make_screen("lobby"))

            # Simulate score rising across loops: 20,000 -> 40,000 -> 52,500 (target >= 50,000!)
            readings = iter(["Score: 20,000", "Score: 40,000", "Score: 52,500"])

            macro = Macro(
                name="Farm Until 50k",
                mode=MACRO_MODE_SCRIPTED,
                script_steps=[
                    ScriptStep(
                        step_type=STEP_IF_OCR,
                        name="Target Score",
                        roi=ROI(0.1, 0.1, 0.6, 0.3),
                        ocr_mode=OCR_MODE_NUMBER,
                        ocr_operator=">=",
                        ocr_target="50000",
                        check_timeout=0.0,
                        then_steps=[
                            ScriptStep(step_type=STEP_STOP_MACRO, name="Target Reached"),
                        ],
                        else_steps=[
                            ScriptStep(step_type=STEP_TAP, name="Play Again", tap_x=0.8, tap_y=0.9, post_delay=0.0),
                        ],
                    ),
                    # Must NOT execute once Stop Macro triggers!
                    ScriptStep(step_type=STEP_TAP, name="Trailing Step", tap_x=0.1, tap_y=0.1, post_delay=0.0),
                ],
            )

            with patch("src.core.runner.read_region_text", side_effect=lambda *_a, **_kw: next(readings)):
                runner = MacroRunner(adb, stream, storage)
                # Run in INFINITE loop -> Stop Macro must cleanly terminate the entire infinite loop!
                runner.start(macro, serial="DEV1", infinite=True)
                self._wait_until_done(runner)

            status = runner.get_status()
            self.assertEqual(status.state, "completed")
            self.assertIn("Target Reached", status.status_message)
            # Loop 1: Play Again + Trailing; Loop 2: Play Again + Trailing; Loop 3: Stop Macro (0 taps)
            self.assertEqual(adb.tap.call_count, 4)

    def test_if_ocr_string_branching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            adb = MagicMock()
            stream = FakeScreenStream(_make_screen("lobby"))

            macro = Macro(
                name="String Check",
                mode=MACRO_MODE_SCRIPTED,
                script_steps=[
                    ScriptStep(
                        step_type=STEP_IF_OCR,
                        name="Check MAX",
                        ocr_mode=OCR_MODE_STRING,
                        ocr_operator="contains",
                        ocr_target="MAX",
                        check_timeout=0.0,
                        then_steps=[ScriptStep(step_type=STEP_TAP, name="Matched Tap", tap_x=0.5, tap_y=0.5, post_delay=0.0)],
                        else_steps=[ScriptStep(step_type=STEP_TAP, name="Else Tap", tap_x=0.2, tap_y=0.2, post_delay=0.0)],
                    )
                ],
            )
            with patch("src.core.runner.read_region_text", return_value="Level max reached"):
                runner = MacroRunner(adb, stream, storage)
                runner.start(macro, serial="DEV1", infinite=False, repeat_count=1)
                self._wait_until_done(runner)

            self.assertEqual(runner.get_status().state, "completed")
            adb.tap.assert_called_once_with("DEV1", 100, 50)


if __name__ == "__main__":
    unittest.main()
