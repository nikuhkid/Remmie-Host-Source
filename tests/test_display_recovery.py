import asyncio
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from av import VideoFrame
from aiortc.mediastreams import MediaStreamError
from remmie.session import DesktopTrack
from remmie.service_bridge import DesktopBridge


class Capture:
    def __init__(self):self.calls=0;self.failures=set();self.closed=False
    def grab(self):
        self.calls+=1
        if self.calls in self.failures:raise OSError("Temporary display transition")
        return VideoFrame(320,180,"yuv420p"),(0,0,1920,1080)
    def close(self):self.closed=True


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_temporary_loss_keeps_the_track_and_resumes_with_fresh_bounds(self):
        capture=Capture();capture.failures={2,3}
        errors=[];states=[]
        track=DesktopTrack(capture,60,errors.append,states.append,recovery_timeout=.5,recovery_interval=.03)
        track.ready.set()
        try:
            before=await track.recv()
            pending=asyncio.create_task(track.recv())
            async with asyncio.timeout(1):
                while not states:await asyncio.sleep(.005)
            self.assertIsNone(track.bounds)
            self.assertEqual(track.readyState,"live")
            after=await asyncio.wait_for(pending,1)
            self.assertEqual(states,["unavailable","available"])
            self.assertFalse(errors)
            self.assertGreater(after.pts,before.pts)
            self.assertEqual(track.bounds,(0,0,1920,1080))
            self.assertEqual(track.recovery_count,1)
            self.assertFalse(track.recovering)
        finally:await track.shutdown()
        self.assertTrue(capture.closed)

    async def test_persistent_loss_uses_reconnect_callback_after_bounded_retries(self):
        capture=Capture();capture.failures=set(range(1,1000))
        errors=[];states=[]
        track=DesktopTrack(capture,60,errors.append,states.append,recovery_timeout=.04,recovery_interval=.01)
        track.ready.set()
        track.ready.set()
        try:
            with self.assertRaises(MediaStreamError):await asyncio.wait_for(track.recv(),1)
            self.assertEqual(len(errors),1)
            self.assertIn("Reconnecting",errors[0])
            self.assertEqual(states,["unavailable"])
            self.assertGreater(capture.calls,1)
            self.assertIsNone(track.bounds)
        finally:await track.shutdown()

    async def test_stopping_during_display_loss_does_not_revive_the_track(self):
        capture=Capture();capture.failures=set(range(1,1000))
        track=DesktopTrack(capture,60,lambda _:None,recovery_interval=.01)
        track.ready.set();pending=asyncio.create_task(track.recv())
        async with asyncio.timeout(1):
            while not track.recovering:await asyncio.sleep(.005)
        await track.shutdown()
        with self.assertRaises(MediaStreamError):await asyncio.wait_for(pending,1)


class DesktopSafetyTests(unittest.TestCase):
    def test_worker_state_loss_discards_the_previous_dxgi_surface(self):
        from remmie.capture import AdaptiveCapture
        bridge=SimpleNamespace(call=lambda *args,**kwargs:(_ for _ in ()).throw(OSError("switching")))
        capture=AdaptiveCapture(bridge,1,640,360)
        released=[]
        capture.camera=SimpleNamespace(release=lambda:released.append(True))
        capture.cached=object();capture.backend="DXGI"
        with self.assertRaises(OSError):capture.grab()
        self.assertEqual(released,[True])
        self.assertIsNone(capture.cached)
        self.assertIsNone(capture.camera)
        self.assertEqual(capture.backend,"GDI")

    def test_unavailable_worker_blocks_user_features_until_desktop_is_known(self):
        bridge=DesktopBridge(1);bridge.secure=False;bridge.desktop="Default"
        with patch("remmie.service_bridge.request",side_effect=OSError("switching")):
            with self.assertRaises(OSError):bridge.call("capture",monitor=1)
        self.assertTrue(bridge.secure)
        self.assertEqual(bridge.desktop,"unavailable")
        with patch("remmie.service_bridge.request",return_value=({"desktop":"Default"},b"")):
            bridge.call("state")
        self.assertFalse(bridge.secure)


if __name__=="__main__":unittest.main()
