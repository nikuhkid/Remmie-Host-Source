"""Version-pinned raw-frame NVENC adapter using aiortc's RFC 6184 packetizer."""
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
import logging

import av
from aiortc.codecs.h264 import H264Encoder
from aiortc.mediastreams import VIDEO_TIME_BASE, convert_timebase

LOG = logging.getLogger(__name__)


class NvencH264Encoder:
    def __init__(self, frame_rate=lambda:20, maximum=20_000_000, on_fallback=None, allow_software_fallback=True, on_error=None):
        self.codec = None
        self.frame_rate = frame_rate
        self.maximum = maximum
        self._target = min(4_000_000, maximum)
        self.fallback = None
        self.on_fallback = on_fallback
        self.allow_software_fallback=allow_software_fallback
        self.on_error=on_error
        self.context_initializations = self.bitrate_updates = self.keyframes = 0
        self.configured_bitrate = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="remmie-h264")

    @property
    def target_bitrate(self): return self._target

    @target_bitrate.setter
    def target_bitrate(self, value): self._target = max(250_000, min(int(value), self.maximum))

    def encode(self, frame, force_keyframe=False):
        return self.executor.submit(self._encode, frame, force_keyframe).result()

    def _encode(self, frame, force_keyframe):
        if self.fallback:
            self.fallback.target_bitrate = self.target_bitrate
            return self.fallback.encode(frame, force_keyframe)
        try:
            fps = max(1, min(60, round(self.frame_rate())))
            if self.codec and ((frame.width, frame.height) != (self.codec.width, self.codec.height)
                               or self.codec.framerate != fps):
                self.codec = None
            initializing = self.codec is None
            if self.codec is None:
                codec = av.CodecContext.create("h264_nvenc", "w")
                codec.width, codec.height = frame.width, frame.height
                codec.pix_fmt = "yuv420p"
                codec.time_base, codec.framerate = VIDEO_TIME_BASE, Fraction(fps,1)
                codec.bit_rate = self.target_bitrate
                codec.max_b_frames, codec.gop_size = 0, 120
                codec.options = {"preset":"p3", "tune":"ull", "rc":"cbr", "zerolatency":"1",
                                 "delay":"0", "rc-lookahead":"0", "profile":"baseline", "forced-idr":"1",
                                 "bufsize":str(max(64000,self.maximum//fps)), "maxrate":str(self.maximum)}
                self.codec = codec
            elif abs(self.codec.bit_rate-self.target_bitrate)/self.codec.bit_rate>.15:
                # FFmpeg/NVENC can reconfigure rate control on the existing
                # context. Reopening it here caused ~100 ms stalls per update.
                self.codec.bit_rate = self.target_bitrate
                self.bitrate_updates += 1
            frame.pict_type = av.video.frame.PictureType.I if force_keyframe else av.video.frame.PictureType.NONE
            packets = self.codec.encode(frame)
            if not packets: raise RuntimeError("NVENC returned no immediate frame")
            self.context_initializations += initializing
            self.configured_bitrate = self.codec.bit_rate
            data = b"".join(bytes(packet) for packet in packets)
            nalus = list(H264Encoder._split_bitstream(data))
            self.keyframes += any(nalu and nalu[0] & 31 == 5 for nalu in nalus)
            return H264Encoder._packetize(nalus), convert_timebase(frame.pts,frame.time_base,VIDEO_TIME_BASE)
        except Exception as error:
            if not self.allow_software_fallback:
                if self.on_error:self.on_error()
                raise
            # An encoder problem must not take the desktop away. Browser codec
            # and RTP payload stay H264; the replacement emits an IDR.
            LOG.warning("H264 NVENC failed; continuing with software H264: %s", type(error).__name__)
            self.codec = None
            self.configured_bitrate = None
            self.fallback = H264Encoder()
            self.fallback.target_bitrate = self.target_bitrate
            if self.on_fallback: self.on_fallback()
            return self.fallback.encode(frame, True)

    def pack(self, packet): return H264Encoder().pack(packet)

    def diagnostics(self):
        return {"context_initializations":self.context_initializations,"bitrate_updates":self.bitrate_updates,
                "keyframes":self.keyframes,"configured_bitrate_mbps":self.configured_bitrate/1e6 if self.configured_bitrate else None,
                "software_fallback":self.fallback is not None}

    def close(self):
        self.executor.submit(self._release).result()
        self.executor.shutdown(wait=True)

    def _release(self): self.codec = self.fallback = None


def available():
    encoder = NvencH264Encoder()
    try:
        frame = av.VideoFrame(320,240,"yuv420p")
        for plane, value in zip(frame.planes,(32,128,128)): plane.update(bytes([value])*plane.buffer_size)
        frame.pts, frame.time_base = 0, VIDEO_TIME_BASE
        payloads, _ = encoder.encode(frame, True)
        return bool(payloads) and encoder.fallback is None
    except Exception:
        return False
    finally: encoder.close()
