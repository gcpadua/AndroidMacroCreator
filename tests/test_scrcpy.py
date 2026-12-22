"""Unit tests for scrcpy-server protocol helpers, binary packets, and PPM/H.264 decoding."""

from __future__ import annotations

import io
import struct
import unittest
from unittest.mock import MagicMock

from PIL import Image

from src.adb.scrcpy import (
    ACTION_DOWN,
    ACTION_UP,
    CTRL_TYPE_INJECT_KEYCODE,
    CTRL_TYPE_INJECT_TOUCH_EVENT,
    POINTER_ID_GENERIC_FINGER,
    PRESSURE_MAX,
    ScrcpySession,
    build_keycode_packet,
    build_touch_packet,
    detect_scrcpy_server_version,
    find_ffmpeg_executable,
    find_scrcpy_server,
    inspect_h264_packet,
    read_ppm_frame,
    split_annex_b_nals,
)


class TestScrcpyProtocol(unittest.TestCase):
    def test_build_touch_packet_exact_32_byte_wire_format(self) -> None:
        pkt = build_touch_packet(ACTION_DOWN, 200, 400, 432, 960, pressure=PRESSURE_MAX)
        self.assertEqual(len(pkt), 32)
        msg_type, action, ptr_id, x, y, sw, sh, pressure, act_btn, btns = struct.unpack(">BBqiiHHHII", pkt)
        self.assertEqual(msg_type, CTRL_TYPE_INJECT_TOUCH_EVENT)
        self.assertEqual(action, ACTION_DOWN)
        self.assertEqual(ptr_id, POINTER_ID_GENERIC_FINGER)
        self.assertEqual((x, y), (200, 400))
        self.assertEqual((sw, sh), (432, 960))
        self.assertEqual(pressure, 0xFFFF)
        self.assertEqual((act_btn, btns), (0, 0))

    def test_build_touch_packet_clamps_bounds(self) -> None:
        pkt = build_touch_packet(ACTION_UP, 9999, -50, 432, 960, pressure=0)
        _, action, _, x, y, sw, sh, pressure, _, _ = struct.unpack(">BBqiiHHHII", pkt)
        self.assertEqual(action, ACTION_UP)
        self.assertEqual((x, y), (431, 0))
        self.assertEqual((sw, sh), (432, 960))
        self.assertEqual(pressure, 0)

    def test_build_keycode_packet_exact_14_byte_wire_format(self) -> None:
        pkt = build_keycode_packet(ACTION_DOWN, 4)
        self.assertEqual(len(pkt), 14)
        msg_type, action, keycode, repeat, meta = struct.unpack(">BBiii", pkt)
        self.assertEqual((msg_type, action, keycode, repeat, meta), (CTRL_TYPE_INJECT_KEYCODE, 0, 4, 0, 0))

    def test_inspect_h264_packet_config_vs_slice(self) -> None:
        sps = b"\x00\x00\x00\x01\x67\x42\x00\x1f"  # NAL type 7
        pps = b"\x00\x00\x01\x68\xce\x3c\x80"      # NAL type 8 (3-byte start code)
        idr = b"\x00\x00\x00\x01\x65\x88\x84\x21"  # NAL type 5

        self.assertEqual(len(split_annex_b_nals(sps + pps)), 2)

        found_sps, has_slice = inspect_h264_packet(sps + pps)
        self.assertEqual(found_sps, sps)
        self.assertFalse(has_slice)

        found_sps2, has_slice2 = inspect_h264_packet(idr)
        self.assertIsNone(found_sps2)
        self.assertTrue(has_slice2)

        found_sps3, has_slice3 = inspect_h264_packet(sps + pps + idr)
        self.assertEqual(found_sps3, sps)
        self.assertTrue(has_slice3)

    def test_read_ppm_frame_decodes_concatenated_frames(self) -> None:
        f1 = b"P6\n2 2\n255\n" + bytes([255, 0, 0] * 4)
        f2 = b"P6\n# comment\n3 1\n255\n" + bytes([0, 255, 128] * 3)
        buf = io.BytesIO(f1 + f2)

        img1 = read_ppm_frame(buf)
        self.assertIsNotNone(img1)
        assert img1 is not None
        self.assertEqual(img1.size, (2, 2))
        self.assertEqual(img1.getpixel((0, 0)), (255, 0, 0))

        img2 = read_ppm_frame(buf)
        self.assertIsNotNone(img2)
        assert img2 is not None
        self.assertEqual(img2.size, (3, 1))
        self.assertEqual(img2.getpixel((2, 0)), (0, 255, 128))

        self.assertIsNone(read_ppm_frame(buf))

    def test_detect_installed_scrcpy_version_if_present(self) -> None:
        server = find_scrcpy_server()
        if server:
            ver = detect_scrcpy_server_version(server)
            self.assertRegex(ver, r"^[0-9]+\.[0-9]+")

    def test_session_tap_scales_coords_to_video_size(self) -> None:
        sent = []
        fake_sock = MagicMock()
        fake_sock.sendall.side_effect = lambda b: sent.append(b)

        session = ScrcpySession(MagicMock(), "DEV1", "/fake/server", "/fake/ffmpeg", lambda img, ms: None)
        session._running = True
        session._control_sock = fake_sock
        session._video_size = (480, 960)

        # Caller passes coordinates from a 1080x2160 space -> scaled cleanly to 480x960
        session.tap(540, 1080, screen_w=1080, screen_h=2160)
        self.assertEqual(len(sent), 2)
        _, act1, _, x1, y1, sw1, sh1, p1, _, _ = struct.unpack(">BBqiiHHHII", sent[0])
        _, act2, _, x2, y2, sw2, sh2, p2, _, _ = struct.unpack(">BBqiiHHHII", sent[1])
        self.assertEqual((act1, x1, y1, sw1, sh1, p1), (ACTION_DOWN, 240, 480, 480, 960, PRESSURE_MAX))
        self.assertEqual((act2, x2, y2, sw2, sh2, p2), (ACTION_UP, 240, 480, 480, 960, 0))

    def test_input_dispatcher_prefers_scrcpy_over_adb(self) -> None:
        from src.adb.stream import InputDispatcher

        mock_adb = MagicMock()
        mock_stream = MagicMock()
        mock_scrcpy = MagicMock()
        mock_stream.get_active_scrcpy.return_value = mock_scrcpy

        dispatcher = InputDispatcher(mock_adb, screen_stream=mock_stream)
        try:
            dispatcher.send_tap("DEV1", 100, 200, screen_w=480, screen_h=960)
            dispatcher.send_swipe("DEV1", 10, 20, 30, 40, 200, screen_w=480, screen_h=960)
            dispatcher.send_keyevent("DEV1", 4)
            dispatcher._queue.join()
        finally:
            dispatcher.stop()

        mock_scrcpy.tap.assert_called_once_with(100, 200, screen_w=480, screen_h=960)
        mock_scrcpy.swipe.assert_called_once_with(10, 20, 30, 40, duration_ms=200, screen_w=480, screen_h=960)
        mock_scrcpy.keyevent.assert_called_once_with(4)
        mock_adb.tap.assert_not_called()
        mock_adb.swipe.assert_not_called()
        mock_adb.keyevent.assert_not_called()

    def test_input_dispatcher_falls_back_to_adb_when_no_scrcpy(self) -> None:
        from src.adb.stream import InputDispatcher

        mock_adb = MagicMock()
        mock_stream = MagicMock()
        mock_stream.get_active_scrcpy.return_value = None

        dispatcher = InputDispatcher(mock_adb, screen_stream=mock_stream)
        try:
            dispatcher.send_tap("DEV1", 123, 456)
            dispatcher._queue.join()
        finally:
            dispatcher.stop()

        mock_adb.tap.assert_called_once_with("DEV1", 123, 456)


if __name__ == "__main__":
    unittest.main()
