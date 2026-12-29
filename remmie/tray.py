"""Native Windows notification icon; callbacks never call Tk from this thread."""
import ctypes as C
from ctypes import wintypes as W
import os
import threading
import uuid

WM_CLOSE,WM_DESTROY,WM_COMMAND,WM_NULL=0x10,2,0x111,0
WM_TRAY,WM_UPDATE=0x800b,0x800c
HWND_TOPMOST,HWND_NOTOPMOST=-1,-2
MENU_OWNER_POSITION_FLAGS=0x0001|0x0002|0x0010  # Preserve geometry; do not activate here.
MENU_OWNER_SHOW_FLAGS=0x0001|0x0010|0x0040
COMMANDS={1001:"show",1002:"start",1003:"stop",1004:"restart",1005:"disconnect",1006:"exit"}


def menu_items(alive=False, viewer=False, busy=False):
    return [(1001,"Show Remmie Host",True),None,
            (1002,"Start sharing",not alive and not busy),
            (1003,"Stop sharing",alive and not busy),
            (1004,"Restart host",alive and not busy),
            (1005,"Disconnect viewer",alive and viewer and not busy),None,
            (1006,"Exit (stop sharing)",not busy)]


LRESULT=C.c_ssize_t
WNDPROC=C.WINFUNCTYPE(LRESULT,W.HWND,W.UINT,C.c_size_t,C.c_ssize_t)


class WNDCLASS(C.Structure):
    _fields_=[("style",W.UINT),("lpfnWndProc",WNDPROC),("cbClsExtra",C.c_int),
              ("cbWndExtra",C.c_int),("hInstance",W.HINSTANCE),("hIcon",W.HICON),
              ("hCursor",W.HANDLE),("hbrBackground",W.HBRUSH),
              ("lpszMenuName",W.LPCWSTR),("lpszClassName",W.LPCWSTR)]


class GUID(C.Structure):
    _fields_=[("data",C.c_ubyte*16)]


class NOTIFYICONDATA(C.Structure):
    _fields_=[("cbSize",W.DWORD),("hWnd",W.HWND),("uID",W.UINT),("uFlags",W.UINT),
              ("uCallbackMessage",W.UINT),("hIcon",W.HICON),("szTip",W.WCHAR*128),
              ("dwState",W.DWORD),("dwStateMask",W.DWORD),("szInfo",W.WCHAR*256),
              ("uVersion",W.UINT),("szInfoTitle",W.WCHAR*64),("dwInfoFlags",W.DWORD),
              ("guidItem",GUID),("hBalloonIcon",W.HICON)]


