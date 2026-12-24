"""Offline upscaling, preflight, and responsive raster exports."""
from __future__ import annotations

from dataclasses import dataclass
import html
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import quote

from PIL import Image, ImageChops, ImageFilter, ImageOps

from converter import ConversionCancelled, solve_target_size_quality
from media_engine import get_ffmpeg_path
from preflight import disk_preflight
from studio_runtime import StagedOutput, StudioCancelled, check_cancel, run_engine
from utils import format_file_size, next_available_output_path


@dataclass(frozen=True)
class ImageOutput:
    source: Path
    path: Path
    source_size: tuple[int, int]
    size: tuple[int, int]
    conflict: bool

    @property
    def rgba_bytes(self) -> int:
        return 4 * (self.source_size[0] * self.source_size[1] + self.size[0] * self.size[1])

    def report(self) -> dict:
        return {
            "input": self.source.name,
            "output": str(self.path),
            "dimensions": f"{self.size[0]} × {self.size[1]}",
            "format": self.path.suffix[1:].upper(),
            "name_conflict": self.conflict,
            "estimated_rgba_buffers": format_file_size(self.rgba_bytes),
        }


def _source_size(image: Image.Image) -> tuple[int, int]:
    if getattr(image, "is_animated", False) or getattr(image, "n_frames", 1) > 1:
        raise ValueError("Choose a single-frame image for this tool.")
    if image.mode not in {"1", "L", "LA", "P", "PA", "RGB", "RGBA", "RGBX", "YCbCr"}:
        raise ValueError(f"Convert {image.mode} images to an 8-bit RGB or RGBA image before using this tool.")
    return image.size[::-1] if image.getexif().get(274) in {5, 6, 7, 8} else image.size


def _valid_size(size: tuple[int, int]) -> tuple[int, int]:
    width, height = size
    if min(size) < 1 or max(size) > 16384 or width * height > 64_000_000:
        raise ValueError(f"{width} × {height} exceeds the supported output limits (16,384 px per side, 64 megapixels total).")
    return size


def plan_exports(sources, output_dir: Path, options: dict, *, responsive: bool, cancel_check=None) -> list[ImageOutput]:
    plans = []
    reserved: set[Path] = set()
    codec = options["format"].lower()
    if responsive:
        tokens = re.split(r"[,\s]+", options["widths"].strip())
        try:
            widths = sorted({int(token) for token in tokens})
        except ValueError as exc:
            raise ValueError("Enter comma-separated whole-number widths in pixels.") from exc
        if not widths or widths[0] < 1 or widths[-1] > 16384 or len(widths) > 16:
            raise ValueError("Enter up to 16 widths from 1 to 16,384 pixels.")
    for source in dict.fromkeys(sources):
        check_cancel(cancel_check)
        with Image.open(source) as image:
            original = _source_size(image)
        width, height = original
        if responsive:
            sizes = [(item, max(1, round(height * item / width))) for item in widths if item <= width] or [original]
        else:
            if options["scale"] == "Custom":
                out_width, out_height = options["width"], options["height"]
                if out_width < 0 or out_height < 0 or not (out_width or out_height):
                    raise ValueError("Enter a custom width or height, or both.")
                if options["lock_ratio"] or not (out_width and out_height):
                    ratio = min(out_width / width if out_width else float("inf"), out_height / height if out_height else float("inf"))
                    out_width, out_height = round(width * ratio), round(height * ratio)
                size = (max(1, out_width), max(1, out_height))
            else:
                factor = int(options["scale"][0])
                size = width * factor, height * factor
            if any(target < current for target, current in zip(size, original)) or size == original:
                raise ValueError(f"Choose larger dimensions for {source.name} ({width} × {height}).")
            sizes = [size]
        for size in sizes:
            _valid_size(size)
            suffix = f"{size[0]}w" if responsive else f"upscaled-{size[0]}x{size[1]}"
            desired = output_dir / f"{source.stem}-{suffix}.{codec}"
            path = next_available_output_path(desired, reserved_paths=reserved)
            reserved.add(path)
            plans.append(ImageOutput(source, path, original, size, path != desired))
    return plans


