"""Local face detection with OpenCV's YuNet model.

YuNet is a small (~230KB) ONNX detector bundled with the app. It runs on CPU,
needs no network access, and only outputs bounding boxes + a confidence score.
It does *not* identify people or estimate age; classification of each face as
Child / Adult is always an explicit operator decision in the UI.
"""
from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

log = logging.getLogger(__name__)

MODEL_FILENAME = "face_detection_yunet_2023mar.onnx"


def default_model_path() -> Path:
    """Locate the bundled ONNX model in source checkouts and PyInstaller builds."""
    candidates = []
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        candidates.append(base / "face_blur" / "models" / MODEL_FILENAME)
        candidates.append(base / "models" / MODEL_FILENAME)
    here = Path(__file__).resolve().parent.parent / "models" / MODEL_FILENAME
    candidates.append(here)
    env = os.environ.get("FACE_BLUR_MODEL")
    if env:
        candidates.insert(0, Path(env))
    for c in candidates:
        if c.is_file():
            return c
    raise FileNotFoundError(
        f"YuNet model '{MODEL_FILENAME}' not found. Looked in: "
        + ", ".join(str(c) for c in candidates)
    )


@dataclass(frozen=True)
class Detection:
    x: float
    y: float
    w: float
    h: float
    score: float


class FaceDetector:
    """Thin wrapper around cv2.FaceDetectorYN.

    Not thread-safe: create one instance per worker thread.
    """

    def __init__(
        self,
        model_path: Path | str | None = None,
        *,
        score_threshold: float = 0.55,
        nms_threshold: float = 0.3,
        max_side: int = 1600,
        top_k: int = 5000,
    ) -> None:
        self.model_path = Path(model_path) if model_path else default_model_path()
        self.score_threshold = score_threshold
        self.max_side = max_side
        self._net = cv2.FaceDetectorYN.create(
            str(self.model_path), "", (320, 320), score_threshold, nms_threshold, top_k
        )
        self._current_size: tuple[int, int] | None = None

    def detect(self, rgb: np.ndarray) -> list[Detection]:
        """Detect faces in an RGB uint8 array. Returns boxes in *rgb* pixel space."""
        if rgb.ndim != 3:
            raise ValueError("expected an HxWx3 RGB array")
        if rgb.shape[2] == 4:
            rgb = rgb[:, :, :3]
        h, w = rgb.shape[:2]
        scale = 1.0
        work = rgb
        long_side = max(h, w)
        if long_side > self.max_side:
            scale = self.max_side / long_side
            work = cv2.resize(rgb, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)
        bgr = cv2.cvtColor(np.ascontiguousarray(work), cv2.COLOR_RGB2BGR)
        size = (bgr.shape[1], bgr.shape[0])
        if size != self._current_size:
            self._net.setInputSize(size)
            self._current_size = size
        _, faces = self._net.detect(bgr)
        results: list[Detection] = []
        if faces is None:
            return results
        inv = 1.0 / scale
        for row in faces:
            x, y, bw, bh = (float(v) * inv for v in row[:4])
            score = float(row[14])
            if score < self.score_threshold:
                continue
            # Clip to image bounds; YuNet can poke slightly outside.
            x0 = max(0.0, x)
            y0 = max(0.0, y)
            x1 = min(float(w), x + bw)
            y1 = min(float(h), y + bh)
            if x1 - x0 < 4 or y1 - y0 < 4:
                continue
            results.append(Detection(x0, y0, x1 - x0, y1 - y0, score))
        results.sort(key=lambda d: (d.y, d.x))
        return results
