"""Kokoro voices using the existing local sherpa-onnx runtime."""
import json
from bisect import bisect_right
from pathlib import Path
import re
import wave

VOICES = {
    'af_heart': (3, 'Heart · US female'), 'am_michael': (16, 'Michael · US male'),
    'bf_emma': (21, 'Emma · UK female'), 'bm_daniel': (24, 'Daniel · UK male'),
}
_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
_SENTENCE_BREAK = re.compile(r"""(?P<mark>[.!?。！？])["'”’»）)\]]*""")
_ABBREVIATION = re.compile(
    r"(?<!\w)(?:(?:mr|mrs|ms|mx|dr|prof|sr|jr|st|vs|e\.g|i\.e|a\.m|p\.m)|[a-z](?:\.[a-z])*)\.$",
    re.IGNORECASE,
)
_CLAUSE_BREAK = re.compile(r"[,;:—–](?=\s)|[，；：]")
_SPACE = re.compile(r"\s+")
DEFAULT_PARAGRAPH_PAUSE = 0.26


def install_voice_descriptors(folder):
    folder = Path(folder) / 'voices'
    folder.mkdir(parents=True, exist_ok=True)
    for name, (speaker, label) in VOICES.items():
        (folder / f'{name}.voice.json').write_text(json.dumps({'engine':'kokoro', 'speaker_id':speaker,
                                                            'label':label + ' · Natural'}), encoding='utf-8')


def voice_ready(path):
    path = Path(path)
    if path.name.endswith('.voice.json'):
        root = path.parent.parent
        try:
            metadata = json.loads(path.read_text(encoding='utf-8'))
            valid = metadata.get('engine') == 'kokoro' and type(metadata.get('speaker_id')) is int and 0 <= metadata['speaker_id'] < 28 and isinstance(metadata.get('label'), str)
        except (OSError, ValueError, AttributeError):return False
        return valid and (root / 'espeak-ng-data').is_dir() and all(
            (root / name).is_file() and (root / name).stat().st_size > 0
            for name in ('model.onnx','voices.bin','tokens.txt','lexicon-us-en.txt','lexicon-gb-en.txt'))
    return path.is_file() and path.stat().st_size > 0 and Path(str(path) + '.json').is_file()


def voice_label(path):
    path = Path(path)
    if path.name.endswith('.voice.json'):
        return json.loads(path.read_text(encoding='utf-8'))['label']
    return None


def _sentence_ends(text):
    for match in _SENTENCE_BREAK.finditer(text):
        mark = match.group("mark")
        if mark in ".!?" and match.end() < len(text) and not text[match.end()].isspace():
            continue
        if mark == ".":
            end = match.start() + 1
            if _ABBREVIATION.search(text, max(0, end - 20), end):
                continue
        yield match.end()


def speech_chunks(text, *, limit=800):
    return [chunk for chunk, _ in speech_plan(text, limit=limit)]


def _last_boundary(ends, cutoff, minimum):
    index = bisect_right(ends, cutoff) - 1
    if index >= 0 and ends[index] >= minimum:
        return ends[index]
    return None


