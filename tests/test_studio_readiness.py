from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from studio_readiness import speech_readiness


class StudioReadinessTests(unittest.TestCase):
    def test_natural_voice_does_not_require_piper(self):
        with patch('speech_engine.default_voice', return_value=Path('af_heart.voice.json')), \
             patch('natural_speech.voice_ready', return_value=True), \
             patch('studio_readiness.package_available', side_effect=lambda name: name == 'sherpa_onnx'):
            self.assertIn('Kokoro installed', speech_readiness())

    def test_missing_runtime_and_voice_have_actionable_messages(self):
        with patch('speech_engine.default_voice', return_value=None):
            self.assertIn('Extra features', speech_readiness())
        with patch('speech_engine.default_voice', return_value=Path('en_voice.onnx')), \
             patch('natural_speech.voice_ready', return_value=True), \
             patch('studio_readiness.package_available', return_value=False):
            self.assertIn('Piper package missing', speech_readiness())

    def test_partial_translation_install_is_not_offered(self):
        from translation_engine import installed_pairs
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pair = root / 'translation' / 'en-es'
            pair.mkdir(parents=True)
            for name in ('model.bin', 'source.spm'):
                (pair / name).write_bytes(b'fixture')
            with patch('translation_engine.model_directories', return_value=[root]):
                self.assertEqual(installed_pairs(), [])
                for name in ('target.spm', 'config.json'):
                    (pair / name).write_bytes(b'fixture')
                self.assertEqual(installed_pairs(), [('en', 'es')])

    def test_missing_synthesis_packages_produce_setup_guidance_without_output(self):
        from natural_speech import synthesize_kokoro
        from speech_engine import synthesize_speech
        with tempfile.TemporaryDirectory() as td:
            output = Path(td) / 'voice.wav'
            with patch.dict('sys.modules', {'sherpa_onnx': None}):
                with self.assertRaisesRegex(RuntimeError, 'Kokoro speech engine is missing'):
                    synthesize_kokoro('hello', output, Path('voice.voice.json'), 1, None, None)
            with patch.dict('sys.modules', {'piper': None}), patch('natural_speech.voice_ready', return_value=True):
                with self.assertRaisesRegex(RuntimeError, 'Piper speech engine is missing'):
                    synthesize_speech('hello', output, voice_path=Path('en_voice.onnx'))
            self.assertFalse(output.exists())
