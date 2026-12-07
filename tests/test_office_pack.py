from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import office_pack
from studio_runtime import StudioCancelled, office_executable


class OfficePackTests(unittest.TestCase):
    def test_existing_engine_needs_no_download(self):
        with patch("office_pack.find_libreoffice", return_value="existing-soffice"), patch("model_catalog._download") as fetch:
            self.assertEqual(office_pack.install_office(), Path("existing-soffice"))
        fetch.assert_not_called()

    def test_only_a_verified_complete_runtime_is_published(self):
        release = office_pack._DOWNLOADS[("win32", "x86_64")]
        with TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "engines" / "libreoffice"

            def extract(_archive, stage, _cancel):
                executable = office_executable(stage)
                executable.parent.mkdir(parents=True)
                executable.touch()
                self.assertFalse(target.exists())

            with patch("office_pack.office_download", return_value=release), patch("model_catalog._download") as fetch, \
                 patch("office_pack._extract", side_effect=extract), patch("office_pack.run_engine", return_value="LibreOffice 26.2.6.2"):
                self.assertEqual(office_pack.install_office(destination=target), office_executable(target).resolve())
            self.assertEqual(fetch.call_args.kwargs["sha256"], release.sha256)
            self.assertTrue(office_executable(target).is_file())
            self.assertEqual(list(target.parent.iterdir()), [target])

    def test_cancelled_install_keeps_the_destination_unpublished(self):
        release = office_pack._DOWNLOADS[("win32", "x86_64")]
        with TemporaryDirectory() as folder:
            target = Path(folder) / "libreoffice"
            with patch("office_pack.office_download", return_value=release), patch("model_catalog._download"), \
                 patch("office_pack._extract", side_effect=StudioCancelled):
                with self.assertRaises(StudioCancelled):
                    office_pack.install_office(destination=target)
            self.assertEqual(list(target.parent.iterdir()), [])

    def test_managed_engine_is_found_and_can_be_removed(self):
        from model_catalog import find_entry, installed_bytes
        from studio_runtime import find_libreoffice

        with TemporaryDirectory() as folder:
            root = Path(folder)
            with patch("settings.get_app_data_dir", return_value=root), patch.dict("os.environ", {"SHADOW_LIBREOFFICE": ""}):
                managed = office_pack.managed_office_root()
                binary = office_executable(managed)
                binary.parent.mkdir(parents=True)
                binary.write_bytes(b'engine')
                (managed / 'data').write_bytes(b'model files')
                with patch('office_pack.office_download', return_value=office_pack._DOWNLOADS[('win32', 'x86_64')]):
                    self.assertEqual(installed_bytes(find_entry('office-libreoffice')), 17)
                self.assertEqual(find_libreoffice(), str(binary.resolve()))
                office_pack.remove_managed_office()
                self.assertFalse(managed.exists())
