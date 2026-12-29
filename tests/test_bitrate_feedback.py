import unittest
from fractions import Fraction
from types import SimpleNamespace
from unittest.mock import patch
import av
from remmie.h264_nvenc import NvencH264Encoder
from remmie.metrics import MeasuredEncoder

class FakeCodec:
    def encode(self,frame):return [b'\x00\x00\x00\x01\x65\x88\x84']

class RateFeedbackTests(unittest.TestCase):
    def test_rate_feedback_preserves_context_but_geometry_change_rebuilds(self):
        encoder=NvencH264Encoder(frame_rate=lambda:30,maximum=20_000_000)
        frame=av.VideoFrame(320,240,'yuv420p');frame.pts=0;frame.time_base=Fraction(1,90000)
        try:
            with patch('remmie.h264_nvenc.av.CodecContext') as context:
                context.create.side_effect=lambda *args:FakeCodec()
                encoder.encode(frame)
                encoder.target_bitrate=8_000_000;frame.pts=3000;encoder.encode(frame)
                self.assertEqual(context.create.call_count,1)
                self.assertEqual(encoder.diagnostics()['context_initializations'],1)
                self.assertEqual(encoder.diagnostics()['bitrate_updates'],1)
                self.assertEqual(encoder.codec.bit_rate,8_000_000)
                self.assertEqual(encoder.codec.options['maxrate'],'20000000')
                frame=av.VideoFrame(640,360,'yuv420p');frame.pts=6000;frame.time_base=Fraction(1,90000)
                encoder.encode(frame)
                self.assertEqual(context.create.call_count,2)
        finally:encoder.close()

    def test_failed_rate_reconfiguration_keeps_h264_with_software_recovery(self):
        class RejectUpdate(FakeCodec):
            opened=False
            @property
            def bit_rate(self):return self.rate
            @bit_rate.setter
            def bit_rate(self,value):
                if self.opened:raise RuntimeError('Rate update rejected')
                self.rate=value
            def encode(self,frame):self.opened=True;return super().encode(frame)
        fallback=[];encoder=NvencH264Encoder(on_fallback=lambda:fallback.append(True))
        frame=av.VideoFrame(320,240,'yuv420p');frame.pts=0;frame.time_base=Fraction(1,90000)
        try:
            with patch('remmie.h264_nvenc.av.CodecContext') as context,patch('remmie.h264_nvenc.H264Encoder') as software:
                context.create.return_value=RejectUpdate();software.return_value.encode.return_value=([b'recovery'],0)
                encoder.encode(frame);encoder.target_bitrate=8_000_000
                self.assertEqual(encoder.encode(frame),([b'recovery'],0))
                self.assertEqual(fallback,[True]);self.assertTrue(encoder.diagnostics()['software_fallback'])
                software.return_value.encode.assert_called_once_with(frame,True)
        finally:encoder.close()

    def test_payload_rate_counts_elapsed_frames_without_the_initial_boundary(self):
        payloads=iter(([b'a'*100],[b'b'*200,b'c'*100],[b'd'*500]))
        source=SimpleNamespace(target_bitrate=4_000_000,encode=lambda *args:(next(payloads),0))
        measured=MeasuredEncoder(source,20_000_000)
        with patch('remmie.metrics.time.monotonic',side_effect=(1,2,3)):
            for _ in range(3):measured.encode(None)
        result=measured.report()
        self.assertEqual(result['recent_payload_mbps'],.003)
        self.assertEqual(result['window_seconds'],2)
        self.assertEqual(result['largest_frame_bytes'],500)
        self.assertEqual(result['largest_frame_packets'],2)
        self.assertEqual(result['target_bitrate_mbps'],4)

    def test_payload_history_is_bounded_and_ceiling_applies_to_feedback(self):
        source=SimpleNamespace(target_bitrate=4_000_000,encode=lambda *args:([b'a'],0))
        measured=MeasuredEncoder(source,20_000_000);measured.target_bitrate=50_000_000
        for _ in range(400):measured.encode(None)
        self.assertEqual(measured.report()['frames'],300)
        self.assertEqual(measured.target_bitrate,20_000_000)

if __name__=='__main__':unittest.main()
