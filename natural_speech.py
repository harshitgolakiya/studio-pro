"""Kokoro voices using the existing local sherpa-onnx runtime."""
import json
from pathlib import Path
import re
import textwrap
import wave

VOICES = {
    'af_heart': (3, 'Heart · US female'), 'am_michael': (16, 'Michael · US male'),
    'bf_emma': (21, 'Emma · UK female'), 'bm_daniel': (24, 'Daniel · UK male'),
}
_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?。！？])\s+")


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
        return valid and all((root / name).exists() for name in ('model.onnx','voices.bin','tokens.txt','espeak-ng-data','lexicon-us-en.txt','lexicon-gb-en.txt'))
    return path.is_file() and Path(str(path) + '.json').is_file()


def voice_label(path):
    path = Path(path)
    if path.name.endswith('.voice.json'):
        return json.loads(path.read_text(encoding='utf-8'))['label']
    return None


def speech_chunks(text, *, limit=800):
    # Keep paragraph breaks and sentence punctuation; split only oversized paragraphs.
    chunks = []
    for paragraph in _PARAGRAPH_BREAK.split(text.strip()):
        if len(paragraph) <= limit:
            if paragraph.strip():
                chunks.append(paragraph)
        else:
            current = ''
            for sentence in _SENTENCE_BREAK.split(paragraph):
                for piece in textwrap.wrap(sentence, width=limit, replace_whitespace=False):
                    if current and len(current) + len(piece) + 1 > limit:
                        chunks.append(current);current = ''
                    current = (current + ' ' + piece).strip()
            if current:chunks.append(current)
    return chunks


def speech_plan(text, *, limit=800):
    """Pair each chunk with a pause before it, based on the source boundary."""
    plan = []
    for paragraph in _PARAGRAPH_BREAK.split(text.strip()):
        for index, chunk in enumerate(speech_chunks(paragraph, limit=limit)):
            if not plan:
                pause = 0.0
            elif index == 0:
                pause = 0.26
            else:
                pause = 0.09 if plan[-1][0].rstrip("\"'”’)]").endswith((".", "!", "?", "。", "！", "？")) else 0.03
            plan.append((chunk, pause))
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
    sentence_end = max((match.start() for match in _SENTENCE_BREAK.finditer(sample)), default=0)
    if sentence_end >= min(40, limit):
        return sample[:sentence_end].rstrip()
    if text[limit].isspace() or sample[-1].isspace():
        return sample.rstrip()
    words = sample.rsplit(maxsplit=1)
    return words[0].rstrip() if len(words) == 2 else sample.rstrip()


def synthesize_kokoro(text, temporary, voice_path, speed, cancel_check, progress):
    import sherpa_onnx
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
    chunks = speech_plan(text, limit=480)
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