def _cuda_resize(image: Image.Image, size: tuple[int, int], algorithm: str, ffmpeg: str, cancel_check=None) -> Image.Image:
    width, height = size
    # Premultiply alpha so the filter cannot bleed transparent RGB into edges.
    premultiplied = Image.frombytes("RGBA", image.size, image.convert("RGBa").tobytes())
    with TemporaryDirectory(prefix="shadow-cuda-image-") as directory:
        source, target = Path(directory) / "source.png", Path(directory) / "target.png"
        premultiplied.save(source, compress_level=0)
        run_engine([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                    "-init_hw_device", "cuda=gpu:0", "-filter_hw_device", "gpu", "-i", str(source),
                    "-vf", f"format=rgba,hwupload,scale_cuda={width}:{height}:interp_algo={algorithm},hwdownload,format=rgba",
                    "-frames:v", "1", str(target)], timeout=90, cancel_check=cancel_check)
        with Image.open(target) as result:
            if result.mode != "RGBA" or result.size != size:
                raise ValueError("Unexpected output from CUDA scaling.")
            return Image.frombytes("RGBa", size, result.tobytes()).convert("RGBA")


def cuda_scaling_ready(cancel_check=None) -> bool:
    ffmpeg = get_ffmpeg_path() if os.environ.get("SHADOW_DISABLE_GPU", "").lower() not in {"1", "true", "yes"} else None
    if ffmpeg:
        try:
            _cuda_resize(Image.new("RGBA", (16, 16), "white"), (32, 32), "lanczos", ffmpeg, cancel_check)
            return True
        except (OSError, RuntimeError, ValueError):
            return False
    return False


def run_image_exports(sources, output_dir: Path, options: dict, *, responsive: bool, cancel_check=None, progress=None):
    from studio_actions import StudioResult

    plans = plan_exports(sources, output_dir, options, responsive=responsive, cancel_check=cancel_check)
    limit = options["target_kib"] * 1024 if responsive else 0
    if limit < 0:
        raise ValueError("Choose a non-negative size target in KiB.")
    if options["plan_only"]:
        disk = disk_preflight(sources, output_dir, options["format"])
        summary = {"mode": "Preflight", "disk_free": format_file_size(disk.free_bytes),
                   "estimated_rgba_buffers_max": format_file_size(max(plan.rgba_bytes for plan in plans)),
                   "items": [plan.report() for plan in plans]}
        if responsive:
            summary["target_per_image_kib"] = options["target_kib"] or None
            summary["html_snippets"] = len({plan.source for plan in plans})
        return StudioResult(details=summary)

    algorithm = "lanczos" if responsive else options["algorithm"].lower()
    resample = Image.Resampling.NEAREST if algorithm == "nearest" else Image.Resampling.LANCZOS
    wants_gpu = not responsive and options["backend"] == "Auto" and algorithm != "nearest"
    ffmpeg = get_ffmpeg_path() if wants_gpu and os.environ.get("SHADOW_DISABLE_GPU", "").lower() not in {"1", "true", "yes"} else None
    codec = options["format"]
    paths, details = [], []
    plans_by_source: dict[Path, list[ImageOutput]] = {}
    for plan in plans:
        plans_by_source.setdefault(plan.source, []).append(plan)
    for source, source_plans in plans_by_source.items():
        check_cancel(cancel_check)
        with Image.open(source) as original:
            original_size = _source_size(original)
            oriented = ImageOps.exif_transpose(original)
            profile = oriented.info.get("icc_profile") if oriented.mode in {"RGB", "RGBA", "RGBX"} else None
            image = oriented.convert("RGBA")
        candidates = []
        for plan in source_plans:
            check_cancel(cancel_check)
            if plan.source_size != original_size:
                raise ValueError(f"The dimensions of {source.name} changed after preflight.")
            if progress:
                progress(f"Processing {source.name} at {plan.size[0]} × {plan.size[1]}…")
            scaled = None
            if ffmpeg:
                try:
                    scaled = _cuda_resize(image, plan.size, algorithm, ffmpeg, cancel_check)
                except (OSError, RuntimeError, ValueError):
                    ffmpeg = None
            backend = "CUDA" if scaled is not None else "CPU"
            if scaled is None:
                scaled = image.resize(plan.size, resample) if image.size != plan.size else image.copy()
            if codec == "JPEG":
                flattened = Image.new("RGB", scaled.size, "white")
                flattened.paste(scaled, mask=scaled.getchannel("A"))
                scaled = flattened
            save_options = {"icc_profile": profile} if profile else {}
            quality = 85
            if limit:
                try:
                    quality = solve_target_size_quality(scaled, limit, fmt=codec, save_kwargs=save_options, cancel_check=cancel_check)
                except ConversionCancelled as exc:
                    raise StudioCancelled("Cancelled") from exc
            if codec != "PNG":
                save_options["quality"] = quality
            with StagedOutput(plan.path) as stage:
                check_cancel(cancel_check)
                scaled.save(stage.path, format=codec, **save_options)
                check_cancel(cancel_check)
            path = stage.output
            size = path.stat().st_size
            row = {**plan.report(), "output": str(path), "backend": backend, "bytes": size}
            if limit:
                row["meets_size_target"] = size <= limit
            details.append(row)
            paths.append(path)
            candidates.append((path, plan.size[0]))
        if responsive:
            srcset = ", ".join(f"{quote(path.name)} {width}w" for path, width in candidates)
            with StagedOutput(output_dir / f"{source.stem}-srcset.html") as stage:
                stage.path.write_text(f'<img src="{quote(candidates[-1][0].name)}" srcset="{srcset}" sizes="100vw" alt="{html.escape(source.stem, quote=True)}">\n', encoding="utf-8")
            paths.append(stage.output)
    return StudioResult(paths, {"items": details})


