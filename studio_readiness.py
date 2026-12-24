"""Lightweight setup checks; installed resources do not imply a successful run."""
import importlib.util


def package_available(module):
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def speech_readiness():
    from speech_engine import default_voice
    from natural_speech import voice_ready
    voice = default_voice()
    if voice is None or not voice_ready(voice):
        return 'Missing voice model — install a voice in Preferences → Extra features'
    natural = voice.name.endswith('.voice.json')
    module, package = ('sherpa_onnx', 'sherpa-onnx') if natural else ('piper', 'piper-tts')
    engine = 'Kokoro' if natural else 'Piper'
    if not package_available(module):
        return f'{engine} package missing ({package}) — install requirements-studio.txt'
    return f'{engine} installed · selected voice: {voice.stem}'
