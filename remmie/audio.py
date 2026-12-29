"""Authenticated, bounded Windows playback capture; no microphone or extra driver."""
import asyncio
import ctypes as C
import struct
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction

from aiortc import AudioStreamTrack
from aiortc.mediastreams import MediaStreamError
from av import AudioFifo, AudioFrame, AudioResampler


RATE = 48000
SAMPLES = 960


def silence(samples=SAMPLES):
    frame = AudioFrame(format="s16", layout="stereo", samples=samples)
    frame.sample_rate = RATE
    frame.planes[0].update(bytes(samples * 4))
    return frame


class DesktopAudioTrack(AudioStreamTrack):
    def __init__(self, factory, on_state, samples=SAMPLES):
        super().__init__()
        self.capture = factory()
        if hasattr(self.capture,"set_packet_samples"):
            self.capture.set_packet_samples(samples)
        self.samples=samples
        self.permitted=lambda:True
        self.on_state = on_state
        self.ready = asyncio.Event()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="remmie-audio")
        self.started = None
        self.next_frame = 0
        self.last_pts = -samples
        self.capture_skipped_samples = 0
        self.frames = 0
        self.state = None

    async def recv(self):
        await self.ready.wait()
        if self.readyState != "live":
            raise MediaStreamError
        loop = asyncio.get_running_loop()
        now = loop.time()
        if self.started is None:
            self.started = now
            self.next_frame = now
        if now < self.next_frame:
            await asyncio.sleep(self.next_frame - now)
        # Preserve phase through ordinary late wakeups. Permit at most two
        # packet of catch-up; the source still discards stale FIFO samples.
        period = self.samples / RATE
        self.next_frame = max(self.next_frame + period, loop.time() - 2 * period)
        try:
            if self.permitted():frame, state = await loop.run_in_executor(self.executor, self.capture.grab)
            else:frame,state=silence(self.samples),"disabled-for-viewer"
        except Exception:
            # Audio failure must not take away the only remote desktop connection.
            frame, state = silence(self.samples), "unavailable"
        if state != self.state:
            self.state = state
            self.on_state(state)
        # RTP describes sample time, not the instant the scheduler woke up.
        # The capture FIFO already bounds latency by discarding old samples;
        # only those real discards create gaps in the transmitted sample clock.
        dropped = max(self.capture_skipped_samples, getattr(self.capture, "dropped_samples", 0))
        if dropped > self.capture_skipped_samples:
            # The FIFO already skipped to recent audio. Do not try to catch
            # up again by reading it faster and manufacturing silence.
            self.next_frame = loop.time()
        frame.pts = self.last_pts + self.samples + dropped - self.capture_skipped_samples
        self.capture_skipped_samples = dropped
        self.last_pts = frame.pts
        self.frames += 1
        frame.time_base = Fraction(1, RATE)
        return frame

    def report(self):
        return {"frames": self.frames, "packet_samples": self.samples,
                "capture_skipped_samples": self.capture_skipped_samples,
                "last_timestamp_samples": self.last_pts if self.frames else None}

    async def shutdown(self):
        self.stop()
        self.ready.set()
        try:
            await asyncio.get_running_loop().run_in_executor(self.executor, self.capture.close)
        finally:
            self.executor.shutdown(wait=False)


class GUID(C.Structure):
    _fields_ = [("data", C.c_ubyte * 16)]

    def __init__(self, value):
        super().__init__((C.c_ubyte * 16).from_buffer_copy(uuid.UUID(value).bytes_le))


