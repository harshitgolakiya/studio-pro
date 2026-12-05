import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch
import wave

from cloud_speech import CLOUD_VOICES, check_elevenlabs_connection, synthesize_cloud_speech
from studio_runtime import StudioCancelled


class CloudSpeechTests(unittest.TestCase):
    def test_connection_checks_subscription_without_generating_audio(self):
        response = Mock(status=200)
        response.read.return_value = b'{"tier":"free"}'
        with patch("cloud_speech.HTTPSConnection") as connect:
            connection = connect.return_value
            connection.getresponse.return_value = response
            self.assertEqual(check_elevenlabs_connection(" test-key "), "free")
            connection.request.assert_called_once_with(
                "GET", "/v1/user/subscription", headers={"xi-api-key": "test-key"}
            )
            response.close.assert_called_once()
            connection.close.assert_called_once()

    def test_connection_handles_denials_unexpected_responses_and_timeouts(self):
        with patch("cloud_speech.HTTPSConnection") as connect:
            connection = connect.return_value
            for status, body, message in (
                (401, b"", "User set to Read"),
                (403, b"", "User set to Read"),
                (503, b"", "HTTP 503"),
                (200, b"unexpected", "unexpected response"),
            ):
                with self.subTest(status=status):
                    response = Mock(status=status)
                    response.read.return_value = body
                    connection.getresponse.return_value = response
                    with self.assertRaisesRegex(RuntimeError, message):
                        check_elevenlabs_connection("test-key")
                    response.close.assert_called_once()
            connection.request.side_effect = socket.timeout
            with self.assertRaisesRegex(RuntimeError, "connection.*interrupted"):
                check_elevenlabs_connection("test-key")
            with self.assertRaisesRegex(ValueError, "API key"):
                check_elevenlabs_connection("bad\nkey")

    def test_explicit_voice_and_style_use_the_provider_and_publish_pcm_as_wav(self):
        response = Mock(status=200)
        response.getheader.return_value = "audio/pcm"
        response.read.side_effect = [b"\x05\x00\x02", b"\x00", b""]
        with TemporaryDirectory() as folder, patch("cloud_speech.HTTPSConnection") as connect:
            connection = connect.return_value
            connection.getresponse.return_value = response
            destination = Path(folder) / "narration.wav"
            voice = next(iter(CLOUD_VOICES.values()))
            self.assertEqual(synthesize_cloud_speech("Use the original words.", destination, voice, "test-key", delivery="Warm"), destination)
            connect.assert_called_once_with("api.elevenlabs.io", timeout=15)
            request = connection.request.call_args
            self.assertEqual(request.args, ("POST", f"/v1/text-to-speech/{voice}/stream?output_format=pcm_24000"))
            self.assertEqual(request.kwargs["headers"]["xi-api-key"], "test-key")
            payload = json.loads(request.kwargs["body"])
            self.assertEqual(payload, {"model_id": "eleven_v4", "text": "[Warm, conversational narration] Use the original words."})
            with wave.open(str(destination), "rb") as audio:
                self.assertEqual(audio.getparams()[:4], (1, 2, 24000, 2))
                self.assertEqual(audio.readframes(2), b"\x05\x00\x02\x00")

    def test_truncated_audio_leaves_existing_file_intact(self):
        response = Mock(status=200)
        response.getheader.return_value = "application/octet-stream"
        response.read.side_effect = [b"\x01\x00\x02", b""]
        with TemporaryDirectory() as folder, patch("cloud_speech.HTTPSConnection") as connect:
            connect.return_value.getresponse.return_value = response
            destination = Path(folder) / "preview.wav"
            destination.write_bytes(b"previous audio")
            with self.assertRaisesRegex(RuntimeError, "incomplete audio"):
                synthesize_cloud_speech("Hello", destination, next(iter(CLOUD_VOICES.values())), "test-key", overwrite=True)
            self.assertEqual(destination.read_bytes(), b"previous audio")
            self.assertEqual(list(Path(folder).iterdir()), [destination])

    def test_missing_key_and_rejected_response_publish_nothing(self):
        with TemporaryDirectory() as folder, patch("cloud_speech.HTTPSConnection") as connect:
            destination = Path(folder) / "narration.wav"
            voice = next(iter(CLOUD_VOICES.values()))
            with self.assertRaisesRegex(ValueError, "API key"):
                synthesize_cloud_speech("Hello", destination, voice, "")
            connect.assert_not_called()
            connect.return_value.getresponse.return_value = Mock(status=403)
            with self.assertRaisesRegex(RuntimeError, "does not have access"):
                synthesize_cloud_speech("Hello", destination, voice, "test-key")
            self.assertFalse(destination.exists())

    def test_cancellation_during_stream_does_not_publish_audio(self):
        cancelled = Event()

        def cancel_on_read(_size):
            cancelled.set()
            return b"\x05\x00"

        response = Mock(status=200)
        response.getheader.return_value = "audio/pcm"
        response.read.side_effect = cancel_on_read
        with TemporaryDirectory() as folder, patch("cloud_speech.HTTPSConnection") as connect:
            connect.return_value.getresponse.return_value = response
            destination = Path(folder) / "narration.wav"
            with self.assertRaises(StudioCancelled):
                synthesize_cloud_speech("Hello", destination, next(iter(CLOUD_VOICES.values())), "test-key",
                                        cancel_check=cancelled.is_set)
            self.assertFalse(destination.exists())
            response.close.assert_called_once()
            connect.return_value.close.assert_called_once()
