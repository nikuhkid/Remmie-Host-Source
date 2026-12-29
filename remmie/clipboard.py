import ctypes
import time
from ctypes import wintypes


CLIPBOARD_LIMIT = 8192
CF_UNICODETEXT = 13


class WindowsClipboard:
    def __init__(self):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.window = None
        self.user32.CreateWindowExW.argtypes = (
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
        )
        self.user32.CreateWindowExW.restype = wintypes.HWND
        self.user32.DestroyWindow.argtypes = (wintypes.HWND,)
        self.user32.DestroyWindow.restype = wintypes.BOOL
        self.user32.OpenClipboard.argtypes = (wintypes.HWND,)
        self.user32.OpenClipboard.restype = wintypes.BOOL
        self.user32.CloseClipboard.restype = wintypes.BOOL
        self.user32.EmptyClipboard.restype = wintypes.BOOL
        self.user32.IsClipboardFormatAvailable.argtypes = (wintypes.UINT,)
        self.user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
        self.user32.GetClipboardData.argtypes = (wintypes.UINT,)
        self.user32.GetClipboardData.restype = wintypes.HANDLE
        self.user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
        self.user32.SetClipboardData.restype = wintypes.HANDLE
        self.kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
        self.kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
        self.kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
        self.kernel32.GlobalLock.restype = ctypes.c_void_p
        self.kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
        self.kernel32.GlobalSize.argtypes = (wintypes.HGLOBAL,)
        self.kernel32.GlobalSize.restype = ctypes.c_size_t
        self.kernel32.GlobalFree.argtypes = (wintypes.HGLOBAL,)
        self.kernel32.GlobalFree.restype = wintypes.HGLOBAL

    def _open(self):
        if self.window is None:
            self.window = self.user32.CreateWindowExW(
                0, "STATIC", "Remmie clipboard", 0, 0, 0, 0, 0,
                wintypes.HWND(-3), None, None, None,
            )
            if not self.window:
                raise ctypes.WinError(ctypes.get_last_error())
        for _ in range(5):
            if self.user32.OpenClipboard(self.window):
                return
            time.sleep(0.02)
        self.close()
        raise OSError("The host clipboard is busy. Try again.")

    def get_text(self):
        self._open()
        try:
            if not self.user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                raise ValueError("The host clipboard does not contain text")
            handle = self.user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            size = self.kernel32.GlobalSize(handle)
            if size > CLIPBOARD_LIMIT * 2 + 2:
                raise ValueError("Clipboard text exceeds the 8 KiB limit")
            pointer = self.kernel32.GlobalLock(handle)
            if not pointer:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                text = ctypes.string_at(pointer, size).decode("utf-16-le").split("\0", 1)[0]
            finally:
                self.kernel32.GlobalUnlock(handle)
            if len(text.encode("utf-8")) > CLIPBOARD_LIMIT:
                raise ValueError("Clipboard text exceeds the 8 KiB limit")
            return text
        finally:
            self.user32.CloseClipboard()
            self.close()

    def set_text(self, text):
        if not isinstance(text, str) or "\0" in text:
            raise ValueError("Clipboard text must be a string without null characters")
        if len(text.encode("utf-8")) > CLIPBOARD_LIMIT:
            raise ValueError("Clipboard text exceeds the 8 KiB limit")
        data = (text + "\0").encode("utf-16-le")
        handle = self.kernel32.GlobalAlloc(0x0002, len(data))
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            pointer = self.kernel32.GlobalLock(handle)
            if not pointer:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                ctypes.memmove(pointer, data, len(data))
            finally:
                self.kernel32.GlobalUnlock(handle)
            self._open()
            try:
                if not self.user32.EmptyClipboard():
                    raise ctypes.WinError(ctypes.get_last_error())
                if not self.user32.SetClipboardData(CF_UNICODETEXT, handle):
                    raise ctypes.WinError(ctypes.get_last_error())
                handle = None
            finally:
                self.user32.CloseClipboard()
                self.close()
        finally:
            if handle:
                self.kernel32.GlobalFree(handle)

    def close(self):
        if self.window:
            self.user32.DestroyWindow(self.window)
            self.window = None
