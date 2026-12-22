"""Fast NumPy-based screen similarity engine with optional ROI support."""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Dict, Optional, Tuple

import numpy as np
from PIL import Image

from .models import ROI


MAX_COMPARE_DIM = 240
SSIM_C1 = 0.01 ** 2
SSIM_C2 = 0.03 ** 2


def _compute_target_size(width: int, height: int, max_dim: int = MAX_COMPARE_DIM) -> Tuple[int, int]:
    if width <= 0 or height <= 0:
        return (1, 1)
    longest = max(width, height)
    if longest <= max_dim:
        return (max(2, width), max(2, height))
    scale = max_dim / float(longest)
    return (max(2, int(round(width * scale))), max(2, int(round(height * scale))))


def _to_rgb_array(image: Image.Image, target_size: Tuple[int, int]) -> np.ndarray:
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    if rgb.size != target_size:
        rgb = rgb.resize(target_size, Image.Resampling.BILINEAR)
    return np.asarray(rgb, dtype=np.float32) * (1.0 / 255.0)


def _block_ssim(a: np.ndarray, b: np.ndarray) -> float:
    """Compute grid-block multi-channel SSIM in pure NumPy."""
    h, w, _ = a.shape
    gh = min(8, max(1, h // 8))
    gw = min(8, max(1, w // 8))

    bh = h // gh
    bw = w // gw
    if bh < 1 or bw < 1:
        gh, gw = 1, 1
        bh, bw = h, w

    a_crop = a[: gh * bh, : gw * bw, :].reshape(gh, bh, gw, bw, 3)
    b_crop = b[: gh * bh, : gw * bw, :].reshape(gh, bh, gw, bw, 3)

    mu_a = np.mean(a_crop, axis=(1, 3))
    mu_b = np.mean(b_crop, axis=(1, 3))

    da = a_crop - mu_a[:, None, :, None, :]
    db = b_crop - mu_b[:, None, :, None, :]

    var_a = np.mean(da * da, axis=(1, 3))
    var_b = np.mean(db * db, axis=(1, 3))
    cov_ab = np.mean(da * db, axis=(1, 3))

    numerator = (2.0 * mu_a * mu_b + SSIM_C1) * (2.0 * cov_ab + SSIM_C2)
    denominator = (mu_a * mu_a + mu_b * mu_b + SSIM_C1) * (var_a + var_b + SSIM_C2)
    ssim_map = numerator / denominator
    return float(np.clip(np.mean(ssim_map), 0.0, 1.0))


def compare_images(
    live_image: Image.Image,
    reference_image: Image.Image,
    roi: Optional[ROI] = None,
) -> float:
    """Return visual similarity between `live_image` and `reference_image` in [0.0, 1.0].

    Uses a combined metric of normalized color accuracy (1 - MAD) and block-wise
    structural similarity (SSIM), so dark screens with different UI layouts are
    reliably distinguished while minor game animations/compression noise still match.
    """
    lw, lh = live_image.size
    rw, rh = reference_image.size
    if lw < 2 or lh < 2 or rw < 2 or rh < 2:
        return 0.0

    # Reject mismatched screen orientation (e.g., portrait vs landscape)
    live_aspect = lw / float(lh)
    ref_aspect = rw / float(rh)
    if (lw > lh) != (rw > rh) and abs(live_aspect - ref_aspect) > 0.35:
        return 0.0

    if roi is not None and roi.is_valid():
        live_region = live_image.crop(roi.crop_box(lw, lh))
        ref_region = reference_image.crop(roi.crop_box(rw, rh))
    else:
        live_region = live_image
        ref_region = reference_image

    target_size = _compute_target_size(ref_region.width, ref_region.height)
    arr_live = _to_rgb_array(live_region, target_size)
    arr_ref = _to_rgb_array(ref_region, target_size)

    pixel_sim = float(np.clip(1.0 - np.mean(np.abs(arr_live - arr_ref)), 0.0, 1.0))
    ssim_score = _block_ssim(arr_live, arr_ref)

    return float(np.clip(0.35 * pixel_sim + 0.65 * ssim_score, 0.0, 1.0))


def is_screen_match(
    live_image: Image.Image,
    reference_image: Image.Image,
    threshold: float = 0.88,
    roi: Optional[ROI] = None,
) -> Tuple[bool, float]:
    """Compare images and return `(matched, similarity_score)`."""
    score = compare_images(live_image, reference_image, roi=roi)
    return (score >= threshold, score)


class ReferenceImageCache:
    """Thread-safe disk image cache for fast repeated screen matching during execution."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cache: Dict[Path, Image.Image] = {}

    def get(self, path: Path) -> Optional[Image.Image]:
        resolved = path.resolve()
        with self._lock:
            cached = self._cache.get(resolved)
        if cached is not None:
            return cached
        if not resolved.is_file():
            return None
        try:
            with Image.open(resolved) as img:
                loaded = img.convert("RGB")
        except OSError:
            return None
        with self._lock:
            self._cache[resolved] = loaded
        return loaded

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()
