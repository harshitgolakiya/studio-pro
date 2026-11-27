"""Windows drag-and-drop for Tk / CustomTkinter windows via an OLE drop target.

Why not subclass the window procedure (the previous approach)?
    A Python WNDPROC installed with SetWindowLongPtr sits in front of Tk's own
    window procedure for *every* message. Each message then runs
    Python -> CallWindowProcW -> Tk WndProc -> Tcl_ServiceAll, and when that
    chain is entered while Python already sits inside a Tk callback (Tcl has
    handed the thread state to Python), _tkinter re-enters with a NULL thread
    state and Python aborts the process ("Fatal Python error"). Crash dumps of
    the packaged app showed exactly that stack. It only needs a message that is
    *sent* to the window while a Python callback runs — common during a real
    Explorer drag, when UI Automation and the shell poke the target window.

    An OLE IDropTarget avoids the problem entirely: Windows calls our object
    only for drag events, nothing else is routed through Python, and the
    callbacks never touch Tcl. Dropped paths are queued and delivered to the
    Tk thread from Tk's own event loop by TkEventBridge.

Public API (unchanged): hook_dropfiles(widget, on_drop_files) / unhook_dropfiles(widget).
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import sys
from typing import Any, Callable

from ui_dispatch import TkEventBridge

logger = logging.getLogger(__name__)

# {hwnd: DropTarget}   – one registered COM object per toplevel window
_HOOKED_WINDOWS: dict[int, Any] = {}
# {hwnd: callback}
_CALLBACKS: dict[int, Callable[[list[str]], None]] = {}
_DROP_BRIDGES: dict[Any, TkEventBridge] = {}

WM_DROPFILES = 0x0233  # kept for callers/tests that reference the constant
CF_HDROP = 15
DVASPECT_CONTENT = 1
TYMED_HGLOBAL = 1
DROPEFFECT_NONE = 0
DROPEFFECT_COPY = 1
S_OK = 0
S_FALSE = 1
E_NOINTERFACE = ctypes.c_long(0x80004002).value
E_FAIL = ctypes.c_long(0x80004005).value
E_POINTER = ctypes.c_long(0x80004003).value
GA_ROOT = 2

if sys.platform == "win32":
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)

    user32.GetAncestor.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]

    shell32.DragQueryFileW.restype = wintypes.UINT
    shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]

    ole32.OleInitialize.restype = ctypes.c_long
    ole32.OleInitialize.argtypes = [ctypes.c_void_p]
    ole32.RegisterDragDrop.restype = ctypes.c_long
    ole32.RegisterDragDrop.argtypes = [wintypes.HWND, ctypes.c_void_p]
    ole32.RevokeDragDrop.restype = ctypes.c_long
    ole32.RevokeDragDrop.argtypes = [wintypes.HWND]
    ole32.ReleaseStgMedium.restype = None
    ole32.ReleaseStgMedium.argtypes = [ctypes.c_void_p]

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        @classmethod
        def from_string(cls, text: str) -> "GUID":
            text = text.strip("{}")
            parts = text.split("-")
            g = cls()
            g.Data1 = int(parts[0], 16)
            g.Data2 = int(parts[1], 16)
            g.Data3 = int(parts[2], 16)
            tail = bytes.fromhex(parts[3] + parts[4])
            g.Data4 = (ctypes.c_ubyte * 8)(*tail)
            return g

        def __eq__(self, other: object) -> bool:
            return isinstance(other, GUID) and bytes(self) == bytes(other)

    IID_IUnknown = GUID.from_string("00000000-0000-0000-C000-000000000046")
    IID_IDropTarget = GUID.from_string("00000122-0000-0000-C000-000000000046")

    class POINTL(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class FORMATETC(ctypes.Structure):
        _fields_ = [("cfFormat", wintypes.WORD), ("ptd", ctypes.c_void_p), ("dwAspect", wintypes.DWORD),
                    ("lindex", ctypes.c_long), ("tymed", wintypes.DWORD)]

    class STGMEDIUM(ctypes.Structure):
        _fields_ = [("tymed", wintypes.DWORD), ("hGlobal", ctypes.c_void_p), ("pUnkForRelease", ctypes.c_void_p)]

    # IDataObject vtable slots we call on the *source's* object.
    _GetData = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(FORMATETC), ctypes.POINTER(STGMEDIUM))
    _QueryGetData = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(FORMATETC))
    _DATAOBJ_GETDATA = 3
    _DATAOBJ_QUERYGETDATA = 5

    # Our IDropTarget vtable.
    _QueryInterface = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
    _AddRef = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
    _Release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
    _DragEnter = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, POINTL, ctypes.POINTER(wintypes.DWORD))
    _DragOver = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.DWORD, POINTL, ctypes.POINTER(wintypes.DWORD))
    _DragLeave = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)
    _Drop = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, POINTL, ctypes.POINTER(wintypes.DWORD))

    class IDropTargetVtbl(ctypes.Structure):
        _fields_ = [("QueryInterface", _QueryInterface), ("AddRef", _AddRef), ("Release", _Release),
                    ("DragEnter", _DragEnter), ("DragOver", _DragOver), ("DragLeave", _DragLeave), ("Drop", _Drop)]

    class IDropTargetObject(ctypes.Structure):
        _fields_ = [("lpVtbl", ctypes.POINTER(IDropTargetVtbl))]

    def _vtable_call(obj: int, index: int, proto):
        """Fetch slot *index* of a COM object's vtable as a callable."""
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0]
        fn = ctypes.cast(vtbl, ctypes.POINTER(ctypes.c_void_p))[index]
        return proto(fn)

    def _hdrop_files(hglobal: int) -> list[str]:
        files: list[str] = []
        count = shell32.DragQueryFileW(hglobal, 0xFFFFFFFF, None, 0)
        for i in range(count):
            length = shell32.DragQueryFileW(hglobal, i, None, 0)
            buf = ctypes.create_unicode_buffer(length + 1)
            shell32.DragQueryFileW(hglobal, i, buf, length + 1)
            if buf.value:
                files.append(buf.value)
        return files

    def extract_hdrop_paths(data_object: int) -> list[str]:
        """Read CF_HDROP paths from an IDataObject pointer. Never touches Tk."""
        fmt = FORMATETC(CF_HDROP, None, DVASPECT_CONTENT, -1, TYMED_HGLOBAL)
        medium = STGMEDIUM()
        hr = _vtable_call(data_object, _DATAOBJ_GETDATA, _GetData)(data_object, ctypes.byref(fmt), ctypes.byref(medium))
        if hr != S_OK or not medium.hGlobal:
            return []
        try:
            return _hdrop_files(medium.hGlobal)
        finally:
            ole32.ReleaseStgMedium(ctypes.byref(medium))

    def _has_hdrop(data_object: int) -> bool:
        fmt = FORMATETC(CF_HDROP, None, DVASPECT_CONTENT, -1, TYMED_HGLOBAL)
        try:
            return _vtable_call(data_object, _DATAOBJ_QUERYGETDATA, _QueryGetData)(data_object, ctypes.byref(fmt)) == S_OK
        except Exception:
            return False

    class DropTarget:
        """A minimal, single-use IDropTarget COM object bound to one HWND.

        Every method is invoked by OLE on the window's thread while Tk's
        event loop is pumping messages. They do bookkeeping only; the
        operator callback runs later from Tk's loop via the bridge.
        """

        def __init__(self, hwnd: int, bridge: TkEventBridge) -> None:
            self.hwnd = hwnd
            self.bridge = bridge
            self.refcount = 1
            self.accepting = False
            # Bound callbacks must stay referenced for the object's lifetime.
            self._thunks = (
                _QueryInterface(self._query_interface), _AddRef(self._add_ref), _Release(self._release),
                _DragEnter(self._drag_enter), _DragOver(self._drag_over), _DragLeave(self._drag_leave), _Drop(self._drop),
            )
            self.vtbl = IDropTargetVtbl(*self._thunks)
            self.obj = IDropTargetObject(ctypes.pointer(self.vtbl))
            self.pointer = ctypes.addressof(self.obj)

        # --- IUnknown ------------------------------------------------------
        def _query_interface(self, this: int, riid, out) -> int:
            try:
                if not out:
                    return E_POINTER
                if riid.contents == IID_IUnknown or riid.contents == IID_IDropTarget:
                    out[0] = self.pointer
                    self.refcount += 1
                    return S_OK
                out[0] = None
                return E_NOINTERFACE
            except Exception:
                return E_FAIL

        def _add_ref(self, this: int) -> int:
            self.refcount += 1
            return self.refcount

        def _release(self, this: int) -> int:
            self.refcount = max(0, self.refcount - 1)
            return self.refcount

        # --- IDropTarget ---------------------------------------------------
        def _drag_enter(self, this: int, data_object: int, key_state: int, pt, effect) -> int:
            try:
                self.accepting = bool(data_object) and _has_hdrop(data_object) and self.hwnd in _CALLBACKS
                effect[0] = DROPEFFECT_COPY if self.accepting else DROPEFFECT_NONE
                return S_OK
            except Exception:
                logger.exception("DragEnter failed")
                self.accepting = False
                return E_FAIL

        def _drag_over(self, this: int, key_state: int, pt, effect) -> int:
            try:
                effect[0] = DROPEFFECT_COPY if self.accepting else DROPEFFECT_NONE
                return S_OK
            except Exception:
                return E_FAIL

        def _drag_leave(self, this: int) -> int:
            self.accepting = False
            return S_OK

        def _drop(self, this: int, data_object: int, key_state: int, pt, effect) -> int:
            try:
                files = extract_hdrop_paths(data_object) if data_object else []
                self.accepting = False
                callback = _CALLBACKS.get(self.hwnd)
                if files and callback is not None:
                    # Defer: we are inside OLE's call on Tk's message pump; never
                    # enter Tcl from here. TkEventBridge runs it from Tk's loop.
                    self.bridge.post(lambda f=files, cb=callback: cb(f), defer=True)
                    effect[0] = DROPEFFECT_COPY
                else:
                    effect[0] = DROPEFFECT_NONE
                return S_OK
            except Exception:
                logger.exception("Drop failed")
                try:
                    effect[0] = DROPEFFECT_NONE
                except Exception:
                    pass
                return E_FAIL

        def deliver(self, files: list[str]) -> None:
            """Programmatic drop (tests / automation): same path as a real drop."""
            callback = _CALLBACKS.get(self.hwnd)
            if files and callback is not None:
                self.bridge.post(lambda f=list(files), cb=callback: cb(f), defer=True)


