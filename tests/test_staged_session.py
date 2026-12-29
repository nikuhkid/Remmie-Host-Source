import unittest
from unittest.mock import patch
from aiortc import RTCPeerConnection, RTCConfiguration
from remmie.session import DesktopHost, Password, SessionError
from remmie.host_config import defaults
from av import VideoFrame


class Capture:
    max_width,max_height=1920,1080
    def grab(self):return VideoFrame(640,360,'yuv420p'),(0,0,640,360)
    def set_resolution(self,*_args):pass
    def close(self):pass


class Input:
    relative_mouse=False
    def apply(self,*_args):raise AssertionError('No native input is allowed')
    def release_all(self):pass


class StagedSessionTests(unittest.IsolatedAsyncioTestCase):
    async def negotiate(self, configuration, level, profile='general', fps=30):
        policy=defaults();policy['video'].update(resolution='1920x1080',preferred_codec='AV1',bitrate_mbps=20)
        host=DesktopHost(Password('isolated-session-test'),Capture,Input(),fps=60,policy=policy)
        if 'AV1' not in host.codec_backends:self.skipTest('AV1 NVENC is unavailable')
        peer=RTCPeerConnection(RTCConfiguration(iceServers=[]))
        try:
            peer.addTransceiver('video',direction='recvonly');peer.createDataChannel('remmie-control-v1')
            with patch('aioice.ice.get_host_addresses',return_value=['127.0.0.1']):
                await peer.setLocalDescription(await peer.createOffer())
            import re
            sdp=peer.localDescription.sdp
            for payload in re.findall(r'a=rtpmap:(\d+) AV1/90000',sdp):
                sdp=re.sub(r'(a=fmtp:'+payload+r' [^\r\n]*level-idx=)\d+',r'\g<1>'+str(level),sdp)
            payload=dict(type='offer',sdp=sdp,codec='AV1',fps=fps,profile=profile)
            if configuration is not None:payload['av1Receive']=configuration
            await host.accept_offer(payload)
            return host.active.encoder.source.maximum,host.active.video_limits.copy()
        finally:
            await host.close();await peer.close()

    async def test_legacy_clients_keep_original_rate_ceilings(self):
        for level,ceiling in ((5,4_000_000),(8,8_000_000),(9,12_000_000)):
            with self.subTest(level=level):
                maximum,limits=await self.negotiate(None,level)
                self.assertEqual(maximum,ceiling);self.assertEqual(limits['bitrate'],ceiling)

    async def test_confirmed_tuple_can_use_expanded_owner_bounded_ceiling(self):
        maximum,limits=await self.negotiate({'width':1920,'height':1080,'fps':60},9)
        self.assertEqual(maximum,20_000_000);self.assertEqual(limits['fps'],60)

    async def test_office_cannot_bypass_30fps_cap_with_manual_60fps_request(self):
        maximum,limits=await self.negotiate({'width':1920,'height':1080,'fps':60},9,profile='office',fps=60)
        self.assertEqual(limits['fps'],30)

    async def test_overstated_configuration_is_rejected_by_actual_offer_handler(self):
        with self.assertRaises(SessionError):
            await self.negotiate({'width':1920,'height':1080,'fps':60},8)


if __name__=='__main__':unittest.main()
