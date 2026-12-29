"""Policy-bounded VP8 using the pinned aiortc packetizer and codec settings."""
from aiortc.codecs.vpx import Vp8Encoder


class DesktopVp8Encoder(Vp8Encoder):
    def __init__(self, maximum=20_000_000):
        self.maximum = max(250_000, int(maximum))
        self.context_initializations = 0
        self._codec = None
        super().__init__()
        self.target_bitrate = min(4_000_000, self.maximum)

    @property
    def codec(self):
        return self._codec

    @codec.setter
    def codec(self, value):
        if value is not None:
            self.context_initializations += 1
        self._codec = value

    @property
    def target_bitrate(self):
        return self._Vp8Encoder__target_bitrate

    @target_bitrate.setter
    def target_bitrate(self, value):
        # aiortc 1.15's stock setter imposes a fixed 1.5 Mbps target ceiling.
        # Keep its implementation and RTP format; use the owner's policy cap.
        self._Vp8Encoder__target_bitrate = max(250_000, min(int(value), self.maximum))

    def diagnostics(self):
        return {"context_initializations": self.context_initializations,
                "configured_bitrate_mbps": self.codec.bit_rate / 1e6 if self.codec else None}

    def close(self):
        self.codec = None
