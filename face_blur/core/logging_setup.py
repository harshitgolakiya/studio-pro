"""File + in-app logging. Log lines never include pixel data, only file names."""
from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

from .project import app_data_dir

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def log_file_path() -> Path:
    return app_data_dir() / "logs" / "face_blur.log"


def setup_logging(level: int = logging.INFO) -> Path:
    path = log_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level)
    # Avoid duplicate handlers when called twice (tests, re-launch inside Shadow).
    for h in list(root.handlers):
        if getattr(h, "_face_blur_handler", False):
            root.removeHandler(h)
    fh = logging.handlers.RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter(LOG_FORMAT))
    fh._face_blur_handler = True  # type: ignore[attr-defined]
    root.addHandler(fh)
    sh = logging.StreamHandler()
    sh.setFormatter(logging.Formatter(LOG_FORMAT))
    sh._face_blur_handler = True  # type: ignore[attr-defined]
    root.addHandler(sh)
    return path
