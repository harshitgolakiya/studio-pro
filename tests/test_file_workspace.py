from pathlib import Path
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _headless

from file_context import file_tags, tool_catalog
from studio_actions import ACTION_LABELS


class FileContextTests(unittest.TestCase):
    def test_every_existing_action_is_discoverable(self):
        keys = [t.key for t in tool_catalog()]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue(set(ACTION_LABELS).issubset(keys))

    def test_mixed_inputs_are_explicitly_filtered_per_tool(self):
        paths = [Path('photo.png'), Path('voice.wav'), Path('document.pdf'), Path('bundle.zip')]
        tools = {t.key: t for t in tool_catalog()}
        self.assertEqual(tools['transcribe'].inputs(paths), [paths[1]])
        self.assertEqual(tools['ocr'].inputs(paths), [paths[0], paths[2]])
        self.assertEqual(tools['archive-extract'].inputs(paths), [paths[3]])
        self.assertEqual(tools['convert-image'].inputs(paths), [paths[0]])

    def test_spreadsheet_exposes_data_and_office_but_subtitles_do_not(self):
        self.assertTrue({'data', 'office', 'document', 'workbook'}.issubset(file_tags(Path('budget.xlsx'))))
        tools = {t.key: t for t in tool_catalog()}
        self.assertFalse(tools['data-export-sheets'].inputs([Path('table.csv')]))
        self.assertEqual(tools['subtitle-edit'].inputs([Path('captions.srt')]), [Path('captions.srt')])
        self.assertFalse(tools['ocr'].inputs([Path('recording.wav')]))


