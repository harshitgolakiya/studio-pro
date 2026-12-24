from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("SHADOW_NO_QUEUE_RESTORE", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _headless  # noqa: E402,F401 -- stubs modal dialogs so the suite can never hang

from PIL import Image

import drag_drop
from main import WebPCompressorApp


class DragDropTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'win32', 'Windows native drop integration')
    def test_posted_drops_in_native_message_pump(self) -> None:
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name('native_drop_probe.py'))],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Native posted drops passed', result.stdout)

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = WebPCompressorApp()
        cls.app.update()

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.app.destroy()
        except Exception:
            pass

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)

        # Create sample files
        self.img1 = self.tmp_path / "test1.png"
        Image.new("RGB", (50, 50), color="blue").save(self.img1)

        self.img2 = self.tmp_path / "test2.jpg"
        Image.new("RGB", (50, 50), color="red").save(self.img2)

        # Documents, data, subtitles, and archives have contextual tools now.
        self.unsupported_file = self.tmp_path / "unknown.unsupported"
        self.unsupported_file.write_text("not a supported format")

        self.sub_dir = self.tmp_path / "nested"
        self.sub_dir.mkdir()
        self.img3 = self.sub_dir / "test3.png"
        Image.new("RGB", (20, 20), color="green").save(self.img3)

    def tearDown(self) -> None:
        self.app.selected_files.clear()
        self.app.row_ids.clear()
        self.tmp_dir.cleanup()

    def test_drag_drop_hook_active(self) -> None:
        """Verify drag_drop hook is active on the application window."""
        if sys.platform == "win32":
            child_hwnd = int(self.app.winfo_id())
            top_hwnd = ctypes.windll.user32.GetAncestor(child_hwnd, 2) or child_hwnd
            self.assertTrue(top_hwnd in drag_drop._HOOKED_WINDOWS or child_hwnd in drag_drop._HOOKED_WINDOWS)

    def test_on_drop_files_ingests_valid_media_and_ignores_invalid(self) -> None:
        """Verify _on_drop_files handles files, ignores non-media files, and traverses folders."""
        dropped_items = [
            str(self.img1),
            str(self.unsupported_file),  # should be ignored
            str(self.sub_dir),   # should recursively ingest img3
        ]
        self.app._on_drop_files(dropped_items)

        selected_filenames = [p.name for p in self.app.selected_files]
        self.assertIn("test1.png", selected_filenames)
        self.assertIn("test3.png", selected_filenames)
        self.assertNotIn("unknown.unsupported", selected_filenames)
        self.assertEqual(len(self.app.selected_files), 2)

    def test_ole_drop_is_delivered_from_tk_loop(self) -> None:
        """A COM Drop() on the registered target reaches the app's handler."""
        if sys.platform != "win32":
            return
        import _fake_dataobject

        received: list[list[str]] = []
        drag_drop.hook_dropfiles(self.app, lambda files: received.append(files))
        hwnd = drag_drop._toplevel_hwnd(self.app)
        target = drag_drop._HOOKED_WINDOWS[hwnd]
        enter, effect = _fake_dataobject.drop_onto(target, [str(self.img1)])
        self.assertEqual((enter, effect), (drag_drop.DROPEFFECT_COPY, drag_drop.DROPEFFECT_COPY))
        # Delivery happens on the next bridge tick, never inside the COM call.
        self.assertEqual(received, [])
        self.app.after(150, self.app.quit)
        self.app.mainloop()
        self.assertEqual(len(received), 1)
        self.assertEqual(Path(received[0][0]), self.img1)

        # A source without CF_HDROP (e.g. dragged text) is refused, not crashed.
        source = _fake_dataobject.FakeDataObject([])
        source._matches = lambda fmt: False
        eff = wintypes.DWORD(1)
        hr = target.vtbl.DragEnter(target.pointer, source.pointer, 0, drag_drop.POINTL(0, 0), ctypes.byref(eff))
        self.assertEqual((hr, eff.value), (0, drag_drop.DROPEFFECT_NONE))
        target.vtbl.DragLeave(target.pointer)

        drag_drop.hook_dropfiles(self.app, self.app._on_drop_files)

    def test_simulate_drop_uses_registered_target(self) -> None:
        if sys.platform != "win32":
            return
        received: list[list[str]] = []
        drag_drop.hook_dropfiles(self.app, lambda files: received.append(files))
        self.assertTrue(drag_drop.simulate_drop(self.app, [str(self.img2)]))
        self.app.after(150, self.app.quit)
        self.app.mainloop()
        self.assertEqual([Path(f[0]) for f in received], [self.img2])
        drag_drop.hook_dropfiles(self.app, self.app._on_drop_files)

    def test_no_window_procedure_is_subclassed(self) -> None:
        """The crash guard: Tk's own WndProc must stay in place."""
        if sys.platform != "win32":
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetWindowLongPtrW.restype = ctypes.c_void_p
        user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetClassLongPtrW.restype = ctypes.c_void_p
        user32.GetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        hwnd = drag_drop._toplevel_hwnd(self.app)
        # GWLP_WNDPROC (-4) equals GCLP_WNDPROC (-24) when nobody subclassed the window.
        self.assertEqual(user32.GetWindowLongPtrW(hwnd, -4), user32.GetClassLongPtrW(hwnd, -24))


    @unittest.skipUnless(os.environ.get("SHADOW_REAL_DRAG_TEST") == "1", "moves the real mouse; set SHADOW_REAL_DRAG_TEST=1")
    def test_real_ole_drag_from_another_process(self) -> None:
        """Explorer-style drag: a second process calls DoDragDrop and drops on us."""
        import subprocess
        received: list[list[str]] = []
        drag_drop.hook_dropfiles(self.app, lambda files: received.append(files))
        self.app.geometry("900x600+400+200")
        self.app.deiconify()
        self.app.lift()
        self.app.attributes("-topmost", True)
        self.app.update()
        tx = self.app.winfo_rootx() + self.app.winfo_width() // 2
        ty = self.app.winfo_rooty() + self.app.winfo_height() // 2
        child = subprocess.Popen([sys.executable, str(Path(__file__).with_name("real_drag_source.py")), str(tx), str(ty), str(self.img1)],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        import time
        deadline = time.time() + 25
        while child.poll() is None and time.time() < deadline:
            self.app.update()
            time.sleep(0.01)
        for _ in range(40):
            self.app.update()
            time.sleep(0.02)
        self.app.attributes("-topmost", False)
        self.assertEqual(child.returncode, 0, child.stdout.read())
        self.assertEqual([Path(f[0]) for f in received], [self.img1])
        drag_drop.hook_dropfiles(self.app, self.app._on_drop_files)


if __name__ == "__main__":
    unittest.main()