class TrayIcon:
    def __init__(self, icon, on_action):
        if os.name!="nt":raise OSError("The notification icon requires Windows")
        self.icon_path,self.on_action=str(icon),on_action
        self.lock=threading.Lock();self.ready=threading.Event();self.stopping=threading.Event()
        self.hwnd=None;self.available=False;self.error=None;self.tip="Remmie Host"
        self.notification=None
        self.state={"alive":False,"viewer":False,"busy":False}
        self.thread=threading.Thread(target=self._run,name="remmie-tray",daemon=True)
        self.thread.start()
        if not self.ready.wait(5):
            self.stop();raise OSError("The Windows notification area did not respond")
        if self.error:
            self.stop();raise OSError(self.error)

    def _bind(self):
        self.user=C.WinDLL("user32",use_last_error=True)
        self.shell=C.WinDLL("shell32",use_last_error=True)
        self.kernel=C.WinDLL("kernel32",use_last_error=True)
        bindings=[(self.kernel,"GetModuleHandleW",W.HMODULE,[W.LPCWSTR]),
            (self.user,"RegisterClassW",W.ATOM,[C.POINTER(WNDCLASS)]),
            (self.user,"UnregisterClassW",W.BOOL,[W.LPCWSTR,W.HINSTANCE]),
            (self.user,"CreateWindowExW",W.HWND,[W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,C.c_int,C.c_int,C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,W.LPVOID]),
            (self.user,"DefWindowProcW",LRESULT,[W.HWND,W.UINT,C.c_size_t,C.c_ssize_t]),
            (self.user,"DestroyWindow",W.BOOL,[W.HWND]),
            (self.user,"PostMessageW",W.BOOL,[W.HWND,W.UINT,C.c_size_t,C.c_ssize_t]),
            (self.user,"PostQuitMessage",None,[C.c_int]),
            (self.user,"GetMessageW",W.BOOL,[C.POINTER(W.MSG),W.HWND,W.UINT,W.UINT]),
            (self.user,"TranslateMessage",W.BOOL,[C.POINTER(W.MSG)]),
            (self.user,"DispatchMessageW",LRESULT,[C.POINTER(W.MSG)]),
            (self.user,"RegisterWindowMessageW",W.UINT,[W.LPCWSTR]),
            (self.user,"LoadImageW",W.HANDLE,[W.HINSTANCE,W.LPCWSTR,W.UINT,C.c_int,C.c_int,W.UINT]),
            (self.user,"LoadIconW",W.HICON,[W.HINSTANCE,C.c_void_p]),
            (self.user,"DestroyIcon",W.BOOL,[W.HICON]),
            (self.user,"CreatePopupMenu",W.HMENU,[]),
            (self.user,"AppendMenuW",W.BOOL,[W.HMENU,W.UINT,C.c_size_t,W.LPCWSTR]),
            (self.user,"SetMenuDefaultItem",W.BOOL,[W.HMENU,W.UINT,W.UINT]),
            (self.user,"GetCursorPos",W.BOOL,[C.POINTER(W.POINT)]),
            (self.user,"GetSystemMetrics",C.c_int,[C.c_int]),
            (self.user,"SetForegroundWindow",W.BOOL,[W.HWND]),
            (self.user,"SetWindowPos",W.BOOL,[W.HWND,W.HWND,C.c_int,C.c_int,C.c_int,C.c_int,W.UINT]),
            (self.user,"ShowWindow",W.BOOL,[W.HWND,C.c_int]),
            (self.user,"TrackPopupMenu",W.UINT,[W.HMENU,W.UINT,C.c_int,C.c_int,C.c_int,W.HWND,C.c_void_p]),
            (self.user,"DestroyMenu",W.BOOL,[W.HMENU]),
            (self.shell,"Shell_NotifyIconW",W.BOOL,[W.DWORD,C.POINTER(NOTIFYICONDATA)])]
        for library,name,result,args in bindings:
            function=getattr(library,name);function.restype=result;function.argtypes=args

    def _data(self):
        value=NOTIFYICONDATA();value.cbSize=C.sizeof(value);value.hWnd=self.hwnd;value.uID=1
        value.uFlags=1|2|4;value.uCallbackMessage=WM_TRAY;value.hIcon=self.icon
        with self.lock:value.szTip=self.tip[:127]
        return value

    def _add(self):
        value=self._data()
        self.available=bool(self.shell.Shell_NotifyIconW(0,C.byref(value)))
        if self.available:
            value.uVersion=4
            self.shell.Shell_NotifyIconW(4,C.byref(value))
        return self.available

    def update(self, *, alive=False, viewer=False, busy=False, tip="Remmie Host"):
        with self.lock:
            changed=tip!=self.tip
            self.state=dict(alive=bool(alive),viewer=bool(viewer),busy=bool(busy));self.tip=tip
        if changed and self.hwnd:self.user.PostMessageW(self.hwnd,WM_UPDATE,0,0)

    def _command(self, command):
        with self.lock:items=menu_items(**self.state)
        if any(item and item[0]==command and item[2] for item in items):
            self.on_action(COMMANDS[command])

    def notify(self,title,message):
        with self.lock:self.notification=(str(title)[:63],str(message)[:255])
        if self.hwnd:self.user.PostMessageW(self.hwnd,WM_UPDATE,0,0)

    def _menu(self):
        menu=self.user.CreatePopupMenu()
        if not menu:raise C.WinError(C.get_last_error())
        raised=False
        try:
            with self.lock:items=menu_items(**self.state)
            for item in items:
                if item is None:self.user.AppendMenuW(menu,0x800,0,None)
                else:self.user.AppendMenuW(menu,0 if item[2] else 1,item[0],item[1])
            self.user.SetMenuDefaultItem(menu,1001,0)
            point=W.POINT();self.user.GetCursorPos(C.byref(point))
            # A hidden/off-screen owner cannot reliably acquire foreground
            # ordering. Show its one pixel beneath the menu anchor temporarily.
            # The actual host window is never shown or made topmost here.
            if not self.user.SetWindowPos(self.hwnd,HWND_TOPMOST,point.x,point.y,0,0,MENU_OWNER_SHOW_FLAGS):
                raise C.WinError(C.get_last_error())
            raised=True
            self.user.SetForegroundWindow(self.hwnd)
            command=self.user.TrackPopupMenu(menu,0x100|2,point.x,point.y,0,self.hwnd,None)
        finally:
            if raised:
                self.user.SetWindowPos(self.hwnd,HWND_NOTOPMOST,0,0,0,0,MENU_OWNER_POSITION_FLAGS)
                self.user.ShowWindow(self.hwnd,0)
                self.user.PostMessageW(self.hwnd,WM_NULL,0,0)
            self.user.DestroyMenu(menu)
        if command:self._command(command)
        else:
            value=self._data();self.shell.Shell_NotifyIconW(3,C.byref(value))

    def _run(self):
        registered=False;owned_icon=False;self.icon=None
        class_name="RemmieTray-"+uuid.uuid4().hex
        try:
            self._bind();instance=self.kernel.GetModuleHandleW(None)
            self.icon=self.user.LoadImageW(None,self.icon_path,1,0,0,0x10|0x40)
            owned_icon=bool(self.icon)
            if not self.icon:self.icon=self.user.LoadIconW(None,C.c_void_p(32512))
            taskbar_created=self.user.RegisterWindowMessageW("TaskbarCreated")
            @WNDPROC
            def procedure(hwnd,message,wparam,lparam):
                try:
                    if message==WM_TRAY:
                        event=lparam&0xffff
                        if event==0x405:self.on_action('updates')  # NIN_BALLOONUSERCLICK
                        elif event in (0x400,0x401,0x203,0x202):self.on_action("show")
                        elif event in (0x7b,0x205):self._menu()
                        return 0
                    if message==WM_COMMAND:self._command(wparam&0xffff);return 0
                    if message==WM_UPDATE:
                        if self.available:
                            value=self._data();self.available=bool(self.shell.Shell_NotifyIconW(1,C.byref(value)))
                            with self.lock:notification=self.notification;self.notification=None
                            if notification:
                                value.uFlags|=0x10;value.szInfoTitle,value.szInfo=notification;value.dwInfoFlags=1
                                self.shell.Shell_NotifyIconW(1,C.byref(value))
                        return 0
                    if message==taskbar_created:self._add();return 0
                    if message==WM_CLOSE:self.user.DestroyWindow(hwnd);return 0
                    if message==WM_DESTROY:self.user.PostQuitMessage(0);return 0
                except Exception as error:
                    self.error=str(error);self.available=False
                return self.user.DefWindowProcW(hwnd,message,wparam,lparam)
            self._procedure=procedure
            window_class=WNDCLASS();window_class.lpfnWndProc=procedure;window_class.hInstance=instance
            window_class.lpszClassName=class_name
            if not self.user.RegisterClassW(C.byref(window_class)):raise C.WinError(C.get_last_error())
            registered=True
            # Park the one-pixel tool owner outside the virtual screen initially.
            # It is only shown beneath an open menu, never in taskbar/Alt-Tab.
            x=self.user.GetSystemMetrics(76)-2;y=self.user.GetSystemMetrics(77)-2
            self.hwnd=self.user.CreateWindowExW(0x80,class_name,"Remmie notification area",0x80000000,x,y,1,1,None,None,instance,None)
            if not self.hwnd:raise C.WinError(C.get_last_error())
            if self.stopping.is_set():return
            if not self._add():raise OSError("Windows could not add Remmie to the notification area")
            self.ready.set();message=W.MSG()
            while True:
                result=self.user.GetMessageW(C.byref(message),None,0,0)
                if result==0:break
                if result==-1:raise C.WinError(C.get_last_error())
                self.user.TranslateMessage(C.byref(message));self.user.DispatchMessageW(C.byref(message))
        except Exception as error:self.error=str(error)
        finally:
            self.available=False
            if self.hwnd:
                value=self._data();self.shell.Shell_NotifyIconW(2,C.byref(value))
                self.user.DestroyWindow(self.hwnd);self.hwnd=None
            if owned_icon:self.user.DestroyIcon(self.icon)
            if registered:self.user.UnregisterClassW(class_name,instance)
            self.ready.set()

    def stop(self):
        self.stopping.set()
        if self.hwnd:
            self.user.PostMessageW(self.hwnd,0x1f,0,0)  # Cancel an open popup before closing.
            self.user.PostMessageW(self.hwnd,WM_CLOSE,0,0)
        if self.thread is not threading.current_thread():self.thread.join(timeout=2)
