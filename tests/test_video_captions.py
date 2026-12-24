"""Captions must land on the picture, at the right time, for ordinary and phone video."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from converter import ConversionResult
from media_engine import get_ffmpeg_path
from studio_actions import run_action
from studio_runtime import StudioCancelled
from subtitle_tools import Cue
from video_captions import build_ass, caption_video, video_size

SRT = "1\n00:00:01,000 --> 00:00:02,000\nHello {world}\n"


class CaptionScriptTests(unittest.TestCase):
    def test_text_cannot_inject_styling_and_keeps_line_breaks(self):
        script = build_ass([Cue(1, 61.239, "a {b}\\N\nsecond")], (1920, 1080))
        self.assertIn("Dialogue: 0,0:00:01.00,0:01:01.24,Default,,0,0,0,,a \\{b\\}\\\u2060N\\Nsecond", script)

    def test_portrait_captions_clear_social_controls(self):
        style = next(line for line in build_ass([Cue(0, 1, "x")], (1080, 1920)).splitlines() if line.startswith("Style:"))
        self.assertGreater(int(style.split(",")[-2]), 300)


@unittest.skipUnless(get_ffmpeg_path(), "FFmpeg is not available")
class CaptionVideoTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "Client's, [draft]; 1"
        self.root.mkdir()

    def video(self, name="clip.mp4", size="321x241", extra=()):
        path = self.root / name
        subprocess.run([get_ffmpeg_path(), "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=blue:s={size}:d=3:r=10",
                        "-f", "lavfi", "-i", "sine=d=3", "-c:v", "libx264", "-pix_fmt", "yuv444p", *extra, str(path)], check=True)
        return path

    def frame(self, path, second):
        width, height = video_size(path)
        data = subprocess.run([get_ffmpeg_path(), "-v", "error", "-ss", str(second), "-i", str(path), "-frames:v", "1",
                               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
        return np.frombuffer(data, np.uint8).reshape(height, width, 3)

    def white(self, path, second):
        return (self.frame(path, second).min(axis=2) > 200)

    def test_matching_file_is_drawn_only_during_its_cue(self):
        source = self.video()
        source.with_suffix(".srt").write_text(SRT, encoding="utf-8")
        before = source.read_bytes()
        result = run_action("video-captions", [source], self.root / "out")
        output, = result.outputs
        self.assertEqual(video_size(output), (320, 240))
        shown = self.white(output, 1.5)
        self.assertGreater(shown[160:].sum(), 50)
        self.assertEqual(shown[:120].sum(), 0)
        self.assertEqual(self.white(output, 0.5).sum(), 0)
        self.assertEqual(self.white(output, 2.5).sum(), 0)
        self.assertEqual(source.read_bytes(), before)

    def test_rotated_phone_video_is_upright(self):
        flat = self.video("flat.mp4", "320x240")
        phone = self.root / "phone.mp4"
        subprocess.run([get_ffmpeg_path(), "-v", "error", "-display_rotation", "90", "-i", str(flat), "-c", "copy", str(phone)], check=True)
        self.assertEqual(video_size(phone), (240, 320))
        subtitles = self.root / "words.srt"
        subtitles.write_text(SRT, encoding="utf-8")
        output = caption_video(phone, self.root, subtitles=subtitles, position="Top", style="Box")[0][0]
        self.assertEqual(video_size(output), (240, 320))
        shown = self.white(output, 1.5)
        self.assertGreater(shown[:160].sum(), 50)
        self.assertEqual(shown[160:].sum(), 0)

    def test_missing_subtitles_are_transcribed_and_kept(self):
        source = self.video()
        transcript = self.root / "clip-transcript.srt"

        def transcribe(video, folder, fmt, **_options):
            transcript.write_text(SRT, encoding="utf-8")
            return ConversionResult(video, transcript, 1, 1, "", "Completed")

        with patch("speech_engine.transcribe_media", side_effect=transcribe):
            outputs, details = caption_video(source, self.root)
        self.assertEqual([path.name for path in outputs], ["clip-captioned.mp4", "clip-transcript.srt"])
        self.assertEqual(details["captions"], 1)
        with patch("speech_engine.transcribe_media") as speech, self.assertRaisesRegex(ValueError, "No subtitles found"):
            caption_video(source, self.root, when_missing="Matching file only")
        speech.assert_not_called()

    def test_mismatched_subtitles_and_cancel_leave_no_video(self):
        source = self.video()
        late = self.root / "late.srt"
        late.write_text("1\n00:10:00,000 --> 00:10:01,000\nLate\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "after the video ends"):
            caption_video(source, self.root / "out", subtitles=late)
        late.write_text(SRT, encoding="utf-8")
        with self.assertRaises(StudioCancelled):
            caption_video(source, self.root / "out", subtitles=late, cancel_check=lambda: True)
        self.assertEqual(list(self.root.glob("out/*")), [])


if __name__ == "__main__":
    unittest.main()
