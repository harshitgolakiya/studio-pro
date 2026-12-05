import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from feature_files import install_feature_file, save_feature_file, transferable
from model_catalog import ModelEntry
from office_pack import OfficeDownload


class FeatureFileTests(unittest.TestCase):
    def setUp(self):
        self.payload = b"verified-model-payload"
        self.entry = ModelEntry("test-model", "image-ai", "Test model", "Test", 1, "image-ai", "model.onnx",
                                files=(("https://example.invalid/model.onnx", "model.onnx"),),
                                sha256=hashlib.sha256(self.payload).hexdigest())

    def test_installed_model_can_be_saved_and_installed_offline(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            sender = root / "sender"
            original = sender / self.entry.folder / self.entry.marker
            original.parent.mkdir(parents=True)
            original.write_bytes(self.payload)
            with patch.dict(os.environ, {"SHADOW_MODEL_DIR": str(sender)}), patch("feature_files._download") as fetch:
                saved = save_feature_file(self.entry, root / "usb" / "renamed.onnx")
                fetch.assert_not_called()
            recipient = root / "recipient"
            with patch.dict(os.environ, {"SHADOW_MODEL_DIR": str(recipient)}), \
                 patch("feature_files.catalog", return_value=[self.entry]), patch("urllib.request.urlopen") as network:
                entry, path = install_feature_file(saved)
                network.assert_not_called()
            self.assertEqual(entry, self.entry)
            self.assertEqual(path, recipient / self.entry.folder)
            self.assertEqual((path / self.entry.marker).read_bytes(), self.payload)

    def test_unknown_file_is_rejected_before_writing_anything(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "bad.onnx"
            source.write_bytes(self.payload + b"changed")
            with patch.dict(os.environ, {"SHADOW_MODEL_DIR": str(root / "models")}), \
                 patch("feature_files.catalog", return_value=[self.entry]):
                with self.assertRaisesRegex(ValueError, "does not match a verified download"):
                    install_feature_file(source)
            self.assertFalse((root / "models").exists())

    def test_office_file_for_wrong_architecture_gets_a_specific_error(self):
        release = OfficeDownload("1", "Intel Mac", "mac/x86_64", "office.dmg", self.entry.sha256, 1)
        with TemporaryDirectory() as folder:
            source = Path(folder) / "office.dmg"
            source.write_bytes(self.payload)
            with patch("feature_files.office_downloads", return_value=(release,)), \
                 patch("feature_files.office_download", return_value=None), patch("feature_files.install_office") as install:
                with self.assertRaisesRegex(ValueError, "for Intel Mac"):
                    install_feature_file(source)
                install.assert_not_called()

    def test_unpinned_repository_is_not_offered_for_transfer(self):
        self.assertFalse(transferable(ModelEntry("translation", "translation", "Translation", "Test", 1,
                                                "translation/en-fr", "model.bin", repo="model/repo")))
