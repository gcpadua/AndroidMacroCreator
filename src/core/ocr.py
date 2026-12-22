"""Cross-platform OCR engine for reading numbers and text from a screen region.

Backends (in priority order):
  1. `rapidocr-onnxruntime` (PP-OCRv4 ONNX — bundled in standalone .exe / AppImage releases,
     zero external binaries, high accuracy on stylized game HUD fonts).
  2. `tesseract` CLI via subprocess (automatic fallback when running from source without
     RapidOCR installed; no `pytesseract` package required).
"""

from __future__ import annotations

import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
from typing import Optional, Tuple

import numpy as np
from PIL import Image, ImageOps

from .models import ROI


NUMBER_OPERATORS = (">=", ">", "<=", "<", "==", "!=")
STRING_OPERATORS = ("contains", "equals", "not_contains", "not_equals", "starts_with", "ends_with")

_rapidocr_lock = threading.Lock()
_rapidocr_instance = None
_rapidocr_checked = False
_rapidocr_available = False

_SUFFIX_MULTIPLIERS = {
    "k": 1_000.0,
    "m": 1_000_000.0,
    "b": 1_000_000_000.0,
}

# Matches numeric tokens like "50000", "50,000", "1.250.000", "12.5K", "-42.5"
_NUMBER_TOKEN_RE = re.compile(r"[+-]?\d(?:[\d,.\s]*\d)?(?:\s*[kKmMbB])?")


def _subprocess_kwargs() -> dict:
    kwargs: dict = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return kwargs


def is_rapidocr_available() -> bool:
    """Return True if `rapidocr_onnxruntime` is importable."""
    global _rapidocr_checked, _rapidocr_available
    if _rapidocr_checked:
        return _rapidocr_available
    with _rapidocr_lock:
        if not _rapidocr_checked:
            try:
                import rapidocr_onnxruntime  # type: ignore[import-not-found]
                _rapidocr_available = hasattr(rapidocr_onnxruntime, "RapidOCR")
            except Exception:
                _rapidocr_available = False
            _rapidocr_checked = True
    return _rapidocr_available


def _get_rapidocr():
    global _rapidocr_instance
    if _rapidocr_instance is not None:
        return _rapidocr_instance
    with _rapidocr_lock:
        if _rapidocr_instance is None:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-not-found]
            _rapidocr_instance = RapidOCR()
    return _rapidocr_instance


def find_tesseract_executable(custom_path: str = "") -> Optional[str]:
    """Locate the `tesseract` CLI executable on Linux or Windows."""
    if custom_path:
        p = Path(custom_path).expanduser()
        if p.is_file():
            return str(p)

    which_t = shutil.which("tesseract")
    if which_t:
        return which_t

    candidates = []
    if sys.platform == "win32":
        prog_files = os.environ.get("ProgramFiles", "C:/Program Files")
        prog_x86 = os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates.extend([
            Path(prog_files) / "Tesseract-OCR" / "tesseract.exe",
            Path(prog_x86) / "Tesseract-OCR" / "tesseract.exe",
            Path("C:/Tesseract-OCR/tesseract.exe"),
        ])
        if local_app:
            candidates.append(Path(local_app) / "Programs" / "Tesseract-OCR" / "tesseract.exe")
    else:
        candidates.extend([
            Path("/usr/bin/tesseract"),
            Path("/usr/local/bin/tesseract"),
        ])

    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def get_ocr_backend() -> str:
    """Return active OCR backend name: 'rapidocr', 'tesseract', or 'none'."""
    if is_rapidocr_available():
        return "rapidocr"
    if find_tesseract_executable() is not None:
        return "tesseract"
    return "none"


