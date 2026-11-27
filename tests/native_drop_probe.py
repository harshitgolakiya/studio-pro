"""Exercise the OLE drop target inside Tk's event loop in a child process.

Runs as a separate process because the failure mode being guarded against
(entering Tcl with a stale thread state) aborts the interpreter outright.
Drops are delivered from an `after` callback, i.e. while Tk is inside
Tcl_DoOneEvent with Python's thread state handed to Tcl -- the same situation
as a real Explorer drop arriving through OLE's message pump.
"""
from __future__ import annotations

from pathlib import Path
import sys
import threading
import tkinter as tk

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import drag_drop
import _fake_dataobject

root = tk.Tk()
label = tk.Label(root, text='Waiting')
label.pack()
received: list[list[str]] = []
owner = threading.get_ident()
paths = [r'C:\Dropped files\résumé.png', r'C:\Dropped files\字幕.srt']


def receive(files: list[str]) -> None:
    assert threading.get_ident() == owner
    received.append(files)
    label.configure(text=str(len(received)))  # entering Tcl here must be safe
    if len(received) == 4:
        root.quit()


assert drag_drop.hook_dropfiles(root, receive)
hwnd = drag_drop._toplevel_hwnd(root)
target = drag_drop._HOOKED_WINDOWS[hwnd]
assert drag_drop.ole32.RegisterDragDrop(hwnd, target.pointer) != 0, 'window should already be registered'


def drop() -> None:
    enter, effect = _fake_dataobject.drop_onto(target, paths)
    assert enter == drag_drop.DROPEFFECT_COPY and effect == drag_drop.DROPEFFECT_COPY, (enter, effect)
    # Nothing is delivered synchronously from inside the COM call.
    assert len(received) < 4


for delay in (100, 200, 300, 400):
    root.after(delay, drop)
root.after(5000, root.quit)
root.mainloop()
drag_drop.unhook_dropfiles(root)
assert root not in drag_drop._DROP_BRIDGES
assert hwnd not in drag_drop._HOOKED_WINDOWS
# After revoke a fresh registration must succeed again (proves RevokeDragDrop ran).
assert drag_drop.ole32.RegisterDragDrop(hwnd, target.pointer) == 0
drag_drop.ole32.RevokeDragDrop(hwnd)
root.destroy()
assert received == [paths] * 4, received
print('Native posted drops passed')
