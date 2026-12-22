"""Unit tests for ADB client and screen stream."""

from __future__ import annotations

import io
import struct
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

from src.adb.client import (
    AdbClient,
    AdbError,
    AdbNotFoundError,
    DeviceInfo,
    parse_adb_devices_output,
    parse_png_screencap,
    parse_raw_screencap,
)
from src.adb.stream import ScreenStream


class TestAdbParsing(unittest.TestCase):
    def test_parse_adb_devices_output_mixed_states(self) -> None:
        output = (
            "* daemon not running; starting now at tcp:5037\n"
            "* daemon started successfully\n"
            "List of devices attached\n"
            "R5CR123456A            device usb:1-2 product:p3s model:SM_G998B device:p3s transport_id:1\n"
            "emulator-5554          unauthorized transport_id:2\n"
            "192.168.1.50:5555      offline transport_id:3\n"
            "\n"
        )
        devices = parse_adb_devices_output(output)
        self.assertEqual(len(devices), 3)

        self.assertEqual(devices[0].serial, "R5CR123456A")
        self.assertTrue(devices[0].is_authorized)
        self.assertEqual(devices[0].model, "SM_G998B")
        self.assertEqual(devices[0].display_name, "SM G998B (R5CR123456A)")

        self.assertEqual(devices[1].serial, "emulator-5554")
        self.assertTrue(devices[1].is_unauthorized)
        self.assertEqual(devices[1].display_name, "emulator-5554")

        self.assertEqual(devices[2].serial, "192.168.1.50:5555")
        self.assertTrue(devices[2].is_offline)

    def test_parse_raw_screencap_16byte_header(self) -> None:
        w, h = 4, 3
        header = struct.pack("<IIII", w, h, 1, 0)  # RGBA_8888, Android 8+
        pixels = bytes([255, 10, 20, 255] * (w * h))
        img = parse_raw_screencap(header + pixels)
        self.assertEqual(img.size, (w, h))
        self.assertEqual(img.mode, "RGB")
        self.assertEqual(img.getpixel((0, 0)), (255, 10, 20))

    def test_parse_raw_screencap_12byte_header(self) -> None:
        w, h = 3, 2
        header = struct.pack("<III", w, h, 1)  # Android < 8
        pixels = bytes([10, 200, 30, 255] * (w * h))
        img = parse_raw_screencap(header + pixels)
        self.assertEqual(img.size, (w, h))
        self.assertEqual(img.getpixel((2, 1)), (10, 200, 30))

    def test_parse_raw_screencap_invalid_raises(self) -> None:
        with self.assertRaises(AdbError):
            parse_raw_screencap(b"too short")
        bad_header = struct.pack("<IIII", 10, 10, 1, 0)
        with self.assertRaises(AdbError):
            parse_raw_screencap(bad_header + b"\x00" * 10)

    def test_parse_png_screencap_with_leading_noise(self) -> None:
        src = Image.new("RGB", (8, 6), color=(12, 34, 56))
        buf = io.BytesIO()
        src.save(buf, format="PNG")
        noisy = b"WARNING: something\n" + buf.getvalue()
        img = parse_png_screencap(noisy)
        self.assertEqual(img.size, (8, 6))
        self.assertEqual(img.getpixel((0, 0)), (12, 34, 56))


class TestAdbClient(unittest.TestCase):
    @patch("src.adb.client.find_adb_executable", return_value="/usr/bin/adb")
    @patch("src.adb.client.subprocess.run")
    def test_tap_and_swipe_commands(self, mock_run: MagicMock, _mock_find: MagicMock) -> None:
        mock_run.return_value = MagicMock(returncode=0, stdout=b"", stderr=b"")
        client = AdbClient()
        client.tap("ABC123", 540, 1200)
        called_cmd = mock_run.call_args_list[0].args[0]
        self.assertEqual(called_cmd, ["/usr/bin/adb", "-s", "ABC123", "shell", "input", "tap", "540", "1200"])

        client.swipe("ABC123", 100, 200, 300, 400, 250)
        called_cmd = mock_run.call_args_list[1].args[0]
        self.assertEqual(
            called_cmd,
            ["/usr/bin/adb", "-s", "ABC123", "shell", "input", "swipe", "100", "200", "300", "400", "250"],
        )

    @patch("src.adb.client.find_adb_executable", return_value="/usr/bin/adb")
    @patch("src.adb.client.subprocess.run")
    def test_capture_screen_auto_falls_back_to_png(self, mock_run: MagicMock, _mock_find: MagicMock) -> None:
        src = Image.new("RGB", (10, 10), color=(99, 88, 77))
        buf = io.BytesIO()
        src.save(buf, format="PNG")
        png_bytes = buf.getvalue()

        # First call (raw) returns invalid bytes, second call (png) succeeds
        mock_run.side_effect = [
            MagicMock(returncode=0, stdout=b"not-raw-data", stderr=b""),
            MagicMock(returncode=0, stdout=png_bytes, stderr=b""),
            MagicMock(returncode=0, stdout=png_bytes, stderr=b""),
        ]
        client = AdbClient()
        img1 = client.capture_screen("DEV1", mode="auto")
        self.assertEqual(img1.size, (10, 10))
        self.assertEqual(img1.getpixel((0, 0)), (99, 88, 77))

        # Second capture should use cached PNG directly without retrying raw
        img2 = client.capture_screen("DEV1", mode="auto")
        self.assertEqual(img2.size, (10, 10))
        self.assertEqual(mock_run.call_count, 3)

    @patch("src.adb.client.find_adb_executable", return_value=None)
    def test_missing_adb_raises_not_found(self, _mock_find: MagicMock) -> None:
        client = AdbClient()
        self.assertFalse(client.is_available())
        with self.assertRaises(AdbNotFoundError):
            client.list_devices()


class TestScreenStream(unittest.TestCase):
    def test_stream_captures_and_waits_for_new_frame(self) -> None:
        mock_adb = MagicMock()
        mock_adb.capture_screen.side_effect = lambda serial, mode="auto": Image.new("RGB", (16, 9), (1, 2, 3))

        stream = ScreenStream(mock_adb, interval_ms=50, capture_mode="png")
        stream.set_device("SERIAL1")
        stream.start()
        try:
            frame1 = stream.wait_for_new_frame(0, timeout=2.0)
            self.assertIsNotNone(frame1)
            assert frame1 is not None
            self.assertEqual((frame1.width, frame1.height), (16, 9))

            frame2 = stream.wait_for_new_frame(frame1.frame_id, timeout=2.0)
            self.assertIsNotNone(frame2)
            assert frame2 is not None
            self.assertGreater(frame2.frame_id, frame1.frame_id)
        finally:
            stream.stop()


if __name__ == "__main__":
    unittest.main()