def _toplevel_hwnd(widget: Any) -> int:
    child_hwnd = int(widget.winfo_id())
    return int(user32.GetAncestor(child_hwnd, GA_ROOT) or child_hwnd)


def hook_dropfiles(widget: Any, on_drop_files: Callable[[list[str]], None]) -> bool:
    """Accept file drops on the toplevel window that contains *widget*.

    Returns True when the window accepts drops. Safe to call again to replace
    the callback.
    """
    if sys.platform != "win32":
        return False
    try:
        widget.update_idletasks()
    except Exception:
        pass
    try:
        hwnd = _toplevel_hwnd(widget)
    except Exception as err:
        logger.warning("Could not get window handle for widget: %s", err)
        return False
    if not hwnd:
        return False

    bridge = _DROP_BRIDGES.get(widget)
    if bridge is None:
        bridge = _DROP_BRIDGES[widget] = TkEventBridge(widget)
    _CALLBACKS[hwnd] = on_drop_files
    if hwnd in _HOOKED_WINDOWS:
        return True

    hr = ole32.OleInitialize(None)
    if hr not in (S_OK, S_FALSE):
        # RPC_E_CHANGED_MODE (0x80010106): thread already in the MTA; OLE drops
        # need an STA. Nothing we can do without breaking whoever set that up.
        logger.warning("OleInitialize failed (0x%08x); drag and drop disabled", hr & 0xFFFFFFFF)
        return False

    target = DropTarget(hwnd, bridge)
    hr = ole32.RegisterDragDrop(hwnd, target.pointer)
    if hr != S_OK:
        logger.warning("RegisterDragDrop failed (0x%08x); drag and drop disabled", hr & 0xFFFFFFFF)
        return False
    _HOOKED_WINDOWS[hwnd] = target
    target.widget = widget
    logger.debug("drag and drop registered on hwnd 0x%x", hwnd)
    return True


def unhook_dropfiles(widget: Any = None) -> None:
    """Revoke drop targets for *widget*'s window (or every window when None)."""
    if sys.platform != "win32":
        return
    for hwnd, target in list(_HOOKED_WINDOWS.items()):
        if widget is None or getattr(target, "widget", None) is widget:
            try:
                ole32.RevokeDragDrop(hwnd)
            except Exception:
                pass
            _HOOKED_WINDOWS.pop(hwnd, None)
            _CALLBACKS.pop(hwnd, None)
    for owner in list(_DROP_BRIDGES):
        if widget is None or owner is widget:
            _DROP_BRIDGES.pop(owner).close()


def simulate_drop(widget: Any, files: list[str]) -> bool:
    """Deliver *files* through the registered target as if they were dropped."""
    if sys.platform != "win32":
        return False
    try:
        hwnd = _toplevel_hwnd(widget)
    except Exception:
        return False
    target = _HOOKED_WINDOWS.get(hwnd)
    if target is None:
        return False
    target.deliver(files)
    return True
