import math,time,unittest
from fractions import Fraction
from types import SimpleNamespace
from unittest.mock import patch
import av
from aiortc.codecs.h264 import H264Decoder,h264_depayload
from aiortc.jitterbuffer import JitterFrame
from remmie.profiles import PROFILES,choose_route
from remmie.metrics import MeasuredEncoder
from remmie.bandwidth_policy import video_budget,apply_completed_probe
from remmie.h264_software import SoftwareH264Encoder

class ProfileRoutesTests(unittest.TestCase):
    def route(self,profile,**options):
        args=dict(width=1920,height=1080,fps=60,av1_level=9,hardware_h264=True)
        args.update(options)
        return choose_route(profile,['H264','AV1','VP9','VP8'],['H264','AV1','VP9','VP8'],**args)

    def test_exact_profile_orders_and_initial_backend(self):
        self.assertEqual({p:PROFILES[p]['routes'] for p in PROFILES},{
            'office':('vp9',),'general':('h264-software','vp9'),
            'media':('av1','h264-software','vp9'),
            'gaming':('h264-hardware','av1','h264-software','vp9')})
        for profile,expected in [('general','h264-software'),('gaming','h264-hardware'),('media','av1'),('office','vp9')]:
            self.assertEqual(self.route(profile)['id'],expected)
        self.assertEqual(self.route('gaming',requested='h264-software')['encoder'],'software')
        self.assertEqual(self.route('gaming',requested='vp9')['codec'],'VP9')

    def test_unavailable_hardware_and_av1_geometry_skip_in_order(self):
        self.assertEqual(self.route('gaming',hardware_h264=False)['id'],'av1')
        self.assertEqual(self.route('gaming',hardware_h264=False,av1_level=5)['id'],'h264-software')
        self.assertEqual(self.route('media',av1_level=5)['id'],'h264-software')
        self.assertEqual(choose_route('gaming',['VP9'],['VP9'])['id'],'vp9')

    def test_no_automatic_vp8_and_office_never_uses_an_alternate(self):
        for mode in PROFILES:
            with self.assertRaises(ValueError):choose_route(mode,['VP8'],['VP8'])
            self.assertEqual(choose_route(mode,['VP8'],['VP8'],preferred='VP8')['id'],'vp8')
        with self.assertRaises(ValueError):self.route('office',requested='h264-software')

    def test_explicit_h264_backends_and_host_hardware_policy(self):
        self.assertEqual(self.route('general',preferred='H264',manual_encoder='hardware')['id'],'h264-hardware')
        self.assertEqual(self.route('gaming',preferred='H264',manual_encoder='software')['id'],'h264-software')
        with self.assertRaises(ValueError):self.route('gaming',preferred='H264',manual_encoder='hardware',hardware_h264=False)

    def test_bandwidth_accounts_for_simultaneous_media_and_host_decoder_limits(self):
        self.assertEqual(video_budget(10_000_000,5_000_000,50_000_000),10_000_000)
        self.assertEqual(video_budget(100_000_000,0,8_000_000),8_000_000)
        self.assertEqual(video_budget(20_000_000,0,50_000_000,4_000_000),4_000_000)
        for value in (float('nan'),float('inf'),-1):
            with self.assertRaises(ValueError):video_budget(value,0,50_000_000)
        with self.assertRaises(ValueError):video_budget(100_000,0,50_000_000)

    def test_applied_budget_is_a_ceiling_and_preserves_lower_congestion_feedback(self):
        source=SimpleNamespace(target_bitrate=4_000_000,maximum=50_000_000)
        encoder=MeasuredEncoder(source,50_000_000)
        self.assertEqual(encoder.apply_network_budget(10_000_000),10_000_000)
        self.assertEqual(encoder.target_bitrate,4_000_000)
        encoder.target_bitrate=20_000_000;self.assertEqual(encoder.target_bitrate,10_000_000)
        encoder.target_bitrate=1_000_000;self.assertEqual(encoder.target_bitrate,1_000_000)

    def test_budget_requires_a_completed_current_authenticated_probe_and_can_be_reused_only_downward(self):
        source=SimpleNamespace(target_bitrate=4_000_000,maximum=50_000_000)
        session=SimpleNamespace(authenticated=True,close_task=None,encoder=MeasuredEncoder(source),
            completed_bandwidth={'id':'test','bps':20_000_000,'bytes':10_000_000,'seconds':4,'completed':time.monotonic()})
        session.manager=SimpleNamespace(active=session)
        result=apply_completed_probe(session,{'id':'test','mediaBps':5_000_000,'receivedSeconds':5})
        self.assertEqual(result['bps'],14_200_000)
        self.assertTrue(result['congestionControlRetained'])
        with self.assertRaises(ValueError):apply_completed_probe(session,{'id':'wrong'})
        session.completed_bandwidth=None
        result=apply_completed_probe(session,{'id':'test','receiverLimit':6_000_000})
        self.assertEqual(result['bps'],6_000_000)
        with self.assertRaises(ValueError):apply_completed_probe(session,{'id':'test','receiverLimit':8_000_000})

    def test_real_software_h264_exceeds_old_clamp_and_uses_requested_timestamps(self):
        for width,height,fps in ((640,360,30),(640,360,60),(1920,1080,60)):
            encoder=SoftwareH264Encoder(maximum=12_000_000,frame_rate=lambda:fps)
            encoder.target_bitrate=8_000_000;decoder=H264Decoder();decoded=0
            try:
                for index in range(8):
                    frame=av.VideoFrame(width,height,'yuv420p')
                    for plane,color in zip(frame.planes,(32+index*8,128,128)):plane.update(bytes([color])*plane.buffer_size)
                    frame.pts=index*(90000//fps);frame.time_base=Fraction(1,90000)
                    payloads,stamp=encoder.encode(frame,index==0)
                    pictures=decoder.decode(JitterFrame(data=b''.join(h264_depayload(p) for p in payloads),timestamp=stamp))
                    decoded+=len(pictures);self.assertEqual(stamp,frame.pts)
                self.assertEqual(decoded,8);self.assertEqual(encoder.codec.framerate,fps)
                self.assertEqual(encoder.codec.bit_rate,8_000_000)
            finally:encoder.close()

    def test_budget_rejects_stale_unauthenticated_or_non_owner_connections(self):
        for invalid in ('stale','unauthenticated','non-owner','closing'):
            source=SimpleNamespace(target_bitrate=4_000_000,maximum=50_000_000)
            session=SimpleNamespace(authenticated=True,close_task=None,encoder=MeasuredEncoder(source),
                completed_bandwidth={'id':'test','bps':20_000_000,'bytes':10_000_000,'seconds':4,'completed':time.monotonic()})
            session.manager=SimpleNamespace(active=session)
            if invalid=='stale':session.completed_bandwidth['completed']-=61
            if invalid=='unauthenticated':session.authenticated=False
            if invalid=='non-owner':session.manager.active=None
            if invalid=='closing':session.close_task=True
            with self.assertRaises(ValueError):apply_completed_probe(session,{'id':'test'})
            self.assertIsNone(session.encoder.network_ceiling)

    def test_automatic_hardware_failure_reports_without_silently_skipping_av1(self):
        from remmie.h264_nvenc import NvencH264Encoder
        failures=[];encoder=NvencH264Encoder(allow_software_fallback=False,on_error=lambda:failures.append(True))
        try:
            frame=av.VideoFrame(16,16,'yuv420p');frame.pts=0;frame.time_base=Fraction(1,90000)
            with patch('remmie.h264_nvenc.av.CodecContext.create',side_effect=RuntimeError('Isolated NVENC failure')):
                with self.assertRaises(RuntimeError):encoder.encode(frame)
            self.assertEqual(failures,[True]);self.assertIsNone(encoder.fallback)
        finally:encoder.close()

if __name__=='__main__':unittest.main()
