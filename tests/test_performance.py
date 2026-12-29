import unittest
from unittest.mock import patch
from fractions import Fraction
from types import SimpleNamespace

import av

from remmie.capture import AdaptiveCapture
from remmie.metrics import Timings


class CaptureTests(unittest.TestCase):
    def bridge(self, desktop="Default"):
        return SimpleNamespace(call=lambda op, **kw: ({"desktop":desktop},b""))

    def test_secure_desktop_never_uses_or_reuses_dxgi(self):
        capture = AdaptiveCapture(self.bridge("Winlogon"),1,640,360)
        capture.cached = object()
        with patch.object(capture,"_open") as opened, patch("remmie.service_bridge.BridgeCapture.grab",return_value=("secure-frame",(0,0,100,100))):
            self.assertEqual(capture.grab()[0],"secure-frame")
            opened.assert_not_called()
            self.assertIsNone(capture.cached)

    def test_dxgi_failure_falls_back_and_retries_after_cooldown(self):
        capture = AdaptiveCapture(self.bridge(),1,640,360)
        with patch.object(capture,"_open",side_effect=RuntimeError("display gone")) as opened, patch("remmie.service_bridge.BridgeCapture.grab",return_value=("fallback",None)):
            self.assertEqual(capture.grab()[0],"fallback")
            self.assertEqual(capture.grab()[0],"fallback")
            opened.assert_called_once()
            self.assertEqual(capture.metrics["fallbacks"],1)

    def test_desktop_switch_during_acquisition_discards_user_frame(self):
        import numpy as np
        states = iter(["Default","Winlogon"])
        bridge = SimpleNamespace(call=lambda op,**kw: ({"desktop":next(states),"protocol":2},b""))
        capture = AdaptiveCapture(bridge,1,320,240)
        camera = SimpleNamespace(grab=lambda **kw:np.zeros((240,320,4),dtype=np.uint8),release=lambda:None)
        capture.camera,capture.geometry = camera,(0,0,320,240)
        with patch("remmie.service_bridge.BridgeCapture.grab",return_value=("secure",None)):
            self.assertEqual(capture.grab()[0],"secure")
            self.assertIsNone(capture.cached)

    def test_metrics_have_bounded_history_and_no_raw_data(self):
        timings=Timings(3)
        for value in (1,2,3,4,float("nan")):timings.add(value)
        self.assertEqual(timings.report(),{"samples":3,"median_ms":3,"p95_ms":4})


class EncoderTests(unittest.TestCase):
    def test_opus_packet_duration_matches_capture_and_rtp_timestamps(self):
        from remmie.audio import silence
        from remmie.audio_encoder import TunedOpusEncoder
        from aiortc.codecs.opus import OpusDecoder
        from aiortc.jitterbuffer import JitterFrame
        for milliseconds in (10,20):
            samples=milliseconds*48
            encoder=TunedOpusEncoder(192000,milliseconds,"audio")
            decoder=OpusDecoder()
            timestamps=[]
            for index in range(4):
                frame=silence(samples);frame.pts=index*samples;frame.time_base=Fraction(1,48000)
                packets,timestamp=encoder.encode(frame)
                self.assertEqual(len(packets),1)
                decoded=decoder.decode(JitterFrame(data=packets[0],timestamp=timestamp))
                self.assertEqual(sum(f.samples for f in decoded),samples)
                timestamps.append(timestamp)
            self.assertEqual(timestamps,[index*samples for index in range(4)])

    def test_nvenc_failure_keeps_h264_and_emits_recovery_frame(self):
        from remmie.h264_nvenc import NvencH264Encoder
        encoder=NvencH264Encoder()
        frame=av.VideoFrame(320,240,"yuv420p")
        for plane,value in zip(frame.planes,(32,128,128)):plane.update(bytes([value])*plane.buffer_size)
        frame.pts,frame.time_base=0,Fraction(1,90000)
        try:
            with patch("remmie.h264_nvenc.av.CodecContext.create",side_effect=RuntimeError("GPU lost")):
                # Software codec creation must remain available during fallback.
                with patch("remmie.h264_nvenc.H264Encoder") as software:
                    software.return_value.encode.return_value=([b"IDR"],0)
                    self.assertEqual(encoder.encode(frame),([b"IDR"],0))
                    software.return_value.encode.assert_called_once_with(frame,True)
        finally:encoder.close()


class PolicyTests(unittest.TestCase):
    def test_cumulative_pointer_recovers_lost_motion_and_ignores_reordering(self):
        from remmie.profiles import PointerState
        state=PointerState();state.reset("epoch-one")
        calls=[];device=SimpleNamespace(apply=lambda message,bounds:calls.append(message))
        def message(seq,x,y):return {"epoch":"epoch-one","seq":seq,"relative":True,"totalX":x,"totalY":y}
        self.assertTrue(state.apply(message(1,4,2),device,None))
        # State 2 is lost; cumulative state 3 catches up without reapplying 1.
        self.assertTrue(state.apply(message(3,15,7),device,None))
        self.assertFalse(state.apply(message(2,8,4),device,None))
        self.assertEqual([(m["dx"],m["dy"]) for m in calls],[(4,2),(11,5)])
        state.reset("epoch-two")
        self.assertFalse(state.apply(message(4,18,8),device,None))

    def test_profile_policies_never_exceed_host_cap(self):
        from remmie.profiles import settings
        for profile in ("general","gaming","media"):
            self.assertLessEqual(settings(profile,20)["fps"],20)
        self.assertEqual(settings("gaming",60)["fps"],60)
        with self.assertRaises(ValueError):settings("unknown",20)

    def test_legacy_settings_migrate_in_memory_without_mutation(self):
        from remmie.host_config import defaults,validate,ADDED
        import copy
        value=defaults()
        for module,keys in ADDED.items():
            for key in keys:del value[module][key]
        original=copy.deepcopy(value)
        result=validate(value)
        self.assertEqual(value,original)
        self.assertEqual(result["sound"]["packet_ms"],20)

    def test_saving_advanced_settings_keeps_the_old_fallback_schema_readable(self):
        import tempfile,json
        from pathlib import Path
        from remmie.host_config import defaults,save,load,ADDED
        config=defaults();config["sound"]["packet_ms"]=10;config["general"]["profile"]="gaming"
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"settings.local.json";save(path,config)
            base=json.loads(path.read_text())
            for module,keys in ADDED.items():self.assertFalse(set(base[module])&keys)
            self.assertEqual(load(path),config)
            self.assertEqual(base["version"],1)

    def test_transfer_pacing_respects_profile_and_host_budget(self):
        import asyncio,time
        from remmie.files import pace
        policy={"files":{"transfer_mbps":1}}
        session=SimpleNamespace(manager=SimpleNamespace(policy=policy),profile="general")
        started=time.monotonic()
        asyncio.run(pace(session,12500))
        # Windows/asyncio can wake within one coarse timer tick of a deadline.
        self.assertGreaterEqual(time.monotonic()-started,.075)


if __name__=="__main__":unittest.main()
