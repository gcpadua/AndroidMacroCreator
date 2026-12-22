"""Unit tests for packaging-safe configuration and user data paths."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from src.config import get_executable_dir, get_user_data_dir, is_packaged


class TestConfigPaths(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
