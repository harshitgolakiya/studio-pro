"""Catalog of optional local models and the explicit downloads that install them.

Nothing here runs during a conversion. A model is fetched only when the user
asks for it in Preferences → Extra features or runs a setup command.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import tempfile
from typing import Callable
import urllib.request

from studio_runtime import check_cancel, model_directories, model_directory, model_file

_HF = "https://huggingface.co"
_USER_AGENT = "Shadow-Studio-Setup"
KIND_LABELS = {"speech-ai": "AI Text to Speech", "office": "Documents & PDF", "translation": "Text & subtitle translation", "image-ai": "AI image tools", "whisper": "Transcription", "voice": "Voices", "ocr": "OCR scripts",
               "diarization": "Speaker labels",
               "denoise": "Voice isolation", "color": "Print color"}
IMAGE_MODELS = {"image-background": "u2netp.onnx", "image-background-quality": "birefnet-general-lite.onnx",
                "image-restore": "realesr-general-x4v3.onnx",
                "image-object": "lama_512_int8.onnx"}


def image_model_path(key: str) -> Path:
    return model_file(Path("image-ai") / IMAGE_MODELS[key])


@dataclass(frozen=True)
class ModelEntry:
    key: str
    kind: str
    label: str
    language: str  # human-readable coverage
    size_mb: int   # approximate download size
    folder: str    # install location below the model directory
    marker: str    # file whose presence means "installed"
    repo: str = ""                                  # Hugging Face repository to mirror into ``folder``
    files: tuple[tuple[str, str], ...] = ()         # (url, file name) pairs
    archive: tuple[str, str, str] | None = None     # (url, member suffix, saved file name)
    sha256: str = ""                                # for single-file entries
    bundle_archive: str = ""                       # full, self-contained model directory


def _voice(code: str, name: str, quality: str, language: str, size: int) -> ModelEntry:
    stem = f"{code}-{name}-{quality}"
    base = f"{_HF}/rhasspy/piper-voices/resolve/main/{code.split('_')[0]}/{code}/{name}/{quality}/"
    return ModelEntry(f"voice-{stem}", "voice", f"{language} — {name.title()}", language, size, "voices",
                      f"{stem}.onnx.json", files=((base + f"{stem}.onnx", f"{stem}.onnx"),
                                                  (base + f"{stem}.onnx.json", f"{stem}.onnx.json")))


def _whisper(name: str, repo: str, language: str, size: int) -> ModelEntry:
    return ModelEntry(f"whisper-{name}", "whisper", f"Whisper {name}", language, size, f"whisper-{name}",
                      "model.bin", repo=repo)


def _translation(source: str, target: str, repo: str, label: str, size: int) -> ModelEntry:
    return ModelEntry(f"translate-{source}-{target}", "translation", label, label, size,
                      f"translation/{source}-{target}", "model.bin", repo=repo)


LANGUAGE_NAMES = {"en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
                  "nl": "Dutch", "ru": "Russian", "ar": "Arabic", "zh": "Chinese", "hi": "Hindi",
                  "ja": "Japanese", "tr": "Turkish", "uk": "Ukrainian", "pl": "Polish", "ko": "Korean",
                  "pt": "Portuguese", "sv": "Swedish", "id": "Indonesian", "vi": "Vietnamese"}

_TO_ENGLISH = {"es": "gaudi/opus-mt-es-en-ctranslate2", "fr": "gaudi/opus-mt-fr-en-ctranslate2",
               "de": "gaudi/opus-mt-de-en-ctranslate2", "it": "gaudi/opus-mt-it-en-ctranslate2",
               "nl": "gaudi/opus-mt-nl-en-ctranslate2", "ru": "gaudi/opus-mt-ru-en-ctranslate2",
               "ar": "gaudi/opus-mt-ar-en-ctranslate2", "zh": "gaudi/opus-mt-zh-en-ctranslate2",
               "hi": "gaudi/opus-mt-hi-en-ctranslate2", "ja": "gaudi/opus-mt-ja-en-ctranslate2",
               "tr": "gaudi/opus-mt-tr-en-ctranslate2", "uk": "gaudi/opus-mt-uk-en-ctranslate2",
               "pl": "gaudi/opus-mt-pl-en-ctranslate2", "ko": "gaudi/opus-mt-ko-en-ctranslate2",
               "sv": "gaudi/opus-mt-sv-en-ctranslate2", "id": "gaudi/opus-mt-id-en-ctranslate2",
               "vi": "gaudi/opus-mt-vi-en-ctranslate2"}
_FROM_ENGLISH = {"es": "michaelfeil/ct2fast-opus-mt-en-es", "fr": "michaelfeil/ct2fast-opus-mt-en-fr",
                 "de": "gaudi/opus-mt-en-de-ctranslate2", "it": "ooeoeo/opus-mt-en-it-ct2-float16",
                 "ru": "ooeoeo/opus-mt-en-ru-ct2-float16", "ar": "ooeoeo/opus-mt-en-ar-ct2-float16",
                 "zh": "gaudi/opus-mt-en-zh-ctranslate2", "vi": "gaudi/opus-mt-en-vi-ctranslate2"}

_OCR_FILES = {"Cyrillic": "cyrillic_PP-OCRv5_rec_mobile", "East Slavic": "eslav_PP-OCRv5_rec_mobile",
              "Arabic": "arabic_PP-OCRv5_rec_mobile", "Devanagari": "devanagari_PP-OCRv5_rec_mobile",
              "Korean": "korean_PP-OCRv5_rec_mobile", "Thai": "th_PP-OCRv5_rec_mobile",
              "Greek": "el_PP-OCRv5_rec_mobile", "Tamil": "ta_PP-OCRv5_rec_mobile",
              "Telugu": "te_PP-OCRv5_rec_mobile"}

_SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"


def _ocr_entries() -> list[ModelEntry]:
    """OCR recognition models, with URLs and checksums taken from the installed OCR package."""
    try:
        import rapidocr
        import yaml
        listing = yaml.safe_load((Path(rapidocr.__file__).parent / "default_models.yaml").read_text(encoding="utf-8"))
        models = listing["onnxruntime"]["PP-OCRv5"]["rec"]
    except Exception:
        return []
    entries = []
    for language, name in _OCR_FILES.items():
        details = models.get(name)
        if details:
            entries.append(ModelEntry(f"ocr-{name}", "ocr", f"{language} text", language, 16, "ocr", f"{name}.onnx",
                                      files=((details["model_dir"], f"{name}.onnx"),), sha256=details.get("SHA256", "")))
    return entries


def catalog() -> list[ModelEntry]:
    from office_pack import office_download
    from ollama_speech import FEATURE_KEY, speech_model

    entries = [
        ModelEntry("image-background", "image-ai", "Background removal — U²-Netp", "Transparent PNG cutouts", 5,
                   "image-ai", IMAGE_MODELS["image-background"],
                   files=(("https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx", IMAGE_MODELS["image-background"]),),
                   sha256="309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8"),
        ModelEntry("image-background-quality", "image-ai", "High-detail background removal — BiRefNet", "Finer hair and subject edges", 224,
                   "image-ai", IMAGE_MODELS["image-background-quality"],
                   files=(("https://github.com/danielgatis/rembg/releases/download/v0.0.0/BiRefNet-general-bb_swin_v1_tiny-epoch_232.onnx",
                           IMAGE_MODELS["image-background-quality"]),),
                   sha256="5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333"),
        ModelEntry("image-restore", "image-ai", "AI Restore — Real-ESRGAN", "Photo restoration and enlargement", 5,
                   "image-ai", IMAGE_MODELS["image-restore"],
                   files=((f"{_HF}/thisismert/real-esrgan-onnx/resolve/238b42ef61dcf2cd2c8b3632208ae29b847f194d/onnx/realesr-general-x4v3.onnx",
                           IMAGE_MODELS["image-restore"]),),
                   sha256="5518a106453e751655edc12f208973207ab8355d0cafc1816b8a9041b01810dd"),
        ModelEntry("image-object", "image-ai", "Object removal — LaMa", "Fill a painted area in an image", 62,
                   "image-ai", IMAGE_MODELS["image-object"],
                   files=((f"{_HF}/g-ronimo/lama/resolve/386a67cedf9b8bb4fe76798c10c8d77abc0a5cc8/lama_512_int8.onnx",
                           IMAGE_MODELS["image-object"]),),
                   sha256="cab19978adc306622fe37ef60d4a52103b99c98141d499c2a2366a7ed1255dbe"),
        ModelEntry('voice-kokoro-v1', 'voice', 'Natural English voices — Kokoro', 'English (US / UK)',
                   350, 'kokoro-v1', 'model.onnx', bundle_archive=_SHERPA + 'tts-models/kokoro-multi-lang-v1_0.tar.bz2'),
        _voice("en_US", "lessac", "medium", "English (US)", 64),
        _whisper("base.en", "Systran/faster-whisper-base.en", "English only", 145),
        _whisper("base", "Systran/faster-whisper-base", "99 languages, fastest", 145),
        _whisper("small", "Systran/faster-whisper-small", "99 languages, balanced", 485),
        _whisper("medium", "Systran/faster-whisper-medium", "99 languages, accurate", 1530),
        _whisper("large-v3-turbo", "deepdml/faster-whisper-large-v3-turbo-ct2", "99 languages, best accuracy", 1620),
        *_ocr_entries(),
    ]
    speech = speech_model()
    if speech:
        entries.insert(0, ModelEntry(FEATURE_KEY, "speech-ai", f"{speech.name} · Ollama",
                                     f"{speech.language} · Offline", speech.size_mb, "ollama-speech",
                                     speech.manifest_path.as_posix()))
    office = office_download()
    if office:
        entries.insert(0, ModelEntry("office-libreoffice", "office", "Office conversion — LibreOffice",
                                     "Layout previews and conversions for Word, Excel and PowerPoint",
                                     office.size_mb, "libreoffice", office.filename,
                                     files=((office.url, office.filename),), sha256=office.sha256))
    for code, repo in _TO_ENGLISH.items():
        entries.append(_translation(code, "en", repo, f"{LANGUAGE_NAMES[code]} → English", 150))
    for code, repo in _FROM_ENGLISH.items():
        entries.append(_translation("en", code, repo, f"English → {LANGUAGE_NAMES[code]}", 150))
    entries += [
        ModelEntry("diarization-segmentation", "diarization", "Speaker change detection", "Any language", 7,
                   "diarization", "segmentation.onnx",
                   archive=(_SHERPA + "speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
                            "/model.onnx", "segmentation.onnx")),
        ModelEntry("diarization-embedding", "diarization", "Speaker voice matching", "Any language", 38,
                   "diarization", "embedding.onnx",
                   files=((_SHERPA + "speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
                           "embedding.onnx"),)),
        ModelEntry("denoise-speech", "denoise", "Speech isolation (RNNoise)", "Any language", 1, "denoise", "sh.rnnn",
                   files=(("https://raw.githubusercontent.com/GregorR/rnnoise-models/master/"
                           "somnolent-hogwash-2018-09-01/sh.rnnn", "sh.rnnn"),)),
        ModelEntry("color-cmyk", "color", "Generic CMYK press profile (Ghostscript)", "Print", 1, "color",
                   "default_cmyk.icc",
                   files=(("https://raw.githubusercontent.com/ArtifexSoftware/ghostpdl/master/iccprofiles/"
                           "default_cmyk.icc", "default_cmyk.icc"),)),
    ]
    return entries


def find_entry(key: str) -> ModelEntry:
    for entry in catalog():
        if entry.key == key:
            return entry
    raise ValueError(f"Unknown model: {key}")


def entry_path(entry: ModelEntry) -> Path:
    if entry.kind == "speech-ai":
        from ollama_speech import models_folder
        return models_folder()
    if entry.kind == "office":
        from studio_runtime import find_libreoffice, managed_office_root
        return Path(find_libreoffice() or managed_office_root())
    roots = model_directories(model_directory())
    return next((root / entry.folder for root in roots if _ready(entry, root / entry.folder)), roots[0] / entry.folder)


def is_installed(entry: ModelEntry) -> bool:
    if entry.kind == "office":
        return entry_path(entry).is_file()
    return _ready(entry, entry_path(entry))


def _ready(entry: ModelEntry, folder: Path) -> bool:
    if entry.bundle_archive:
        return all((folder / name).exists() for name in ('model.onnx', 'voices.bin', 'tokens.txt', 'espeak-ng-data', 'voices/af_heart.voice.json'))
    required = (entry.marker, "source.spm", "target.spm") if entry.kind == "translation" else (entry.marker,)
    return all((folder / name).is_file() for name in required)


def is_bundled(entry: ModelEntry) -> bool:
    if entry.kind == "speech-ai":
        return False
    if entry.kind == "office":
        from studio_runtime import managed_office_root, office_executable
        return entry_path(entry) != office_executable(managed_office_root()).resolve()
    roots = model_directories(model_directory())
    return len(roots) > 1 and entry_path(entry) == roots[-1] / entry.folder


def _owned_files(entry: ModelEntry) -> list[Path]:
    """Files this entry placed in a folder it shares with other entries."""
    folder = entry_path(entry)
    names = [name for _, name in entry.files]
    if entry.archive:
        names.append(entry.archive[2])
    return [folder / name for name in names]


def installed_bytes(entry: ModelEntry) -> int:
    if not is_installed(entry):
        return 0
    if entry.kind == "office":
        from studio_runtime import managed_office_root

        if is_bundled(entry):
            return 0
        files = managed_office_root().rglob("*")
    elif entry.repo or entry.bundle_archive or entry.kind == "speech-ai":
        files = entry_path(entry).rglob("*")
    else:
        files = _owned_files(entry)
    total = 0
    for path in files:
        try:
            if not path.is_symlink() and path.is_file():
                total += path.stat().st_size
        except OSError:
            continue
    return total


def remove(entry: ModelEntry) -> None:
    """Delete an installed model. Only paths inside the model directory are touched."""
    if entry.kind == "speech-ai":
        from ollama_speech import remove_speech_model, speech_model
        speech = speech_model()
        if speech:
            remove_speech_model(speech)
        return
    if entry.kind == "office":
        from office_pack import remove_managed_office
        remove_managed_office()
        return
    folder = entry_path(entry).resolve()
    root = model_directories(model_directory())[0].resolve()
    if root not in folder.parents:
        raise ValueError("Only models in the writable model folder can be removed.")
    if entry.repo or entry.bundle_archive:
        if folder.is_dir():
            shutil.rmtree(folder)
    else:
        for path in _owned_files(entry):
            path.unlink(missing_ok=True)


def _download(url: str, destination: Path, sha256: str = "", label: str = "",
              progress: Callable[[str], None] | None = None,
              cancel_check: Callable[[], bool] | None = None, *, download_progress=None) -> None:
    """Stream to a ``.download`` sibling, verify, then move into place."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".download", delete=False) as stream:
        temporary = Path(stream.name)
    digest = hashlib.sha256()
    try:
        request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
        with urllib.request.urlopen(request, timeout=60) as response, temporary.open("wb") as stream:
            total = int(response.headers.get("Content-Length") or 0)
            received, reported = 0, -1
            while chunk := response.read(1024 * 256):
                check_cancel(cancel_check)
                stream.write(chunk)
                digest.update(chunk)
                received += len(chunk)
                percent = int(received * 100 / total) if total else received // (1024 * 1024)
                if percent != reported:
                    reported = percent
                    if download_progress:
                        download_progress(f"Downloading {label or destination.name}", received, total)
                    elif progress:
                        progress(f"Downloading {label or destination.name}: "
                                 + (f"{percent}%" if total else f"{percent} MB"))
        if sha256 and digest.hexdigest().lower() != sha256.lower():
            raise RuntimeError(f"Checksum mismatch for {destination.name}; the download was discarded")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def _repository_files(repo: str) -> list[str]:
    request = urllib.request.Request(f"{_HF}/api/models/{repo}", headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        listing = json.load(response)
    names = [item["rfilename"] for item in listing.get("siblings", [])]
    return [name for name in names if not name.startswith(".") and name.lower() != "readme.md"]


def install(entry: ModelEntry, progress: Callable[[str], None] | None = None,
            cancel_check: Callable[[], bool] | None = None, *, download_progress=None) -> Path:
    """Download one model. A partial install never leaves the marker file behind."""
    check_cancel(cancel_check)
    if entry.kind == "speech-ai":
        from ollama_speech import install_speech_model, speech_model
        speech = speech_model()
        if not speech:
            raise RuntimeError("This AI voice is unavailable on this device.")
        return install_speech_model(speech, progress, cancel_check, download_progress=download_progress)
    if entry.kind == "office":
        from office_pack import install_office
        return install_office(progress, cancel_check, download_progress=download_progress).parent
    if is_installed(entry):
        return entry_path(entry)
    folder = model_directories(model_directory())[0] / entry.folder
    try:
        if entry.bundle_archive:
            with tempfile.TemporaryDirectory(prefix='shadow-voice-pack-') as td:
                packed = Path(td) / 'voices.tar.bz2'
                _download(entry.bundle_archive, packed, label=entry.label, progress=progress,
                          cancel_check=cancel_check, download_progress=download_progress)
                if progress:
                    progress(f"Installing {entry.label}…")
                extracted = Path(td) / 'unpacked'
                with tarfile.open(packed) as archive:
                    archive.extractall(extracted, filter='data')
                source = next(extracted.glob('*/model.onnx'), None)
                if source is None:raise RuntimeError('Voice pack has no model.onnx')
                from natural_speech import install_voice_descriptors
                install_voice_descriptors(source.parent)
                folder.mkdir(parents=True, exist_ok=True)
                for path in sorted(source.parent.rglob('*'), key=lambda p:p.name == entry.marker):
                    check_cancel(cancel_check)
                    relative = path.relative_to(source.parent)
                    target = folder / relative
                    if path.is_dir():target.mkdir(parents=True, exist_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(path, target)
        elif entry.repo:
            names = _repository_files(entry.repo)
            if entry.marker not in names:
                raise RuntimeError(f"{entry.repo} does not provide {entry.marker}")
            # The marker goes last so an interrupted install is not mistaken for a complete one.
            for name in sorted(names, key=lambda item: item == entry.marker):
                _download(f"{_HF}/{entry.repo}/resolve/main/{name}", folder / name, label=f"{entry.label} ({name})",
                          progress=progress, cancel_check=cancel_check, download_progress=download_progress)
        elif entry.archive:
            url, member_suffix, saved = entry.archive
            with tempfile.TemporaryDirectory(prefix="shadow-model-") as td:
                packed = Path(td) / "model.tar.bz2"
                _download(url, packed, label=entry.label, progress=progress,
                          cancel_check=cancel_check, download_progress=download_progress)
                if progress:
                    progress(f"Installing {entry.label}…")
                with tarfile.open(packed) as archive:
                    member = next((m for m in archive if m.isfile() and ("/" + m.name).endswith(member_suffix)), None)
                    if member is None:
                        raise RuntimeError(f"{entry.label}: the download does not contain {member_suffix}")
                    folder.mkdir(parents=True, exist_ok=True)
                    temporary = folder / (saved + ".download")
                    try:
                        with archive.extractfile(member) as source, temporary.open("wb") as stream:
                            shutil.copyfileobj(source, stream)
                        temporary.replace(folder / saved)
                    finally:
                        temporary.unlink(missing_ok=True)
        else:
            for url, name in sorted(entry.files, key=lambda item: item[1] == entry.marker):
                _download(url, folder / name, sha256=entry.sha256, label=entry.label,
                          progress=progress, cancel_check=cancel_check, download_progress=download_progress)
    except OSError as exc:
        raise RuntimeError(f"Could not download {entry.label}. Check the internet connection and try again. ({exc})")
    if not is_installed(entry):
        raise RuntimeError(f"{entry.label} did not install correctly")
    return folder