def _clean_cutout_edges(image: Image.Image, mask: Image.Image, cancel_check=None) -> None:
    """Reduce color spill in soft mask edges using nearby opaque subject pixels."""
    import numpy as np

    opacity = image.getchannel("A")
    width, height = image.size
    radius = max(2, min(6, min(width, height) // 400))
    blur = ImageFilter.GaussianBlur(radius)
    margin = 4 * radius
    tile_size = 768
    for top in range(0, height, tile_size):
        for left in range(0, width, tile_size):
            check_cancel(cancel_check)
            right, bottom = min(left + tile_size, width), min(top + tile_size, height)
            box = (left, top, right, bottom)
            alpha = np.asarray(mask.crop(box))
            edges = (alpha >= 12) & (alpha < 250) & (np.asarray(opacity.crop(box)) == 255)
            if not edges.any():
                continue
            x, y = max(0, left - margin), max(0, top - margin)
            neighborhood = (x, y, min(width, right + margin), min(height, bottom + margin))
            core = (left - x, top - y, right - x, bottom - y)
            foreground = mask.crop(neighborhood).point(lambda value: 255 if value >= 250 else 0)
            solid = opacity.crop(neighborhood).point(lambda value: 255 if value == 255 else 0)
            foreground = ImageChops.multiply(foreground, solid)
            support = np.asarray(foreground.filter(blur).crop(core))
            edges &= support >= 32
            if not edges.any():
                continue
            rgb = image.crop(neighborhood).convert("RGB")
            nearby_color = ImageChops.multiply(rgb, foreground.convert("RGB")).filter(blur).crop(core)
            pixels = np.array(image.crop(box))
            clean_rgb = np.asarray(nearby_color)[edges].astype(np.float32) * (255.0 / support[edges, None])
            strength = np.minimum(0.85, (255.0 - alpha[edges, None]) / 255.0 * 1.25)
            pixels[edges, :3] = np.rint(pixels[edges, :3] * (1 - strength) + clean_rgb * strength).clip(0, 255)
            image.paste(Image.fromarray(pixels), (left, top))


def run_background_removal(sources, output_dir: Path, *, quality="Auto", clean_edges=True, cancel_check=None, progress=None):
    from model_catalog import image_model_path
    from studio_actions import StudioResult

    detail_model = image_model_path("image-background-quality")
    high_detail = quality == "High detail" or (quality == "Auto" and detail_model.is_file())
    model = detail_model if high_detail else image_model_path("image-background")
    if not model.is_file():
        pack = {"High detail": "High-detail background removal", "Fast": "Background removal"}.get(quality, "a background removal model")
        raise RuntimeError(f"Download {pack} under Preferences → Extra features → AI image tools.")
    import numpy as np
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"])
    input_name = session.get_inputs()[0].name
    resolution = 1024 if high_detail else 320
    model_name = "BiRefNet General Lite" if high_detail else "U²-Netp"
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
    outputs = []
    for source in dict.fromkeys(sources):
        check_cancel(cancel_check)
        if progress:
            progress(f"Removing background from {source.name} with {model_name}…")
        with Image.open(source) as original:
            _valid_size(_source_size(original))
            oriented = ImageOps.exif_transpose(original)
            profile = oriented.info.get("icc_profile") if oriented.mode in {"RGB", "RGBA", "RGBX"} else None
            image = oriented.convert("RGBA")
        sample = image.resize((resolution, resolution), Image.Resampling.LANCZOS)
        rgb = Image.new("RGB", sample.size, "white")
        rgb.paste(sample, mask=sample.getchannel("A"))
        pixels = np.asarray(rgb, dtype=np.float32)
        pixel_scale = 255.0 if high_detail else max(1.0, float(pixels.max()))
        pixels = (pixels / pixel_scale - mean) / std
        mask = session.run(None, {input_name: np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])})[0][0, 0]
        check_cancel(cancel_check)
        if high_detail:
            mask = 1.0 / (1.0 + np.exp(-mask.clip(-60.0, 60.0)))
        else:
            low, high = float(mask.min()), float(mask.max())
            if high > low:
                mask = (mask - low) / (high - low)
        alpha = Image.fromarray((mask.clip(0, 1) * 255).astype(np.uint8)).resize(image.size, Image.Resampling.LANCZOS)
        if clean_edges:
            if progress:
                progress(f"Cleaning edge colors in {source.name}…")
            _clean_cutout_edges(image, alpha, cancel_check)
        image.putalpha(ImageChops.multiply(alpha, image.getchannel("A")))
        suffix = "-cutout-detail.png" if high_detail else "-cutout.png"
        with StagedOutput(output_dir / f"{source.stem}{suffix}") as stage:
            image.save(stage.path, icc_profile=profile)
            check_cancel(cancel_check)
        outputs.append(stage.output)
    return StudioResult(outputs, {"model": model_name, "backend": "CPU", "edge_color_cleanup": clean_edges})


