import importlib.metadata
import logging
import secrets
from fractions import Fraction
from struct import pack
from threading import Lock
from concurrent.futures import ThreadPoolExecutor

import av
from aiortc.codecs.base import Encoder
from aiortc.mediastreams import VIDEO_TIME_BASE, convert_timebase
from aiortc.rtcrtpparameters import RTCRtcpFeedback, RTCRtpCodecParameters


LOG = logging.getLogger(__name__)
PAYLOAD_MAX = 1100
BACKENDS = {}
_installed = False
_lock = Lock()


def av1_limits(level, width=None, height=None):
    """Implemented Main-tier levels, bounded by the receiver's SDP offer."""
    if level >= 9:
        limits={"level":9,"width":1920,"height":1080,"fps":60,"bitrate":20_000_000,"encoder_level":"4.1"}
        display_rate=141557760
    elif level >= 8:
        limits={"level":8,"width":1920,"height":1080,"fps":30,"bitrate":12_000_000,"encoder_level":"4.0"}
        display_rate=70778880
    else:
        limits={"level":5,"width":1280,"height":720,"fps":30,"bitrate":10_000_000,"encoder_level":"3.1"}
        display_rate=31950720
    if width and height:
        pixels=min(width,limits['width'])*min(height,limits['height'])
        limits['fps']=max(f for f in (5,10,15,20,30,60) if pixels*f<=display_rate)
    return limits


def video_probe_limits(host):
    from .session import RESOLUTIONS
    policy=getattr(host,'policy',None)
    width,height=RESOLUTIONS[policy['video']['resolution']] if policy else (1920,1080)
    return {'width':width,'height':height,'fps':getattr(host,'fps',60),
            'bitrate':policy['video']['bitrate_mbps']*1_000_000 if policy else 20_000_000,
            'profile':policy['general'].get('profile','general') if policy else 'general'}


def av1_receive_configuration(value, level):
    """A selected, tested tuple; never combine independent dimension/FPS maxima."""
    if not isinstance(value,dict) or set(value)!={'width','height','fps'}:
        raise ValueError('Invalid AV1 receiver configuration')
    width,height,fps=(value[k] for k in ('width','height','fps'))
    if any(type(v) is not int for v in (width,height,fps)) or width<2 or height<2 or width%2 or height%2:
        raise ValueError('Invalid AV1 receiver dimensions')
    limits=av1_limits(level,width,height)
    if width>limits['width'] or height>limits['height'] or fps not in (5,10,15,20,30,60) or fps>limits['fps']:
        raise ValueError('AV1 receiver configuration exceeds the negotiated level')
    return {**limits,'width':width,'height':height,'fps':fps}


def read_leb(data, offset):
    value = 0
    for shift in range(0, 56, 7):
        if offset >= len(data):
            raise ValueError("Truncated AV1 length")
        byte = data[offset]
        offset += 1
        value |= (byte & 127) << shift
        if not byte & 128:
            return value, offset
    raise ValueError("Invalid AV1 length")


def av1_obus(data):
    offset = 0
    while offset < len(data):
        header = data[offset]
        if header & 0x81:
            raise ValueError("Invalid AV1 OBU header")
        size = 2 if header & 4 else 1
        end_header = offset + size
        if end_header > len(data):
            raise ValueError("Truncated AV1 OBU header")
        if header & 4 and data[offset + 1] != 0:
            raise ValueError("Only AV1 single-layer streams are supported")
        if header & 2:
            length, start = read_leb(data, end_header)
            end = start + length
            if end > len(data):
                raise ValueError("Truncated AV1 OBU")
        else:
            start, end = end_header, len(data)
        kind = (header >> 3) & 15
        # Temporal delimiters, tile lists and padding do not belong on this RTP path.
        if kind not in (2, 8, 15):
            yield bytes([header & ~2]) + data[offset + 1:end_header] + data[start:end]
        offset = end


