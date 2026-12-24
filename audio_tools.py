"""Audio mastering and delivery using the bundled FFmpeg engine."""
from __future__ import annotations

from pathlib import Path
import json
import math
import re
import tempfile
from typing import Callable

from media_engine import get_ffmpeg_path, get_ffprobe_path
from studio_runtime import check_cancel, model_file, run_engine
from utils import publish_output_file, release_output_path, reserve_output_path

ENCODERS = {
    "WAV": (".wav", ["-c:a", "pcm_s16le"]),
    "MP3": (".mp3", ["-c:a", "libmp3lame", "-b:a", "192k"]),
    "FLAC": (".flac", ["-c:a", "flac"]),
    "AAC": (".m4a", ["-c:a", "aac", "-b:a", "192k"]),
    "OPUS": (".opus", ["-c:a", "libopus", "-b:a", "128k"]),
}


def voice_isolation_model() -> Path:
    return model_file("denoise/sh.rnnn")


def _filter_path(path: Path) -> str:
    """Quote a file path for use inside an FFmpeg filter argument."""
    return "'" + str(path.resolve()).replace("\\", "/").replace(":", "\\:").replace("'", "\\'") + "'"


def _source_sample_rate(source: Path, cancel_check: Callable[[], bool] | None) -> int:
    probe = get_ffprobe_path()
    if probe:
        try:
            output = run_engine([probe, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate",
                                 "-of", "csv=p=0", str(source.resolve())], timeout=20, cancel_check=cancel_check)
            rate = int(output.strip())
            if rate > 0:
                return rate
        except (OSError, RuntimeError, ValueError):
            pass
    return 48000


def process_audio(source: Path, destination: Path, fmt: str = "WAV", normalize: bool = True,
                  denoise: bool = False, start: float = 0, duration: float | None = None,
                  overwrite: bool = False, cancel_check: Callable[[], bool] | None = None,
                  isolate_voice: bool = False, *, deess: bool = False) -> Path:
    """``isolate_voice`` keeps speech and suppresses everything else with a neural
    filter; ``denoise`` only reduces steady hum and hiss."""
    if not source.is_file():
        raise FileNotFoundError("Choose an existing audio or video file")
    if fmt not in ENCODERS:
        raise ValueError("Choose WAV, MP3, FLAC, AAC, or OPUS")
    if not math.isfinite(start) or start < 0 or (duration is not None and (not math.isfinite(duration) or duration <= 0)):
        raise ValueError("Start must be non-negative; duration must be positive or empty")
    extension, codec = ENCODERS[fmt]
    if destination.suffix.lower() != extension:
        raise ValueError(f"{fmt} requires a {extension} destination")
    if destination.resolve() == source.resolve():
        raise ValueError("Choose a different output filename to keep the source")
    engine = get_ffmpeg_path()
    if not engine:
        raise RuntimeError("FFmpeg is missing. Run fetch_ffmpeg.ps1")
    if isolate_voice and not voice_isolation_model().is_file():
        raise RuntimeError("The voice isolation model is not installed. Add it in Preferences → Extra features, "
                           "or run setup_studio.ps1.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    reservations: set[Path] = set()
    output = reserve_output_path(destination, overwrite, reservations)
    try:
        with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".shadow-audio-") as td:
            temporary = Path(td) / ("audio" + extension)
            args = [engine, "-hide_banner", "-nostdin", "-y", "-abort_on", "empty_output"]
            if isolate_voice:
                # Keep scheduling consistent for the stateful speech model.
                args.extend(["-filter_threads", "1"])
            if start:
                args.extend(["-ss", str(start)])
            args.extend(["-i", str(source.resolve()), "-map", "0:a:0", "-vn"])
            filters = []
            if duration is not None:
                # The loudness analysis and render both receive the selected segment.
                filters.extend(["asetpts=PTS-STARTPTS", f"atrim=duration={duration}"])
            if isolate_voice:
                # RNNoise consumes 480-sample frames at 48 kHz. Pad the final
                # frame explicitly: short frames can corrupt native output.
                filters.append(f"aresample=48000,asetnsamples=n=480:p=1,arnndn=m={_filter_path(voice_isolation_model())}")
            if denoise:
                filters.extend(["highpass=f=65", "afftdn=nr=12:nf=-32:gs=5"])
            if deess:
                filters.append("deesser=i=0.32:m=0.5:f=0.5")
            if normalize:
                # Measure first. Digital silence has no finite integrated
                # loudness; applying dynamic gain to it can create NaNs.
                analysis_filter = ",".join([*filters, "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json"])
                diagnostic = run_engine([*args, "-af", analysis_filter, "-f", "null", "-"],
                                        timeout=3600, cancel_check=cancel_check)
                match = re.search(r'\{\s*"input_i".*?\}', diagnostic, re.S)
                if not match:
                    raise RuntimeError("FFmpeg did not return loudness measurements")
                measured = json.loads(match.group())
                keys = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
                values = [float(measured[key]) for key in keys]
                if all(math.isfinite(value) for value in values):
                    filters.append("loudnorm=I=-16:TP=-1.5:LRA=11:linear=true:"
                                   f"measured_I={values[0]}:measured_TP={values[1]}:measured_LRA={values[2]}:"
                                   f"measured_thresh={values[3]}:offset={values[4]}")
                    # Dynamic loudnorm runs at 192 kHz internally. Publish at the
                    # recording's sample rate (48 kHz for the speech model).
                    rate = 48000 if isolate_voice else _source_sample_rate(source, cancel_check)
                    filters.append(f"aresample={rate}")
            if filters:
                args.extend(["-af", ",".join(filters)])
            if duration is not None:
                # Neural isolation may have padded the final frame.
                args.extend(["-t", str(duration)])
            args.extend([*codec, str(temporary)])
            run_engine(args, timeout=3600, cancel_check=cancel_check)
            if not temporary.is_file() or temporary.stat().st_size < 16:
                raise RuntimeError("No audio was produced. Check the source has an audio track and the selected trim range.")
            check_cancel(cancel_check)
            return publish_output_file(temporary, output, overwrite, reservations)
    except RuntimeError as exc:
        detail = str(exc).casefold()
        if any(message in detail for message in ("empty output", "output file is empty", "matches no streams")):
            raise RuntimeError("No audio was produced. Check the source has an audio track and the selected trim range.") from exc
        raise
    finally:
        release_output_path(output, reservations)
