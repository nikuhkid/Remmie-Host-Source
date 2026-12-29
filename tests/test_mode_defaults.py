import copy
import unittest
from fractions import Fraction
from types import SimpleNamespace

from remmie.profiles import PROFILES,settings,audio_settings,choose_codec
from remmie.host_config import defaults,validate


class ModeDefaultsTests(unittest.TestCase):
    def test_automatic_av1_uses_the_requested_geometry_not_independent_level_maxima(self):
        self.assertEqual(choose_codec('media',['AV1','H264'],['AV1','H264'],width=1280,height=720,fps=60,av1_level=8)[0],'AV1')
        self.assertEqual(choose_codec('media',['AV1','H264'],['AV1','H264'],width=1920,height=1080,fps=60,av1_level=8)[0],'H264')
    def choose(self,mode,**options):
        values=dict(width=1920,height=1080,fps=60,av1_level=9,hardware_h264=True)
        values.update(options)
        return choose_codec(mode,["VP8","VP9","H264","AV1"],
                            ["VP8","VP9","H264","AV1"],**values)[0]

    def test_modes_have_distinct_codecs_cadence_and_sound(self):
        self.assertEqual([self.choose(mode) for mode in PROFILES],["H264","H264","AV1","VP9"])
        self.assertEqual([settings(mode,60)["fps"] for mode in PROFILES],[30,60,60,30])
        for mode in PROFILES:self.assertLessEqual(settings(mode,10)["fps"],10)
        self.assertEqual(audio_settings("gaming",{}),dict(bitrate_kbps=192,packet_ms=10,application="lowdelay"))
        self.assertEqual(audio_settings("media",{})["bitrate_kbps"],256)

    def test_automatic_av1_never_reduces_requested_size_or_cadence(self):
        self.assertEqual(self.choose("media",av1_level=5),"H264")
        self.assertEqual(self.choose("media",av1_level=8),"H264")
        self.assertEqual(self.choose("media",av1_level=8,fps=30),"AV1")
        self.assertEqual(self.choose("media",width=2560,height=1440),"H264")

    def test_host_and_manual_preferences_and_allowed_list_win(self):
        self.assertEqual(self.choose("office",preferred="H264"),"H264")
        self.assertEqual(self.choose("media",preferred="AV1",av1_level=5),"AV1")
        with self.assertRaises(ValueError):choose_codec("office",["VP8"],["VP8"])
        self.assertEqual(choose_codec("office",["VP8"],["VP8"],preferred='VP8')[0],"VP8")
        with self.assertRaises(ValueError):choose_codec("office",["VP9"],["H264"])
        with self.assertRaises(ValueError):choose_codec("media",["AV1"],["AV1"],width=1920,height=1080)

    def test_manual_audio_opt_out_survives_modes(self):
        owner=dict(profile_defaults=False,bitrate_kbps=128,packet_ms=20,application="voip")
        for mode in PROFILES:
            self.assertEqual(audio_settings(mode,owner),dict(bitrate_kbps=128,packet_ms=20,application="voip"))
        values=settings("gaming",60);values["audio"]["packet_ms"]=20
        self.assertEqual(settings("gaming",60)["audio"]["packet_ms"],10)

    def test_additive_config_migration_does_not_change_old_file(self):
        old=defaults();del old["sound"]["profile_defaults"]
        before=copy.deepcopy(old)
        self.assertTrue(validate(old)["sound"]["profile_defaults"])
        self.assertEqual(old,before)
        for mode in PROFILES:
            value=defaults();value["general"]["profile"]=mode;validate(value)

    def test_real_opus_modes_preserve_packet_samples_and_rtp_clock(self):
        from remmie.audio import silence
        from remmie.audio_encoder import TunedOpusEncoder
        from aiortc.codecs.opus import OpusDecoder
        from aiortc.jitterbuffer import JitterFrame
        for mode in PROFILES:
            sound=audio_settings(mode,{})
            encoder=TunedOpusEncoder(sound["bitrate_kbps"]*1000,sound["packet_ms"],sound["application"])
            decoder=OpusDecoder();count=sound["packet_ms"]*48
            for index in range(6):
                frame=silence(count);frame.pts=index*count;frame.time_base=Fraction(1,48000)
                packets,timestamp=encoder.encode(frame)
                self.assertEqual(len(packets),1)
                frames=decoder.decode(JitterFrame(data=packets[0],timestamp=timestamp))
                self.assertEqual(sum(f.samples for f in frames),count)
                self.assertEqual(timestamp,index*count)

    def test_capture_packet_size_is_set_before_windows_opens(self):
        from remmie.audio import WindowsLoopback
        from remmie.service_bridge import SecureLoopback
        capture=WindowsLoopback();capture.set_packet_samples(480)
        self.assertEqual(capture.samples,480)
        secure=SecureLoopback(SimpleNamespace(secure=False));secure.set_packet_samples(480)
        self.assertEqual(secure.source.samples,480)
        with self.assertRaises(ValueError):capture.set_packet_samples(1)


if __name__=="__main__":unittest.main()