def packetize_av1(data, keyframe):
    obus = list(av1_obus(data))
    if not obus or (obus[-1][0] >> 3) & 15 != 6:
        raise ValueError("Expected a complete single-layer AV1 frame OBU")
    prefix = b"".join(write_leb(len(o)) + o for o in obus[:-1])
    if len(prefix) > PAYLOAD_MAX // 2:
        raise ValueError("AV1 frame prefix exceeds the supported RTP budget")
    if keyframe and not any((o[0] >> 3) & 15 == 1 for o in obus[:-1]):
        raise ValueError("An AV1 recovery keyframe needs its sequence header")
    frame = obus[-1]
    if prefix:
        count = PAYLOAD_MAX - 1 - len(prefix)
        while count + len(write_leb(count)) > PAYLOAD_MAX - 1 - len(prefix):
            count -= 1
        count = min(count, len(frame))
        # Aggregate the sequence header and frame start. Chromium must see one
        # frame boundary, rather than a standalone sequence-header 'frame'.
        header = (8 if keyframe else 0) | (0x40 if count < len(frame) else 0)
        payloads = [bytes([header]) + prefix + write_leb(count) + frame[:count]]
        offset = count
    else:
        payloads, offset = [], 0
    while offset < len(frame):
        block = frame[offset:offset + PAYLOAD_MAX - 1]
        header = 0x10 | (0x80 if offset else 0) | (0x40 if offset + len(block) < len(frame) else 0)
        payloads.append(bytes([header]) + block)
        offset += len(block)
    return payloads


def write_leb(value):
    data = bytearray()
    while value >= 128:
        data.append((value & 127) | 128)
        value >>= 7
    data.append(value)
    return bytes(data)


def packetize_vp9(data, keyframe, picture_id, tl0, width, height):
    payloads = []
    offset = 0
    while offset < len(data):
        first = offset == 0
        structure = b""
        if first and keyframe:
            # One spatial/temporal layer; a conservative chain of previous pictures.
            structure = bytes([0x18]) + pack("!HH", width, height) + bytes([1, 4, 1])
        header = 0xA0 | (0 if keyframe else 0x40) | (8 if first else 0) | (2 if structure else 0)
        descriptor = pack("!HBB", 0x8000 | picture_id, 0, tl0) + structure
        count = min(len(data) - offset, PAYLOAD_MAX - 1 - len(descriptor))
        if offset + count == len(data):
            header |= 4
        payloads.append(bytes([header]) + descriptor + data[offset:offset + count])
        offset += count
    return payloads


