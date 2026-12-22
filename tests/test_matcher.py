"""Unit tests for the NumPy screen similarity matcher."""

from __future__ import annotations

import unittest

from PIL import Image, ImageDraw

from src.core.matcher import compare_images, is_screen_match
from src.core.models import ROI


def _make_game_screen(button_color=(240, 180, 30), show_popup=False, landscape=True) -> Image.Image:
    size = (320, 180) if landscape else (180, 320)
    img = Image.new("RGB", size, color=(22, 26, 38))
    draw = ImageDraw.Draw(img)
    # Background UI header & character area
    draw.rectangle([10, 10, size[0] - 10, 36], fill=(45, 55, 80))
    draw.ellipse([40, 60, 110, 130], fill=(70, 140, 210))
    # Primary action button at bottom-right
    draw.rectangle([size[0] - 95, size[1] - 48, size[0] - 15, size[1] - 12], fill=button_color)
    if show_popup:
        # Bright popup modal in the center
        cx, cy = size[0] // 2, size[1] // 2
        draw.rectangle([cx - 60, cy - 35, cx + 60, cy + 35], fill=(235, 230, 215), outline=(220, 60, 60), width=3)
        draw.rectangle([cx - 30, cy + 5, cx + 30, cy + 25], fill=(50, 190, 80))
    return img


class TestScreenMatcher(unittest.TestCase):
    def test_identical_images_score_one(self) -> None:
        img = _make_game_screen()
        score = compare_images(img, img.copy())
        self.assertGreater(score, 0.999)

    def test_slight_noise_still_matches(self) -> None:
        ref = _make_game_screen()
        live = ref.copy()
        draw = ImageDraw.Draw(live)
        # Tiny particle/clock change in corner
        draw.rectangle([14, 14, 28, 28], fill=(120, 130, 150))
        matched, score = is_screen_match(live, ref, threshold=0.88)
        self.assertTrue(matched, f"Expected match, got {score:.4f}")

    def test_different_screen_rejected(self) -> None:
        ref = _make_game_screen(show_popup=False)
        other = Image.new("RGB", (320, 180), color=(20, 24, 34))
        draw = ImageDraw.Draw(other)
        draw.rectangle([20, 40, 300, 150], fill=(170, 60, 60))
        matched, score = is_screen_match(other, ref, threshold=0.85)
        self.assertFalse(matched, f"Expected rejection, got {score:.4f}")

    def test_roi_detects_optional_popup_reliably(self) -> None:
        no_popup = _make_game_screen(show_popup=False)
        with_popup = _make_game_screen(show_popup=True)
        popup_roi = ROI(0.3, 0.25, 0.7, 0.75)

        score_match = compare_images(with_popup, with_popup.copy(), roi=popup_roi)
        score_absent = compare_images(no_popup, with_popup, roi=popup_roi)

        self.assertGreater(score_match, 0.99)
        self.assertLess(score_absent, 0.55)

    def test_orientation_mismatch_returns_zero(self) -> None:
        landscape = _make_game_screen(landscape=True)
        portrait = _make_game_screen(landscape=False)
        self.assertEqual(compare_images(landscape, portrait), 0.0)


if __name__ == "__main__":
    unittest.main()
