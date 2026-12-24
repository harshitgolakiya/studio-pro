"""Anonymisation filters: strong Gaussian blur or pixelation over an expanded box.

Strength scales with the size of the face so a 2000px face and a 60px face
end up equally unrecognisable at the same intensity setting. The region is
expanded by ``expand_ratio`` on every side (default 35%) so hair line, ears
and chin are covered, not just the tight detector box.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import cv2
import numpy as np

BlurMode = str  # "gaussian" | "pixelate"


BlurShape = str  # "oval" | "rect"


@dataclass
class BlurSettings:
    mode: BlurMode = "gaussian"
    intensity: int = 70  # 1..100
    expand_ratio: float = 0.35  # fraction of box size added to each side
    shape: BlurShape = "oval"  # soft oval reads as a deliberate privacy mask, not a patch

    def clamp(self) -> "BlurSettings":
        self.mode = self.mode if self.mode in ("gaussian", "pixelate") else "gaussian"
        self.shape = self.shape if self.shape in ("oval", "rect") else "oval"
        self.intensity = int(min(100, max(1, self.intensity)))
        self.expand_ratio = float(min(2.0, max(0.0, self.expand_ratio)))
        return self

    def to_dict(self) -> dict:
        return {"mode": self.mode, "intensity": self.intensity, "expand_ratio": self.expand_ratio, "shape": self.shape}

    @classmethod
    def from_dict(cls, data: dict | None) -> "BlurSettings":
        data = data or {}
        return cls(
            mode=str(data.get("mode", "gaussian")),
            intensity=int(data.get("intensity", 70)),
            expand_ratio=float(data.get("expand_ratio", 0.35)),
            shape=str(data.get("shape", "oval")),
        ).clamp()


def expand_box(
    x: float, y: float, w: float, h: float, expand_ratio: float, img_w: int, img_h: int
) -> tuple[int, int, int, int]:
    """Grow a box by expand_ratio per side and clip to the image. Returns x0,y0,x1,y1."""
    dx = w * expand_ratio
    dy = h * expand_ratio
    x0 = int(np.floor(max(0.0, x - dx)))
    y0 = int(np.floor(max(0.0, y - dy)))
    x1 = int(np.ceil(min(float(img_w), x + w + dx)))
    y1 = int(np.ceil(min(float(img_h), y + h + dy)))
    if x1 <= x0:
        x1 = min(img_w, x0 + 1)
    if y1 <= y0:
        y1 = min(img_h, y0 + 1)
    return x0, y0, x1, y1


def _gaussian(region: np.ndarray, intensity: int) -> np.ndarray:
    h, w = region.shape[:2]
    base = min(h, w)
    # sigma from ~5% of the face at intensity 1 to ~22% at 100. At the default
    # (70) eyes, nose and mouth are gone but skin and hair still read as a
    # soft gradient instead of a flat grey block.
    sigma = max(2.5, base * (0.05 + 0.17 * (intensity / 100.0)))
    target = 160
    if base > target * 2:
        # Blur at a reduced size for speed on large faces, then upscale.
        f = target / base
        small = cv2.resize(region, (max(1, int(w * f)), max(1, int(h * f))), interpolation=cv2.INTER_AREA)
        small = cv2.GaussianBlur(small, (0, 0), sigmaX=max(1.5, sigma * f), sigmaY=max(1.5, sigma * f), borderType=cv2.BORDER_REPLICATE)
        return cv2.resize(small, (w, h), interpolation=cv2.INTER_CUBIC)
    return cv2.GaussianBlur(region, (0, 0), sigmaX=sigma, sigmaY=sigma, borderType=cv2.BORDER_REPLICATE)


def _pixelate(region: np.ndarray, intensity: int) -> np.ndarray:
    h, w = region.shape[:2]
    base = min(h, w)
    # Block count: ~16 blocks across at intensity 1 down to ~4 at intensity 100.
    blocks = max(3, int(round(16 - 12 * (intensity / 100.0))))
    block = max(2, base // blocks)
    small_w = max(1, w // block)
    small_h = max(1, h // block)
    small = cv2.resize(region, (small_w, small_h), interpolation=cv2.INTER_AREA)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)


def apply_blur_region(region: np.ndarray, settings: BlurSettings) -> np.ndarray:
    if region.size == 0:
        return region
    if settings.mode == "pixelate":
        return _pixelate(region, settings.intensity)
    return _gaussian(region, settings.intensity)


def _shape_mask(x: float, y: float, w: float, h: float, settings: BlurSettings,
                x0: int, y0: int, x1: int, y1: int) -> np.ndarray | None:
    """Float mask (y1-y0, x1-x0) in [0,1]: 1 = fully anonymised, soft edge.

    Returns None for a plain hard rectangle.
    """
    if settings.shape != "oval":
        return None
    ew, eh = w * (1 + 2 * settings.expand_ratio), h * (1 + 2 * settings.expand_ratio)
    cx, cy = x + w / 2, y + h / 2
    ys = np.arange(y0, y1, dtype=np.float32) + 0.5
    xs = np.arange(x0, x1, dtype=np.float32) + 0.5
    ax, ay = max(ew / 2, 1.0), max(eh / 2, 1.0)
    dist = ((xs[None, :] - cx) / ax) ** 2 + ((ys[:, None] - cy) / ay) ** 2
    mask = (dist <= 1.0).astype(np.float32)
    feather = max(1.0, min(ew, eh) * 0.05)
    mask = cv2.GaussianBlur(mask, (0, 0), sigmaX=feather, sigmaY=feather, borderType=cv2.BORDER_REPLICATE)
    # Keep the interior fully opaque: the feather should only soften the rim.
    return np.clip(mask * 1.25, 0.0, 1.0)


def blur_boxes(
    pixels: np.ndarray,
    boxes: Iterable[tuple[float, float, float, float]],
    settings: BlurSettings,
) -> np.ndarray:
    """Return a copy of *pixels* (RGB/RGBA uint8) with every box anonymised.

    Boxes are (x, y, w, h) in the pixel space of *pixels*. Alpha, if present,
    is left untouched so PNG transparency is preserved exactly.
    """
    out = np.array(pixels, copy=True)
    img_h, img_w = out.shape[:2]
    has_alpha = out.ndim == 3 and out.shape[2] == 4
    for (x, y, w, h) in boxes:
        x0, y0, x1, y1 = expand_box(x, y, w, h, settings.expand_ratio, img_w, img_h)
        region = out[y0:y1, x0:x1, :3] if has_alpha else out[y0:y1, x0:x1]
        if region.size == 0:
            continue
        region = np.ascontiguousarray(region)
        filtered = apply_blur_region(region, settings)
        mask = _shape_mask(x, y, w, h, settings, x0, y0, x1, y1)
        if mask is not None:
            m = mask[:, :, None]
            filtered = (region.astype(np.float32) * (1.0 - m) + filtered.astype(np.float32) * m + 0.5).astype(np.uint8)
        if has_alpha:
            out[y0:y1, x0:x1, :3] = filtered
        else:
            out[y0:y1, x0:x1] = filtered
    return out
