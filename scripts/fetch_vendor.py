#!/usr/bin/env python3
"""Download official runtime dependencies (`adb` + `scrcpy-server`) for plug-and-play builds.

Fetches pinned official Genymobile/scrcpy release bundles (which include both `scrcpy-server`
and `adb` + Windows USB DLLs) with automatic fallback to Google's Android Platform Tools.
"""

from __future__ import annotations

import argparse
import io
from pathlib import Path
import shutil
import stat
import sys
import tarfile
import urllib.request
import zipfile


PROJECT_ROOT = Path(__file__).resolve().parent.parent

SCRCPY_VERSION = "v5.2"
SCRCPY_WIN64_URL = f"https://github.com/Genymobile/scrcpy/releases/download/{SCRCPY_VERSION}/scrcpy-win64-{SCRCPY_VERSION}.zip"
SCRCPY_LINUX_URL = f"https://github.com/Genymobile/scrcpy/releases/download/{SCRCPY_VERSION}/scrcpy-linux-x86_64-{SCRCPY_VERSION}.tar.gz"

PLATFORM_TOOLS_WIN_URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
PLATFORM_TOOLS_LINUX_URL = "https://dl.google.com/android/repository/platform-tools-latest-linux.zip"

WINDOWS_REQUIRED = ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll", "scrcpy-server")
LINUX_REQUIRED = ("adb", "scrcpy-server")


def _download_bytes(url: str) -> bytes:
    print(f"==> Downloading {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "AndroidMacroCreator-Builder/1.1"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


def _extract_from_zip(data: bytes, target_names: tuple[str, ...], dest_dir: Path) -> None:
    wanted = {name.lower(): name for name in target_names}
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            base = Path(info.filename).name
            canonical = wanted.get(base.lower())
            if canonical and not (dest_dir / canonical).is_file():
                out_path = dest_dir / canonical
                with zf.open(info) as src, out_path.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                print(f"    Extracted {canonical} ({out_path.stat().st_size // 1024} KB)")


def _extract_from_tar_gz(data: bytes, target_names: tuple[str, ...], dest_dir: Path) -> None:
    wanted = {name.lower(): name for name in target_names}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            base = Path(member.name).name
            canonical = wanted.get(base.lower())
            if canonical and not (dest_dir / canonical).is_file():
                out_path = dest_dir / canonical
                src = tf.extractfile(member)
                if src is not None:
                    with src, out_path.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
                    print(f"    Extracted {canonical} ({out_path.stat().st_size // 1024} KB)")


def fetch_vendor(platform_name: str, force: bool = False) -> Path:
    dest_dir = PROJECT_ROOT / "vendor" / platform_name
    required = WINDOWS_REQUIRED if platform_name == "windows" else LINUX_REQUIRED

    if not force and all((dest_dir / name).is_file() for name in required):
        print(f"==> Vendor dependencies already cached in {dest_dir}")
        return dest_dir

    if force and dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    if platform_name == "windows":
        scrcpy_bytes = _download_bytes(SCRCPY_WIN64_URL)
        _extract_from_zip(scrcpy_bytes, required, dest_dir)
        missing = [n for n in required if not (dest_dir / n).is_file()]
        if missing:
            pt_bytes = _download_bytes(PLATFORM_TOOLS_WIN_URL)
            _extract_from_zip(pt_bytes, tuple(missing), dest_dir)
    else:
        scrcpy_bytes = _download_bytes(SCRCPY_LINUX_URL)
        _extract_from_tar_gz(scrcpy_bytes, required, dest_dir)
        missing = [n for n in required if not (dest_dir / n).is_file()]
        if missing:
            pt_bytes = _download_bytes(PLATFORM_TOOLS_LINUX_URL)
            _extract_from_zip(pt_bytes, tuple(missing), dest_dir)

        adb_bin = dest_dir / "adb"
        if adb_bin.is_file():
            adb_bin.chmod(adb_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    still_missing = [n for n in required if not (dest_dir / n).is_file()]
    if still_missing:
        raise RuntimeError(f"Failed to fetch required {platform_name} binaries: {', '.join(still_missing)}")

    print(f"==> Vendor bundle ready in {dest_dir}")
    return dest_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch official ADB & scrcpy-server binaries for bundling.")
    parser.add_argument(
        "--platform",
        choices=["windows", "linux"],
        default="windows" if sys.platform == "win32" else "linux",
        help="Target OS platform.",
    )
    parser.add_argument("--force", action="store_true", help="Re-download even if cached.")
    args = parser.parse_args()
    fetch_vendor(args.platform, force=args.force)


if __name__ == "__main__":
    main()
