"""Unit tests for macro models and filesystem storage."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from PIL import Image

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
from src.core.storage import MacroStorage


class TestModelsAndStorage(unittest.TestCase):
    def test_roi_ordering_and_crop_box(self) -> None:
        roi = ROI(0.8, 0.9, 0.2, 0.1)
        self.assertAlmostEqual(roi.x1, 0.2)
        self.assertAlmostEqual(roi.x2, 0.8)
        self.assertAlmostEqual(roi.y1, 0.1)
        self.assertAlmostEqual(roi.y2, 0.9)
        self.assertTrue(roi.is_valid())
        self.assertEqual(roi.crop_box(1000, 2000), (200, 200, 800, 1800))

    def test_recorded_macro_roundtrip(self) -> None:
        macro = Macro(
            name="Quick Dungeon Farm",
            mode=MACRO_MODE_RECORDED,
            ref_width=1080,
            ref_height=2400,
            recorded_steps=[
                RecordedStep(x=0.5, y=0.8, delay_before=1.25, name="Start"),
                RecordedStep(x=0.2, y=0.5, end_x=0.8, end_y=0.5, action="swipe", duration_ms=400, delay_before=2.0),
            ],
        )
        restored = Macro.from_dict(macro.to_dict())
        self.assertEqual(restored.name, "Quick Dungeon Farm")
        self.assertEqual(restored.step_count, 2)
        self.assertEqual(restored.recorded_steps[1].action, "swipe")
        self.assertAlmostEqual(restored.recorded_steps[1].end_x or 0.0, 0.8)

    def test_scripted_macro_with_nested_if_else_and_images(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            img_battle = Image.new("RGB", (64, 36), color=(20, 40, 200))
            img_popup = Image.new("RGB", (64, 36), color=(200, 40, 20))

            then_tap = ScriptStep(step_type=STEP_TAP, name="Claim Bonus", tap_x=0.5, tap_y=0.6)
            else_delay = ScriptStep(step_type=STEP_DELAY, name="Short Wait", delay_seconds=0.5)
            cond = ScriptStep(
                step_type=STEP_IF_ELSE,
                name="Check Bonus Chest",
                threshold=0.90,
                roi=ROI(0.3, 0.3, 0.7, 0.7),
                check_timeout=3.0,
                then_steps=[then_tap],
                else_steps=[else_delay],
                pending_image=img_popup,
            )
            start = ScriptStep(
                step_type=STEP_WAIT_AND_TAP,
                name="Start Battle",
                tap_x=0.85,
                tap_y=0.9,
                pending_image=img_battle,
            )
            macro = Macro(
                name="Stage 4-2 Script",
                mode=MACRO_MODE_SCRIPTED,
                script_steps=[start, cond],
            )
            self.assertEqual(macro.step_count, 4)

            storage.save_macro(macro)
            self.assertIsNone(start.pending_image)
            self.assertTrue(start.reference_image.startswith("images/"))

            listed = storage.list_macros()
            self.assertEqual(len(listed), 1)
            loaded = storage.load_macro(macro.id)
            self.assertEqual(loaded.name, "Stage 4-2 Script")
            self.assertEqual(loaded.step_count, 4)
            loaded_cond = loaded.script_steps[1]
            self.assertEqual(loaded_cond.step_type, STEP_IF_ELSE)
            self.assertEqual(len(loaded_cond.then_steps), 1)
            self.assertEqual(len(loaded_cond.else_steps), 1)
            self.assertIsNotNone(loaded_cond.roi)

            loaded_img = storage.load_step_image(loaded.id, loaded_cond)
            self.assertIsNotNone(loaded_img)
            assert loaded_img is not None
            self.assertEqual(loaded_img.getpixel((0, 0)), (200, 40, 20))

            # Removing a step cleans up its orphaned image on next save
            loaded.script_steps.pop(1)
            storage.save_macro(loaded)
            remaining_imgs = list(storage.images_dir(loaded.id).glob("*.png"))
            self.assertEqual(len(remaining_imgs), 1)

            self.assertTrue(storage.delete_macro(loaded.id))
            self.assertEqual(storage.list_macros(), [])

    def test_while_loop_and_hold_step_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            img_wave = Image.new("RGB", (64, 36), color=(15, 180, 90))
            img_btn = Image.new("RGB", (64, 36), color=(220, 140, 20))

            while_step = ScriptStep(
                step_type=STEP_WHILE,
                name="While Battle Active",
                threshold=0.86,
                check_timeout=1.5,
                hold_duration=0.5,
                max_iterations=10,
                pending_image=img_wave,
                body_steps=[
                    ScriptStep(
                        step_type=STEP_WAIT_AND_TAP,
                        name="Use Skill",
                        tap_x=0.7,
                        tap_y=0.8,
                        pending_image=img_btn,
                    )
                ],
            )
            static_if = ScriptStep(
                step_type=STEP_IF_ELSE,
                name="If End Screen Held",
                match_source=MATCH_SOURCE_STATIC,
                hold_duration=2.5,
                check_timeout=4.0,
                then_steps=[ScriptStep(step_type=STEP_TAP, name="Continue", tap_x=0.5, tap_y=0.9)],
            )
            self.assertTrue(while_step.requires_reference_image())
            self.assertFalse(static_if.requires_reference_image())

            macro = Macro(name="While & Hold Test", mode=MACRO_MODE_SCRIPTED, script_steps=[while_step, static_if])
            self.assertEqual(macro.step_count, 4)

            storage.save_macro(macro)
            loaded = storage.load_macro(macro.id)
            self.assertEqual(loaded.step_count, 4)

            w_loaded = loaded.script_steps[0]
            self.assertEqual(w_loaded.step_type, STEP_WHILE)
            self.assertAlmostEqual(w_loaded.hold_duration, 0.5)
            self.assertEqual(w_loaded.max_iterations, 10)
            self.assertEqual(len(w_loaded.body_steps), 1)
            self.assertIsNotNone(storage.load_step_image(loaded.id, w_loaded))
            self.assertIsNotNone(storage.load_step_image(loaded.id, w_loaded.body_steps[0]))

            s_loaded = loaded.script_steps[1]
            self.assertEqual(s_loaded.match_source, MATCH_SOURCE_STATIC)
            self.assertAlmostEqual(s_loaded.hold_duration, 2.5)

    def test_if_ocr_and_stop_macro_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = MacroStorage(Path(tmp))
            ocr_step = ScriptStep(
                step_type=STEP_IF_OCR,
                name="Check Target Score",
                roi=ROI(0.1, 0.05, 0.5, 0.15),
                ocr_mode=OCR_MODE_NUMBER,
                ocr_operator=">=",
                ocr_target="50000",
                check_timeout=1.0,
                then_steps=[ScriptStep(step_type=STEP_STOP_MACRO, name="Goal Reached")],
                else_steps=[ScriptStep(step_type=STEP_TAP, name="Farm Again", tap_x=0.8, tap_y=0.9)],
            )
            self.assertFalse(ocr_step.requires_reference_image())
            self.assertFalse(ocr_step.then_steps[0].requires_reference_image())

            macro = Macro(name="Score Target Farm", mode=MACRO_MODE_SCRIPTED, script_steps=[ocr_step])
            storage.save_macro(macro)
            loaded = storage.load_macro(macro.id)

            step = loaded.script_steps[0]
            self.assertEqual(step.step_type, STEP_IF_OCR)
            self.assertEqual(step.ocr_mode, OCR_MODE_NUMBER)
            self.assertEqual(step.ocr_operator, ">=")
            self.assertEqual(step.ocr_target, "50000")
            self.assertEqual(step.then_steps[0].step_type, STEP_STOP_MACRO)
            self.assertEqual(step.then_steps[0].name, "Goal Reached")


if __name__ == "__main__":
    unittest.main()
