import ctypes
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path


KERNEL = ctypes.WinDLL("kernel32", use_last_error=True)


class StartupInfo(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("reserved", wintypes.LPWSTR),
        ("desktop", wintypes.LPWSTR), ("title", wintypes.LPWSTR),
        ("x", wintypes.DWORD), ("y", wintypes.DWORD),
        ("x_size", wintypes.DWORD), ("y_size", wintypes.DWORD),
        ("x_chars", wintypes.DWORD), ("y_chars", wintypes.DWORD),
        ("fill", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("show", wintypes.WORD), ("reserved_size", wintypes.WORD),
        ("reserved_bytes", ctypes.c_void_p),
        ("stdin", wintypes.HANDLE), ("stdout", wintypes.HANDLE), ("stderr", wintypes.HANDLE),
    ]


class ProcessInfo(ctypes.Structure):
    _fields_ = [
        ("process", wintypes.HANDLE), ("thread", wintypes.HANDLE),
        ("pid", wintypes.DWORD), ("thread_id", wintypes.DWORD),
    ]


KERNEL.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
KERNEL.OpenProcess.restype = wintypes.HANDLE
KERNEL.CloseHandle.argtypes = (wintypes.HANDLE,)
KERNEL.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
KERNEL.GetProcessTimes.restype = wintypes.BOOL
KERNEL.QueryFullProcessImageNameW.argtypes = (
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
)
KERNEL.QueryFullProcessImageNameW.restype = wintypes.BOOL
KERNEL.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
KERNEL.WaitForSingleObject.restype = wintypes.DWORD
KERNEL.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
KERNEL.GetExitCodeProcess.restype = wintypes.BOOL
KERNEL.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
KERNEL.CreateJobObjectW.restype = wintypes.HANDLE
KERNEL.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
KERNEL.AssignProcessToJobObject.restype = wintypes.BOOL
KERNEL.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
KERNEL.TerminateJobObject.restype = wintypes.BOOL
KERNEL.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
KERNEL.TerminateProcess.restype = wintypes.BOOL
KERNEL.CreateProcessW.argtypes = (
    wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
    wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
    ctypes.POINTER(StartupInfo), ctypes.POINTER(ProcessInfo),
)
KERNEL.CreateProcessW.restype = wintypes.BOOL
KERNEL.ResumeThread.argtypes = (wintypes.HANDLE,)
KERNEL.ResumeThread.restype = wintypes.DWORD
KERNEL.AttachConsole.argtypes = (wintypes.DWORD,)
KERNEL.AttachConsole.restype = wintypes.BOOL
KERNEL.SetConsoleCtrlHandler.argtypes = (ctypes.c_void_p, wintypes.BOOL)
KERNEL.SetConsoleCtrlHandler.restype = wintypes.BOOL
KERNEL.GenerateConsoleCtrlEvent.argtypes = (wintypes.DWORD, wintypes.DWORD)
KERNEL.GenerateConsoleCtrlEvent.restype = wintypes.BOOL


def require(value):
    if not value:
        raise ctypes.WinError(ctypes.get_last_error())
    return value


def identity_from_handle(handle, pid):
    creation, exit_time, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
    require(KERNEL.GetProcessTimes(
        handle, ctypes.byref(creation), ctypes.byref(exit_time),
        ctypes.byref(kernel_time), ctypes.byref(user_time),
    ))
    size = wintypes.DWORD(32768)
    image = ctypes.create_unicode_buffer(size.value)
    require(KERNEL.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size)))
    return {"pid": pid, "created": (creation.dwHighDateTime << 32) | creation.dwLowDateTime,
            "image": image.value}


def process_identity(pid):
    handle = require(KERNEL.OpenProcess(0x1000, False, pid))
    try:
        return identity_from_handle(handle, pid)
    finally:
        KERNEL.CloseHandle(handle)


def is_running(identity, *, strict=False):
    try:
        handle = require(KERNEL.OpenProcess(0x1000 | 0x100000, False, identity["pid"]))
    except OSError as error:
        if strict and error.winerror not in (87, 1168):
            raise
        return False
    try:
        return identity_from_handle(handle, identity["pid"]) == identity and KERNEL.WaitForSingleObject(handle, 0) == 258
    finally:
        KERNEL.CloseHandle(handle)


class ProcessJob:
    def __init__(self):
        self.job = require(KERNEL.CreateJobObjectW(None, None))
        self.process = None
        self.identity = None

    def adopt(self, root, children=()):
        for identity in (root, *children):
            handle = require(KERNEL.OpenProcess(0x1000 | 0x100000 | 0x0100 | 0x0001, False, identity["pid"]))
            try:
                if identity_from_handle(handle, identity["pid"]) != identity:
                    raise RuntimeError("The process identity changed before adoption")
                require(KERNEL.AssignProcessToJobObject(self.job, handle))
                if identity == root:
                    self.process = handle
                    self.identity = identity
                    handle = None
            finally:
                if handle:
                    KERNEL.CloseHandle(handle)

    def start(self, command, cwd, environment, *, visible=True):
        startup = StartupInfo(cb=ctypes.sizeof(StartupInfo))
        startup.title = "Remmie host"
        startup.flags = 0x00000001
        startup.show = 5 if visible else 0
        info = ProcessInfo()
        command_line = ctypes.create_unicode_buffer(subprocess.list2cmdline([str(item) for item in command]))
        block = ctypes.create_unicode_buffer("\0".join(
            f"{key}={value}" for key, value in sorted(environment.items(), key=lambda item: item[0].upper())
        ) + "\0\0")
        flags = 0x00000004 | 0x00000400 | 0x00000010
        require(KERNEL.CreateProcessW(
            str(command[0]), command_line, None, None, False, flags, block, str(cwd),
            ctypes.byref(startup), ctypes.byref(info),
        ))
        self.process = info.process
        try:
            require(KERNEL.AssignProcessToJobObject(self.job, self.process))
            self.identity = identity_from_handle(self.process, info.pid)
            if KERNEL.ResumeThread(info.thread) == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error())
        except Exception:
            KERNEL.TerminateProcess(self.process, 1)
            KERNEL.TerminateJobObject(self.job, 1)
            raise
        finally:
            KERNEL.CloseHandle(info.thread)
        return self.identity

    def poll(self):
        if KERNEL.WaitForSingleObject(self.process, 0) == 258:
            return None
        code = wintypes.DWORD()
        require(KERNEL.GetExitCodeProcess(self.process, ctypes.byref(code)))
        return code.value

    def terminate(self):
        require(KERNEL.TerminateJobObject(self.job, 1))

    def close(self):
        if self.process:
            KERNEL.CloseHandle(self.process)
            self.process = None
        if self.job:
            KERNEL.CloseHandle(self.job)
            self.job = None


def _console_interrupt(pid):
    import time

    KERNEL.FreeConsole()
    require(KERNEL.AttachConsole(pid))
    try:
        require(KERNEL.SetConsoleCtrlHandler(None, True))
        require(KERNEL.GenerateConsoleCtrlEvent(0, 0))
        time.sleep(0.15)
    finally:
        KERNEL.FreeConsole()


def console_interrupt(pid):
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
    try:
        result = subprocess.run(
            [sys.executable, "-c",
             "import sys; from remmie.winprocess import _console_interrupt; _console_interrupt(int(sys.argv[1]))",
             str(pid)], env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=5,
        )
    except subprocess.SubprocessError as error:
        raise OSError("The console interruption helper failed") from error
    if result.returncode:
        raise OSError("The host console could not be interrupted")