class WindowsLoopback:
    """All COM calls stay on the track's single worker. Construction opens nothing."""
    CLSID = GUID("bcde0395-e52f-467c-8e3d-c4579291692e")
    ENUMERATOR = GUID("a95664d2-9614-4f35-a746-de8db63617e6")
    CLIENT = GUID("1cb9ad4c-dbfa-4c32-b178-c2f568a703b2")
    CAPTURE = GUID("c8adbd64-e71e-48a0-a4de-185c395cd317")

    def set_packet_samples(self,samples):
        if samples not in (480,960):raise ValueError("Choose 10 or 20 ms playback capture")
        if self.client:raise ValueError("Configure playback packets before capture starts")
        self.samples=samples

    def render_devices(self):
        self._com()
        collection=C.c_void_p()
        self.call(self.enumerator,3,(C.c_int,C.c_ulong,C.POINTER(C.c_void_p)),(0,1,C.byref(collection)))
        result=[]
        try:
            count=C.c_uint()
            self.call(collection,3,(C.POINTER(C.c_uint),),(C.byref(count),))
            for index in range(min(count.value,256)):
                device=C.c_void_p();identity=C.c_void_p()
                self.call(collection,4,(C.c_uint,C.POINTER(C.c_void_p)),(index,C.byref(device)))
                try:
                    self.call(device,5,(C.POINTER(C.c_void_p),),(C.byref(identity),))
                    result.append(C.wstring_at(identity))
                finally:
                    if identity:self.ole.CoTaskMemFree(identity)
                    if device:self.call(device,2,check=False)
        finally:self.call(collection,2,check=False)
        return result

    def __init__(self, device_id="", samples=SAMPLES):
        self.selected_device=device_id
        self.samples=samples
        self.ole = None
        self.enumerator = self.device = self.client = self.reader = None
        self.device_id = None
        self.retry_at = self.check_at = 0
        self.fifo = AudioFifo()
        self.resampler = None
        self.dropped_samples = 0
        self.packets = 0
        self.last_error = None

    @staticmethod
    def call(pointer, slot, types=(), values=(), check=True):
        table = C.cast(pointer, C.POINTER(C.POINTER(C.c_void_p))).contents
        method = C.WINFUNCTYPE(C.c_long, C.c_void_p, *types)(table[slot])
        result = method(pointer, *values)
        if check and result < 0:
            raise OSError(f"Windows playback capture failed (0x{result & 0xffffffff:08X})")
        return result

    def _com(self):
        if self.ole is not None and self.enumerator:
            return
        ole = self.ole or C.OleDLL("ole32")
        ole.CoInitializeEx.argtypes = (C.c_void_p, C.c_ulong)
        if self.ole is None:
            ole.CoInitializeEx(None, 0)  # MTA, owned by this worker only.
        ole.CoCreateInstance.argtypes = (C.POINTER(GUID), C.c_void_p, C.c_ulong,
                                        C.POINTER(GUID), C.POINTER(C.c_void_p))
        ole.CoTaskMemFree.argtypes = (C.c_void_p,)
        ole.CoUninitialize.argtypes = ()
        self.ole = ole
        self.enumerator = C.c_void_p()
        ole.CoCreateInstance(C.byref(self.CLSID), None, 1, C.byref(self.ENUMERATOR), C.byref(self.enumerator))

    def _default(self):
        device = C.c_void_p()
        if self.selected_device:
            if self.selected_device not in self.render_devices():raise ValueError("Selected playback endpoint is unavailable")
            self.call(self.enumerator,5,(C.c_wchar_p,C.POINTER(C.c_void_p)),(self.selected_device,C.byref(device)))
        else:
            self.call(self.enumerator, 4, (C.c_int, C.c_int, C.POINTER(C.c_void_p)),
                      (0, 1, C.byref(device)))  # eRender, eMultimedia: never eCapture.
        identity = C.c_void_p()
        try:
            self.call(device, 5, (C.POINTER(C.c_void_p),), (C.byref(identity),))
            return device, C.wstring_at(identity)
        except BaseException:
            self.call(device, 2, check=False)
            raise
        finally:
            if identity:
                self.ole.CoTaskMemFree(identity)

    def _open(self, device, identity):
        self.device, self.device_id = device, identity
        self.client = C.c_void_p()
        self.call(device, 3, (C.POINTER(GUID), C.c_ulong, C.c_void_p, C.POINTER(C.c_void_p)),
                  (C.byref(self.CLIENT), 23, None, C.byref(self.client)))
        fmt = C.c_void_p()
        self.call(self.client, 8, (C.POINTER(C.c_void_p),), (C.byref(fmt),))
        try:
            tag, channels, rate, _, align, bits, extra = struct.unpack("<HHIIHHH", C.string_at(fmt, 18))
            if tag == 0xfffe and extra >= 22:
                subtype = uuid.UUID(bytes_le=C.string_at(fmt.value + 24, 16))
                if subtype not in (uuid.UUID("00000001-0000-0010-8000-00aa00389b71"),
                                   uuid.UUID("00000003-0000-0010-8000-00aa00389b71")):
                    raise ValueError("Unsupported Windows playback sample format")
                tag = subtype.time_low
            self.format = {(1, 16): "s16", (1, 32): "s32", (3, 32): "flt"}.get((tag, bits))
            self.layout = {1: "mono", 2: "stereo", 4: "quad", 6: "5.1", 8: "7.1"}.get(channels)
            if not self.format or not self.layout or not 8000 <= rate <= 192000 or align != channels * bits // 8:
                raise ValueError("Unsupported Windows playback format; select a standard mono/stereo output")
            self.rate, self.align = rate, align
            self.call(self.client, 3, (C.c_int, C.c_ulong, C.c_longlong, C.c_longlong, C.c_void_p, C.c_void_p),
                      (0, 0x00020000, 1000000, 0, fmt, None))  # Shared loopback, 100 ms endpoint buffer.
        finally:
            self.ole.CoTaskMemFree(fmt)
        self.reader = C.c_void_p()
        self.call(self.client, 14, (C.POINTER(GUID), C.POINTER(C.c_void_p)),
                  (C.byref(self.CAPTURE), C.byref(self.reader)))
        self.resampler = AudioResampler(format="s16", layout="stereo", rate=RATE)
        self.fifo = AudioFifo()
        self.call(self.client, 10)

    def _drop_stream(self):
        if self.client:
            self.call(self.client, 11, check=False)
        for name in ("reader", "client", "device"):
            pointer = getattr(self, name)
            if pointer:
                self.call(pointer, 2, check=False)
            setattr(self, name, None)
        self.device_id = None
        self.fifo = AudioFifo()
        self.resampler = None

    def _drain(self):
        for _ in range(64):  # Bounded work even if the capture endpoint misbehaves.
            count = C.c_uint()
            self.call(self.reader, 5, (C.POINTER(C.c_uint),), (C.byref(count),))
            if not count.value:
                break
            data, flags, frames = C.c_void_p(), C.c_ulong(), C.c_uint()
            self.call(self.reader, 3, (C.POINTER(C.c_void_p), C.POINTER(C.c_uint), C.POINTER(C.c_ulong),
                                      C.c_void_p, C.c_void_p),
                      (C.byref(data), C.byref(frames), C.byref(flags), None, None))
            try:
                if frames.value > self.rate:
                    raise ValueError("Windows returned an oversized playback packet")
                size = frames.value * self.align
                raw = bytes(size) if flags.value & 2 else C.string_at(data, size)
                frame = AudioFrame(format=self.format, layout=self.layout, samples=frames.value)
                frame.sample_rate = self.rate
                frame.planes[0].update(raw)
                for converted in self.resampler.resample(frame):
                    self.fifo.write(converted)
                self.packets += 1
            finally:
                self.call(self.reader, 4, (C.c_uint,), (frames.value,))
        if self.fifo.samples > RATE // 10:
            dropped = self.fifo.samples - self.samples * 2
            self.fifo.read(dropped)
            self.dropped_samples += dropped

    def grab(self):
        now = time.monotonic()
        try:
            if now < self.retry_at:
                return silence(self.samples), "unavailable"
            self._com()
            if not self.client or now >= self.check_at:
                device, identity = self._default()
                if identity != self.device_id:
                    self._drop_stream()
                    self._open(device, identity)
                else:
                    self.call(device, 2, check=False)
                self.check_at = now + 2
            self._drain()
            frame = silence(self.samples)
            available = min(self.samples, self.fifo.samples)
            if available:
                partial = self.fifo.read(available)
                data = bytes(partial.planes[0])[:available * 4]
                frame.planes[0].update(data + bytes((self.samples - available) * 4))
            self.last_error = None
            return frame, "capturing"
        except (OSError, ValueError) as error:
            self.last_error = str(error)
            self._drop_stream()
            self.retry_at = now + 2
            return silence(self.samples), "unavailable"

    def close(self):
        self._drop_stream()
        if self.enumerator:
            self.call(self.enumerator, 2, check=False)
            self.enumerator = None
        if self.ole is not None:
            self.ole.CoUninitialize()
            self.ole = None
