import ctypes
from ctypes import wintypes

from av import VideoFrame
from mss import MSS


def enable_physical_coordinates():
    set_awareness = ctypes.windll.user32.SetProcessDpiAwarenessContext
    set_awareness.argtypes = (ctypes.c_void_p,)
    set_awareness.restype = wintypes.BOOL
    set_awareness(ctypes.c_void_p(-4))  # Per-monitor DPI awareness, version 2.


class WindowsCapture:
    def __init__(self, monitor_number, max_width, max_height):
        self.monitor_number = monitor_number
        self.max_width = max_width
        self.max_height = max_height
        self.capture = None
        self.monitor = None

    def _open(self):
        if self.capture is None:
            self.capture = MSS()
        return self.capture.monitors

    def describe_displays(self):
        monitors = self._open()
        return {
            "selected": self.monitor_number,
            "displays": [
                {"id": index, "width": monitor["width"], "height": monitor["height"],
                 "left": monitor["left"], "top": monitor["top"]}
                for index, monitor in enumerate(monitors[1:], start=1)
            ],
        }

    def select_monitor(self, number):
        monitors = self._open()
        if type(number) is not int or not 1 <= number < len(monitors):
            raise ValueError("That display is unavailable")
        self.monitor = monitors[number]
        self.monitor_number = number
        return self.describe_displays()

    def set_resolution(self, width, height):
        self.max_width, self.max_height = width, height

    def grab(self):
        if self.monitor is None:
            self.select_monitor(self.monitor_number)
        monitor = self.monitor
        image = self.capture.grab(monitor)
        frame = VideoFrame(image.width, image.height, "bgra")
        plane = frame.planes[0]
        stride = image.width * 4
        if plane.line_size == stride:
            plane.update(image.raw)
        else:
            source = memoryview(image.raw)
            target = memoryview(plane)
            for row in range(image.height):
                start = row * plane.line_size
                target[start:start + stride] = source[row * stride:(row + 1) * stride]

        scale = min(1, self.max_width / image.width, self.max_height / image.height)
        width = max(2, int(image.width * scale) & ~1)
        height = max(2, int(image.height * scale) & ~1)
        frame = frame.reformat(width=width, height=height, format="yuv420p")
        bounds = (monitor["left"], monitor["top"], image.width, image.height)
        return frame, bounds

    def close(self):
        if self.capture is not None:
            self.capture.close()
            self.capture = None
        self.monitor = None


class MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG), ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t),
    ]