class DesktopVideoEncoder(Encoder):
    def __init__(self, name, on_error=None, frame_rate=None, maximum=20_000_000, av1_level=5):
        self.name = name
        self.codec = None
        self.on_error = on_error
        self.frame_rate = frame_rate or (lambda: 20)
        self.av1_level = av1_level
        self.limits = av1_limits(av1_level) if name == "AV1" else None
        self.maximum = min(maximum, self.limits["bitrate"]) if self.limits else maximum
        self.picture_id = secrets.randbelow(32768)
        self.tl0 = secrets.randbelow(256)
        self._target_bitrate = min(4_000_000, self.maximum)
        self.failure_reported = False
        self.frames = self.keyframes = self.fragments = 0
        self.context_initializations = self.bitrate_updates = 0
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="remmie-av1") if name == "AV1" else None
        self.closed = False

    @property
    def target_bitrate(self):
        return self._target_bitrate

    @target_bitrate.setter
    def target_bitrate(self, value):
        self._target_bitrate = max(250_000, min(int(value), self.maximum))

    def encode(self, frame, force_keyframe=False):
        if self.closed:
            raise RuntimeError("Desktop encoder is closed")
        if self.executor:
            return self.executor.submit(self._guarded_encode, frame, force_keyframe).result()
        return self._guarded_encode(frame, force_keyframe)

    def _guarded_encode(self, frame, force_keyframe):
        try:
            return self._encode(frame, force_keyframe)
        except Exception as error:
            LOG.warning("%s encoder failed: %s", self.name, error)
            if self.on_error and not self.failure_reported:
                self.failure_reported = True
                self.on_error()
            raise

    def _encode(self, frame, force_keyframe):
        if not isinstance(frame, av.VideoFrame):
            raise ValueError("Expected a desktop video frame")
        frame_limits=av1_limits(self.av1_level,frame.width,frame.height) if self.limits else None
        fps = min(frame_limits["fps"] if frame_limits else 60, max(1, round(self.frame_rate())))
        width, height = frame.width, frame.height
        if self.name == "AV1":
            scale = min(1, self.limits["width"] / width, self.limits["height"] / height)
            width, height = max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)
        if (width, height, frame.format.name) != (frame.width, frame.height, "yuv420p"):
            frame = frame.reformat(width=width, height=height, format="yuv420p")
        bitrate = self.effective_bitrate(width, height, fps)
        if self.codec and ((width, height) != (self.codec.width, self.codec.height)
                or fps != self.codec.framerate
                or (self.name != "AV1" and abs(bitrate - self.codec.bit_rate) / self.codec.bit_rate > .15)):
            self.codec = None
        if self.codec is None:
            self.codec = self.create_context(width, height, fps)
        elif self.name == "AV1" and abs(bitrate - self.codec.bit_rate) / self.codec.bit_rate > .15:
            self.codec.bit_rate = bitrate
            self.bitrate_updates += 1
        frame.pict_type = av.video.frame.PictureType.I if force_keyframe else av.video.frame.PictureType.NONE
        packets = self.codec.encode(frame)
        if not packets:
            raise RuntimeError("The desktop encoder did not produce an immediate frame")
        payloads = []
        for packet in packets:
            keyframe = packet.is_keyframe
            if self.name == "VP9":
                payloads.extend(packetize_vp9(bytes(packet), keyframe, self.picture_id, self.tl0, width, height))
            else:
                payloads.extend(packetize_av1(bytes(packet), keyframe))
            self.keyframes += int(keyframe)
        if not payloads:
            raise RuntimeError("The desktop encoder returned no video payload")
        self.picture_id = (self.picture_id + 1) % 32768
        self.tl0 = (self.tl0 + 1) % 256
        self.frames += 1
        self.fragments += len(payloads)
        return payloads, convert_timebase(frame.pts, frame.time_base, VIDEO_TIME_BASE)

    def create_context(self, width, height, fps):
        self.context_initializations += 1
        codec = av.CodecContext.create("av1_nvenc" if self.name == "AV1" else "libvpx-vp9", "w")
        codec.width, codec.height = width, height
        codec.pix_fmt = "yuv420p"
        codec.time_base = VIDEO_TIME_BASE
        codec.framerate = Fraction(fps, 1)
        codec.bit_rate = self.effective_bitrate(width, height, fps)
        codec.gop_size = 120
        codec.max_b_frames = 0
        if self.name == "AV1":
            capacity = min(self.maximum, max(250_000, width * height * fps))
            codec.options = {"preset": "p3", "tune": "ull", "rc": "cbr", "zerolatency": "1",
                             "delay": "0", "rc-lookahead": "0", "level": self.limits["encoder_level"], "forced-idr": "1",
                             "bufsize": str(max(64000, capacity // fps)), "maxrate": str(capacity)}
        else:
            codec.thread_count = 4
            codec.options = {"deadline": "realtime", "cpu-used": "8", "lag-in-frames": "0", "row-mt": "1",
                             "auto-alt-ref": "0", "error-resilient": "1"}
        return codec

    def effective_bitrate(self, width, height, fps):
        # Avoid violating AV1's level compression limits on small displays.
        if self.name == "AV1":
            return min(self.target_bitrate, max(250_000, width * height * fps))
        return self.target_bitrate

    def diagnostics(self):
        return {"context_initializations":self.context_initializations,"bitrate_updates":self.bitrate_updates,
                "keyframes":self.keyframes,"configured_bitrate_mbps":self.codec.bit_rate/1e6 if self.codec else None}

    def pack(self, packet):
        raise ValueError("This desktop encoder accepts raw frames only")

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.executor:
            self.executor.submit(self._release).result()
            self.executor.shutdown(wait=True)
            self.executor = None
        else:
            self._release()

    def _release(self):
        self.codec = None


def compatible(original, a, b):
    if a.mimeType.lower() in ("video/vp9", "video/av1"):
        if a.mimeType.lower() != b.mimeType.lower() or a.clockRate != b.clockRate:
            return False
        try:
            if b.payloadType not in tuple(range(35, 64)) + tuple(range(96, 128)):
                return False
            if a.mimeType.lower() == "video/vp9":
                return int(a.parameters.get("profile-id", 0)) == int(b.parameters.get("profile-id", 0)) == 0
            return (int(a.parameters.get("profile", 0)) == int(b.parameters.get("profile", 0)) == 0
                    and int(b.parameters.get("level-idx", 5)) >= 5
                    and int(b.parameters.get("tier", 0)) in (0, 1))
        except (TypeError, ValueError):
            return False
    return original(a, b)


def install():
    global _installed
    with _lock:
        if _installed:
            return BACKENDS.copy()
        # Runtime compatibility is pinned; sender and teardown hooks live in session.py.
        # Keep source fallback/environment independent; never edit site-packages.
        if importlib.metadata.version("aiortc") != "1.15.0":
            LOG.warning("Extra video codecs disabled: untested aiortc version")
            _installed = True
            return {}
        from aiortc import codecs, rtcpeerconnection, rtp
        # Chromium uses the unassigned 35..63 RTP payload range for newer codecs.
        # aiortc 1.15 otherwise leaves AV1's local PT in an answer to an offered PT45,
        # and drops its RTX association. 64..95 remain excluded for RTP/RTCP mux.
        rtp.DYNAMIC_PAYLOAD_TYPES = tuple(range(35, 64)) + tuple(range(96, 128))
        for name, backend in (("VP9", "CPU · libvpx-vp9"), ("AV1", "GPU · NVIDIA NVENC")):
            encoder = DesktopVideoEncoder(name)
            frame = av.VideoFrame(320, 240, "yuv420p")
            for plane, value in zip(frame.planes, (32, 128, 128)):
                plane.update(bytes([value]) * plane.buffer_size)
            frame.pts, frame.time_base = 0, VIDEO_TIME_BASE
            try:
                encoder.encode(frame)
            except Exception as error:
                LOG.warning("%s unavailable: %s", name, type(error).__name__)
                continue
            finally:
                encoder.close()
            used = {c.payloadType for c in codecs.CODECS["video"]}
            pt = next(p for p in range(96, 127, 2) if p not in used and p + 1 not in used)
            codecs.CODECS["video"].extend([
                RTCRtpCodecParameters(mimeType=f"video/{name}", clockRate=90000, payloadType=pt,
                    parameters={"profile-id": "0"} if name == "VP9" else {"profile": "0", "level-idx": "5", "tier": "0"},
                    rtcpFeedback=[RTCRtcpFeedback(type="nack"), RTCRtcpFeedback(type="nack", parameter="pli"), RTCRtcpFeedback(type="goog-remb")]),
                RTCRtpCodecParameters(mimeType="video/rtx", clockRate=90000, payloadType=pt + 1, parameters={"apt": pt}),
            ])
            BACKENDS[name] = backend
        original = rtcpeerconnection.is_codec_compatible
        rtcpeerconnection.is_codec_compatible = lambda a, b: compatible(original, a, b)
        _installed = True
        return BACKENDS.copy()