class WorkspaceFlowTests(unittest.TestCase):
    def setUp(self):
        import main
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.enterContext(patch('settings.SETTINGS_FILE', Path(self.tmp.name) / 'settings.json'))
        with patch.object(main.WebPCompressorApp, '_show_setup_status_if_needed'), patch.object(main.WebPCompressorApp, '_show_missing_runtime_warning_if_needed'):
            self.app = main.WebPCompressorApp()
        self.app.withdraw()
        self.addCleanup(self.app.destroy)

    def add(self, names):
        paths = [Path(self.tmp.name) / n for n in names]
        for path in paths: path.write_bytes(b'fixture')
        self.app._ingest_image_paths(paths)
        return [p.resolve() for p in paths]

    def test_empty_home_and_context_after_import_and_clear(self):
        workspace = self.app._file_workspace
        self.assertEqual(workspace.home.winfo_manager(), 'grid')
        self.assertEqual(self.app.settings_tabview.winfo_manager(), '')
        self.assertEqual(workspace.queue.winfo_manager(), '')
        self.add(['recording.wav', 'captions.srt', 'delivery.zip'])
        self.assertIn('transcribe', workspace.visible_tools)
        self.assertIn('subtitle-edit', workspace.visible_tools)
        self.assertIn('archive-extract', workspace.visible_tools)
        self.assertNotIn('ocr', workspace.visible_tools)
        self.app._clear_all()
        self.assertEqual(workspace.home.winfo_manager(), 'grid')
        self.assertEqual(workspace.browser.winfo_manager(), '')

    def test_conversion_uses_only_matching_inputs_and_returns_to_actions(self):
        paths = self.add(['recording.wav', 'photo.png'])
        workspace = self.app._file_workspace
        workspace.open(next(t for t in workspace.tools if t.key == 'convert-audio'))
        self.assertEqual(self.app._conversion_inputs, [paths[0]])
        self.assertEqual(self.app.settings_tabview.winfo_manager(), 'grid')
        self.assertNotIn('Watermark', self.app.settings_tabview._segmented_button.cget('values'))
        with patch.object(self.app, '_start_conversion') as start:
            self.app._run_workspace_conversion()
        start.assert_called_once_with(only=[paths[0]])
        workspace.back_to_actions()
        self.assertEqual(self.app.settings_tabview.winfo_manager(), '')
        self.assertEqual(workspace.browser.winfo_manager(), 'grid')

    def test_action_opens_matching_form_with_inputs_already_selected(self):
        paths = self.add(['captions.srt'])
        workspace = self.app._file_workspace
        workspace.open(next(t for t in workspace.tools if t.key == 'subtitle-edit'))
        dialog = workspace.studio_panel
        panel = dialog.panels['Advanced workflows']
        self.assertEqual(dialog.tabs.get(), 'Advanced workflows')
        self.assertEqual(panel.sources, paths)
        self.assertEqual(panel.action.get(), ACTION_LABELS['subtitle-edit'])
        self.assertIs(dialog.winfo_toplevel(), self.app)
        self.assertEqual(workspace.mode, 'tool')
        self.assertEqual(self.app._content_shell._parent_frame.winfo_manager(), '')
        dialog.show_page('Data')
        dialog.show_page('Text to Audio')
        self.app.update()
        self.assertEqual(dialog.tabs.get(), 'Text to Audio')
        workspace.back_from_tool()
        self.assertEqual(workspace.mode, 'files')
        self.assertEqual(self.app._content_shell._parent_frame.winfo_manager(), 'grid')

    def test_tool_library_exposes_creation_without_input(self):
        workspace = self.app._file_workspace
        workspace.show_library()
        workspace.query.set('text to audio')
        workspace.render_tools()
        self.assertEqual(workspace.visible_tools, ['speak'])
        workspace.open(next(t for t in workspace.tools if t.key == 'speak'))
        self.assertEqual(workspace.studio_panel.tabs.get(), 'Text to Audio')
        workspace.back_from_tool()
        self.assertEqual(workspace.mode, 'library')
        self.assertEqual(workspace.query.get(), 'text to audio')

    def test_pdf_compression_has_its_own_page_and_saves_without_dialog(self):
        from pypdf import PdfWriter

        workspace = self.app._file_workspace
        path = self.add(['scan.pdf'])[0]
        with PdfWriter() as writer:
            writer.add_blank_page(width=200, height=300)
            writer.write(path)
        workspace.show_library('Documents & PDF')
        workspace.open(next(tool for tool in workspace.tools if tool.key == 'pdf-compress'))
        panel = workspace.studio_panel
        self.assertEqual(panel.tool_title.cget('text'), 'Compress PDF')
        self.assertEqual(panel.pdf_filename.get(), 'scan-compressed.pdf')
        panel.output.set(str(path.parent))
        self.assertEqual(panel.pdf_compression.get(), 'Auto')
        with patch('studio_dialog.filedialog.asksaveasfilename') as save:
            with patch.object(panel, '_run', side_effect=lambda work, describe: work(None)):
                panel._process_pdf()
            save.assert_not_called()
        self.assertTrue(path.with_name('scan-compressed.pdf').is_file())
        workspace.back_from_tool()
        self.assertEqual(workspace.section, 'Documents & PDF')

    def test_categories_and_search_keep_all_tools_accessible(self):
        from translation_engine import installed_pairs
        from workspace_ui import SECTIONS
        workspace = self.app._file_workspace
        workspace.show_library()
        self.assertEqual(workspace.visible_tools, [])
        discovered = set()
        for section in SECTIONS:
            workspace._show_section(section)
            discovered.update(workspace.visible_tools)
        unavailable = set() if installed_pairs() else {'text-translate', 'subtitle-translate'}
        self.assertEqual(discovered, {t.key for t in workspace.tools} - unavailable)
        workspace._show_section('Video')
        self.assertIn('subtitle-edit', workspace.visible_tools)
        self.assertIn('transcribe', workspace.visible_tools)
        workspace._categories()
        self.assertEqual(workspace.visible_tools, [])

    def test_one_file_shows_four_actions_and_more_is_available(self):
        self.add(['recording.wav'])
        workspace = self.app._file_workspace
        self.assertEqual(workspace.queue.winfo_manager(), '')
        self.assertEqual(len(workspace.visible_tools), 4)
        self.assertEqual(workspace.filters.winfo_manager(), '')
        workspace._toggle_more()
        self.assertIn('audio-isolate', workspace.visible_tools)
        workspace._toggle_more()
        self.assertEqual(len(workspace.visible_tools), 4)
        before = list(self.app.selected_files)
        with patch('tkinter.filedialog.askopenfilenames', return_value=()):
            workspace._change_files()
        self.assertEqual(self.app.selected_files, before)

    def test_sidebar_navigation_preserves_files_and_opens_preferences(self):
        self.add(['recording.wav'])
        workspace = self.app._file_workspace
        before = list(self.app.selected_files)
        workspace.nav_buttons['Preferences'].invoke()
        self.assertEqual(workspace.preferences.winfo_manager(), 'grid')
        self.assertEqual(workspace.browser.winfo_manager(), '')
        workspace.nav_buttons['Home'].invoke()
        self.assertEqual(workspace.home.winfo_manager(), 'grid')
        self.assertEqual(workspace.preferences.winfo_manager(), '')
        self.assertEqual(self.app.selected_files, before)
        workspace.nav_buttons['Audio'].invoke()
        self.assertEqual(workspace.section, 'Audio')
        self.assertIn('speak', workspace.visible_tools)
        self.assertEqual(workspace.home.winfo_manager(), '')
        self.assertTrue(workspace.breadcrumb.cget('text').endswith('Audio'))
        self.app.conversion_running = True
        try:
            workspace.nav_buttons['Preferences'].invoke()
            self.assertEqual(workspace.mode, 'library')
            self.assertEqual(workspace.section, 'Audio')
        finally:
            self.app.conversion_running = False

    def test_elevenlabs_connection_from_preferences(self):
        from elevenlabs_ui import ElevenLabsDialog
        from elevenlabs_credentials import get_elevenlabs_key

        self.app.deiconify()
        workspace = self.app._file_workspace
        workspace.nav_buttons['Preferences'].invoke()
        button = next(child for card in workspace.preferences.winfo_children()
                      for child in card.winfo_children()
                      if hasattr(child, 'invoke') and child.cget('text').startswith('Connect to ElevenLabs'))
        keys = {}
        self.enterContext(patch.dict(os.environ, {'ELEVENLABS_API_KEY': ''}))
        store = self.enterContext(patch('elevenlabs_credentials._credential_store')).return_value
        store.get_password.side_effect = lambda service, account: keys.get((service, account))
        store.set_password.side_effect = lambda service, account, key: keys.update({(service, account): key})
        store.delete_password.side_effect = lambda service, account: keys.pop((service, account))
        check = self.enterContext(patch('elevenlabs_ui.check_elevenlabs_connection',
                                        side_effect=[RuntimeError('Key rejected.'), 'free']))
        button.invoke()
        dialog = next(child for child in self.app.winfo_children() if isinstance(child, ElevenLabsDialog))
        self.addCleanup(dialog.destroy)
        self.assertEqual(dialog.key_entry.cget('show'), '*')
        check.assert_not_called()
        dialog.key_entry.insert(0, 'test-key')

        def finish_check():
            dialog.check_button.invoke()
            deadline = time.monotonic() + 3
            while dialog.check_button.cget('state') == 'disabled' and time.monotonic() < deadline:
                self.app.update()
                time.sleep(0.01)
            self.assertEqual(dialog.check_button.cget('state'), 'normal')

        finish_check()
        self.assertEqual(dialog.status.cget('text'), 'Key rejected.')
        self.assertEqual(get_elevenlabs_key(), '')
        finish_check()
        self.assertIn('verified and saved', dialog.status.cget('text'))
        self.assertIn('paid ElevenLabs plan', dialog.status.cget('text'))
        self.assertEqual(dialog.key_entry.get(), '')
        self.assertEqual(get_elevenlabs_key(), 'test-key')
        dialog.remove_button.invoke()
        self.assertEqual(get_elevenlabs_key(), '')

    def test_extra_features_enables_subtitle_translation_after_one_download(self):
        from model_catalog import catalog

        workspace = self.app._file_workspace
        with patch.dict(os.environ, {'SHADOW_MODEL_DIR': str(Path(self.tmp.name) / 'models')}):
            workspace.nav_buttons['Video'].invoke()
            self.assertNotIn('subtitle-translate', workspace.visible_tools)
            workspace.nav_buttons['Preferences'].invoke()
            card_buttons = [child for card in workspace.preferences.winfo_children()
                            for child in card.winfo_children()
                            if hasattr(child, 'invoke') and child.cget('text').startswith('Extra features')]
            self.assertEqual(len(card_buttons), 1)
            card_buttons[0].invoke()
            studio = workspace.studio_panel
            panel = studio.panels['Models']
            self.assertEqual(studio.tabs.get(), 'Models')
            self.assertEqual(set(panel.cards), {entry.key for entry in catalog()})
            _, tile, _, _, status, download = panel.cards['translate-es-en']
            self.assertEqual(tile.winfo_manager(), 'grid')
            self.assertEqual(status.cget('text'), 'Download · about 150 MB')
            scale = panel.parent._get_widget_scaling()
            with patch.object(panel.parent, 'winfo_width', return_value=round(720 * scale)):
                panel.layout()
                first = panel.cards['image-background'][1]
                second = panel.cards['image-background-quality'][1]
                self.assertEqual(first.grid_info()['row'], second.grid_info()['row'])
                self.assertNotEqual(first.grid_info()['column'], second.grid_info()['column'])
            with patch.object(panel.parent, 'winfo_width', return_value=round(450 * scale)):
                panel.layout()
                self.assertEqual(first.grid_info()['column'], second.grid_info()['column'])

            def download_file(_url, destination, **_kwargs):
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(b'model')

            with patch('model_catalog._repository_files', return_value=['model.bin', 'source.spm', 'target.spm']), \
                 patch('model_catalog._download', side_effect=download_file), \
                 patch.object(studio, '_run', side_effect=lambda work, **_: work(lambda _message: None)):
                download.invoke()

            self.assertEqual(status.cget('text'), 'Installed · 15 B\nDownload · about 150 MB')
            self.assertIn('Removable features · 15 B', panel.storage_summary.cget('text'))
            self.assertEqual(download.cget('text'), 'Remove')
            panel.removable_only.set(True)
            panel.refresh()
            self.assertEqual(panel.visible_keys, {'translate-es-en'})
            self.assertEqual(tile.winfo_manager(), 'grid')
            self.assertEqual(first.winfo_manager(), '')
            workspace.nav_buttons['Video'].invoke()
            self.assertIn('subtitle-translate', workspace.visible_tools)
            workspace.open(next(tool for tool in workspace.tools if tool.key == 'subtitle-translate'))
            choice, routes = studio.panels['Advanced workflows'].translation_choice
            self.assertEqual(routes[choice.get()], ('es', 'en'))

            with patch('studio_workflow_ui.messagebox.askyesno', return_value=True) as confirm, \
                 patch.object(studio, '_run', side_effect=lambda work, **_: work(lambda _message: None)):
                download.invoke()
            self.assertIn('free 15 B', confirm.call_args.args[1])
            self.assertIn('Removable features · 0 B', panel.storage_summary.cget('text'))
            self.assertEqual(panel.visible_keys, set())
            self.assertEqual(panel.empty.winfo_manager(), 'pack')

    def test_extra_features_downloads_ai_speech_for_text_to_audio(self):
        from ollama_speech import FEATURE_KEY, SpeechModel

        model = SpeechModel("test:1", "Test narrator", "English", 104)
        folder = Path(self.tmp.name) / "voice-models"
        workspace = self.app._file_workspace

        def install(_entry, progress, _cancel, *, download_progress):
            progress("Checking the Ollama runtime…")
            self.assertEqual(bar.cget("mode"), "indeterminate")
            self.assertEqual(bar.winfo_manager(), "grid")

            download_progress("Downloading Ollama runtime", 512 * 1024, 0)
            self.assertIn("512.0 KB downloaded", status.cget("text"))
            self.assertEqual(bar.cget("mode"), "indeterminate")

            download_progress("Downloading voice model file", 512 * 1024, 1024 * 1024)
            self.assertIn("512.0 KB of 1.0 MB · 50%", status.cget("text"))
            self.assertEqual(bar.cget("mode"), "determinate")
            self.assertEqual(bar.get(), 0.5)
            panel.refresh()
            self.assertEqual(bar.get(), 0.5)
            self.assertIn("50%", status.cget("text"))

            model.manifest.parent.mkdir(parents=True)
            model.manifest.touch()
            return folder

        with patch("ollama_speech.models_folder", return_value=folder), \
             patch("ollama_speech.speech_model", return_value=model), \
             patch("studio_dialog.speech_model", return_value=model):
            workspace.nav_buttons["Preferences"].invoke()
            workspace.open(next(tool for tool in workspace.tools if tool.key == "models"))
            studio = workspace.studio_panel
            panel = studio.panels["Models"]
            _, tile, _, _, status, button = panel.cards[FEATURE_KEY]
            bar = panel.download_bars[FEATURE_KEY]
            self.assertEqual(bar.winfo_manager(), "")
            self.assertEqual(tile.winfo_manager(), "grid")
            self.assertIn("104 MB", status.cget("text"))
            self.assertEqual(button.cget("text"), "Download")
            def run(work, **_kwargs):
                studio._busy = True
                try:
                    work(lambda _message: None)
                finally:
                    studio._busy = False

            with patch("model_catalog.install", side_effect=install) as download, \
                 patch.object(studio, "_run", side_effect=run):
                button.invoke()
                download.assert_called_once()
            self.assertEqual(bar.winfo_manager(), "")
            self.assertEqual(button.cget("text"), "Remove")
            studio.open_tool("speak")
            self.assertIn(model.voice_label, studio.voice_menu.cget("values"))

    def test_ai_image_tools_guide_fresh_install_to_the_right_model(self):
        from model_catalog import IMAGE_MODELS

        workspace = self.app._file_workspace
        models = Path(self.tmp.name) / 'models'
        with patch.dict(os.environ, {'SHADOW_MODEL_DIR': str(models)}):
            workspace.nav_buttons['Images'].invoke()
            self.assertTrue({'image-restore', 'image-background', 'image-object'} <= set(workspace.visible_tools))
            _, restore, _, requirement = workspace._tool_rows['image-restore']
            self.assertIn('Model download required', requirement.cget('text'))

            def download_model(_url, destination, **_kwargs):
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(b'model')

            with patch('model_catalog._download', side_effect=download_model) as download:
                restore.invoke()
                download.assert_not_called()
                studio = workspace.studio_panel
                panel = studio.panels['Models']
                self.assertEqual(studio.tabs.get(), 'Models')
                self.assertEqual(panel.visible_keys, {'image-restore'})
                panel.show_all.invoke()
                self.assertIn('image-background', panel.visible_keys)
                panel.show('image-restore')
                with patch.object(studio, '_run', side_effect=lambda work, **_: work(lambda _message: None)):
                    panel.cards['image-restore'][-1].invoke()
                download.assert_called_once()
            workspace.back_from_tool()
            self.assertEqual(requirement.winfo_manager(), '')
            restore.invoke()
            workflow = studio.panels['Advanced workflows']
            self.assertEqual(workflow.action.get(), 'AI Restore')
            self.assertEqual(workflow.variables['scale'].get(), '2×')

            pack = models / 'image-ai' / IMAGE_MODELS['image-background-quality']
            pack.touch()
            workspace.nav_buttons['Images'].invoke()
            _, cutout, _, cutout_requirement = workspace._tool_rows['image-background']
            self.assertEqual(cutout_requirement.winfo_manager(), '')
            cutout.invoke()
            self.assertEqual(workflow.action.get(), 'Remove background')
            self.assertEqual(workflow.variables['quality'].get(), 'Auto')

    def test_extra_features_file_buttons_use_the_selected_feature_and_file(self):
        workspace = self.app._file_workspace
        workspace.nav_buttons['Preferences'].invoke()
        workspace.open(next(tool for tool in workspace.tools if tool.key == 'models'))
        studio = workspace.studio_panel
        panel = studio.panels['Models']
        entry, tile, *_ = panel.cards['image-restore']
        save = next(child for child in tile.winfo_children()
                    if hasattr(child, 'invoke') and child.cget('text') == 'Save file…')
        toolbar = next(child for child in panel.parent.winfo_children()
                       if any(hasattr(item, 'invoke') and item.cget('text') == 'Install from file…'
                              for item in child.winfo_children()))
        install = next(child for child in toolbar.winfo_children()
                       if hasattr(child, 'invoke') and child.cget('text') == 'Install from file…')
        filename = Path(self.tmp.name) / 'usb-model.onnx'
        with patch.object(studio, '_run', side_effect=lambda work, **_: work(lambda _message: None)), \
             patch('studio_workflow_ui.filedialog.asksaveasfilename', return_value=str(filename)), \
             patch('studio_workflow_ui.filedialog.askopenfilename', return_value=str(filename)), \
             patch('feature_files.save_feature_file', return_value=filename) as export_file, \
             patch('feature_files.install_feature_file', return_value=(entry, filename.parent)) as import_file:
            save.invoke()
            install.invoke()
        self.assertEqual(export_file.call_args.args, (entry, filename))
        self.assertEqual(import_file.call_args.args, (filename,))

    def test_sidebar_local_ai_can_draft_without_a_file(self):
        workspace = self.app._file_workspace
        workspace.nav_buttons['Local AI'].invoke()
        studio = workspace.studio_panel
        self.assertEqual(studio.tabs.get(), 'Local AI')
        panel = studio.panels['Local AI']
        panel.prompt.insert('1.0', 'Draft a short invitation.')

        def draft(prompt, *, model, cancel_check, on_text):
            on_text('Join us')
            self.assertEqual(panel.response.get('1.0', 'end-1c'), 'Join us')
            return 'Join us on Friday.', 'starter:1b'

        with patch('local_ai_ui.setup_text_ai', return_value=['starter:1b']) as setup, \
             patch('local_ai_ui.ask_local_ai', side_effect=draft) as ask, \
             patch.object(studio, '_run', side_effect=lambda work, **_: work(lambda _message: None)):
            panel.setup()
            panel.generate()
        setup.assert_called_once()
        self.assertEqual(ask.call_args.args, ('Draft a short invitation.',))
        self.assertEqual(panel.response.get('1.0', 'end-1c'), 'Join us on Friday.')

    def test_remove_objects_paints_and_passes_only_the_selected_mask(self):
        from types import SimpleNamespace
        from PIL import Image
        from model_catalog import IMAGE_MODELS

        workspace = self.app._file_workspace
        root = Path(self.tmp.name)
        source = root / 'photo.png'
        result = root / 'edited.png'
        Image.new('RGB', (160, 90), 'white').save(source)
        self.app._ingest_image_paths([source])
        models = root / 'models'
        with patch.dict(os.environ, {'SHADOW_MODEL_DIR': str(models)}):
            model = models / 'image-ai' / IMAGE_MODELS['image-object']
            model.parent.mkdir(parents=True)
            model.touch()
            workspace.nav_buttons['Images'].invoke()
            self.assertIn('image-object', workspace.visible_tools)
            workspace.open(next(tool for tool in workspace.tools if tool.key == 'image-object'))
            studio = workspace.studio_panel
            panel = studio.panels['Remove objects']
            self.assertEqual(studio.tabs.get(), 'Remove objects')
            panel.select(source)
            panel.rect = (0, 0, 200, 100)
            panel.begin_stroke(SimpleNamespace(x=40, y=20))
            panel.extend_stroke(SimpleNamespace(x=90, y=40))
            panel.end_stroke()
            studio.output.set(str(root))
            with patch('object_removal_ui.remove_objects', return_value=result) as remove, \
                 patch.object(studio, '_run', side_effect=lambda work: work(lambda _message: None)):
                panel.run()
            self.assertEqual(remove.call_args.kwargs['strokes'], ((0.04, ((0.2, 0.2), (0.45, 0.4))),))
            self.assertEqual(panel.result, result)
            panel.undo()
            self.assertEqual(panel.strokes, [])

    def test_collection_groups_and_cached_rows_stay_in_order(self):
        workspace = self.app._file_workspace
        with patch.object(workspace, 'render_tools', wraps=workspace.render_tools) as render:
            workspace.nav_buttons['Video'].invoke()
        self.assertEqual(render.call_count, 1)
        self.assertEqual(workspace.tool_groups, ['Convert & edit', 'Audio & transcription', 'Subtitles'])
        keys = workspace.visible_tools
        self.assertLess(keys.index('trim'), keys.index('transcribe'))
        self.assertLess(keys.index('transcribe'), keys.index('subtitle-edit'))
        previous = workspace._tool_rows['trim'][0]
        workspace.nav_buttons['Audio'].invoke()
        workspace.nav_buttons['Video'].invoke()
        self.assertIs(workspace._tool_rows['trim'][0], previous)
        self.assertEqual(workspace.visible_tools, keys)

    def test_search_coalesces_fast_typing(self):
        import time
        workspace = self.app._file_workspace
        workspace.show_library()
        with patch.object(workspace, 'render_tools') as render:
            for query in ('s', 'su', 'sub', 'subtitle'):
                workspace.query.set(query)
                workspace._schedule_search()
            self.assertEqual(render.call_count, 0)
            deadline = time.monotonic() + .2
            while time.monotonic() < deadline:
                self.app.update()
                time.sleep(.005)
            render.assert_called_once()

    def test_completion_opens_actual_output_and_handles_removed_file(self):
        from converter import ConversionResult
        source = self.add(['photo.png'])[0]
        output = Path(self.tmp.name) / 'actual-output.webp'
        output.write_bytes(b'output')
        workspace = self.app._file_workspace
        workspace.open(next(t for t in workspace.tools if t.key == 'convert-image'))
        result = ConversionResult(source, output, 100, 60, '40%', 'Completed')
        workspace.show_batch_result([result], False, 1.2)
        self.assertEqual(workspace.result_card.winfo_manager(), 'grid')
        self.assertNotEqual(workspace.result_card.grid_info()['row'], workspace.queue.grid_info()['row'])
        self.assertEqual(workspace.result_title.cget('text'), 'Your files are ready')
        self.assertEqual(self.app.settings_tabview.winfo_manager(), '')
        self.assertEqual(workspace.output.winfo_manager(), '')
        with patch('utils.open_file_or_folder') as opened:
            workspace.result_open.invoke()
            opened.assert_called_once_with(output)
            output.unlink()
            workspace.result_open.invoke()
            self.assertEqual(opened.call_count, 1)
        self.assertIn('moved or deleted', self.app.status_text.get())
        workspace.back_to_actions()
        self.assertEqual(workspace.result_card.winfo_manager(), '')

    def test_quick_compression_shares_settings_and_discloses_transforms(self):
        self.add(['photo.png'])
        workspace = self.app._file_workspace
        workspace.open(next(t for t in workspace.tools if t.key == 'convert-image'))
        panel = workspace.quick_compress
        self.assertEqual(panel.winfo_manager(), 'grid')
        self.assertEqual(self.app.settings_tabview.winfo_manager(), '')
        self.assertIn('Original dimensions', panel.summary.cget('text'))
        self.app.enable_watermark.set(True)
        self.assertIn('Watermark', panel.summary.cget('text'))
        panel.quality.delete(0, 'end')
        panel.quality.insert(0, '87')
        self.assertEqual(self.app.quality_text.get(), '87')
        panel.toggle.invoke()
        self.assertEqual(self.app.settings_tabview.winfo_manager(), 'grid')
        self.app.quality_text.set('65')
        panel.toggle.invoke()
        self.assertEqual(panel.quality.get(), '65')
        self.assertTrue(self.app.enable_watermark.get())
        self.app._clear_all()
        self.assertEqual(panel.winfo_manager(), '')

    def test_partial_and_cancelled_batches_do_not_claim_all_files_ready(self):
        from converter import ConversionResult
        source, second = self.add(['first.png', 'second.png'])
        output = Path(self.tmp.name) / 'first.webp'
        output.write_bytes(b'output')
        workspace = self.app._file_workspace
        workspace.open(next(t for t in workspace.tools if t.key == 'convert-image'))
        results = [ConversionResult(source, output, 100, 50, '50%', 'Completed'),
                   ConversionResult(second, None, 100, None, '-', 'Failed', 'bad input')]
        for result in results:self.app._display_result(result)
        self.app.events.put(('complete', (results, False, 2.0)))
        with patch('main.record_batch'), patch('main.play_completion_sound'):
            self.app._process_events()
        self.assertEqual(workspace.result_title.cget('text'), 'Some files need attention')
        self.assertIn('1 failed', workspace.result_detail.cget('text'))
        with patch.object(self.app, '_start_conversion') as start:
            workspace.result_retry.invoke()
        start.assert_called_once_with(only=[second])
        workspace.show_batch_result([], True, .1)
        self.assertEqual(workspace.result_title.cget('text'), 'Conversion stopped')
        self.assertEqual(workspace.result_open.winfo_manager(), '')
        self.assertEqual(workspace.result_card.winfo_manager(), 'grid')
        self.app._clear_all()
        self.assertIsNone(workspace._batch_result)

    def test_favorites_save_order_and_remove_without_losing_other_settings(self):
        import settings
        settings.update_setting('theme', 'Light')
        workspace = self.app._file_workspace
        workspace.nav_buttons['Audio'].invoke()
        workspace._favorite_buttons['speak'].invoke()
        workspace._favorite_buttons['transcribe'].invoke()
        workspace.nav_buttons['Favorites'].invoke()
        self.assertEqual(workspace.visible_tools, ['speak', 'transcribe'])
        self.assertEqual(settings.load_settings()['favorite_tools'], ['speak', 'transcribe'])
        self.assertEqual(settings.load_settings()['theme'], 'Light')
        workspace._favorite_buttons['speak'].invoke()
        self.assertEqual(workspace.visible_tools, ['transcribe'])
        self.assertEqual(settings.load_settings()['favorite_tools'], ['transcribe'])
        workspace._favorite_buttons['transcribe'].invoke()
        self.assertEqual(workspace.visible_tools, [])
        self.assertIn('No favorites yet', workspace._layout_items[0][1].cget('text'))

    def test_favorites_survive_restart_and_ignore_obsolete_or_invalid_keys(self):
        import settings, main
        settings.update_setting('favorite_tools', ['speak', 'removed-tool', 'speak', None, 'transcribe'])
        self.app.destroy()
        with patch.object(main.WebPCompressorApp, '_show_setup_status_if_needed'), patch.object(main.WebPCompressorApp, '_show_missing_runtime_warning_if_needed'):
            restored = main.WebPCompressorApp()
        restored.withdraw()
        try:
            workspace = restored._file_workspace
            workspace.nav_buttons['Favorites'].invoke()
            self.assertEqual(workspace.visible_tools, ['speak', 'transcribe'])
            workspace._tool_rows['speak'][1].invoke()
            self.assertEqual(workspace.studio_panel.tabs.get(), 'Text to Audio')
            workspace.studio_panel.destroy()
        finally:restored.destroy()

    def test_favorite_search_is_scoped_and_write_failure_keeps_session_working(self):
        workspace = self.app._file_workspace
        with patch('settings.update_setting', return_value=False):
            workspace._toggle_favorite('speak')
        self.assertIn('this session', self.app.status_text.get())
        workspace.nav_buttons['Favorites'].invoke()
        workspace.query.set('transcribe');workspace.render_tools()
        self.assertEqual(workspace.visible_tools, [])
        workspace.query.set('voice');workspace.render_tools()
        self.assertEqual(workspace.visible_tools, ['speak'])
        workspace.show_library('Audio')
        self.assertEqual(workspace._favorite_buttons['speak'].cget('text'), '\u2605')

    def test_role_shortcuts_reuse_real_tools_and_keep_full_catalog(self):
        from agency_roles import ROLE_TOOLS
        from settings import load_settings
        workspace=self.app._file_workspace
        workspace.show_library()
        for role,keys in ROLE_TOOLS.items():
            workspace._set_role(role)
            self.assertTrue(set(keys)<={tool.key for tool in workspace.tools})
            self.assertEqual([widget for kind,widget in workspace._layout_items if kind=='featured'],[workspace._featured[key] for key in keys])
        self.assertEqual(load_settings()['workspace_role'],'Developers & IT')
        workspace.query.set('voiceover');workspace.render_tools()
        self.assertEqual(workspace.visible_tools[0],'speak')


class FaceBlurActionTests(WorkspaceFlowTests):
    def test_image_exposes_face_blur_and_opens_workspace_on_its_folder(self):
        workspace = self.app._file_workspace
        paths = self.add(['event.jpg', 'notes.pdf'])
        self.assertIn('face-blur', workspace.visible_tools)
        tools = {t.key: t for t in tool_catalog()}
        self.assertEqual(tools['face-blur'].inputs(paths), [paths[0]])
        opened = []
        with patch.object(self.app, '_open_face_blur_tool', side_effect=lambda folder=None: opened.append(folder)):
            workspace.open(tools['face-blur'])
        self.assertEqual(opened, [str(paths[0].parent)])
