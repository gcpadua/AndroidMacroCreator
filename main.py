#!/usr/bin/env python3
"""Entry point for Android Macro Creator."""

from __future__ import annotations

import json
from pathlib import Path
import sys


def _check_dependencies(out_path: str = "") -> int:
    """Headless self-check verifying bundled ADB, scrcpy-server, and H.264 decoder (PyAV/FFmpeg)."""
    from src import __version__
    from src.adb.client import AdbClient, AdbError
    from src.adb.scrcpy import (
        detect_scrcpy_server_version,
        find_ffmpeg_executable,
        find_scrcpy_server,
        is_pyav_available,
    )
    from src.config import ensure_bundled_tools_extracted, is_packaged

    extracted = ensure_bundled_tools_extracted()
    adb = AdbClient()
    adb_version = ""
    if adb.is_available():
        try:
            adb_version = adb.get_version()
        except AdbError as exc:
            adb_version = f"ERROR: {exc}"

    scrcpy_server = find_scrcpy_server()
    scrcpy_version = ""
    if scrcpy_server:
        try:
            scrcpy_version = detect_scrcpy_server_version(scrcpy_server)
        except AdbError as exc:
            scrcpy_version = f"ERROR: {exc}"

    pyav_ok = False
    if is_pyav_available():
        try:
            import av  # type: ignore[import-not-found]
            av.CodecContext.create("h264", "r")
            pyav_ok = True
        except Exception:
            pyav_ok = False

    ffmpeg_path = find_ffmpeg_executable()
    decoder = "pyav" if pyav_ok else ("ffmpeg" if ffmpeg_path else "none")

    from PIL import Image, ImageDraw, ImageFont
    from src.core.ocr import get_ocr_backend, parse_ocr_number, read_region_text

    ocr_backend = get_ocr_backend()
    ocr_test_read = ""
    ocr_ok = False
    if ocr_backend != "none":
        try:
            test_img = Image.new("RGB", (240, 80), (18, 22, 36))
            draw = ImageDraw.Draw(test_img)
            font = ImageFont.load_default(size=40)
            draw.text((30, 18), "12345", fill=(255, 255, 255), font=font)
            ocr_test_read = read_region_text(test_img, numeric_hint=True)
            ocr_ok = parse_ocr_number(ocr_test_read) == 12345.0
        except Exception as exc:
            ocr_test_read = f"ERROR: {exc}"
            ocr_ok = False

    report = {
        "version": __version__,
        "packaged": is_packaged(),
        "extracted_bin_dir": str(extracted) if extracted else None,
        "adb_path": adb.adb_path,
        "adb_version": adb_version,
        "scrcpy_server_path": scrcpy_server,
        "scrcpy_server_version": scrcpy_version,
        "h264_decoder": decoder,
        "ffmpeg_path": ffmpeg_path,
        "ocr_backend": ocr_backend,
        "ocr_test_read": ocr_test_read,
        "ocr_ok": ocr_ok,
        "plug_and_play_ready": bool(
            adb.adb_path
            and scrcpy_server
            and scrcpy_version
            and not scrcpy_version.startswith("ERROR:")
            and decoder != "none"
            and ocr_ok
        ),
    }
    payload = json.dumps(report, indent=2)
    if out_path:
        Path(out_path).write_text(payload, encoding="utf-8")
    print(payload)
    return 0 if report["plug_and_play_ready"] else 1


def main() -> None:
    project_root = Path(__file__).resolve().parent
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    if "--check-deps" in sys.argv[1:]:
        out_path = ""
        if "--check-deps-out" in sys.argv[1:]:
            idx = sys.argv.index("--check-deps-out")
            if idx + 1 < len(sys.argv):
                out_path = sys.argv[idx + 1]
        raise SystemExit(_check_dependencies(out_path=out_path))

    from src.ui.app import run_app

    run_app()


if __name__ == "__main__":
    main()
