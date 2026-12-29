"""Compose DXGI's separate hardware pointer without changing the desktop pixels.

DXcam 0.3.0 discards pointer metadata, so observe AcquireNextFrame while the
resource is still held. An embedded/application cursor must never be redrawn.
"""
import ctypes
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from ctypes import wintypes

import numpy as np

LOG = logging.getLogger(__name__)
MAX_SHAPE = 1024 * 1024


class ShapeInfo(ctypes.Structure):
    _fields_ = [(name, wintypes.UINT) for name in ("Type", "Width", "Height", "Pitch")] + [("HotSpot", wintypes.POINT)]


@dataclass(frozen=True)
class Shape:
    kind: int
    width: int
    height: int
    pitch: int
    data: bytes

    def __post_init__(self):
        minimum = (self.width + 7) // 8 if self.kind == 1 else self.width * 4
        if (self.kind not in (1, 2, 4) or not 0 < self.width <= 2048
                or not 0 < self.height <= 4096 or self.pitch < minimum
                or self.pitch * self.height > MAX_SHAPE
                or len(self.data) < self.pitch * self.height
                or (self.kind == 1 and self.height % 2)):
            raise ValueError("Invalid DXGI pointer shape")


def read_shape(duplicator, size):
    if not 0 < size <= MAX_SHAPE:
        raise ValueError("Oversized DXGI pointer shape")
    data = ctypes.create_string_buffer(size)
    required, info = wintypes.UINT(), ShapeInfo()
    # IDXGIOutputDuplication inherits IUnknown (3) + IDXGIObject (4).
    # GetDesc/Acquire/Dirty/Move precede GetFramePointerShape at slot 11.
    table = ctypes.cast(duplicator, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    method = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.UINT,
                               ctypes.c_void_p, ctypes.POINTER(wintypes.UINT),
                               ctypes.POINTER(ShapeInfo))(table[11])
    result = method(duplicator, size, data, ctypes.byref(required), ctypes.byref(info))
    if result < 0 or required.value > size:
        raise OSError("DXGI pointer shape unavailable")
    return Shape(info.Type, info.Width, info.Height, info.Pitch, data.raw[:required.value])


class Pointer:
    def __init__(self):
        self.visible = False
        self.position = (0, 0)
        self.shape = None
        self.revision = 0

    def update(self, info, duplicator, reader=read_shape):
        if info.LastMouseUpdateTime:
            self.visible = bool(info.PointerPosition.Visible)
            self.position = (info.PointerPosition.Position.x, info.PointerPosition.Position.y)
            self.revision += 1
        if info.PointerShapeBufferSize or (self.visible and self.shape is None):
            # Do not retain an obsolete icon when a shape read fails.
            self.shape = None
            self.revision += 1
            self.shape = reader(duplicator, info.PointerShapeBufferSize or MAX_SHAPE)

    @contextmanager
    def paint(self, pixels):
        """Temporarily paint a clipped pointer; restore even if encoding fails."""
        shape = self.shape
        if not self.visible or shape is None:
            yield
            return
        x, y = self.position  # DXGI already supplies the top-left; no hotspot subtraction.
        height = shape.height // 2 if shape.kind == 1 else shape.height
        left, top = max(x, 0), max(y, 0)
        right, bottom = min(x + shape.width, pixels.shape[1]), min(y + height, pixels.shape[0])
        if right <= left or bottom <= top:
            yield
            return
        target = pixels[top:bottom, left:right]
        original = target.copy()
        sy, sx = slice(top - y, bottom - y), slice(left - x, right - x)
        raw = np.frombuffer(shape.data, dtype=np.uint8, count=shape.height * shape.pitch).reshape(shape.height, shape.pitch)
        try:
            if shape.kind == 1:
                masks = np.unpackbits(raw, axis=1)[:, :shape.width]
                and_mask = masks[:height][sy, sx, None] * 255
                xor_mask = masks[height:][sy, sx, None] * 255
                target[:, :, :3] = (target[:, :, :3] & and_mask) ^ xor_mask
            else:
                icon = raw[:, :shape.width * 4].reshape(shape.height, shape.width, 4)[sy, sx]
                if shape.kind == 2:
                    alpha = icon[:, :, 3:4].astype(np.uint32)
                    rgb = icon[:, :, :3].astype(np.uint32)
                    background = target[:, :, :3].astype(np.uint32)
                    target[:, :, :3] = (rgb * alpha + background * (255 - alpha) + 127) // 255
                else:
                    target[:, :, :3] = np.where(icon[:, :, 3:4] == 0, icon[:, :, :3],
                                                target[:, :, :3] ^ icon[:, :, :3])
            yield
        finally:
            target[:] = original


class ObservedDuplicator:
    def __init__(self, original, pointer, reader=read_shape):
        self.original, self.pointer, self.reader = original, pointer, reader

    def __getattr__(self, name):
        return getattr(self.original, name)

    def AcquireNextFrame(self, timeout, info, resource):
        result = self.original.AcquireNextFrame(timeout, info, resource)
        try:
            self.pointer.update(info._obj, self.original, self.reader)
        except Exception:
            self.pointer.visible = False
            self.pointer.revision += 1
            LOG.warning("DXGI pointer metadata unavailable", exc_info=True)
        return result


def observe(camera, pointer):
    duplicator = camera._duplicator
    if isinstance(duplicator.duplicator, ObservedDuplicator) and duplicator.duplicator.pointer is not pointer:
        duplicator.duplicator = duplicator.duplicator.original
    if not isinstance(duplicator.duplicator, ObservedDuplicator):
        # Output recovery may replace the COM object. Never reuse its old icon.
        pointer.visible, pointer.shape = False, None
        pointer.revision += 1
        duplicator.duplicator = ObservedDuplicator(duplicator.duplicator, pointer)
