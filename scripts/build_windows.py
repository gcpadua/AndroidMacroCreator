#!/usr/bin/env python3
"""Build a self-contained plug-and-play Windows .exe (bundles ADB, scrcpy-server, and PyAV H.264)."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def read_app_version() -> str:
    init_file = PROJECT_ROOT / "src" / "__init__.py"
    match = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init_file.read_text(encoding="utf-8"))
    return match.group(1) if match else "1.0.0"


def sanitize_version(raw: str) -> str:
    cleaned = raw.strip().lstrip("v")
    cleaned = re.sub(r"[^0-9A-Za-z._-]+", "-", cleaned)
    return cleaned or read_app_version()


def main() -> None:
    parser = argparse.ArgumentParser(description="Build plug-and-play Windows standalone .exe via PyInstaller.")
    parser.add_argument(
        "--version",
        default=os.environ.get("APP_VERSION", ""),
        help="Version string embedded in output filename (defaults to src/__init__.py).",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Remove build/ and dist/ before building.",
    )
    parser.add_argument(
        "--skip-vendor",
        action="store_true",
        help="Skip downloading ADB and scrcpy-server into vendor/windows/.",
    )
    args = parser.parse_args()

    version = sanitize_version(args.version) if args.version else read_app_version()
    dist_dir = PROJECT_ROOT / "dist"
    build_dir = PROJECT_ROOT / "build" / "windows"

    if args.clean:
        shutil.rmtree(build_dir, ignore_errors=True)
        shutil.rmtree(dist_dir, ignore_errors=True)

    icon_ico = PROJECT_ROOT / "assets" / "icon.ico"
    icon_png = PROJECT_ROOT / "assets" / "icon.png"
    if not icon_ico.is_file() or not icon_png.is_file():
        subprocess.run([sys.executable, str(PROJECT_ROOT / "scripts" / "generate_icons.py")], check=True)

    vendor_dir = PROJECT_ROOT / "vendor" / "windows"
    if not args.skip_vendor:
        subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "scripts" / "fetch_vendor.py"), "--platform", "windows"],
            check=True,
        )

    output_stem = f"AndroidMacroCreator-{version}-windows-x64"
    add_data_sep = ";" if sys.platform == "win32" else ":"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        f"--name={output_stem}",
        f"--distpath={dist_dir}",
        f"--workpath={build_dir}",
        f"--specpath={build_dir}",
        f"--icon={icon_ico}",
        f"--add-data={PROJECT_ROOT / 'assets'}{add_data_sep}assets",
        "--hidden-import=PIL._tkinter_finder",
        "--hidden-import=PIL.ImageTk",
        "--hidden-import=cv2",
        "--hidden-import=shapely",
        "--hidden-import=pyclipper",
        "--hidden-import=yaml",
        "--collect-all=av",
        "--collect-all=rapidocr_onnxruntime",
        "--collect-all=onnxruntime",
        "--collect-submodules=src",
    ]
    if vendor_dir.is_dir():
        cmd.append(f"--add-data={vendor_dir}{add_data_sep}vendor")
    cmd.append(str(PROJECT_ROOT / "main.py"))

    print("Running PyInstaller:", " ".join(cmd))
    subprocess.run(cmd, cwd=PROJECT_ROOT, check=True)

    expected = dist_dir / (f"{output_stem}.exe" if sys.platform == "win32" else output_stem)
    if not expected.is_file():
        raise FileNotFoundError(f"Expected output binary was not created: {expected}")
    size_mb = expected.stat().st_size / (1024.0 * 1024.0)
    print(f"Windows plug-and-play build complete: {expected} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