def _paragraph_plan(paragraph, limit):
    sentence_ends = list(_sentence_ends(paragraph))
    clause_ends = [match.end() for match in _CLAUSE_BREAK.finditer(paragraph)]
    start = 0
    pause = 0.0
    while len(paragraph) - start > limit:
        cutoff = start + limit
        minimum = start + max(1, limit // 2)
        end = _last_boundary(sentence_ends, cutoff, minimum)
        next_pause = 0.09
        if end is None:
            end = _last_boundary(clause_ends, cutoff, minimum)
            next_pause = 0.06
        if end is None:
            end = max((space.start() for space in _SPACE.finditer(paragraph, start + 1, cutoff + 1)),
                      default=cutoff)
            next_pause = 0.03
        yield paragraph[start:end].rstrip(), pause
        space = _SPACE.match(paragraph, end)
        start = space.end() if space else end
        pause = next_pause
    if start < len(paragraph):
        yield paragraph[start:], pause


def speech_plan(text, *, limit=800, paragraph_pause=DEFAULT_PARAGRAPH_PAUSE):
    """Pair each chunk with a pause before it, based on the source boundary."""
    plan = []
    if limit < 1:
        raise ValueError("Speech chunk limit must be positive.")
    for paragraph in _PARAGRAPH_BREAK.split(text.strip()):
        paragraph = paragraph.strip()
        for index, (chunk, pause) in enumerate(_paragraph_plan(paragraph, limit)):
            plan.append((chunk, paragraph_pause if plan and index == 0 else pause))
    return plan


def write_speech_pause(wav, seconds, speed):
    if seconds and wav.getnframes():
        frames = round(wav.getframerate() * seconds / speed)
        frame_width = wav.getsampwidth() * wav.getnchannels()
        silent_byte = b"\x80" if wav.getsampwidth() == 1 else b"\x00"
        wav.writeframes(silent_byte * (frames * frame_width))


def preview_script(text, limit=400):
    text = text.strip()
    if len(text) <= limit:
        return text
    sample = text[:limit]
    sentence_end = max((end for end in _sentence_ends(text[:limit + 1]) if end <= limit), default=0)
    if sentence_end >= min(40, limit):
        return sample[:sentence_end].rstrip()
    if text[limit].isspace() or sample[-1].isspace():
        return sample.rstrip()
    words = sample.rsplit(maxsplit=1)
    return words[0].rstrip() if len(words) == 2 else sample.rstrip()


def synthesize_kokoro(text, temporary, voice_path, speed, cancel_check, progress, *,
                      paragraph_pause=DEFAULT_PARAGRAPH_PAUSE):
    try:
        import sherpa_onnx
    except ImportError as exc:
        raise RuntimeError('The Kokoro speech engine is missing. Install requirements-studio.txt, then reopen the app.') from exc
    import numpy as np
    from studio_runtime import check_cancel
    metadata = json.loads(Path(voice_path).read_text(encoding='utf-8'))
    root = Path(voice_path).parent.parent
    lexicon = root / ('lexicon-gb-en.txt' if Path(voice_path).name.startswith('b') else 'lexicon-us-en.txt')
    config = sherpa_onnx.OfflineTtsConfig(model=sherpa_onnx.OfflineTtsModelConfig(
        kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(model=str(root/'model.onnx'), voices=str(root/'voices.bin'),
                                                  tokens=str(root/'tokens.txt'), data_dir=str(root/'espeak-ng-data'),
                                                  lexicon=str(lexicon), lang='en'), num_threads=2), max_num_sentences=1)
    if not config.validate():raise RuntimeError('Natural voice pack is incomplete. Reinstall it in Preferences → Extra features.')
    if progress:progress('Loading natural voice…')
    engine = sherpa_onnx.OfflineTts(config)
    chunks = speech_plan(text, limit=480, paragraph_pause=paragraph_pause)
    with wave.open(str(temporary), 'wb') as wav:
        wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(engine.sample_rate)
        for index, (chunk, pause) in enumerate(chunks):
            check_cancel(cancel_check)
            if progress:progress(f'Generating natural speech {index+1}/{len(chunks)}…')
            audio = engine.generate(chunk, sid=int(metadata['speaker_id']), speed=speed,
                                    callback=lambda samples, fraction:0 if cancel_check and cancel_check() else 1)
            check_cancel(cancel_check)
            samples = np.asarray(audio.samples, dtype=np.float32)
            if not samples.size or not np.isfinite(samples).all():raise RuntimeError('The voice produced invalid audio.')
            write_speech_pause(wav, pause, speed)
            wav.writeframes((np.clip(samples,-1,1)*32767).astype('<i2').tobytes())
