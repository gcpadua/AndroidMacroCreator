"""Unit tests for OCR number/string parsing, condition evaluation, and local OCR reading."""

from __future__ import annotations

import unittest

from PIL import Image, ImageDraw, ImageFont

from src.core.models import ROI
from src.core.ocr import (
    evaluate_ocr_condition,
    get_ocr_backend,
    parse_ocr_number,
    read_region_text,
)


class TestOcrParsingAndComparison(unittest.TestCase):
    def test_parse_ocr_number_formats(self) -> None:
        self.assertEqual(parse_ocr_number("50000"), 50000.0)
        self.assertEqual(parse_ocr_number("50,000"), 50000.0)
        self.assertEqual(parse_ocr_number("1,250,000"), 1250000.0)
        self.assertEqual(parse_ocr_number("1.250.000"), 1250000.0)
        self.assertEqual(parse_ocr_number("50 000"), 50000.0)
        self.assertEqual(parse_ocr_number("Score: 42,500 pts"), 42500.0)
        self.assertEqual(parse_ocr_number("12.5K"), 12500.0)
        self.assertEqual(parse_ocr_number("2.5M"), 2500000.0)
        self.assertEqual(parse_ocr_number("99.5"), 99.5)
        self.assertEqual(parse_ocr_number("12,5"), 12.5)
        self.assertEqual(parse_ocr_number("1,234.56"), 1234.56)
        self.assertEqual(parse_ocr_number("1.234,56"), 1234.56)
        self.assertEqual(parse_ocr_number("5O00"), 5000.0)
        self.assertEqual(parse_ocr_number("-15"), -15.0)
        self.assertIsNone(parse_ocr_number("No digits here"))
        self.assertIsNone(parse_ocr_number(""))

    def test_evaluate_ocr_number_operators(self) -> None:
        ok, detail = evaluate_ocr_condition("Score: 52,400", "number", ">=", "50000")
        self.assertTrue(ok)
        self.assertIn("52400", detail)

        ok2, _ = evaluate_ocr_condition("49,999", "number", ">=", "50000")
        self.assertFalse(ok2)

        self.assertTrue(evaluate_ocr_condition("100", "number", "==", "100")[0])
        self.assertTrue(evaluate_ocr_condition("99", "number", "<", "100")[0])
        self.assertTrue(evaluate_ocr_condition("101", "number", "!=", "100")[0])
        self.assertFalse(evaluate_ocr_condition("Loading...", "number", ">=", "100")[0])

    def test_evaluate_ocr_string_operators(self) -> None:
        self.assertTrue(evaluate_ocr_condition("STAGE CLEAR!", "string", "contains", "clear")[0])
        self.assertFalse(evaluate_ocr_condition("STAGE CLEAR!", "string", "contains", "clear", case_sensitive=True)[0])
        self.assertTrue(evaluate_ocr_condition("MAX", "string", "equals", "max")[0])
        self.assertTrue(evaluate_ocr_condition("Battle", "string", "not_contains", "Victory")[0])
        self.assertTrue(evaluate_ocr_condition("Rank S+", "string", "starts_with", "rank")[0])
        self.assertTrue(evaluate_ocr_condition("Rank S+", "string", "ends_with", "s+")[0])

    def test_live_ocr_reads_roi_if_backend_installed(self) -> None:
        backend = get_ocr_backend()
        if backend == "none":
            self.skipTest("No OCR backend installed in test environment")

        img = Image.new("RGB", (400, 200), (18, 22, 36))
        draw = ImageDraw.Draw(img)
        font = ImageFont.load_default(size=36)
        draw.text((130, 75), "54321", fill=(255, 255, 255), font=font)

        roi = ROI(0.25, 0.25, 0.85, 0.70)
        text = read_region_text(img, roi=roi, numeric_hint=True)
        parsed = parse_ocr_number(text)
        self.assertEqual(parsed, 54321.0, f"backend={backend}, raw={text!r}")


if __name__ == "__main__":
    unittest.main()
