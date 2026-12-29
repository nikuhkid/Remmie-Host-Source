from av import AudioResampler
from aiortc.codecs.opus import OpusEncoder


class TunedOpusEncoder(OpusEncoder):
    def __init__(self, bitrate=192000, packet_ms=20, application="audio"):
        super().__init__()
        self.codec.bit_rate=bitrate
        self.codec.options={"application":application,"frame_duration":str(packet_ms)}
        self.resampler=AudioResampler(format="s16",layout="stereo",rate=48000,frame_size=packet_ms*48)
