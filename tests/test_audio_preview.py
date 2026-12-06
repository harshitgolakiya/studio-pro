from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave
import numpy as np

from audio_preview import WavPlayer, audio_duration, wav_info


class AudioPreviewTests(unittest.TestCase):
    def test_preview_preserves_samples_and_selected_device(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'voice.wav'
            samples = np.array([0, 8192, -16384, 32767], dtype='<i2')
            with wave.open(str(path), 'wb') as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(22050)
                wav.writeframes(samples.tobytes())
            info = wav_info(path)
            self.assertGreater(info['rms'], 0.1)
            done, errors = threading.Event(), []
            def finish(error): errors.append(error); done.set()
            with patch('sounddevice.OutputStream') as stream, patch('sounddevice.query_devices', return_value={'default_samplerate': 22050}):
                player = WavPlayer()
                player.play(path, device=7, finished=finish)
                self.assertTrue(done.wait(5))
                player._thread.join(1)
                self.assertEqual(errors, [None])
                self.assertEqual(stream.call_args.kwargs['device'], 7)
                played = stream.return_value.__enter__.return_value.write.call_args.args[0]
                np.testing.assert_allclose(played[:, 0], samples.astype(np.float32) / 32768)
            self.assertEqual(path.read_bytes()[44:], samples.tobytes())

    def test_playback_resamples_for_output_mix_rate_without_editing_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'voice.wav'
            with wave.open(str(path), 'wb') as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(22050)
                wav.writeframes(np.full(4 * 22050, 8192, dtype='<i2').tobytes())
            original = path.read_bytes()
            self.assertEqual(wav_info(path), {"duration": 4, "peak": 0.25, "rms": 0.25})
            done = threading.Event()
            with patch('sounddevice.OutputStream') as stream, patch('sounddevice.query_devices', return_value={'default_samplerate': 48000}):
                player = WavPlayer()
                player.play(path, device=12, finished=lambda error: done.set())
                self.assertTrue(done.wait(5))
                player._thread.join(1)
                self.assertEqual(stream.call_args.kwargs['samplerate'], 48000)
                output = stream.return_value.__enter__.return_value.write.call_args_list
                self.assertEqual(sum(call.args[0].shape[0] for call in output), 4 * 48000)
            self.assertEqual(path.read_bytes(), original)

    def test_missing_file_finishes_with_error(self):
        player = WavPlayer()
        done, errors = threading.Event(), []
        def finish(error): errors.append(error); done.set()
        player.play(Path('missing-voice-preview.wav'), finished=finish)
        self.assertTrue(done.wait(5))
        player._thread.join(1)
        self.assertTrue(errors[0])

    def test_mp3_export_decodes_to_the_selected_device(self):
        import av
        from audio_tools import process_audio
        from media_engine import get_ffmpeg_path

        if not get_ffmpeg_path():
            self.skipTest("FFmpeg is required to encode the test MP3.")
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "voice.wav"
            samples = (12000 * np.sin(2 * np.pi * 440 * np.arange(6000) / 24000)).astype("<i2")
            with wave.open(str(source), "wb") as wav:
                wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                wav.writeframes(samples.tobytes())
            mp3 = process_audio(source, Path(temp) / "voice.mp3", "MP3", normalize=False)
            with av.open(str(mp3)) as container:
                decoded_duration = sum(frame.samples / frame.sample_rate for frame in container.decode(audio=0))
            done, errors = threading.Event(), []

            def finish(error):
                errors.append(error)
                done.set()

            with (
                patch("sounddevice.OutputStream") as stream,
                patch("sounddevice.query_devices", return_value={"default_samplerate": 48000}),
            ):
                player = WavPlayer()
                player.play(mp3, device=7, finished=finish)
                self.assertTrue(done.wait(5))
                player._thread.join(1)
                self.assertEqual(errors, [None])
                self.assertEqual(stream.call_args.kwargs["device"], 7)
                frames = stream.return_value.__enter__.return_value.write.call_args_list
                decoded = np.concatenate([call.args[0] for call in frames])
                self.assertEqual(decoded.shape[1], 1)
                self.assertAlmostEqual(decoded.shape[0] / 48000, decoded_duration, delta=1 / 48000)
                self.assertAlmostEqual(decoded_duration, 0.25, delta=0.05)
                self.assertGreater(np.abs(decoded).max(), 0.3)

    def test_seek_starts_inside_the_file_and_reports_position(self):
        from audio_tools import process_audio
        from media_engine import get_ffmpeg_path

        rate = 24000
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "voice.wav"
            frequency = 440
            tone = np.sin(2 * np.pi * frequency * np.arange(rate) / rate)
            samples = np.concatenate([tone * 1000, tone * 14000]).astype("<i2")
            with wave.open(str(source), "wb") as wav:
                wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                wav.writeframes(samples.tobytes())
            paths = [source]
            if get_ffmpeg_path():
                paths.append(process_audio(source, source.with_suffix(".mp3"), "MP3", normalize=False))

            for path in paths:
                with self.subTest(format=path.suffix):
                    self.assertAlmostEqual(audio_duration(path), 2.0, delta=0.12)
                    done, errors, positions = threading.Event(), [], []

                    def finish(error):
                        errors.append(error)
                        done.set()

                    with (
                        patch("sounddevice.OutputStream") as stream,
                        patch("sounddevice.query_devices", return_value={"default_samplerate": rate}),
                    ):
                        player = WavPlayer()
                        player.play(path, start_at=1.25, position=positions.append, finished=finish)
                        self.assertTrue(done.wait(5))
                        player._thread.join(1)
                        self.assertEqual(errors, [None])
                        writes = stream.return_value.__enter__.return_value.write.call_args_list
                        played = np.concatenate([call.args[0][:, 0] for call in writes])
                        self.assertAlmostEqual(played.size / rate, 0.75, delta=0.08)
                        self.assertGreater(np.abs(played[:2000]).mean(), 0.1)
                        self.assertGreaterEqual(positions[0], 1.25)
                        self.assertAlmostEqual(positions[-1], 2.0, delta=0.08)

    def test_pause_reports_the_last_written_frame_and_drains_the_stream(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "voice.wav"
            rate = 24000
            with wave.open(str(source), "wb") as wav:
                wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                wav.writeframes(np.full(3 * rate, 8192, dtype="<i2").tobytes())
            for drain in (False, True):
                with self.subTest(drain=drain):
                    player = WavPlayer()
                    done, errors, positions = threading.Event(), [], []

                    def finish(error):
                        errors.append(error)
                        done.set()

                    with (
                        patch("sounddevice.OutputStream") as output,
                        patch("sounddevice.query_devices", return_value={"default_samplerate": rate}),
                    ):
                        stream = output.return_value.__enter__.return_value
                        stream.write.side_effect = lambda _samples: player.stop(drain=drain)
                        player.play(source, start_at=1.25, position=positions.append, finished=finish)
                        self.assertTrue(done.wait(5))
                        player._thread.join(1)
                        self.assertEqual(errors, [None])
                        stream.write.assert_called_once()
                        frames_written = len(stream.write.call_args.args[0])
                        self.assertAlmostEqual(positions[-1], 1.25 + frames_written / rate)
                        self.assertEqual(stream.abort.call_count, int(not drain))
