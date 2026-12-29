import asyncio
import unittest
from fractions import Fraction
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from remmie.audio import DesktopAudioTrack, silence
from remmie.audio_encoder import TunedOpusEncoder
from remmie.service_bridge import SecureLoopback


class AudioClockTests(unittest.IsolatedAsyncioTestCase):
    async def test_late_wakeup_keeps_bounded_catchup_and_real_discard_resyncs(self):
        source=SimpleNamespace(dropped_samples=0,close=lambda:None)
        track=DesktopAudioTrack(lambda:source,lambda state:None)
        track.started=0;track.next_frame=.02;track.ready.set()
        loop=SimpleNamespace(time=lambda:.2,run_in_executor=AsyncMock(side_effect=lambda *args:(silence(),'synthetic')))
        try:
            with patch('remmie.audio.asyncio.get_running_loop',return_value=loop):
                await track.recv()
                self.assertAlmostEqual(track.next_frame,.16)
                source.dropped_samples=6720
                await track.recv()
                self.assertAlmostEqual(track.next_frame,.2)
                self.assertEqual(track.capture_skipped_samples,6720)
        finally:await track.shutdown()

    async def test_scheduler_delay_does_not_change_encoded_sample_time(self):
        for samples in (480, 960):
            source = SimpleNamespace(grab=lambda: (silence(samples), "synthetic"), close=lambda: None)
            track = DesktopAudioTrack(lambda: source, lambda state: None, samples=samples)
            encoder = TunedOpusEncoder(packet_ms=samples // 48)
            track.ready.set()
            timestamps = []
            try:
                for index in range(8):
                    # Late production of still-contiguous samples must not
                    # turn scheduling jitter into an RTP discontinuity.
                    if index == 3:
                        await asyncio.sleep(.08)
                    frame = await track.recv()
                    self.assertEqual(frame.time_base, Fraction(1, 48000))
                    packets, timestamp = encoder.encode(frame)
                    self.assertEqual(len(packets), 1)
                    timestamps.append(timestamp)
                self.assertEqual(timestamps, [i * samples for i in range(8)])
                self.assertEqual(track.report()["capture_skipped_samples"], 0)
            finally:
                await track.shutdown()

    async def test_real_capture_discard_advances_clock_once(self):
        source = SimpleNamespace(dropped_samples=0, grab=lambda: (silence(), "synthetic"), close=lambda: None)
        track = DesktopAudioTrack(lambda: source, lambda state: None)
        track.ready.set()
        try:
            self.assertEqual((await track.recv()).pts, 0)
            source.dropped_samples = 6720
            self.assertEqual((await track.recv()).pts, 7680)
            self.assertEqual((await track.recv()).pts, 8640)
            self.assertEqual(track.report()["capture_skipped_samples"], 6720)
        finally:
            await track.shutdown()

    async def test_capture_failure_returns_contiguous_silence(self):
        def broken():
            raise OSError("synthetic unplug")
        states = []
        source = SimpleNamespace(grab=broken, close=lambda: None)
        track = DesktopAudioTrack(lambda: source, states.append)
        track.ready.set()
        try:
            for index in range(3):
                frame = await track.recv()
                self.assertEqual(frame.pts, index * 960)
                self.assertFalse(any(bytes(frame.planes[0])))
            self.assertEqual(states, ["unavailable"])
        finally:
            await track.shutdown()

    async def test_secure_wrapper_exposes_actual_source_discards(self):
        wrapper = SecureLoopback(SimpleNamespace(secure=False))
        wrapper.source.dropped_samples = 5760
        self.assertEqual(wrapper.dropped_samples, 5760)


if __name__ == "__main__":
    unittest.main()
