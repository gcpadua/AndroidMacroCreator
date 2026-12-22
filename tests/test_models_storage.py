"""Unit tests for macro models and filesystem storage."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from PIL import Image

from src.core.models import (
    MACRO_MODE_RECORDED,
    MACRO_MODE_SCRIPTED,
    ROI,
    STEP_DELAY,
    STEP_IF_ELSE,
    STEP_TAP,
    STEP_WAIT_AND_TAP,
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


if __name__ == "__main__":
    unittest.main()
