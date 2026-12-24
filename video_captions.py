"""Draw subtitles onto a video so they show on every platform."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
from typing import Callable

from media_engine import _run_ffmpeg_process, _software_h264_args, get_ffmpeg_path, get_ffprobe_path, get_media_duration
from studio_runtime import StagedOutput, StudioCancelled, check_cancel, resource_root
from subtitle_tools import Cue, load_subtitles

STYLES = ("Outline", "Box")
SIZES = {"Small": 0.040, "Medium": 0.052, "Large": 0.068}
POSITIONS = {"Bottom": 2, "Middle": 5, "Top": 8}
SOURCES = ("Find or transcribe", "Matching file only")


def video_size(source: Path) -> tuple[int, int]:
    """Displayed width and height, after any rotation stored by a phone."""
    probe = get_ffprobe_path()
    if not probe:
        raise RuntimeError("FFmpeg is missing. Reinstall Shadow to restore it.")
    result = subprocess.run(
        [probe, "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", str(source.resolve())],
        capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    streams = json.loads(result.stdout or b"{}").get("streams", [])
    if not streams:
        raise ValueError("This file has no video track.")
    stream = streams[0]
    width, height = int(stream["width"]), int(stream["height"])
    rotation = next((item["rotation"] for item in stream.get("side_data_list", []) if "rotation" in item), 0)
    return (height, width) if round(abs(float(rotation))) % 180 == 90 else (width, height)


def _ass_time(seconds: float) -> str:
    total = max(0, round(seconds * 100))
    return f"{total // 360000}:{total // 6000 % 60:02}:{total // 100 % 60:02}.{total % 100:02}"


def _ass_text(text: str) -> str:
    # A word joiner stops a literal backslash from starting an ASS command.
    text = text.replace("\\", "\\\u2060").replace("{", "\\{").replace("}", "\\}")
    return "\\N".join(line.strip() for line in text.splitlines() if line.strip())


def build_ass(cues: list[Cue], size: tuple[int, int], *, style: str = "Outline", text_size: str = "Medium",
              position: str = "Bottom") -> str:
    width, height = size
    font = max(12, round(min(width, height) * SIZES[text_size]))
    # Tall videos keep captions clear of the buttons social apps draw at the edges.
    vertical = round(height * (0.17 if height > width else 0.06))
    side = round(width * 0.07)
    boxed = style == "Box"
    border = max(1, round(font * (0.28 if boxed else 0.075)))
    outline = "&H00000000"  # Opaque, so boxes on neighbouring lines join without seams.
    return "\n".join((
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        f"Style: Default,Inter,{font},&H00FFFFFF,&H00FFFFFF,{outline},{outline},-1,0,0,0,100,100,0,0,"
        f"{3 if boxed else 1},{border},0,{POSITIONS[position]},{side},{side},{vertical},1", "",
        "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        *(f"Dialogue: 0,{_ass_time(cue.start)},{_ass_time(cue.end)},Default,,0,0,0,,{_ass_text(cue.text)}" for cue in cues),
        "",
    ))


def _filter_value(path: Path) -> str:
    """Escape a path for an unquoted FFmpeg filter option (option level, then graph level)."""
    text = str(path.resolve()).replace("\\", "/")
    for level in ("\\':", "\\'[],;"):
        text = "".join("\\" + char if char in level else char for char in text)
    return text


def matching_subtitles(video: Path) -> Path | None:
    return next((path for path in (video.with_suffix(".srt"), video.with_suffix(".vtt")) if path.is_file()), None)


def caption_video(source: Path, output_dir: Path, *, subtitles: Path | None = None, when_missing: str = SOURCES[0],
                  language: str = "en", style: str = "Outline", text_size: str = "Medium", position: str = "Bottom",
                  cancel_check: Callable[[], bool] | None = None,
                  progress: Callable[[str], None] | None = None) -> tuple[list[Path], dict]:
    """Return the captioned MP4 (and any new transcript) with details for the report."""
    ffmpeg = get_ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("FFmpeg is missing. Reinstall Shadow to restore it.")
    size = video_size(source)
    outputs: list[Path] = []
    subtitles = subtitles or matching_subtitles(source)
    if subtitles is None:
        if when_missing != SOURCES[0]:
            raise ValueError(f"No subtitles found. Choose a file, or save {source.stem}.srt beside the video.")
        from speech_engine import transcribe_media

        result = transcribe_media(source, output_dir, "SRT", language=language or None,
                                  cancel_check=cancel_check, progress=progress)
        if result.status == "Cancelled":
            raise StudioCancelled("Cancelled")
        if result.status != "Completed" or result.output_path is None:
            raise RuntimeError(result.error or "Transcription failed.")
        subtitles = result.output_path
        outputs.append(subtitles)
    cues = load_subtitles(subtitles)
    duration = get_media_duration(source)
    visible = [cue for cue in cues if duration is None or cue.start < duration]
    if not visible:
        raise ValueError("Every subtitle starts after the video ends. Check that the files match.")
    check_cancel(cancel_check)

    def report(_fraction, message):
        if progress:
            progress(message)

    with tempfile.TemporaryDirectory(prefix="shadow-captions-") as folder, \
         StagedOutput(output_dir / f"{source.stem}-captioned.mp4") as stage:
        script = Path(folder) / "captions.ass"
        script.write_text(build_ass(visible, size, style=style, text_size=text_size, position=position), encoding="utf-8")
        fonts = resource_root() / "assets" / "fonts"
        # Captions are drawn at full size first; H.264 then needs even dimensions.
        chain = f"ass=filename={_filter_value(script)}:fontsdir={_filter_value(fonts)},crop=trunc(iw/2)*2:trunc(ih/2)*2"
        arguments = [ffmpeg, "-y", "-nostats", "-loglevel", "error", "-progress", "pipe:1", "-i", str(source.resolve()),
                     "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-vf", chain, *_software_h264_args("high", None, None),
                     "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(stage.path)]
        code, error, cancelled, stalled = _run_ffmpeg_process(arguments, source.name, duration, report, cancel_check)
        if cancelled:
            raise StudioCancelled("Cancelled")
        if stalled:
            raise RuntimeError("The video encoder stopped responding.")
        if code:
            raise RuntimeError("Captions could not be added: " + (error.strip().splitlines() or ["unknown FFmpeg error"])[-1])
    outputs.insert(0, stage.output)
    return outputs, {"captions": len(visible), "subtitles": str(subtitles), "video_size": f"{size[0]} × {size[1]}"}
