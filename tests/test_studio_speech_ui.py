from pathlib import Path
import tempfile
import tkinter as tk
import unittest
import time
from unittest.mock import patch

import customtkinter as ctk
from studio_dialog import StudioToolsPanel
from ui_dispatch import cancel_widget_callbacks


class SpeechUiTests(unittest.TestCase):
    def make_dialog(self):
        root = ctk.CTk()
        root.withdraw()
        root.output_directory = tk.StringVar(master=root, value=tempfile.gettempdir())
        dialog = StudioToolsPanel(root)
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(0, weight=1)
        dialog.grid(row=0, column=0, sticky="nsew")
        tabs = dialog.tabs
        tabs.set("Text to Audio")
        for _ in range(6):
            root.update()
            time.sleep(0.05)
        self.addCleanup(self.close_dialog, root, dialog)
        return root, dialog

    @staticmethod
    def close_dialog(root, dialog):
        dialog.destroy()
        cancel_widget_callbacks(root)
        root.destroy()

    def test_generate_stays_inside_short_window_at_display_scales(self):
        try:
            for scale in (1.0, 1.25, 1.5):
                with self.subTest(scale=scale):
                    ctk.set_widget_scaling(scale)
                    ctk.set_window_scaling(scale)
                    root, dialog = self.make_dialog()
                    root.geometry("740x480")
                    root.deiconify()
                    for _ in range(4):
                        root.update()
                        time.sleep(0.05)
                    button = dialog.generate_speech
                    viewport = dialog.tabs.tab("Text to Audio").winfo_children()[0]
                    button.master._parent_canvas.yview_moveto(1)
                    root.update_idletasks()
                    self.assertTrue(button.winfo_ismapped())
                    self.assertGreater(button.winfo_height(), 20)
                    self.assertGreaterEqual(button.winfo_rooty(), viewport.winfo_rooty())
                    self.assertLessEqual(button.winfo_rooty() + button.winfo_height(), viewport.winfo_rooty() + viewport.winfo_height())
                    self.assertLessEqual(dialog.script.winfo_rooty() + dialog.script.winfo_height(), dialog.voice_menu.winfo_rooty())
                    self.assertLessEqual(dialog.play_audio.winfo_rooty() + dialog.play_audio.winfo_height(), viewport.winfo_rooty() + viewport.winfo_height())
                    self.assertLessEqual(dialog.save_script_button.winfo_rootx() + dialog.save_script_button.winfo_width(),
                                         dialog.preview_voice.winfo_rootx())
                    self.doCleanups()
        finally:
            ctk.set_widget_scaling(1.0)
            ctk.set_window_scaling(1.0)

    def test_selected_installed_voice_is_used_for_generation(self):
        with tempfile.TemporaryDirectory() as temp:
            root_dir = Path(temp)
            voice = root_dir / "en_US-amy-medium.onnx"
            voice.write_bytes(b"test voice fixture")
            Path(str(voice) + ".json").write_text("{}")
            with patch("studio_dialog.available_voices", return_value=[voice]), patch("studio_dialog.default_voice", return_value=voice):
                _, dialog = self.make_dialog()
            choice = next(iter(dialog._voices))
            self.assertIn("Amy", choice)
            dialog._select_voice(choice)
            dialog.script.insert("1.0", "Hello from the installed voice.")
            with patch("studio_dialog.filedialog.asksaveasfilename", return_value=str(root_dir / "voice.wav")), patch.object(dialog, "_run", side_effect=lambda work: work(lambda _: None)), patch("studio_dialog.synthesize_speech") as synthesize:
                dialog.generate_speech.invoke()
            self.assertEqual(synthesize.call_args.args[1:3], (root_dir / "voice.wav", voice))

    def test_preview_uses_selected_voice_without_save_dialog(self):
        with tempfile.TemporaryDirectory() as temp:
            root_dir = Path(temp)
            _, dialog = self.make_dialog()
            dialog._voice = root_dir / 'selected.voice.json'
            dialog.voice_export_format.set("MP3")
            dialog.script.insert('1.0', 'What wonderful news!')
            with patch('settings.get_app_data_dir', return_value=root_dir), patch('studio_dialog.filedialog.asksaveasfilename') as save, patch.object(dialog, '_run', side_effect=lambda work:work(lambda _:None)), patch('studio_dialog.synthesize_speech') as synthesize:
                dialog.preview_voice.invoke()
                self.assertEqual(synthesize.call_args.args[0], 'What wonderful news!')
                dialog.script.insert('end', '\nTake your time.')
                dialog.script.tag_add('sel', '2.0', '2.end')
                dialog.preview_voice.invoke()
            save.assert_not_called()
            self.assertEqual(synthesize.call_args.args[:3], ('Take your time.', root_dir/'voice-previews'/'sample.wav', dialog._voice))
            self.assertTrue(synthesize.call_args.kwargs['overwrite'])
            self.assertTrue(dialog._auto_play_preview)

    def test_cloud_preview_requires_approval_and_uses_selected_delivery(self):
        from cloud_speech import CLOUD_VOICES

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _, dialog = self.make_dialog()
            label, voice = next(iter(CLOUD_VOICES.items()))
            dialog._select_voice(label)
            dialog.cloud_delivery.set("Professional")
            dialog.script.insert("1.0", "The draft is ready.")
            with patch("settings.get_app_data_dir", return_value=root), \
                 patch("studio_dialog.get_elevenlabs_key", return_value="test-key"), \
                 patch("studio_dialog.messagebox.askyesno", side_effect=[False, True]) as approve, \
                 patch("studio_dialog.filedialog.asksaveasfilename", return_value=str(root / "export.wav")), \
                 patch.object(dialog, "_run", side_effect=lambda work: work(lambda _: None)), \
                 patch("studio_dialog.synthesize_cloud_speech") as cloud, \
                 patch("studio_dialog.synthesize_speech") as local:
                dialog.preview_voice.invoke()
                cloud.assert_not_called()
                dialog.preview_voice.invoke()
                cloud.assert_called_once()
                self.assertEqual(cloud.call_args.args, ("The draft is ready.", root / "voice-previews" / "sample.wav", voice, "test-key"))
                self.assertEqual(cloud.call_args.kwargs["delivery"], "Professional")
                self.assertTrue(cloud.call_args.kwargs["overwrite"])
                dialog.generate_speech.invoke()
                self.assertEqual(cloud.call_count, 2)
                self.assertEqual(cloud.call_args.args[1], root / "export.wav")
                self.assertFalse(cloud.call_args.kwargs["overwrite"])
                local.assert_not_called()
                self.assertEqual(approve.call_count, 2)

    def test_enabling_ai_speech_downloads_on_request_and_selects_the_new_voice(self):
        from model_catalog import ModelEntry
        from ollama_speech import SpeechModel

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            model = SpeechModel("test:1", "Test narrator", "English", 1)
            entry = ModelEntry("voice-ollama", "speech-ai", "Test narrator", "English", 1, "ollama-speech", "")
            with patch("ollama_speech.models_folder", return_value=folder), \
                 patch("studio_dialog.speech_model", return_value=model), \
                 patch("settings.SETTINGS_FILE", folder / "settings.json"):
                _, dialog = self.make_dialog()
                self.assertEqual(dialog.enable_ai_speech.cget("text"), "Enable AI Text to Speech")
                self.assertNotIn(model.voice_label, dialog.voice_menu.cget("values"))
                dialog.script.insert("1.0", "Keep this script.")

                def install(*args):
                    model.manifest.parent.mkdir(parents=True)
                    model.manifest.touch()

                with patch("model_catalog.find_entry", return_value=entry), patch("model_catalog.install", side_effect=install) as download, \
                     patch("model_catalog.is_installed", return_value=False), \
                     patch("studio_dialog.messagebox.askyesno", side_effect=[False, True]), \
                     patch.object(dialog, "_run", side_effect=lambda work, **kwargs: work(lambda _: None)):
                    dialog.enable_ai_speech.invoke()
                    download.assert_not_called()
                    dialog.enable_ai_speech.invoke()
                    download.assert_called_once()
                self.assertEqual(dialog.voice_menu.get(), model.voice_label)
                self.assertEqual(dialog.script.get("1.0", "end-1c"), "Keep this script.")
                self.assertFalse(dialog.ollama_english_numbers.get())
                self.assertEqual(dialog.ollama_number_option.winfo_manager(), "grid")
                self.assertFalse(dialog.ollama_deess.get())
                self.assertEqual(dialog.ollama_deess_option.winfo_manager(), "grid")
                dialog.ollama_deess_option.select()
                dialog.ollama_number_option.select()
                with patch("studio_dialog.synthesize_ollama_speech") as synthesize:
                    dialog._prepare_voiceover("Narration.")(folder / "narration.wav", None)
                self.assertEqual(synthesize.call_args.args, ("Narration.", folder / "narration.wav", model))
                self.assertTrue(synthesize.call_args.kwargs["deess"])
                self.assertTrue(synthesize.call_args.kwargs["english_numbers"])

    def test_voice_preferences_survive_reopening_and_an_unavailable_voice_falls_back(self):
        from settings import load_settings

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first, saved_voice = root / "en_US-other-medium.onnx", root / "en_US-amy-medium.onnx"
            for path in (first, saved_voice):
                path.write_bytes(b"test voice fixture")
                Path(f"{path}.json").write_text("{}", encoding="utf-8")
            with patch("settings.SETTINGS_FILE", root / "settings.json"), \
                 patch("studio_dialog.available_voices", return_value=[first, saved_voice]) as available, \
                 patch("studio_dialog.default_voice", return_value=first):
                _, original = self.make_dialog()
                original.script.insert("1.0", "Keep this draft out of preferences.")
                original.speed.set("1.25")
                original.cloud_delivery.set("Professional")
                original.ollama_deess.set(True)
                original.ollama_english_numbers.set(True)
                original.paragraph_pause.set("Long")
                original.voice_export_format.set("MP3")
                label = next(label for label, path in original._voices.items() if path == saved_voice)
                original._remember_voice(label)
                self.doCleanups()

                available.return_value = [first]
                _, restored = self.make_dialog()
                self.assertEqual(restored._voice, first)
                self.assertEqual(restored.speed.get(), "1.25")
                self.assertEqual(restored.cloud_delivery.get(), "Professional")
                self.assertTrue(restored.ollama_deess.get())
                self.assertEqual(restored.ollama_deess_option.winfo_manager(), "")
                self.assertTrue(restored.ollama_english_numbers.get())
                self.assertEqual(restored.paragraph_pause.get(), "Long")
                self.assertEqual(restored.voice_export_format.get(), "MP3")
                self.assertEqual(restored.script.get("1.0", "end-1c"), "")
                self.assertEqual(load_settings()["text_to_audio_preferences"]["voice"], ["local", saved_voice.name])

                available.return_value = [first, saved_voice]
                restored._refresh_voices()
                self.assertEqual(restored._voice, saved_voice)

    def test_pronunciation_dictionary_applies_to_preview_and_export_without_editing_script(self):
        from pronunciation_dialog import PronunciationDialog

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            source = "Ask AcmeID about our account."
            with patch("settings.SETTINGS_FILE", folder / "settings.json"), \
                 patch("settings.get_app_data_dir", return_value=folder), \
                 patch("studio_dialog.filedialog.asksaveasfilename", return_value=str(folder / "result.wav")):
                root, studio = self.make_dialog()
                studio.pronunciation_button.invoke()
                editor = next(child for child in root.winfo_children() if isinstance(child, PronunciationDialog))
                editor.editor.insert("1.0", "AcmeID")
                editor.save_button.invoke()
                self.assertIn("Line 1", editor.status.cget("text"))
                self.assertFalse((folder / "settings.json").exists())
                editor.editor.insert("end", " => Acme eye dee")
                editor.save_button.invoke()
                self.assertFalse(editor.winfo_exists())
                self.doCleanups()

                _, restored = self.make_dialog()
                restored._voice = folder / "test.onnx"
                restored.script.insert("1.0", source)
                restored.paragraph_pause.set("Extra long")
                with patch.object(restored, "_run", side_effect=lambda work: work(lambda _: None)), \
                     patch("studio_dialog.synthesize_speech") as synthesize:
                    restored.preview_voice.invoke()
                    restored.generate_speech.invoke()
                self.assertEqual([call.args[0] for call in synthesize.call_args_list],
                                 ["Ask Acme eye dee about our account."] * 2)
                self.assertEqual([call.kwargs["paragraph_pause"] for call in synthesize.call_args_list], [1.25] * 2)
                self.assertEqual(restored.script.get("1.0", "end-1c"), source)

    def test_generate_mp3_encodes_and_cleans_up_the_intermediate_wav(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            with patch("settings.SETTINGS_FILE", folder / "settings.json"):
                _, studio = self.make_dialog()
            studio.script.insert("1.0", "An MP3 voiceover.")
            studio.voice_export_format.set("MP3")
            destination = folder / "narration.mp3"

            def render(_text, path, *_args, **_kwargs):
                path.write_bytes(b"temporary audio")
                return path

            def encode(source, output, fmt, **kwargs):
                self.assertEqual(source.read_bytes(), b"temporary audio")
                self.assertEqual(source.suffix, ".wav")
                self.assertEqual(output, destination)
                self.assertEqual(fmt, "MP3")
                self.assertFalse(kwargs["normalize"])
                output.write_bytes(b"encoded audio")
                return output

            filenames = [str(folder / "wrong.wav"), str(destination.with_suffix(""))]
            with (
                patch("studio_dialog.get_ffmpeg_path", return_value="ffmpeg"),
                patch("studio_dialog.filedialog.asksaveasfilename", side_effect=filenames) as save,
                patch("studio_dialog.synthesize_speech", side_effect=render) as synthesize,
                patch("studio_dialog.process_audio", side_effect=encode) as encode_audio,
                patch("audio_preview.audio_duration", return_value=3.0),
                patch.object(studio, "_run", side_effect=lambda work: studio._finish(work(lambda _: None), None)),
            ):
                studio.generate_speech.invoke()
                synthesize.assert_not_called()
                studio.generate_speech.invoke()
            self.assertEqual(save.call_args.kwargs["defaultextension"], ".mp3")
            encode_audio.assert_called_once()
            self.assertFalse(synthesize.call_args.args[1].exists())
            self.assertEqual(destination.read_bytes(), b"encoded audio")
            self.assertEqual(studio._preview_output, destination)

    def test_timeline_moves_active_playback_and_stop_resets_the_position(self):
        _, studio = self.make_dialog()
        path = Path("narration.wav")
        studio._load_playback_output(path, 125)
        studio._move_timeline(70)
        studio._commit_timeline()
        self.assertEqual(studio.playback_time.cget("text"), "01:10 / 02:05")
        with patch.object(studio, "_player") as player:
            studio._play_audio()
            playback = player.play.call_args.kwargs
            self.assertEqual(playback["start_at"], 70)
            playback["position"](75)
            self.assertEqual(studio.playback_timeline.get(), 75)
            studio._move_timeline(90)
            playback["position"](76)
            self.assertEqual(studio.playback_timeline.get(), 90)
            studio._commit_timeline()
            player.stop.assert_called_once()
            playback["finished"](None)
            self.assertEqual(player.play.call_args.kwargs["start_at"], 90)
            studio._stop_audio()
            player.play.call_args.kwargs["finished"](None)
            self.assertEqual(studio.playback_time.cget("text"), "00:00 / 02:05")
            studio._play_audio()
            playback = player.play.call_args.kwargs
            studio._move_timeline(125)
            studio._commit_timeline()
            playback["finished"](None)
            self.assertEqual(player.play.call_count, 3)
            self.assertEqual(studio.playback_time.cget("text"), "02:05 / 02:05")

    def test_timeline_keyboard_focus_seeks_without_stealing_script_space(self):
        root, studio = self.make_dialog()
        root.geometry("1100x750")
        root.deiconify()
        root.update()
        focus = studio.timeline_focus
        self.assertFalse(root.tk.getboolean(tk.Frame.cget(focus, "takefocus")))

        studio._load_playback_output(Path("narration.wav"), 12)
        self.assertTrue(root.tk.getboolean(tk.Frame.cget(focus, "takefocus")))
        previous = focus.tk_focusPrev()
        self.assertNotEqual(previous, focus)
        previous.focus_force()
        root.update()
        previous.event_generate("<Tab>")
        root.update()
        self.assertEqual(root.focus_get(), focus)
        self.assertEqual(focus.cget("border_width"), 2)

        with patch.object(studio, "_player") as player:
            focus.event_generate("<Right>")
            self.assertEqual(studio.playback_timeline.get(), 5)
            studio.play_audio.invoke()
            playback = player.play.call_args.kwargs
            self.assertEqual(playback["start_at"], 5)
            focus.event_generate("<Right>")
            playback["finished"](None)
            self.assertEqual(player.play.call_args.kwargs["start_at"], 10)
            studio.play_audio.invoke()
            playback = player.play.call_args.kwargs
            focus.event_generate("<Left>")
            playback["position"](11)
            playback["finished"](None)
            self.assertEqual(studio.play_audio.cget("text"), "Resume")
            self.assertEqual(studio.playback_timeline.get(), 5)

        for _ in range(4):
            focus.event_generate("<Right>")
        self.assertEqual(studio.playback_timeline.get(), 12)
        for _ in range(4):
            focus.event_generate("<Left>")
        self.assertEqual(studio.playback_timeline.get(), 0)

        studio.script.insert("1.0", "First")
        studio.script.focus_force()
        root.update()
        editor = root.focus_get()
        self.assertNotEqual(editor, focus)
        self.assertEqual(focus.cget("border_width"), 0)
        editor.mark_set("insert", "end-1c")
        editor.event_generate("<KeyPress-space>")
        self.assertEqual(studio.script.get("1.0", "end-1c"), "First ")
        self.assertEqual(studio.playback_timeline.get(), 0)

    def test_pause_resumes_from_the_final_position_and_stop_resets_it(self):
        _, studio = self.make_dialog()
        studio._load_playback_output(Path("narration.mp3"), 125)
        with patch.object(studio, "_player") as player:
            studio.play_audio.invoke()
            self.assertEqual(studio.play_audio.cget("text"), "Pause")
            playback = player.play.call_args.kwargs
            playback["position"](31.8)
            studio.play_audio.invoke()
            player.stop.assert_called_once_with(drain=True)
            playback["position"](32.1)
            playback["finished"](None)
            self.assertEqual(studio.play_audio.cget("text"), "Resume")
            self.assertEqual(studio.playback_time.cget("text"), "00:32 / 02:05")
            studio.play_audio.invoke()
            self.assertEqual(player.play.call_args.kwargs["start_at"], 32.1)
            studio.play_audio.invoke()
            player.play.call_args.kwargs["finished"](None)
            studio.stop_audio.invoke()
            self.assertEqual(studio.play_audio.cget("text"), "Play")
            self.assertEqual(studio.playback_time.cget("text"), "00:00 / 02:05")
            studio.play_audio.invoke()
            self.assertEqual(player.play.call_args.kwargs["start_at"], 0)

    def test_save_and_reload_preserves_the_editable_utf8_script(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            with patch("settings.SETTINGS_FILE", folder / "settings.json"):
                _, studio = self.make_dialog()
            script = "Maya said, “Let’s begin.”\n\nSecond paragraph.\n"
            destination = folder / "voiceover.txt"

            def run(work, describe_result=None):
                result = work(lambda _: None)
                studio._finish(result, None, describe_result(result) if describe_result else None)

            with (
                patch("studio_dialog.filedialog.asksaveasfilename", return_value=str(destination.with_suffix(""))) as save,
                patch("studio_dialog.filedialog.askopenfilename", return_value=str(destination)),
                patch.object(studio, "_run", side_effect=run),
            ):
                studio.save_script_button.invoke()
                save.assert_not_called()
                studio._set_script(script)
                studio.save_script_button.invoke()
                self.assertEqual(destination.read_bytes(), script.encode("utf-8"))
                self.assertTrue(save.call_args.kwargs["confirmoverwrite"])
                studio._set_script("Temporary changes")
                studio.save_script_button.invoke()
                self.assertNotEqual(studio._last_output, destination)
                self.assertEqual(destination.read_bytes(), script.encode("utf-8"))
                studio._load_script()
            self.assertEqual(studio.script.get("1.0", "end-1c"), script)


if __name__ == "__main__":
    unittest.main()
