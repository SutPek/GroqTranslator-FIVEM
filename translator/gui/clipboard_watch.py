"""Windows clipboard helpers for the automatic Ctrl+C translation flow.

The GUI polls the clipboard sequence number (cheap Win32 call) instead of
running a clipboard-viewer chain: when the number changes and the clipboard
holds text, the copied text is translated and the result is written back to
the clipboard so a Ctrl+V in any other app pastes the translation.
"""

from __future__ import annotations

import ctypes
import os
import time

CF_UNICODETEXT = 13
_EXCLUDE_FORMAT_NAME = "ExcludeClipboardContentFromMonitorProcessing"
_GMEM_MOVEABLE = 0x0002
_OPEN_ATTEMPTS = 10
_OPEN_RETRY_S = 0.015

if os.name == "nt":
    from ctypes import wintypes

    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
    _user32.GetClipboardSequenceNumber.argtypes = []
    _user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
    _user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    _user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    _user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    _user32.RegisterClipboardFormatW.restype = wintypes.UINT
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = wintypes.BOOL
    _user32.EmptyClipboard.argtypes = []
    _user32.EmptyClipboard.restype = wintypes.BOOL
    _user32.GetClipboardData.argtypes = [wintypes.UINT]
    _user32.GetClipboardData.restype = wintypes.HANDLE
    _user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _user32.SetClipboardData.restype = wintypes.HANDLE
    _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    _kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalFree.restype = wintypes.HGLOBAL
    _kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL
    _exclude_format = int(_user32.RegisterClipboardFormatW(_EXCLUDE_FORMAT_NAME))
else:  # pragma: no cover - the app targets Windows
    _user32 = None
    _kernel32 = None
    _exclude_format = 0


def supported() -> bool:
    return _user32 is not None


def clipboard_sequence() -> int:
    """Windows clipboard change counter (0 when unavailable)."""
    if _user32 is None:
        return 0
    try:
        return int(_user32.GetClipboardSequenceNumber())
    except Exception:
        return 0


def clipboard_has_text() -> bool:
    """True when the clipboard currently offers plain Unicode text."""
    if _user32 is None:
        return False
    try:
        return bool(_user32.IsClipboardFormatAvailable(CF_UNICODETEXT))
    except Exception:
        return False


def clipboard_excluded() -> bool:
    """True when the clipboard owner asked monitors not to process the content.

    Password managers and similar tools set this format so clipboard watchers
    leave secrets alone.
    """
    if _user32 is None or not _exclude_format:
        return False
    try:
        return bool(_user32.IsClipboardFormatAvailable(_exclude_format))
    except Exception:
        return False


def foreground_is_self() -> bool:
    """True when this process owns the foreground window (copies made inside the GUI)."""
    if _user32 is None:
        return False
    try:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) == os.getpid()
    except Exception:
        return False


def _open_clipboard() -> bool:
    for attempt in range(_OPEN_ATTEMPTS):
        try:
            if _user32.OpenClipboard(None):
                return True
        except Exception:
            return False
        if attempt + 1 < _OPEN_ATTEMPTS:
            time.sleep(_OPEN_RETRY_S)
    return False


def read_clipboard_text() -> str:
    """Return the clipboard's Unicode text ('' when empty, non-text or busy)."""
    if _user32 is None:
        return ""
    if not _open_clipboard():
        return ""
    try:
        if not _user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ""
        handle = _user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(handle)
    except Exception:
        return ""
    finally:
        try:
            _user32.CloseClipboard()
        except Exception:
            pass


def set_clipboard_text(text: str) -> bool:
    """Replace the Windows clipboard with ``text`` (CF_UNICODETEXT)."""
    if _user32 is None:
        return False
    data = (text + "\0").encode("utf-16-le")
    handle = _kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
    if not handle:
        return False
    ptr = _kernel32.GlobalLock(handle)
    if not ptr:
        _kernel32.GlobalFree(handle)
        return False
    try:
        ctypes.memmove(ptr, data, len(data))
    finally:
        _kernel32.GlobalUnlock(handle)
    if not _open_clipboard():
        _kernel32.GlobalFree(handle)
        return False
    try:
        _user32.EmptyClipboard()
        if not _user32.SetClipboardData(CF_UNICODETEXT, handle):
            _kernel32.GlobalFree(handle)
            return False
        # The system now owns the handle; freeing it here would corrupt the clipboard.
        return True
    except Exception:
        return False
    finally:
        try:
            _user32.CloseClipboard()
        except Exception:
            pass
