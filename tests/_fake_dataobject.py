"""A ctypes IDataObject that offers CF_HDROP, for exercising the OLE drop target.

Mirrors what Explorer hands us during a real drag: GetData(CF_HDROP) returns
an HGLOBAL holding a DROPFILES block with a double-NUL terminated UTF-16 list.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

import drag_drop

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL

GUID = drag_drop.GUID
FORMATETC = drag_drop.FORMATETC
STGMEDIUM = drag_drop.STGMEDIUM
POINTL = drag_drop.POINTL
IID_IDataObject = GUID.from_string("0000010e-0000-0000-C000-000000000046")

DV_E_FORMATETC = ctypes.c_long(0x80040064).value
E_NOTIMPL = ctypes.c_long(0x80004001).value


class DROPFILES(ctypes.Structure):
    _fields_ = [("pFiles", wintypes.DWORD), ("pt", wintypes.POINT), ("fNC", wintypes.BOOL), ("fWide", wintypes.BOOL)]


def make_hdrop(paths: list[str]) -> int:
    payload = ("\0".join(paths) + "\0\0").encode("utf-16le")
    header = DROPFILES()
    header.pFiles = ctypes.sizeof(header)
    header.fWide = True
    handle = kernel32.GlobalAlloc(0x42, ctypes.sizeof(header) + len(payload))
    assert handle
    pointer = kernel32.GlobalLock(handle)
    assert pointer
    ctypes.memmove(pointer, ctypes.byref(header), ctypes.sizeof(header))
    ctypes.memmove(pointer + ctypes.sizeof(header), payload, len(payload))
    kernel32.GlobalUnlock(handle)
    return handle


_QI = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
_REF = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
_GETDATA = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(FORMATETC), ctypes.POINTER(STGMEDIUM))
_QUERYGETDATA = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(FORMATETC))
_STUB = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)


class IDataObjectVtbl(ctypes.Structure):
    _fields_ = [("QueryInterface", _QI), ("AddRef", _REF), ("Release", _REF),
                ("GetData", _GETDATA), ("GetDataHere", _STUB), ("QueryGetData", _QUERYGETDATA),
                ("GetCanonicalFormatEtc", _STUB), ("SetData", _STUB), ("EnumFormatEtc", _STUB),
                ("DAdvise", _STUB), ("DUnadvise", _STUB), ("EnumDAdvise", _STUB)]


class IDataObjectObject(ctypes.Structure):
    _fields_ = [("lpVtbl", ctypes.POINTER(IDataObjectVtbl))]


class FakeDataObject:
    def __init__(self, paths: list[str]) -> None:
        self.paths = list(paths)
        self.refcount = 1
        self.get_data_calls = 0
        stub = _STUB(lambda this: E_NOTIMPL)
        self._thunks = (_QI(self._qi), _REF(self._addref), _REF(self._release), _GETDATA(self._get_data), stub,
                        _QUERYGETDATA(self._query_get_data), stub, stub, stub, stub, stub, stub)
        self.vtbl = IDataObjectVtbl(*self._thunks)
        self.obj = IDataObjectObject(ctypes.pointer(self.vtbl))
        self.pointer = ctypes.addressof(self.obj)

    def _qi(self, this, riid, out):
        if riid.contents == drag_drop.IID_IUnknown or riid.contents == IID_IDataObject:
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

    def _matches(self, fmt) -> bool:
        return fmt.contents.cfFormat == drag_drop.CF_HDROP and (fmt.contents.tymed & drag_drop.TYMED_HGLOBAL)

    def _query_get_data(self, this, fmt):
        return 0 if self._matches(fmt) else DV_E_FORMATETC

    def _get_data(self, this, fmt, medium):
        if not self._matches(fmt):
            return DV_E_FORMATETC
        self.get_data_calls += 1
        medium.contents.tymed = drag_drop.TYMED_HGLOBAL
        medium.contents.hGlobal = make_hdrop(self.paths)
        medium.contents.pUnkForRelease = None
        return 0


def drop_onto(target: "drag_drop.DropTarget", paths: list[str]) -> tuple[int, int]:
    """Drive DragEnter -> DragOver -> Drop on *target* exactly as OLE would."""
    source = FakeDataObject(paths)
    effect = wintypes.DWORD(0)
    pt = POINTL(10, 10)
    hr = target.vtbl.DragEnter(target.pointer, source.pointer, 0, pt, ctypes.byref(effect))
    assert hr == 0, hex(hr & 0xFFFFFFFF)
    enter_effect = effect.value
    hr = target.vtbl.DragOver(target.pointer, 0, pt, ctypes.byref(effect))
    assert hr == 0
    hr = target.vtbl.Drop(target.pointer, source.pointer, 0, pt, ctypes.byref(effect))
    assert hr == 0, hex(hr & 0xFFFFFFFF)
    return enter_effect, effect.value
