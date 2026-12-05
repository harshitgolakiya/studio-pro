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
                    self.doCleanups()
        finally:
            ctk.set_widget_scaling(1.0)
            ctk.set_window_scaling(1.0)

    def test_selected_installed_voice_is_used_for_generation(self):
        with tempfile.TemporaryDirectory() as temp:
            root_dir = Path(temp)
            voice = root_dir / "en_US-amy-medium.onnx"
            voice.touch()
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
            dialog.script.insert('1.0', 'What wonderful news!')
            with patch('settings.get_app_data_dir', return_value=root_dir), patch('studio_dialog.filedialog.asksaveasfilename') as save, patch.object(dialog, '_run', side_effect=lambda work:work(lambda _:None)), patch('studio_dialog.synthesize_speech') as synthesize:
                dialog.preview_voice.invoke()
            save.assert_not_called()
            self.assertEqual(synthesize.call_args.args[:3], ('What wonderful news!', root_dir/'voice-previews'/'sample.wav', dialog._voice))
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
                 patch("studio_dialog.speech_model", return_value=model):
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
                with patch("studio_dialog.synthesize_ollama_speech") as synthesize:
                    dialog._prepare_voiceover("Narration.")(folder / "narration.wav", None)
                self.assertEqual(synthesize.call_args.args, ("Narration.", folder / "narration.wav", model))


if __name__ == "__main__":
    unittest.main()
