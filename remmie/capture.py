"""DXGI on the signed-in desktop; the privileged worker remains the fallback.

DXcam's synchronous BGRA view is consumed before another grab can reuse it.
This saves the full-frame bytes/pipe copies; conversion still runs on the CPU.
"""
import logging
import os
import time
from contextlib import suppress

from .service_bridge import BridgeCapture
from .cursor import Pointer, observe

LOG = logging.getLogger(__name__)


def bgra_frame(raw, width, height, max_width, max_height):
    from av import VideoFrame
    frame = VideoFrame(width, height, "bgra")
    plane = frame.planes[0]
    stride = width * 4
    if plane.line_size == stride:
        plane.update(raw)
    else:
        target, source = memoryview(plane), memoryview(raw).cast("B")
        for row in range(height):
            target[row * plane.line_size:row * plane.line_size + stride] = source[row * stride:(row + 1) * stride]
    scale = min(1, max_width / width, max_height / height)
    return frame.reformat(width=max(2, int(width * scale) & ~1),
                          height=max(2, int(height * scale) & ~1), format="yuv420p")


class AdaptiveCapture(BridgeCapture):
    def __init__(self, bridge, monitor, max_width, max_height, backend="auto"):
        super().__init__(bridge, monitor, max_width, max_height)
        self.requested_backend = backend
        self.backend = "GDI"
        self.camera = self.cached = self.geometry = None
        self.pixels = None
        self.pointer = Pointer()
        self.cursor_key = None
        self.retry_at = 0
        self.com = None
        self.keepalive_at = 0
        self.metrics = {"frames": 0, "fresh": 0, "reused": 0, "fallbacks": 0, "capture_ms": 0}

    def _release(self):
        if self.camera:
            with suppress(Exception):
                self.camera.release()
        self.camera = self.cached = self.geometry = None
        self.pixels = None
        self.pointer = Pointer()
        self.cursor_key = None

    def _open(self):
        import comtypes
        if self.com is None:
            comtypes.CoInitializeEx()
            self.com = comtypes
        import dxcam
        from importlib.metadata import version
        if version("dxcam") != "0.3.0":
            raise RuntimeError("Unverified DXcam version")
        displays = self.describe_displays()["displays"]
        selected = next(d for d in displays if d["id"] == self.monitor_number)
        bounds = tuple(selected[k] for k in ("left", "top", "width", "height"))
        # The pinned factory exposes DXGI's actual desktop rectangles. Never
        # assume Windows monitor numbering equals DXGI adapter/output numbering.
        factory = dxcam.__dict__["__factory"]
        matches = []
        for device, outputs in enumerate(factory.outputs):
            for output, description in enumerate(outputs):
                description.update_desc()
                rect = description.desc.DesktopCoordinates
                if description.attached_to_desktop and (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top) == bounds:
                    matches.append((device, output))
        if len(matches) != 1:
            raise RuntimeError("Cannot map this display uniquely to a DXGI output")
        self.camera = dxcam.create(device_idx=matches[0][0], output_idx=matches[0][1],
                                   backend="dxgi", output_color="BGRA", processor_backend="numpy")
        self.geometry = bounds

    def grab(self):
        started = time.perf_counter()
        # Never use user-session DXGI for Winlogon/UAC or pre-login transport.
        try:state, _ = self.bridge.call("state")
        except OSError:
            self._release()
            self.backend="GDI"
            raise
        if state.get("protocol",1)<2 and time.monotonic()>=self.keepalive_at:
            # Legacy worker counts capture/input RPCs, but not state RPCs, as
            # lease activity. A zero-flag input does not move/click/type and
            # keeps held keys alive while the authorised DXGI stream runs.
            self.bridge.call("input",kind=0,dx=0,dy=0,data=0,flags=0)
            self.keepalive_at=time.monotonic()+5
        use_dxgi = self.requested_backend != "gdi" and os.environ.get("REMMIE_PRELOGIN") != "1" and state.get("desktop") == "Default"
        if not use_dxgi:
            self._release()
        if use_dxgi and time.monotonic() >= self.retry_at:
            try:
                if self.camera is None:
                    self._open()
                observe(self.camera, self.pointer)
                pixels = self.camera.grab(new_frame_only=True, copy=False)
                fresh = pixels is not None
                if fresh:
                    if not pixels.flags.c_contiguous:
                        raise RuntimeError("DXGI surface is not contiguous")
                    height, width = pixels.shape[:2]
                    if (width, height) != self.geometry[2:]:
                        raise RuntimeError("Display geometry changed")
                    self.pixels = pixels
                cursor_key = (self.relative_cursor, self.pointer.revision if self.relative_cursor else None)
                rendered = fresh or self.cached is None or cursor_key != self.cursor_key
                if self.pixels is not None and rendered:
                    pixels = self.pixels
                    height, width = pixels.shape[:2]
                    if self.relative_cursor:
                        with self.pointer.paint(pixels):
                            self.cached = bgra_frame(memoryview(pixels).cast("B"), width, height, self.max_width, self.max_height)
                    else:
                        self.cached = bgra_frame(memoryview(pixels).cast("B"), width, height, self.max_width, self.max_height)
                    self.cursor_key = cursor_key
                if self.cached is None:
                    raise RuntimeError("DXGI surface is not ready")
                # Reject a user-desktop frame if Windows switched while acquiring.
                after, _ = self.bridge.call("state")
                if after.get("desktop") != "Default":
                    self._release()
                else:
                    # Never give an encoder the retained AVFrame: encoders mutate
                    # pict_type/PTS. Reformat/copy only on reuse, not fresh frames.
                    frame = self.cached
                    if not rendered:
                        from av import VideoFrame
                        frame = VideoFrame(frame.width, frame.height, "yuv420p")
                        for target, source in zip(frame.planes, self.cached.planes):
                            target.update(source)
                    self.backend = "DXGI"
                    self.metrics["fresh" if fresh else "reused"] += 1
                    self.metrics["frames"] += 1
                    self.metrics["capture_ms"] = round((time.perf_counter() - started) * 1000, 3)
                    return frame, self.geometry
            except Exception as error:
                LOG.warning("DXGI unavailable; using desktop worker: %s", type(error).__name__)
                self._release()
                self.retry_at = time.monotonic() + 10
                self.metrics["fallbacks"] += 1
        self.backend = "GDI"
        result = super().grab()
        self.metrics["frames"] += 1
        self.metrics["capture_ms"] = round((time.perf_counter() - started) * 1000, 3)
        return result

    def select_monitor(self, number):
        result = super().select_monitor(number)
        self._release()
        self.retry_at = 0
        return result

    def set_resolution(self, width, height):
        super().set_resolution(width, height)
        self.cached = None

    def close(self):
        self._release()
        if self.com:
            self.com.CoUninitialize()
            self.com = None
