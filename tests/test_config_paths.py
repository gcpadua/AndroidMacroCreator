"""Unit tests for packaging-safe configuration and user data paths."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import src.config as cfg
from src.config import ensure_bundled_tools_extracted, get_executable_dir, get_user_data_dir, is_packaged


class TestConfigPaths(unittest.TestCase):
    def setUp(self) -> None:
        cfg._extracted_dir_cache = None

    def tearDown(self) -> None:
        cfg._extracted_dir_cache = None

    def test_source_mode_uses_project_root(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("APPIMAGE", None)
            self.assertFalse(is_packaged())
            expected_root = Path(__file__).resolve().parent.parent
            self.assertEqual(get_user_data_dir(), expected_root)

    def test_appimage_mode_uses_xdg_data_dir_not_readonly_bundle(self) -> None:
        with patch.object(sys, "platform", "linux"), \
             patch.dict(
                 os.environ,
                 {
                     "APPIMAGE": "/opt/apps/AndroidMacroCreator.AppImage",
                     "XDG_DATA_HOME": "/tmp/test_xdg_data",
                 },
                 clear=False,
             ):
            self.assertTrue(is_packaged())
            self.assertEqual(get_executable_dir(), Path("/opt/apps").resolve())
            self.assertEqual(get_user_data_dir(), Path("/tmp/test_xdg_data/AndroidMacroCreator").resolve())

    def test_windows_frozen_mode_uses_appdata(self) -> None:
        with patch.object(sys, "frozen", True, create=True), \
             patch.object(sys, "platform", "win32"), \
             patch.dict(os.environ, {"APPDATA": "/tmp/win_appdata"}, clear=False):
            os.environ.pop("APPIMAGE", None)
            self.assertTrue(is_packaged())
            self.assertEqual(get_user_data_dir(), Path("/tmp/win_appdata/AndroidMacroCreator").resolve())

    def test_ensure_bundled_tools_extracted_copies_vendor_to_writable_bin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_meipass = tmp_path / "meipass"
            fake_vendor = fake_meipass / "vendor"
            fake_vendor.mkdir(parents=True)
            (fake_vendor / "adb").write_bytes(b"fake-adb-binary")
            (fake_vendor / "scrcpy-server").write_bytes(b"fake-scrcpy-jar")

            fake_xdg = tmp_path / "xdg"
            with patch.object(sys, "frozen", True, create=True), \
                 patch.object(sys, "_MEIPASS", str(fake_meipass), create=True), \
                 patch.object(sys, "platform", "linux"), \
                 patch.dict(os.environ, {"XDG_DATA_HOME": str(fake_xdg)}, clear=False):
                os.environ.pop("APPIMAGE", None)
                extracted = ensure_bundled_tools_extracted()
                self.assertIsNotNone(extracted)
                assert extracted is not None
                self.assertEqual(extracted, (fake_xdg / "AndroidMacroCreator" / "bin").resolve())
                self.assertEqual((extracted / "adb").read_bytes(), b"fake-adb-binary")
                self.assertEqual((extracted / "scrcpy-server").read_bytes(), b"fake-scrcpy-jar")


if __name__ == "__main__":
    unittest.main()
