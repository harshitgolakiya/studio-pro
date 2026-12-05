from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from local_ai_text import DEFAULT_MODEL, OllamaError
import ollama_runtime


class OllamaRuntimeTests(unittest.TestCase):
    def test_fresh_setup_installs_runtime_and_model(self):
        executable = Path("shadow-managed-ollama")
        with patch("local_ai_text.list_local_models", side_effect=[OllamaError("missing"), [], [DEFAULT_MODEL]]), \
             patch("ollama_runtime.find_runtime", return_value=None), \
             patch("ollama_runtime.install_runtime", return_value=executable) as install, \
             patch("ollama_runtime.start_runtime") as start, patch("local_ai_text.pull_model") as pull, \
             patch("settings.update_setting", return_value=True) as settings:
            self.assertEqual(ollama_runtime.setup_text_ai(), [DEFAULT_MODEL])
        install.assert_called_once_with(None, None)
        start.assert_called_once_with(executable, None)
        pull.assert_called_once_with(DEFAULT_MODEL, None, None)
        settings.assert_called_once_with("local_ai_enabled", True)

    def test_existing_local_model_avoids_downloads(self):
        with patch("local_ai_text.list_local_models", return_value=[DEFAULT_MODEL]), \
             patch("ollama_runtime.install_runtime") as install, patch("local_ai_text.pull_model") as pull, \
             patch("settings.update_setting", return_value=True):
            self.assertEqual(ollama_runtime.setup_text_ai(), [DEFAULT_MODEL])
        install.assert_not_called()
        pull.assert_not_called()

    def test_portable_runtime_is_published_after_verification(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / "engines" / "ollama"
            package = ("ollama-test.zip", "a" * 64, 10)

            def fetch(_url, archive, *, sha256, **_):
                self.assertFalse(root.exists())
                self.assertEqual(sha256, package[1])
                with zipfile.ZipFile(archive, "w") as bundle:
                    bundle.writestr(ollama_runtime._binary(root).name, b"standalone runtime")

            with patch("ollama_runtime._runtime_root", return_value=root), \
                 patch("ollama_runtime.runtime_package", return_value=package), patch("model_catalog._download", side_effect=fetch) as download:
                runtime = ollama_runtime.install_runtime()
                self.assertEqual(runtime, ollama_runtime.install_runtime())
                self.assertEqual(runtime.read_bytes(), b"standalone runtime")
                download.assert_called_once()
