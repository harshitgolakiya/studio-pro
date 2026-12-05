"""Painted masks and offline LaMa object removal."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from image_exports import _source_size, _valid_size
from model_catalog import image_model_path
from studio_runtime import StagedOutput, check_cancel


def paint_mask(size, strokes):
    mask = Image.new("L", size)
    draw = ImageDraw.Draw(mask)
    width, height = size
    for fraction, points in strokes:
        diameter = max(1, round(min(size) * fraction))
        pixels = [(round(x * (width - 1)), round(y * (height - 1))) for x, y in points]
        if len(pixels) > 1:
            draw.line(pixels, fill=255, width=diameter, joint="curve")
        radius = diameter // 2
        for x, y in pixels:
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=255)
    return mask


def _context_box(size, bounds):
    left, top, right, bottom = bounds
    length = max(right - left, bottom - top)
    margin = max(48, length // 2)
    # Use a square context when possible, shifting it inward at image edges.
    side = length + 2 * margin
    edges = []
    for start, end, limit in ((left, right, size[0]), (top, bottom, size[1])):
        extent = min(side, limit)
        origin = max(0, min((start + end - extent) // 2, limit - extent))
        edges.append((origin, origin + extent))
    return edges[0][0], edges[1][0], edges[0][1], edges[1][1]


def inpaint_region(image: Image.Image, mask: Image.Image, predict) -> Image.Image:
    """Predict only around the selection and preserve pixels outside the mask."""
    import numpy as np

    if mask.size != image.size:
        raise ValueError(f"The mask must match the oriented image size ({image.width} × {image.height}).")
    mask = mask.convert("L").point(lambda value: 255 if value >= 128 else 0)
    bounds = mask.getbbox()
    if not bounds:
        raise ValueError("Paint over the object you want to remove.")
    if mask.getextrema() == (255, 255):
        raise ValueError("Leave some of the image unpainted so the model has context.")
    box = _context_box(image.size, bounds)
    rgb = image.crop(box).convert("RGB")
    crop_mask = mask.crop(box)
    ratio = 512 / max(rgb.size)
    resized = (max(1, round(rgb.width * ratio)), max(1, round(rgb.height * ratio)))
    width, height = resized
    pixels = np.array(rgb.resize(resized, Image.Resampling.LANCZOS), dtype=np.float32) / np.float32(255)
    # Treat partial coverage as selected after resizing the brush mask.
    coverage = np.asarray(crop_mask.resize(resized, Image.Resampling.BOX)) > 0
    pixels[coverage] = 0
    top, left = (512 - height) // 2, (512 - width) // 2
    padding = ((top, 512 - height - top), (left, 512 - width - left))
    pixels = np.pad(pixels, (*padding, (0, 0)), mode="edge")
    coverage = np.pad(coverage, padding, mode="edge")
    tensor = np.empty((1, 4, 512, 512), dtype=np.float32)
    tensor[0, :3] = pixels.transpose(2, 0, 1)
    tensor[0, 3] = coverage
    result = predict(tensor)
    if result.shape != (1, 3, 512, 512):
        raise RuntimeError("Object removal returned unexpected image dimensions.")
    patch = result[0, :, top:top + height, left:left + width].transpose(1, 2, 0)
    patch_image = Image.fromarray(np.rint(patch.clip(0, 1) * 255).astype(np.uint8)).resize(rgb.size, Image.Resampling.LANCZOS)
    edited = image.copy()
    if image.mode == "RGBA":
        patch_image.putalpha(image.getchannel("A").crop(box))
    edited.paste(patch_image, box[:2], crop_mask)
    return edited


def remove_objects(source: Path, output_dir: Path, *, mask_path: Path | None = None,
                   strokes=(), cancel_check=None, progress=None) -> Path:
    check_cancel(cancel_check)
    model = image_model_path("image-object")
    if not model.is_file():
        raise RuntimeError("Download Object removal in Preferences → Extra features → AI image tools.")
    with Image.open(source) as original:
        size = _valid_size(_source_size(original))
        oriented = ImageOps.exif_transpose(original)
        profile = oriented.info.get("icc_profile") if oriented.mode in {"RGB", "RGBA", "RGBX"} else None
        has_alpha = "A" in oriented.getbands() or "transparency" in oriented.info
        image = oriented.convert("RGBA" if has_alpha else "RGB")
    if mask_path is None:
        mask = paint_mask(size, strokes)
    else:
        with Image.open(mask_path) as stored_mask:
            if stored_mask.size != size:
                raise ValueError(f"The mask must match the oriented image size ({size[0]} × {size[1]}).")
            mask = stored_mask.convert("L")

    def predict(tensor):
        import onnxruntime as ort

        check_cancel(cancel_check)
        if progress:
            progress("Filling the painted area locally…")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        session = ort.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"])
        check_cancel(cancel_check)
        result = session.run(None, {session.get_inputs()[0].name: tensor})[0]
        check_cancel(cancel_check)
        return result

    edited = inpaint_region(image, mask, predict)
    with StagedOutput(output_dir / f"{source.stem}-object-removed.png") as stage:
        edited.save(stage.path, icc_profile=profile)
        check_cancel(cancel_check)
    return stage.output
