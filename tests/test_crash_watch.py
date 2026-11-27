from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import crash_watch


class CrashWatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name) / "data"
        self.data.mkdir()
        self.dumps = Path(self.tmp.name) / "CrashDumps"
        self.dumps.mkdir()
        self.enterContext(patch.object(crash_watch, "get_app_data_dir", lambda: self.data))
        self.enterContext(patch.object(crash_watch, "crash_dump_dir", lambda: self.dumps))

    def test_clean_session_leaves_nothing_behind(self) -> None:
        self.assertIsNone(crash_watch.check_previous_session("2.0.0"))
        crash_watch.mark_running("2.0.0")
        self.assertTrue(crash_watch.marker_path().is_file())
        crash_watch.mark_clean_exit()
        self.assertFalse(crash_watch.marker_path().is_file())
        self.assertIsNone(crash_watch.check_previous_session("2.0.0"))

    def test_stale_marker_from_dead_process_is_reported_with_dumps(self) -> None:
        crash_watch.marker_path().write_text(json.dumps({"pid": 4_000_000, "started_at": "2026-10-12T10:00:00", "version": "1.9"}))
        (self.dumps / "Shadow.exe.123.dmp").write_bytes(b"x")
        (self.dumps / "notepad.exe.9.dmp").write_bytes(b"x")
        report = crash_watch.check_previous_session("2.0.0")
        self.assertIsNotNone(report)
        self.assertEqual(report.pid, 4_000_000)
        self.assertEqual([Path(d).name for d in report.dumps], ["Shadow.exe.123.dmp"])
        saved = json.loads(crash_watch.report_path().read_text())
        self.assertEqual(saved["version"], "1.9")

    def test_marker_of_a_live_process_is_another_instance(self) -> None:
        crash_watch.marker_path().write_text(json.dumps({"pid": os.getpid() + 7, "started_at": "2026-10-12T10:00:00"}))
        with patch.object(crash_watch, "_pid_alive", return_value=True):
            self.assertIsNone(crash_watch.check_previous_session("2.0.0"))

    def test_marker_from_this_process_is_not_a_crash(self) -> None:
        crash_watch.mark_running("2.0.0")
        self.assertIsNone(crash_watch.check_previous_session("2.0.0"))

    def test_clean_exit_does_not_remove_another_instances_marker(self) -> None:
        crash_watch.marker_path().write_text(json.dumps({"pid": os.getpid() + 1}))
        crash_watch.mark_clean_exit()
        self.assertTrue(crash_watch.marker_path().is_file())


if __name__ == "__main__":
    unittest.main()