def _prepare_region(image: Image.Image, roi: Optional[ROI]) -> Image.Image:
    """Crop to ROI (if valid), upscale small text regions, and add clean border padding."""
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    if roi is not None and roi.is_valid():
        crop = rgb.crop(roi.crop_box(rgb.width, rgb.height))
    else:
        crop = rgb

    # Upscale small HUD crops so OCR detects characters cleanly
    w, h = crop.size
    if h < 80 and w > 0 and h > 0:
        scale = min(4.0, max(2.0, 96.0 / float(h)))
        crop = crop.resize((max(4, int(round(w * scale))), max(4, int(round(h * scale)))), Image.Resampling.BICUBIC)

    # Pad border using median edge color so tightly drawn ROIs don't clip character edges
    arr = np.asarray(crop)
    edge_color = tuple(int(c) for c in np.median(arr[0, :, :], axis=0))
    return ImageOps.expand(crop, border=14, fill=edge_color)


def _read_with_rapidocr(crop_rgb: Image.Image) -> str:
    engine = _get_rapidocr()
    # RapidOCR (OpenCV) expects BGR uint8 numpy array
    arr_bgr = np.asarray(crop_rgb, dtype=np.uint8)[:, :, ::-1].copy()
    result, _elapsed = engine(arr_bgr)
    if not result:
        return ""
    # Sort detected boxes top-to-bottom, left-to-right
    def _sort_key(item):
        box = item[0]
        min_x = min(pt[0] for pt in box)
        min_y = min(pt[1] for pt in box)
        return (int(min_y // 16), min_x)

    ordered = sorted(result, key=_sort_key)
    texts = [str(item[1]).strip() for item in ordered if len(item) >= 2 and str(item[1]).strip()]
    return " ".join(texts)


def _read_with_tesseract(crop_rgb: Image.Image, numeric_hint: bool = False) -> str:
    exe = find_tesseract_executable()
    if not exe:
        raise RuntimeError("No OCR backend available (install rapidocr-onnxruntime or tesseract).")

    gray = crop_rgb.convert("L")
    arr = np.asarray(gray, dtype=np.uint8)
    # Invert light-on-dark game HUD text so Tesseract sees dark text on light background
    if float(np.mean(arr)) < 128.0:
        gray = Image.fromarray(255 - arr)
    gray = ImageOps.autocontrast(gray, cutoff=1)

    buf = io.BytesIO()
    gray.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    for psm in ("7", "6"):
        cmd = [exe, "stdin", "stdout", "--psm", psm]
        if numeric_hint:
            cmd.extend(["-c", "tessedit_char_whitelist=0123456789.,+-kKmMbB/%: "])
        try:
            proc = subprocess.run(cmd, input=png_bytes, timeout=6.0, **_subprocess_kwargs())
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f"Tesseract OCR failed: {exc}") from exc
        if proc.returncode == 0:
            text = proc.stdout.decode("utf-8", errors="replace").strip()
            text = re.sub(r"\s+", " ", text)
            if text:
                return text
    return ""


def read_region_text(
    image: Image.Image,
    roi: Optional[ROI] = None,
    numeric_hint: bool = False,
) -> str:
    """Read text from `image` (optionally cropped to `roi`) using RapidOCR or Tesseract."""
    prepared = _prepare_region(image, roi)
    if is_rapidocr_available():
        return _read_with_rapidocr(prepared)
    if find_tesseract_executable() is not None:
        return _read_with_tesseract(prepared, numeric_hint=numeric_hint)
    raise RuntimeError(
        "No OCR backend available. Install 'rapidocr-onnxruntime' or system 'tesseract'."
    )


def _fix_digit_confusions(text: str) -> str:
    """Fix common OCR letter-for-digit mistakes when directly adjacent to digits (e.g. '5O00' -> '5000')."""
    fixed = re.sub(r"(?<=\d)[Oo](?=[\d,.\s]|$)", "0", text)
    fixed = re.sub(r"(^|[\s,.-])[Oo](?=\d)", r"\g<1>0", fixed)
    return fixed


def parse_ocr_number(text: str) -> Optional[float]:
    """Parse the first numeric value from OCR text.

    Handles thousands separators ('50,000', '1.250.000', '50 000'), decimals ('99.5', '12,5'),
    K/M/B suffixes ('12.5K', '2.3M'), and surrounding labels ('Score: 42,500 pts').
    """
    if not text or not text.strip():
        return None

    cleaned = _fix_digit_confusions(text.strip())
    match = _NUMBER_TOKEN_RE.search(cleaned)
    if not match:
        return None

    token = match.group(0).strip()
    multiplier = 1.0
    if token and token[-1].lower() in _SUFFIX_MULTIPLIERS:
        multiplier = _SUFFIX_MULTIPLIERS[token[-1].lower()]
        token = token[:-1].strip()

    # Remove internal whitespace ("50 000" -> "50000")
    token = re.sub(r"\s+", "", token)
    if not token:
        return None

    has_comma = "," in token
    has_dot = "." in token

    if has_comma and has_dot:
        # Whichever separator appears last is the decimal point
        if token.rfind(",") > token.rfind("."):
            token = token.replace(".", "").replace(",", ".")
        else:
            token = token.replace(",", "")
    elif has_comma:
        # Check if commas are standard 3-digit thousands groups (e.g. 12,450 or 1,234,567)
        parts = token.lstrip("+-").split(",")
        if len(parts) >= 2 and all(len(p) == 3 for p in parts[1:]):
            token = token.replace(",", "")
        else:
            token = token.replace(",", ".")
    elif has_dot:
        parts = token.lstrip("+-").split(".")
        if len(parts) >= 3 and all(len(p) == 3 for p in parts[1:]):
            # Multiple 3-digit dot groups -> thousands separator (e.g. "1.250.000")
            token = token.replace(".", "")

    try:
        return float(token) * multiplier
    except ValueError:
        return None


def _fmt_num(val: float) -> str:
    if val == int(val) and abs(val) < 1e15:
        return str(int(val))
    return f"{val:g}"


def evaluate_ocr_condition(
    raw_text: str,
    mode: str,
    operator: str,
    target: str,
    case_sensitive: bool = False,
) -> Tuple[bool, str]:
    """Compare OCR text against a user target in 'number' or 'string' mode.

    Returns `(matched, human_readable_summary)`.
    """
    if mode == "number":
        target_num = parse_ocr_number(target)
        if target_num is None:
            return False, f"invalid target number '{target}'"
        read_num = parse_ocr_number(raw_text)
        if read_num is None:
            preview = raw_text.strip() or "<empty>"
            return False, f"no number in '{preview}'"

        ops = {
            ">=": read_num >= target_num,
            ">": read_num > target_num,
            "<=": read_num <= target_num,
            "<": read_num < target_num,
            "==": abs(read_num - target_num) <= 1e-6,
            "!=": abs(read_num - target_num) > 1e-6,
        }
        matched = ops.get(operator, read_num >= target_num)
        return matched, f"{_fmt_num(read_num)} {operator} {_fmt_num(target_num)}"

    # String comparison mode
    lhs = raw_text.strip()
    rhs = target.strip()
    cmp_lhs = lhs if case_sensitive else lhs.lower()
    cmp_rhs = rhs if case_sensitive else rhs.lower()

    if operator == "equals":
        matched = cmp_lhs == cmp_rhs
    elif operator == "not_equals":
        matched = cmp_lhs != cmp_rhs
    elif operator == "not_contains":
        matched = cmp_rhs not in cmp_lhs
    elif operator == "starts_with":
        matched = cmp_lhs.startswith(cmp_rhs)
    elif operator == "ends_with":
        matched = cmp_lhs.endswith(cmp_rhs)
    else:  # default "contains"
        matched = cmp_rhs in cmp_lhs

    preview = lhs if lhs else "<empty>"
    return matched, f"'{preview}' {operator} '{rhs}'"
