"""A real OLE drag source: drags CF_HDROP from a tiny window onto a target point.

Usage: python real_drag_source.py <target_x> <target_y> <path> [<path> ...]

It opens a small window, presses the left mouse button on it with SendInput,
calls DoDragDrop (the same call Explorer makes), and from a helper thread
moves the cursor to the target and releases the button. Exit code 0 when the
target accepted the drop (DRAGDROP_S_DROP), 3 when the drag was cancelled.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import drag_drop
import _fake_dataobject

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
ole32 = ctypes.WinDLL("ole32", use_last_error=True)

DRAGDROP_S_DROP = 0x00040100
DRAGDROP_S_CANCEL = 0x00040101
DRAGDROP_S_USEDEFAULTCURSORS = 0x00040102
MK_LBUTTON = 0x0001
INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000

# ---- IDropSource -----------------------------------------------------------
_QI = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(drag_drop.GUID), ctypes.POINTER(ctypes.c_void_p))
_REF = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
_QUERYCONTINUE = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD)
_GIVEFEEDBACK = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.DWORD)
IID_IDropSource = drag_drop.GUID.from_string("00000121-0000-0000-C000-000000000046")


class IDropSourceVtbl(ctypes.Structure):
    _fields_ = [("QueryInterface", _QI), ("AddRef", _REF), ("Release", _REF),
                ("QueryContinueDrag", _QUERYCONTINUE), ("GiveFeedback", _GIVEFEEDBACK)]


class IDropSourceObject(ctypes.Structure):
    _fields_ = [("lpVtbl", ctypes.POINTER(IDropSourceVtbl))]


class DropSource:
    def __init__(self) -> None:
        self.refcount = 1
        self._thunks = (_QI(self._qi), _REF(self._addref), _REF(self._release),
                        _QUERYCONTINUE(self._query_continue), _GIVEFEEDBACK(self._give_feedback))
        self.vtbl = IDropSourceVtbl(*self._thunks)
        self.obj = IDropSourceObject(ctypes.pointer(self.vtbl))
        self.pointer = ctypes.addressof(self.obj)

    def _qi(self, this, riid, out):
        if riid.contents == drag_drop.IID_IUnknown or riid.contents == IID_IDropSource:
            out[0] = self.pointer
            self.refcount += 1
            return 0
        out[0] = None
        return drag_drop.E_NOINTERFACE

    def _addref(self, this):
        self.refcount += 1
        return self.refcount

    def _release(self, this):
        self.refcount -= 1
        return self.refcount

    def _query_continue(self, this, escape_pressed, key_state):
        if escape_pressed:
            return DRAGDROP_S_CANCEL
        if not (key_state & MK_LBUTTON):
            return DRAGDROP_S_DROP
        return 0

    def _give_feedback(self, this, effect):
        return DRAGDROP_S_USEDEFAULTCURSORS


# ---- SendInput helpers -------------------------------------------------------
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("pad", ctypes.c_ubyte * 32)]
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT


def mouse(flags: int, x: int | None = None, y: int | None = None) -> None:
    inp = INPUT()
    inp.type = INPUT_MOUSE
    if x is not None:
        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        inp.mi.dx = int(x * 65535 / (sw - 1))
        inp.mi.dy = int(y * 65535 / (sh - 1))
        flags |= MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_MOVE
    inp.mi.dwFlags = flags
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def main() -> int:
    tx, ty = int(sys.argv[1]), int(sys.argv[2])
    paths = sys.argv[3:]
    import tkinter as tk

    root = tk.Tk()
    root.title("drag source")
    root.geometry("200x120+40+40")
    tk.Label(root, text="drag source").pack(expand=True, fill="both")
    root.update()
    root.lift()
    root.attributes("-topmost", True)
    root.update()
    assert ole32.OleInitialize(None) in (0, 1)
    sx, sy = root.winfo_rootx() + 100, root.winfo_rooty() + 60
    user32.SetCursorPos(sx, sy)
    time.sleep(0.2)
    user32.GetAsyncKeyState.restype = ctypes.c_short
    for _attempt in range(5):
        mouse(MOUSEEVENTF_LEFTDOWN, sx, sy)
        deadline = time.time() + 1.0
        while time.time() < deadline and not (user32.GetAsyncKeyState(0x01) & 0x8000):
            root.update()
            time.sleep(0.02)
        if user32.GetAsyncKeyState(0x01) & 0x8000:
            break
    else:
        print("left button never registered as down", flush=True)
        return 5
    root.update()
    time.sleep(0.15)

    def finish_drag() -> None:
        time.sleep(0.6)
        # Walk the cursor to the target so OLE sees real movement, then release.
        steps = 12
        for i in range(1, steps + 1):
            mouse(MOUSEEVENTF_MOVE, sx + (tx - sx) * i // steps, sy + (ty - sy) * i // steps)
            time.sleep(0.05)
        time.sleep(0.4)
        user32.WindowFromPoint.restype = wintypes.HWND
        user32.WindowFromPoint.argtypes = [wintypes.POINT]
        under = user32.WindowFromPoint(wintypes.POINT(tx, ty))
        root_hwnd = user32.GetAncestor(under, 2)
        title = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(root_hwnd, title, 256)
        print(f"release over hwnd=0x{int(under or 0):x} root=0x{int(root_hwnd or 0):x} title={title.value!r}", flush=True)
        mouse(MOUSEEVENTF_LEFTUP, tx, ty)

    threading.Thread(target=finish_drag, daemon=True).start()
    data = _fake_dataobject.FakeDataObject(paths)
    source = DropSource()
    effect = wintypes.DWORD(0)
    ole32.DoDragDrop.restype = ctypes.c_long
    ole32.DoDragDrop.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    hr = ole32.DoDragDrop(data.pointer, source.pointer, drag_drop.DROPEFFECT_COPY, ctypes.byref(effect))
    print(f"DoDragDrop hr=0x{hr & 0xFFFFFFFF:08x} effect={effect.value} getdata_calls={data.get_data_calls}")
    root.destroy()
    if hr == DRAGDROP_S_DROP and effect.value == drag_drop.DROPEFFECT_COPY:
        return 0
    return 3 if hr == DRAGDROP_S_CANCEL else 4


if __name__ == "__main__":
    raise SystemExit(main())
