"""Software H264 with an owner-bounded bitrate, without aiortc's 3 Mbps clamp."""
from aiortc.codecs.h264 import H264Encoder
from aiortc.mediastreams import VIDEO_TIME_BASE
from fractions import Fraction
import av


class SoftwareH264Encoder(H264Encoder):
    def __init__(self,maximum=20_000_000,frame_rate=lambda:30):
        self.maximum=max(250_000,int(maximum));self.context_initializations=0
        self.frame_rate=frame_rate
        self._codec=None
        super().__init__()
        self.target_bitrate=min(4_000_000,self.maximum)

    @property
    def codec(self):return self._codec

    @codec.setter
    def codec(self,value):
        if value is not None:self.context_initializations+=1
        self._codec=value

    @property
    def target_bitrate(self):return self._H264Encoder__target_bitrate

    @target_bitrate.setter
    def target_bitrate(self,value):self._H264Encoder__target_bitrate=max(250_000,min(int(value),self.maximum))

    def _encode_frame(self,frame,force_keyframe):
        fps=max(1,min(60,round(self.frame_rate())))
        if self.codec and ((frame.width,frame.height)!=(self.codec.width,self.codec.height)
                or self.codec.framerate!=fps or abs(self.codec.bit_rate-self.target_bitrate)/self.codec.bit_rate>.15):
            self.codec=None
        if self.codec is None:
            codec=av.CodecContext.create('libx264','w')
            codec.width,codec.height=frame.width,frame.height;codec.pix_fmt='yuv420p'
            codec.bit_rate=self.target_bitrate;codec.time_base=VIDEO_TIME_BASE;codec.framerate=Fraction(fps,1)
            codec.max_b_frames=0;codec.gop_size=120;codec.thread_count=4
            codec.options={'preset':'veryfast','tune':'zerolatency'};codec.profile='Baseline'
            self.codec=codec
        frame.pict_type=av.video.frame.PictureType.I if force_keyframe else av.video.frame.PictureType.NONE
        data=b''.join(bytes(packet) for packet in self.codec.encode(frame))
        if data:yield from self._split_bitstream(data)

    def diagnostics(self):
        return {'context_initializations':self.context_initializations,
                'configured_bitrate_mbps':self.codec.bit_rate/1e6 if self.codec else None,
                'software_h264':True}

    def close(self):self.codec=None
