"""Download and run an optional local text-to-speech model."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import platform
import shutil
import sys
import wave

from local_ai_text import _json, _request, pull_model
from natural_speech import DEFAULT_PARAGRAPH_PAUSE, speech_plan, write_speech_pause
from ollama_runtime import find_runtime, install_runtime, runtime_package, start_runtime, stop_runtime
from spoken_numbers import expand_english_numbers
from studio_runtime import StagedOutput, check_cancel, model_directories


FEATURE_KEY = "voice-ollama"
_SAMPLE_RATE = 24_000


@dataclass(frozen=True)
class SpeechModel:
    tag: str
    name: str
    language: str
    size_mb: int

    @property
    def voice_label(self) -> str:
        return f"{self.name} · Local AI"

    @property
    def manifest_path(self) -> Path:
        name, tag = self.tag.split(":")
        return Path("manifests") / "registry.ollama.ai" / "library" / name / tag

    @property
    def manifest(self) -> Path:
        return models_folder() / self.manifest_path


def speech_model() -> SpeechModel | None:
    machine = platform.machine().lower()
    if sys.platform == "darwin" and machine in {"arm64", "aarch64"}:
        major = platform.mac_ver()[0].partition(".")[0]
        if major.isdecimal() and int(major) >= 14:
            return SpeechModel("phonon:31m-en", "Phonon", "English narration", 104)
    if sys.platform == "win32" and machine in {"amd64", "x64", "x86_64"}:
        return SpeechModel("lfm3-audio:2b-q4_K_M", "LFM3 Audio", "Multilingual narration", 1700)
    return None


def models_folder() -> Path:
    # The first root is writable in the installed app; bundled models are read-only.
    return model_directories()[0].resolve() / "ollama-speech"


def download_description(model: SpeechModel) -> str:
    package = runtime_package()
    description = f"About {model.size_mb:,} MB for the voice model."
    if package and not find_runtime():
        description += f" First-time setup also downloads Ollama ({package[2] / 1_000_000:,.0f} MB)."
    return description


def _speech_port(progress=None, cancel_check=None, *, allow_download=False, download_progress=None) -> int:
    check_cancel(cancel_check)
    folder = models_folder()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise RuntimeError(f"Shadow could not create the AI voice folder at {folder}. Check write access to that location.") from exc
    executable = find_runtime()
    if executable:
        try:
            port = start_runtime(executable, cancel_check, models_directory=folder)
            raw = _json("/api/version", cancel_check=cancel_check, port=port).get("version", "")
            version = tuple(int(part) for part in raw.lstrip("v").split("-", 1)[0].split("."))
            if version >= (0, 40, 13):
                return port
        except (AttributeError, OSError, ValueError, RuntimeError):
            check_cancel(cancel_check)
        stop_runtime(folder)
    if not allow_download:
        raise RuntimeError("Open Preferences → Extra features to download or repair AI Text to Speech.")
    executable = install_runtime(progress, cancel_check, download_progress=download_progress)
    if progress:
        progress("Starting Ollama…")
    return start_runtime(executable, cancel_check, models_directory=folder)


def install_speech_model(model: SpeechModel, progress=None, cancel_check=None, *, download_progress=None) -> Path:
    check_cancel(cancel_check)
    if progress:
        progress("Checking the Ollama runtime…")
    port = _speech_port(progress, cancel_check, allow_download=True, download_progress=download_progress)
    if not model.manifest.is_file():
        if progress:
            progress("Preparing voice model download…")
        pull_model(model.tag, progress, cancel_check, port=port, download_progress=download_progress)
    if not model.manifest.is_file():
        raise RuntimeError("Ollama did not finish installing the voice model.")
    return models_folder()


def remove_speech_model(model: SpeechModel) -> None:
    folder = models_folder()
    if folder.resolve() != folder:
        raise ValueError("The AI speech folder must be inside Shadow’s model directory.")
    if model.manifest.is_file():
        stop_runtime(folder)
        shutil.rmtree(folder)


def synthesize_ollama_speech(text, destination, model, *, english_numbers=False,
                            paragraph_pause=DEFAULT_PARAGRAPH_PAUSE, overwrite=False,
                            cancel_check=None, progress=None, deess=False):
    if english_numbers:
        text = expand_english_numbers(text)
    plan = speech_plan(text, limit=1500, paragraph_pause=paragraph_pause)
    if not plan:
        raise ValueError("Enter text to speak.")
    if not model.manifest.is_file():
        raise RuntimeError("Download the AI voice from Preferences → Extra features.")
    port = _speech_port(progress, cancel_check)
    with StagedOutput(destination, overwrite=overwrite) as stage:
        pcm_path = stage.path.with_name("raw-voice.wav") if deess else stage.path
        with wave.open(str(pcm_path), "wb") as wav:
            wav.setparams((1, 2, _SAMPLE_RATE, 0, "NONE", "not compressed"))
            for index, (chunk, pause) in enumerate(plan, start=1):
                check_cancel(cancel_check)
                if progress:
                    progress(f"Generating AI speech {index}/{len(plan)}…")
                write_speech_pause(wav, pause, 1.0)
                request = {"model": model.tag, "input": chunk, "response_format": "pcm"}
                with _request("/v1/audio/speech", request, cancel_check=cancel_check, timeout=180, port=port) as response:
                    media_type = response.getheader("Content-Type", "").split(";", 1)[0].lower()
                    if media_type not in {"audio/pcm", "audio/l16", "application/octet-stream"}:
                        raise RuntimeError("Ollama returned an unexpected audio format.")
                    pending = b""
                    written = 0
                    while block := response.read(64 * 1024):
                        check_cancel(cancel_check)
                        pcm = pending + block
                        boundary = len(pcm) // 2 * 2
                        wav.writeframesraw(pcm[:boundary])
                        pending = pcm[boundary:]
                        written += boundary
                    if pending or not written:
                        raise RuntimeError("Ollama returned incomplete audio.")
            check_cancel(cancel_check)
        if deess:
            from audio_tools import process_audio

            if progress:
                progress("Softening sharp S sounds…")
            process_audio(pcm_path, stage.path, "WAV", normalize=False,
                          cancel_check=cancel_check, deess=True)
    return stage.output
