"""Batch export: blur child faces at full resolution and write to a separate folder.

Guarantees:
* Originals are never touched; the output folder must differ from the source.
* Output is written at the original oriented pixel size.
* Existing files in the output folder are never overwritten (a numeric
  suffix is appended instead).
* Cancellation is checked between images; a partially written file is removed.
"""
from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass

import numpy as np
from pathlib import Path
from typing import Callable

from .blur import BlurSettings, blur_boxes
from .image_io import load_oriented, output_extension_for, save_image
from .project import LABEL_CHILD, ImageRecord, Project

log = logging.getLogger(__name__)

DEFAULT_SUFFIX = "_blurred"


@dataclass
class ExportResult:
    record: ImageRecord
    output: Path | None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


def validate_output_folder(source_folder: str, output_folder: str) -> str | None:
    """Return an error message if output_folder is unusable, else None."""
    if not output_folder:
        return "Choose an output folder before exporting."
    src = Path(source_folder).resolve() if source_folder else None
    out = Path(output_folder).resolve()
    if src is not None and out == src:
        return "The output folder must be different from the source folder so originals are never overwritten."
    if src is not None and src in out.parents:
        # Allowed but the exporter would then re-scan them if the user re-imports; warn only.
        log.info("output folder is inside the source folder; new files will be ignored on re-import")
    return None


def unique_destination(folder: Path, stem: str, ext: str, suffix: str = DEFAULT_SUFFIX) -> Path:
    candidate = folder / f"{stem}{suffix}{ext}"
    n = 2
    while candidate.exists():
        candidate = folder / f"{stem}{suffix}_{n}{ext}"
        n += 1
    return candidate


def export_record(
    record: ImageRecord,
    settings: BlurSettings,
    output_folder: Path,
    *,
    suffix: str = DEFAULT_SUFFIX,
    jpeg_quality: int = 95,
    cancel: threading.Event | None = None,
) -> Path:
    src = Path(record.path)
    loaded = load_oriented(src)
    if cancel is not None and cancel.is_set():
        raise InterruptedError("cancelled")
    pixels = loaded.image
    arr = np.asarray(pixels)
    boxes = [f.as_tuple() for f in record.faces if f.label == LABEL_CHILD]
    if (loaded.width, loaded.height) != (record.width, record.height) and record.width and record.height:
        # The file changed since detection; scale boxes rather than misplace blur.
        sx = loaded.width / record.width
        sy = loaded.height / record.height
        boxes = [(x * sx, y * sy, w * sx, h * sy) for (x, y, w, h) in boxes]
        log.warning("%s: size changed since detection (%sx%s -> %sx%s); boxes rescaled",
                    src.name, record.width, record.height, loaded.width, loaded.height)
    result = blur_boxes(arr, boxes, settings) if boxes else arr
    ext = output_extension_for(loaded.source_format, src.suffix)
    dest = unique_destination(output_folder, src.stem, ext, suffix)
    try:
        save_image(result, dest, source=loaded, jpeg_quality=jpeg_quality)
    except BaseException:
        if dest.exists():
            try:
                os.remove(dest)
            except OSError:
                pass
        raise
    return dest


def run_export(
    project: Project,
    *,
    records: list[ImageRecord] | None = None,
    progress: Callable[[int, int, ExportResult], None] | None = None,
    cancel: threading.Event | None = None,
    suffix: str = DEFAULT_SUFFIX,
    jpeg_quality: int = 95,
) -> list[ExportResult]:
    """Export all approved images (or *records*). Calls progress(done, total, result)."""
    err = validate_output_folder(project.source_folder, project.output_folder)
    if err:
        raise ValueError(err)
    out_dir = Path(project.output_folder)
    out_dir.mkdir(parents=True, exist_ok=True)
    todo = records if records is not None else project.approved_images()
    results: list[ExportResult] = []
    total = len(todo)
    for i, rec in enumerate(todo):
        if cancel is not None and cancel.is_set():
            break
        if not rec.approved:
            res = ExportResult(rec, None, rec.blocking_reason() or "not approved")
        else:
            try:
                dest = export_record(rec, project.blur, out_dir, suffix=suffix, jpeg_quality=jpeg_quality, cancel=cancel)
                rec.exported_path = str(dest)
                res = ExportResult(rec, dest)
            except InterruptedError:
                break
            except Exception as exc:  # noqa: BLE001 - surfaced to the operator
                log.exception("export failed for %s", rec.path)
                res = ExportResult(rec, None, f"{type(exc).__name__}: {exc}")
        results.append(res)
        if progress is not None:
            progress(i + 1, total, res)
    return results