class KeyboardInput(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class InputData(ctypes.Union):
    _fields_ = [("mouse", MouseInput), ("key", KeyboardInput)]


class Input(ctypes.Structure):
    _anonymous_ = ("data",)
    _fields_ = [("type", wintypes.DWORD), ("data", InputData)]


# Set-1 scan codes identify physical keys. Windows applies the host's layout.
SCAN_CODES = {
    "Escape": 0x01, "Minus": 0x0C, "Equal": 0x0D, "Backspace": 0x0E,
    "Tab": 0x0F, "BracketLeft": 0x1A, "BracketRight": 0x1B,
    "Enter": 0x1C, "ControlLeft": 0x1D, "Semicolon": 0x27,
    "Quote": 0x28, "Backquote": 0x29, "ShiftLeft": 0x2A,
    "Backslash": 0x2B, "Comma": 0x33, "Period": 0x34, "Slash": 0x35,
    "ShiftRight": 0x36, "NumpadMultiply": 0x37, "AltLeft": 0x38,
    "Space": 0x39, "CapsLock": 0x3A, "NumLock": 0x45, "ScrollLock": 0x46,
    "NumpadSubtract": 0x4A, "NumpadAdd": 0x4E, "NumpadDecimal": 0x53,
    "IntlBackslash": 0x56, "F11": 0x57, "F12": 0x58,
    "NumpadEnter": 0xE01C, "ControlRight": 0xE01D, "NumpadDivide": 0xE035,
    "AltRight": 0xE038, "Home": 0xE047, "ArrowUp": 0xE048,
    "PageUp": 0xE049, "ArrowLeft": 0xE04B, "ArrowRight": 0xE04D,
    "End": 0xE04F, "ArrowDown": 0xE050, "PageDown": 0xE051,
    "Insert": 0xE052, "Delete": 0xE053, "MetaLeft": 0xE05B,
    "MetaRight": 0xE05C, "ContextMenu": 0xE05D,
}
for keys, start in (("QWERTYUIOP", 0x10), ("ASDFGHJKL", 0x1E), ("ZXCVBNM", 0x2C)):
    SCAN_CODES.update({f"Key{letter}": start + index for index, letter in enumerate(keys)})
SCAN_CODES.update({f"Digit{digit}": 0x02 + index for index, digit in enumerate("1234567890")})
SCAN_CODES.update({f"F{index + 1}": 0x3B + index for index in range(10)})
SCAN_CODES["F13"] = 0x64
SCAN_CODES.update({f"Numpad{digit}": code for digit, code in enumerate(
    (0x52, 0x4F, 0x50, 0x51, 0x4B, 0x4C, 0x4D, 0x47, 0x48, 0x49)
)})

BUTTON_FLAGS = {
    0: (0x0002, 0x0004),
    1: (0x0020, 0x0040),
    2: (0x0008, 0x0010),
}


class WindowsInput:
    relative_mouse = True
    direct_text = True

    def __init__(self):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int)
        self.user32.SendInput.restype = wintypes.UINT
        self.keys = set()
        self.buttons = set()

    def _send(self, event):
        if self.user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(Input)) != 1:
            raise OSError(ctypes.get_last_error(), "Windows refused input")

    def _mouse(self, flags, dx=0, dy=0, data=0):
        event = Input(type=0)
        event.mouse = MouseInput(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
        self._send(event)

    def _key(self, code, pressed):
        flags = 0x0008  # KEYEVENTF_SCANCODE
        if code > 0xFF:
            flags |= 0x0001  # KEYEVENTF_EXTENDEDKEY
        if not pressed:
            flags |= 0x0002  # KEYEVENTF_KEYUP
        event = Input(type=1)
        event.key = KeyboardInput(0, code & 0xFF, flags, 0, 0)
        self._send(event)

    def text_input(self, text='', erase=0, keys=()):
        from .text_input import key_events
        events = key_events(text, erase, keys)
        pending = {}
        try:
            for scan, flags in events:
                event = Input(type=1)
                event.key = KeyboardInput(0, scan, flags, 0, 0)
                self._send(event)
                identity = (scan, flags & ~2)
                if flags & 2: pending.pop(identity, None)
                else: pending[identity] = event
        finally:
            # Do not repeat any text after a partial failure; release only downs
            # which this edit accepted without a matching up.
            for event in pending.values():
                event.key.dwFlags |= 2
                try: self._send(event)
                except OSError: pass

    def _move(self, message, bounds):
        x, y = message.get("x"), message.get("y")
        if not all(type(value) in (int, float) and 0 <= value <= 1 for value in (x, y)):
            return False
        left, top, width, height = bounds
        metric = self.user32.GetSystemMetrics
        virtual_x, virtual_y = metric(76), metric(77)
        virtual_width, virtual_height = metric(78), metric(79)
        if virtual_width <= 1 or virtual_height <= 1:
            return False
        pixel_x = left + round(x * (width - 1)) - virtual_x
        pixel_y = top + round(y * (height - 1)) - virtual_y
        dx = round(65535 * min(max(pixel_x, 0), virtual_width - 1) / (virtual_width - 1))
        dy = round(65535 * min(max(pixel_y, 0), virtual_height - 1) / (virtual_height - 1))
        self._mouse(0x0001 | 0x4000 | 0x8000, dx, dy)
        return True

    def apply(self, message, bounds):
        kind = message.get("type")
        if kind == "release":
            self.release_all()
        elif kind == "key":
            name, pressed = message.get("code"), message.get("pressed")
            if not isinstance(name, str) or type(pressed) is not bool:
                return
            code = SCAN_CODES.get(name)
            if code is None or (not pressed and code not in self.keys):
                return
            self._key(code, pressed)
            if pressed:
                self.keys.add(code)
            else:
                self.keys.discard(code)
        elif kind == "move":
            self._move(message, bounds)
        elif kind == "relative-move":
            dx, dy = message.get("dx"), message.get("dy")
            if all(type(value) is int and -32767 <= value <= 32767 for value in (dx, dy)):
                self._mouse(0x0001 | 0x2000, dx, dy)
        elif kind == "button":
            button, pressed = message.get("button"), message.get("pressed")
            if type(button) is not int or button not in BUTTON_FLAGS or type(pressed) is not bool:
                return
            if pressed:
                if message.get("relative") is True or self._move(message, bounds):
                    self._mouse(BUTTON_FLAGS[button][0])
                    self.buttons.add(button)
            elif button in self.buttons:
                if message.get("relative") is not True:
                    self._move(message, bounds)
                self._mouse(BUTTON_FLAGS[button][1])
                self.buttons.discard(button)
        elif kind == "wheel":
            dx, dy = message.get("dx"), message.get("dy")
            if not all(type(value) is int and -1200 <= value <= 1200 for value in (dx, dy)):
                return
            if message.get("relative") is True or self._move(message, bounds):
                if dy:
                    self._mouse(0x0800, data=dy)
                if dx:
                    self._mouse(0x1000, data=dx)
        elif kind == "shortcut":
            self.shortcut(message.get("name"))

    def shortcut(self, name):
        shortcuts = {
            "alt-tab": ("AltLeft", "Tab"),
            "windows": ("MetaLeft",),
            "show-desktop": ("MetaLeft", "KeyD"),
            "task-manager": ("ControlLeft", "ShiftLeft", "Escape"),
            "alt-f4": ("AltLeft", "F4"),
            "paste": ("ControlLeft", "KeyV"),
        }
        if not isinstance(name, str) or name not in shortcuts:
            return
        self.release_all()
        try:
            for key in shortcuts[name]:
                code = SCAN_CODES[key]
                self._key(code, True)
                self.keys.add(code)
        finally:
            self.release_all()

    def release_all(self):
        first_error = None
        for code in tuple(self.keys):
            try:
                self._key(code, False)
                self.keys.discard(code)
            except OSError as error:
                first_error = first_error or error
        for button in tuple(self.buttons):
            try:
                self._mouse(BUTTON_FLAGS[button][1])
                self.buttons.discard(button)
            except OSError as error:
                first_error = first_error or error
        if first_error is not None:
            raise first_error
