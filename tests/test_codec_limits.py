import unittest
from fractions import Fraction
from unittest.mock import patch
import av
from remmie.video_codecs import DesktopVideoEncoder, av1_limits, av1_receive_configuration
from remmie.vp8 import DesktopVp8Encoder


class Packet:
    is_keyframe = False
    def __bytes__(self): return b'\x32\x01\x00'


class FakeCodec:
    def encode(self, frame): return [Packet()]


class CodecLimitTests(unittest.TestCase):
    def test_vp8_uses_owner_ceiling_instead_of_fixed_1500kbps(self):
        encoder=DesktopVp8Encoder(maximum=12_000_000)
        for requested,expected in ((20_000_000,12_000_000),(8_000_000,8_000_000),(1,250_000)):
            encoder.target_bitrate=requested
            self.assertEqual(encoder.target_bitrate,expected)

    def test_av1_levels_preserve_legacy_and_bound_higher_receivers(self):
        self.assertEqual((av1_limits(5)['width'],av1_limits(5)['fps']),(1280,30))
        self.assertEqual((av1_limits(8)['width'],av1_limits(8)['fps']),(1920,30))
        self.assertEqual((av1_limits(9)['width'],av1_limits(9)['fps']),(1920,60))
        self.assertEqual(av1_limits(31),av1_limits(9))

    def test_av1_rate_feedback_reuses_context_but_geometry_rebuilds(self):
        encoder=DesktopVideoEncoder('AV1',frame_rate=lambda:30,av1_level=9)
        frame=av.VideoFrame(320,240,'yuv420p');frame.pts=0;frame.time_base=Fraction(1,90000)
        try:
            with patch('remmie.video_codecs.av.CodecContext.create',side_effect=lambda *args:FakeCodec()) as create:
                encoder.encode(frame)
                encoder.target_bitrate=1_000_000;encoder.encode(frame)
                self.assertEqual(create.call_count,1)
                self.assertEqual(encoder.diagnostics()['bitrate_updates'],1)
                self.assertEqual(encoder.codec.bit_rate,1_000_000)
                # NVENC also validates peak rate against tiny-frame compression limits.
                self.assertEqual(encoder.codec.options['maxrate'],'2304000')
                frame=av.VideoFrame(640,360,'yuv420p');frame.pts=3000;frame.time_base=Fraction(1,90000)
                encoder.encode(frame)
                self.assertEqual(create.call_count,2)
        finally:encoder.close()

    def test_av1_target_respects_both_owner_and_negotiated_level(self):
        for level,maximum,expected in ((5,20_000_000,10_000_000),(8,20_000_000,12_000_000),(9,8_000_000,8_000_000)):
            encoder=DesktopVideoEncoder('AV1',maximum=maximum,av1_level=level)
            try:
                encoder.target_bitrate=50_000_000
                self.assertEqual(encoder.target_bitrate,expected)
            finally:encoder.close()

    def test_level_40_preserves_both_valid_combinations_without_inventing_1080p60(self):
        self.assertEqual(av1_receive_configuration({'width':1280,'height':720,'fps':60},8)['fps'],60)
        self.assertEqual(av1_receive_configuration({'width':1920,'height':1080,'fps':30},8)['fps'],30)
        with self.assertRaises(ValueError):
            av1_receive_configuration({'width':1920,'height':1080,'fps':60},8)

    def test_selected_tuple_rejects_unbounded_or_non_integral_values(self):
        for value in ({'width':True,'height':720,'fps':30},
                      {'width':1281,'height':720,'fps':30},
                      {'width':3840,'height':2160,'fps':60},
                      {'width':1280,'height':720,'fps':30,'bitrate':999999999}):
            with self.assertRaises(ValueError):av1_receive_configuration(value,9)

    def test_720p60_uses_level40_display_rate_instead_of_the_1080p30_fps_limit(self):
        encoder=DesktopVideoEncoder('AV1',frame_rate=lambda:60,av1_level=8)
        frame=av.VideoFrame(1280,720,'yuv420p');frame.pts=0;frame.time_base=Fraction(1,90000)
        try:
            with patch('remmie.video_codecs.av.CodecContext.create',side_effect=lambda *args:FakeCodec()):
                encoder.encode(frame)
                self.assertEqual(encoder.codec.framerate,60)
        finally:encoder.close()


if __name__=='__main__':unittest.main()
