"""Image loading/saving with EXIF orientation applied and colour metadata kept.

All pixel work in the app happens in *oriented* space: the image as the
camera intended it to be viewed. Face boxes are stored in those coordinates,
and exports are written already rotated with the EXIF orientation tag reset,
so viewers never double-rotate the result.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

log = logging.getLogger(__name__)

# Pillow refuses very large images by default as a decompression-bomb guard.
# Event photos from modern cameras (50MP+) can trip the 89M-pixel limit, so
# raise it generously rather than disable it entirely.
Image.MAX_IMAGE_PIXELS = 400_000_000

BASE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
HEIC_EXTENSIONS = {".heic", ".heif"}

try:  # Optional HEIC support (iPhone photos).
    import pillow_heif

    pillow_heif.register_heif_opener()
    HEIC_AVAILABLE = True
except Exception:  # pragma: no cover - depends on the environment
    HEIC_AVAILABLE = False


def supported_extensions() -> set[str]:
    exts = set(BASE_EXTENSIONS)
    if HEIC_AVAILABLE:
        exts |= HEIC_EXTENSIONS
    return exts


def list_images(folder: Path | str) -> list[Path]:
    """Return supported image files directly inside *folder*, sorted by name."""
    folder = Path(folder)
    exts = supported_extensions()
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in exts]
    return sorted(files, key=lambda p: p.name.lower())


@dataclass
class LoadedImage:
    """An image in oriented RGB/RGBA space plus the metadata needed to re-save it."""

    image: Image.Image
    source_format: str  # "JPEG", "PNG", "HEIF", ...
    exif: bytes | None = None
    icc_profile: bytes | None = None
    extra_info: dict = field(default_factory=dict)

    @property
    def width(self) -> int:
        return self.image.width

    @property
    def height(self) -> int:
        return self.image.height

    def to_rgb_array(self) -> np.ndarray:
        """RGB uint8 HxWx3 array (alpha dropped) for detection / blurring."""
        img = self.image
        if img.mode != "RGB":
            img = img.convert("RGB")
        return np.asarray(img)


def load_oriented(path: Path | str) -> LoadedImage:
    """Open *path*, apply EXIF orientation, and normalise the mode.

    Returns RGB for opaque images and RGBA for PNGs with transparency, so
    the alpha channel of a PNG survives the round trip untouched.
    """
    path = Path(path)
    with Image.open(path) as opened:
        source_format = opened.format or path.suffix.lstrip(".").upper()
        opened.load()
        # exif_transpose rotates pixels AND rewrites the EXIF so the
        # orientation tag no longer claims a rotation is needed.
        img = ImageOps.exif_transpose(opened)
        if img is None:  # pragma: no cover - defensive; Pillow returns a copy
            img = opened.copy()

    icc = img.info.get("icc_profile")
    exif = img.info.get("exif")
    if exif is None and source_format == "JPEG":
        try:
            exif = img.getexif().tobytes()
        except Exception:
            exif = None

    has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
    if has_alpha:
        img = img.convert("RGBA")
    elif img.mode != "RGB":
        img = img.convert("RGB")

    return LoadedImage(image=img, source_format=source_format, exif=exif, icc_profile=icc)


def _strip_orientation(exif: bytes | None) -> bytes | None:
    """Return EXIF bytes with Orientation forced to 1 (pixels are already rotated)."""
    if not exif:
        return exif
    try:
        ex = Image.Exif()
        ex.load(exif)
        if 0x0112 in ex:
            ex[0x0112] = 1
        return ex.tobytes()
    except Exception:
        return exif


def output_extension_for(source_format: str, original_suffix: str) -> str:
    fmt = (source_format or "").upper()
    if fmt == "PNG":
        return ".png"
    if fmt == "JPEG":
        return ".jpg"
    if fmt in ("HEIF", "HEIC"):
        # HEIC has no universally supported writer; JPEG keeps the photo portable.
        return ".jpg"
    return original_suffix.lower() if original_suffix.lower() in BASE_EXTENSIONS else ".jpg"


def save_image(
    pixels: np.ndarray,
    dest: Path,
    *,
    source: LoadedImage,
    jpeg_quality: int = 95,
) -> None:
    """Write *pixels* (RGB or RGBA uint8) to *dest*, carrying over metadata.

    JPEG output keeps the ICC profile and EXIF (with orientation reset);
    PNG output keeps the ICC profile. Colour values are written as-is: no
    colour-space conversion is performed anywhere in the pipeline.
    """
    dest = Path(dest)
    mode = "RGBA" if pixels.ndim == 3 and pixels.shape[2] == 4 else "RGB"
    out = Image.fromarray(np.ascontiguousarray(pixels), mode)
    ext = dest.suffix.lower()
    params: dict = {}
    if source.icc_profile:
        params["icc_profile"] = source.icc_profile

    if ext == ".png":
        out.save(dest, format="PNG", optimize=False, compress_level=6, **params)
        return

    if mode == "RGBA":
        # JPEG cannot carry alpha; composite on white rather than fail.
        bg = Image.new("RGB", out.size, (255, 255, 255))
        bg.paste(out, mask=out.split()[3])
        out = bg
    exif = _strip_orientation(source.exif)
    if exif:
        params["exif"] = exif
    out.save(
        dest,
        format="JPEG",
        quality=jpeg_quality,
        subsampling=0,  # 4:4:4 keeps colour edges crisp; fidelity over size
        optimize=True,
        **params,
    )


def make_preview(pixels: np.ndarray, max_side: int) -> tuple[np.ndarray, float]:
    """Downscale *pixels* so the long side is <= max_side. Returns (array, scale)."""
    h, w = pixels.shape[:2]
    long_side = max(h, w)
    if long_side <= max_side:
        return pixels, 1.0
    scale = max_side / long_side
    new_w = max(1, round(w * scale))
    new_h = max(1, round(h * scale))
    mode = "RGBA" if pixels.ndim == 3 and pixels.shape[2] == 4 else "RGB"
    small = Image.fromarray(pixels, mode).resize((new_w, new_h), Image.Resampling.BILINEAR)
    return np.asarray(small), new_w / w
