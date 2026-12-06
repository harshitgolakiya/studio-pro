from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import wave

import ollama_speech
from spoken_numbers import expand_english_numbers


class OllamaSpeechTests(unittest.TestCase):
    def test_english_number_expansion_preserves_sign_precision_and_non_targets(self):
        self.assertEqual(
            expand_english_numbers("Growth was -3.50%. Pay $1,250.01, then $.50 and $1."),
            "Growth was minus three point five zero percent. "
            "Pay one thousand two hundred fifty dollars and one cent, then fifty cents and one dollar.",
        )
        intact = "Meet at 8:30. See v2.1.5, C$15, $1.234, $1,25, 5%+6%, https://example.test/$25 and `$1`."
        self.assertEqual(expand_english_numbers(intact), intact)

    def test_ollama_voice_selection_follows_device_support(self):
        with patch("ollama_speech.sys.platform", "win32"), patch("ollama_speech.platform.machine", return_value="AMD64"):
            self.assertEqual(ollama_speech.speech_model().tag, "lfm3-audio:2b-q4_K_M")
        with patch("ollama_speech.sys.platform", "darwin"), patch("ollama_speech.platform.machine", return_value="arm64"):
            with patch("ollama_speech.platform.mac_ver", return_value=("14.4", (), "")):
                self.assertEqual(ollama_speech.speech_model().tag, "phonon:31m-en")
            with patch("ollama_speech.platform.mac_ver", return_value=("13.6", (), "")):
                self.assertIsNone(ollama_speech.speech_model())

    def test_optional_model_uses_separate_storage_and_skips_repeat_download(self):
        model = ollama_speech.SpeechModel("test:1", "Test", "English", 1)
        with TemporaryDirectory() as folder, patch("ollama_speech.model_directory", return_value=Path(folder)), \
             patch("ollama_speech._speech_port", return_value=1234), patch("ollama_speech.pull_model") as pull, \
             patch("ollama_speech.stop_runtime") as stop:
            def publish(*args, **kwargs):
                model.manifest.parent.mkdir(parents=True)
                model.manifest.touch()
            pull.side_effect = publish
            self.assertEqual(ollama_speech.install_speech_model(model), Path(folder).resolve() / "ollama-speech")
            ollama_speech.install_speech_model(model)
            pull.assert_called_once_with("test:1", None, None, port=1234)
            unrelated = Path(folder) / "kokoro-v1"
            unrelated.mkdir()
            ollama_speech.remove_speech_model(model)
            self.assertFalse(model.manifest.exists())
            self.assertTrue(unrelated.exists())
            stop.assert_called_once()

    def test_speech_stream_stitches_sections_into_wav_and_preserves_existing_output_on_error(self):
        model = Mock(tag="test:1")
        model.manifest.is_file.return_value = True
        sections = []

        @contextmanager
        def response(path, payload, **kwargs):
            self.assertEqual(path, "/v1/audio/speech")
            self.assertEqual(kwargs["port"], 1234)
            self.assertEqual(payload["response_format"], "pcm")
            sections.append(payload["input"])
            stream = Mock()
            stream.getheader.return_value = "application/octet-stream"
            stream.read.side_effect = [b"\x01", b"\x00", b""]
            yield stream

        with TemporaryDirectory() as folder, patch("ollama_speech._speech_port", return_value=1234), \
             patch("ollama_speech._request", side_effect=response) as request:
            output = Path(folder) / "speech.wav"
            ollama_speech.synthesize_ollama_speech("First paragraph.\n\nSecond paragraph.", output, model)
            self.assertEqual(sections, ["First paragraph.", "Second paragraph."])
            with wave.open(str(output), "rb") as audio:
                self.assertEqual(audio.getparams()[:4], (1, 2, 24000, 6242))
                self.assertEqual(audio.readframes(1), b"\x01\x00")
                audio.setpos(6241)
                self.assertEqual(audio.readframes(1), b"\x01\x00")
            ollama_speech.synthesize_ollama_speech("One.\n\nTwo.", output, model,
                                                  paragraph_pause=1.25, overwrite=True)
            with wave.open(str(output), "rb") as audio:
                self.assertEqual(audio.getnframes(), 30002)
            narration = "The budget is $1,250 and growth is 3.5%."
            ollama_speech.synthesize_ollama_speech(narration, output, model, overwrite=True)
            self.assertEqual(sections[-1], narration)
            ollama_speech.synthesize_ollama_speech(narration, output, model, english_numbers=True, overwrite=True)
            self.assertEqual(sections[-1], "The budget is one thousand two hundred fifty dollars and growth is three point five percent.")
            previous = output.read_bytes()
            request.side_effect = RuntimeError("interrupted stream")
            with self.assertRaisesRegex(RuntimeError, "interrupted stream"):
                ollama_speech.synthesize_ollama_speech("Replacement.", output, model, overwrite=True)
            self.assertEqual(output.read_bytes(), previous)
