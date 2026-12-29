"""Short-lived, non-activating Windows test target. F13 toggles a captured square."""
import ctypes as C
import json
import sys
import tkinter as tk
from ctypes import wintypes as W


def main():
    from .windows import enable_physical_coordinates
    enable_physical_coordinates()
    left,top,width,height=map(int,sys.argv[1:])
    if width<128 or height<128:raise ValueError("Display is too small for the test")
    root=tk.Tk();root.withdraw();root.overrideredirect(True)
    root.attributes("-topmost",True)
    x,y=left+width-96,top+64
    root.geometry(f"64x64{x:+d}{y:+d}")
    canvas=tk.Canvas(root,width=64,height=64,bg="black",highlightthickness=0)
    canvas.pack();root.update_idletasks()
    user=C.WinDLL("user32",use_last_error=True)
    user.GetParent.argtypes=[W.HWND];user.GetParent.restype=W.HWND
    hwnd=user.GetParent(root.winfo_id()) or root.winfo_id()
    user.GetWindowLongW.argtypes=[W.HWND,C.c_int];user.GetWindowLongW.restype=W.LONG
    user.SetWindowLongW.argtypes=[W.HWND,C.c_int,W.LONG]
    user.SetWindowLongW(hwnd,-20,user.GetWindowLongW(hwnd,-20)|0x08000000|0x80)
    user.RegisterHotKey.argtypes=[W.HWND,C.c_int,W.UINT,W.UINT]
    user.UnregisterHotKey.argtypes=[W.HWND,C.c_int]
    user.IsWindow.argtypes=[W.HWND];user.IsWindow.restype=W.BOOL
    user.SetWindowPos.argtypes=[W.HWND,W.HWND,C.c_int,C.c_int,C.c_int,C.c_int,W.UINT]
    if not user.RegisterHotKey(hwnd,7731,0x4000,0x7c):raise OSError("F13 is already reserved by another application")
    procedure=C.WINFUNCTYPE(C.c_ssize_t,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
    user.SetWindowLongPtrW.argtypes=[W.HWND,C.c_int,C.c_void_p];user.SetWindowLongPtrW.restype=C.c_void_p
    user.CallWindowProcW.argtypes=[C.c_void_p,W.HWND,W.UINT,W.WPARAM,W.LPARAM];user.CallWindowProcW.restype=C.c_ssize_t
    bright=False
    @procedure
    def callback(window,message,wparam,lparam):
        nonlocal bright
        if message==0x0312 and wparam==7731:
            bright=not bright
            canvas.configure(bg="white" if bright else "black")
            return 0
        return user.CallWindowProcW(prior,window,message,wparam,lparam)
    prior=user.SetWindowLongPtrW(hwnd,-4,C.cast(callback,C.c_void_p))
    try:
        root.deiconify()
        user.SetWindowPos(hwnd,W.HWND(-1),x,y,64,64,0x10|0x40)
        root.after(300,lambda:print(json.dumps({"x":(width-64)/width,"y":96/height}),flush=True))
        root.after(15000,root.destroy)
        root.mainloop()
    finally:
        user.UnregisterHotKey(hwnd,7731)
        if user.IsWindow(hwnd):user.SetWindowLongPtrW(hwnd,-4,prior)


if __name__=="__main__":main()
