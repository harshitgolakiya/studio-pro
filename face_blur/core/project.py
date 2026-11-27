"""Project model: images, their face boxes, review state, and JSON persistence.

Coordinates are always stored in *oriented original pixels* (see image_io).
A project is written atomically to a JSON file so a crash mid-save never
leaves a half-written file behind.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from .blur import BlurSettings

log = logging.getLogger(__name__)

PROJECT_VERSION = 1

LABEL_UNREVIEWED = "unreviewed"
LABEL_CHILD = "child"
LABEL_ADULT = "adult"
LABELS = (LABEL_UNREVIEWED, LABEL_CHILD, LABEL_ADULT)

SOURCE_AUTO = "auto"
SOURCE_MANUAL = "manual"

# Image status values surfaced in the grid.
STATUS_PENDING = "pending"  # detection not run yet
STATUS_ERROR = "error"  # could not be loaded
STATUS_NO_FACES = "no_faces"  # zero faces detected, needs manual verification
STATUS_NEEDS_REVIEW = "needs_review"  # has faces but not all classified / not reviewed
STATUS_APPROVED = "approved"  # reviewed and ready to export


@dataclass
class FaceBox:
    x: float
    y: float
    w: float
    h: float
    label: str = LABEL_UNREVIEWED
    score: float | None = None
    source: str = SOURCE_AUTO
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.x, self.y, self.w, self.h)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "x": round(self.x, 2),
            "y": round(self.y, 2),
            "w": round(self.w, 2),
            "h": round(self.h, 2),
            "label": self.label,
            "score": None if self.score is None else round(self.score, 4),
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "FaceBox":
        label = d.get("label", LABEL_UNREVIEWED)
        if label not in LABELS:
            label = LABEL_UNREVIEWED
        return cls(
            x=float(d["x"]),
            y=float(d["y"]),
            w=float(d["w"]),
            h=float(d["h"]),
            label=label,
            score=d.get("score"),
            source=d.get("source", SOURCE_AUTO),
            id=str(d.get("id") or uuid.uuid4().hex[:10]),
        )


@dataclass
class ImageRecord:
    path: str
    width: int = 0
    height: int = 0
    faces: list[FaceBox] = field(default_factory=list)
    detected: bool = False
    reviewed: bool = False
    error: str | None = None
    exported_path: str | None = None

    # ---- derived state -------------------------------------------------
    @property
    def name(self) -> str:
        return Path(self.path).name

    @property
    def unreviewed_count(self) -> int:
        return sum(1 for f in self.faces if f.label == LABEL_UNREVIEWED)

    @property
    def child_count(self) -> int:
        return sum(1 for f in self.faces if f.label == LABEL_CHILD)

    @property
    def adult_count(self) -> int:
        return sum(1 for f in self.faces if f.label == LABEL_ADULT)

    @property
    def status(self) -> str:
        if self.error:
            return STATUS_ERROR
        if not self.detected:
            return STATUS_PENDING
        if self.reviewed and self.unreviewed_count == 0:
            return STATUS_APPROVED
        if not self.faces:
            return STATUS_NO_FACES
        return STATUS_NEEDS_REVIEW

    @property
    def approved(self) -> bool:
        return self.status == STATUS_APPROVED

    def blocking_reason(self) -> str | None:
        """Why this image cannot be exported, or None if it can."""
        if self.error:
            return f"could not be loaded ({self.error})"
        if not self.detected:
            return "face detection has not run yet"
        if self.unreviewed_count:
            n = self.unreviewed_count
            return f"{n} face{'s' if n != 1 else ''} still Unreviewed"
        if not self.reviewed:
            if not self.faces:
                return "no faces were detected - open it and confirm, or add boxes"
            return "not yet marked as reviewed"
        return None

    def find_face(self, face_id: str) -> FaceBox | None:
        for f in self.faces:
            if f.id == face_id:
                return f
        return None

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "width": self.width,
            "height": self.height,
            "faces": [f.to_dict() for f in self.faces],
            "detected": self.detected,
            "reviewed": self.reviewed,
            "error": self.error,
            "exported_path": self.exported_path,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ImageRecord":
        return cls(
            path=str(d["path"]),
            width=int(d.get("width", 0)),
            height=int(d.get("height", 0)),
            faces=[FaceBox.from_dict(f) for f in d.get("faces", [])],
            detected=bool(d.get("detected", False)),
            reviewed=bool(d.get("reviewed", False)),
            error=d.get("error"),
            exported_path=d.get("exported_path"),
        )


@dataclass
class Project:
    source_folder: str = ""
    output_folder: str = ""
    images: list[ImageRecord] = field(default_factory=list)
    blur: BlurSettings = field(default_factory=BlurSettings)
    project_path: str | None = None

    # ---- queries ---------------------------------------------------------
    def __iter__(self) -> Iterator[ImageRecord]:
        return iter(self.images)

    def __len__(self) -> int:
        return len(self.images)

    def index_of(self, path: str) -> int:
        for i, rec in enumerate(self.images):
            if rec.path == path:
                return i
        return -1

    def counts(self) -> dict[str, int]:
        c = {s: 0 for s in (STATUS_PENDING, STATUS_ERROR, STATUS_NO_FACES, STATUS_NEEDS_REVIEW, STATUS_APPROVED)}
        for rec in self.images:
            c[rec.status] += 1
        return c

    def approved_images(self) -> list[ImageRecord]:
        return [r for r in self.images if r.approved]

    def blocked_images(self) -> list[tuple[ImageRecord, str]]:
        out = []
        for rec in self.images:
            reason = rec.blocking_reason()
            if reason:
                out.append((rec, reason))
        return out

    def all_reviewed(self) -> bool:
        return bool(self.images) and not self.blocked_images()

    # ---- folder sync ---------------------------------------------------
    def sync_with_folder(self, files: list[Path]) -> tuple[int, int]:
        """Add new files and drop records whose file vanished. Returns (added, removed)."""
        existing = {rec.path for rec in self.images}
        wanted = [str(p) for p in files]
        wanted_set = set(wanted)
        added = 0
        for p in wanted:
            if p not in existing:
                self.images.append(ImageRecord(path=p))
                added += 1
        before = len(self.images)
        self.images = [r for r in self.images if r.path in wanted_set]
        removed = before - len(self.images)
        order = {p: i for i, p in enumerate(wanted)}
        self.images.sort(key=lambda r: order.get(r.path, 1 << 30))
        return added, removed

    # ---- persistence ---------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "version": PROJECT_VERSION,
            "source_folder": self.source_folder,
            "output_folder": self.output_folder,
            "blur": self.blur.to_dict(),
            "images": [r.to_dict() for r in self.images],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Project":
        version = int(d.get("version", 1))
        if version > PROJECT_VERSION:
            log.warning("project file is version %s, newer than supported %s", version, PROJECT_VERSION)
        return cls(
            source_folder=str(d.get("source_folder", "")),
            output_folder=str(d.get("output_folder", "")),
            blur=BlurSettings.from_dict(d.get("blur")),
            images=[ImageRecord.from_dict(r) for r in d.get("images", [])],
        )

    def save(self, path: Path | str | None = None) -> Path:
        target = Path(path) if path else (Path(self.project_path) if self.project_path else default_project_path(self.source_folder))
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), indent=2)
        fd, tmp = tempfile.mkstemp(prefix=target.stem + ".", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        self.project_path = str(target)
        return target

    @classmethod
    def load(cls, path: Path | str) -> "Project":
        path = Path(path)
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        proj = cls.from_dict(data)
        proj.project_path = str(path)
        return proj


# ---------------------------------------------------------------------------
# Local storage locations
# ---------------------------------------------------------------------------

def app_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    d = base / "ClinicFaceBlur"
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_project_path(source_folder: str) -> Path:
    """Stable per-folder autosave location under the user's local app data."""
    norm = os.path.normcase(os.path.abspath(source_folder)) if source_folder else "untitled"
    digest = hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]
    stem = Path(source_folder).name or "untitled"
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in stem)[:40]
    return app_data_dir() / "projects" / f"{safe}-{digest}.json"