def _restore_tiles(image: Image.Image, scale: int, infer, *, tile_size: int = 160,
                   strength: float = 1.0, cancel_check=None, progress=None) -> Image.Image:
    import numpy as np

    width, height = image.size
    output = Image.new("RGB", (width * scale, height * scale))
    padding = 40  # Include neighbouring pixels so tile edges have model context.
    tile_count = ((width + tile_size - 1) // tile_size) * ((height + tile_size - 1) // tile_size)
    number = 0
    for y in range(0, height, tile_size):
        for x in range(0, width, tile_size):
            check_cancel(cancel_check)
            right, bottom = min(width, x + tile_size), min(height, y + tile_size)
            box = (max(0, x - padding), max(0, y - padding), min(width, right + padding), min(height, bottom + padding))
            tile = image.crop(box)
            pixels = np.asarray(tile, dtype=np.float32).transpose(2, 0, 1)[None] / np.float32(255)
            number += 1
            if progress:
                progress(number, tile_count)
            restored = infer(np.ascontiguousarray(pixels))
            if restored.shape != (1, 3, tile.height * 4, tile.width * 4):
                raise RuntimeError("The AI model returned unexpected image dimensions.")
            check_cancel(cancel_check)
            tile_image = Image.fromarray(np.rint(restored[0].transpose(1, 2, 0).clip(0, 1) * 255).astype(np.uint8))
            core = tuple(value * 4 for value in (x - box[0], y - box[1], right - box[0], bottom - box[1]))
            if scale == 4:
                tile_image = tile_image.crop(core)
            else:
                tile_image = tile_image.resize(((right - x) * scale, (bottom - y) * scale), Image.Resampling.LANCZOS, box=core)
            if strength < 1.0:
                source_tile = image.resize(tile_image.size, Image.Resampling.LANCZOS, box=(x, y, right, bottom))
                tile_image = Image.blend(source_tile, tile_image, strength)
            output.paste(tile_image, (x * scale, y * scale))
    return output


RESTORATION_GPU_PROVIDERS = {
    "CUDAExecutionProvider": "CUDA",
    "DmlExecutionProvider": "DirectML",
    "CoreMLExecutionProvider": "Core ML",
}


def restoration_gpu_provider() -> str | None:
    if os.environ.get("SHADOW_DISABLE_GPU", "").strip().lower() in {"1", "true", "yes"}:
        return None
    try:
        import onnxruntime as ort
    except (ImportError, OSError):
        return None
    available = ort.get_available_providers()
    return next((provider for provider in RESTORATION_GPU_PROVIDERS if provider in available), None)


def run_image_restoration(sources, output_dir: Path, options: dict, *, cancel_check=None, progress=None):
    from model_catalog import image_model_path
    from studio_actions import StudioResult

    model = image_model_path("image-restore")
    if not model.is_file():
        raise RuntimeError("Download AI Restore under Preferences → Extra features → AI image tools.")
    scale = int(options["scale"][0])
    strength = options.get("strength", "Full")
    ai_weight = 0.35 if strength == "Natural" else 1.0
    sizes = {}
    for source in dict.fromkeys(sources):
        check_cancel(cancel_check)
        with Image.open(source) as image:
            width, height = _source_size(image)
        sizes[source] = _valid_size((width * scale, height * scale))

    import onnxruntime as ort

    settings = ort.SessionOptions()
    settings.intra_op_num_threads = 4
    settings.inter_op_num_threads = 1
    providers = ["CPUExecutionProvider"]
    acceleration = restoration_gpu_provider() if options["backend"] == "Auto" else None
    if acceleration:
        providers.insert(0, acceleration)
        if acceleration == "DmlExecutionProvider":
            settings.enable_mem_pattern = False
    check_cancel(cancel_check)
    session = ort.InferenceSession(str(model), sess_options=settings, providers=providers)
    input_name = session.get_inputs()[0].name

    def infer(tile):
        return session.run(None, {input_name: tile})[0]

    outputs, items = [], []
    for source, size in sizes.items():
        check_cancel(cancel_check)
        with Image.open(source) as original:
            if tuple(edge * scale for edge in _source_size(original)) != size:
                raise ValueError(f"The dimensions of {source.name} changed before restoration.")
            oriented = ImageOps.exif_transpose(original)
            profile = oriented.info.get("icc_profile") if oriented.mode in {"RGB", "RGBA", "RGBX"} else None
            alpha = oriented.convert("RGBA").getchannel("A") if "A" in oriented.getbands() or "transparency" in oriented.info else None
            rgb = oriented.convert("RGB")

        def report_tile(number, total):
            if progress:
                progress(f"Restoring {source.name} · tile {number} of {total}…")

        restored = _restore_tiles(rgb, scale, infer, strength=ai_weight, cancel_check=cancel_check, progress=report_tile)
        if alpha is not None:
            restored.putalpha(alpha.resize(size, Image.Resampling.LANCZOS) if alpha.size != size else alpha)
        destination = output_dir / f"{source.stem}-restored-{size[0]}x{size[1]}.png"
        with StagedOutput(destination) as stage:
            restored.save(stage.path, icc_profile=profile)
            check_cancel(cancel_check)
        outputs.append(stage.output)
        items.append({"input": str(source), "output": str(stage.output), "dimensions": f"{size[0]} × {size[1]}"})
    return StudioResult(outputs, {"model": "Real-ESRGAN General x4v3", "strength": strength,
                                  "runtime_providers": session.get_providers(), "items": items})
