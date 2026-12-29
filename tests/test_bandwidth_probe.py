import asyncio
import json
import time
import unittest
from types import SimpleNamespace as NS
from remmie.bandwidth_probe import BandwidthProbe, HIGH_WATER, CHUNK_BYTES, WINDOW_BYTES


class Channel:
    ordered=True
    maxRetransmits=maxPacketLifeTime=None
    readyState='open'
    bufferedAmount=0
    def __init__(self, stall=False):
        self.events={};self.sent=[];self.stall=stall;self.peak=0
    def on(self,key,fn):self.events[key]=fn
    def send(self,value):
        self.sent.append(value)
        if isinstance(value,bytes) and self.stall:
            self.bufferedAmount+=len(value);self.peak=max(self.peak,self.bufferedAmount)
    def close(self):
        self.readyState='closed'
        if 'close' in self.events:self.events['close']()


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    def owner(self, **changes):
        manager=NS(active=None,desktop_locked=lambda:False,candidate=None)
        owner=NS(manager=manager,authenticated=True,close_task=None,handover_from=None,file_tasks=set(),control_task=None)
        for key,value in changes.items():setattr(owner,key,value)
        manager.active=owner
        return owner
    def start(self,probe):probe.receive(json.dumps({'type':'start','id':'a'*32}))

    async def test_byte_bound_and_run_nonce(self):
        probe=BandwidthProbe(self.owner(),seconds=.1,byte_limit=CHUNK_BYTES+7);channel=Channel();probe.attach(channel)
        self.start(probe);await probe.task
        packets=[p for p in channel.sent if isinstance(p,bytes)]
        self.assertEqual(sum(len(p)-16 for p in packets),CHUNK_BYTES+7)
        self.assertTrue(all(p[:16]==bytes.fromhex('a'*32) for p in packets))
        self.assertEqual(json.loads(channel.sent[-1])['type'],'done')
        self.assertIsNone(probe.session.manager.bandwidth_probe_owner)

    async def test_backpressure_and_wall_clock_bound(self):
        probe=BandwidthProbe(self.owner(),seconds=.03);channel=Channel(stall=True);probe.attach(channel)
        started=time.monotonic();self.start(probe);await probe.task
        self.assertLess(time.monotonic()-started,.3)
        self.assertLessEqual(channel.peak,HIGH_WATER+CHUNK_BYTES+16)

    async def test_unauthenticated_locked_and_non_owner_never_send_data(self):
        for kind in ('auth','locked','owner'):
            owner=self.owner()
            if kind=='auth':owner.authenticated=False
            elif kind=='locked':owner.manager.desktop_locked=lambda:True
            else:owner.manager.active=None
            probe=BandwidthProbe(owner);channel=Channel();probe.attach(channel);self.start(probe)
            self.assertIsNone(probe.task);self.assertFalse(any(isinstance(p,bytes) for p in channel.sent))

    async def test_cancel_before_task_starts_releases_global_slot(self):
        probe=BandwidthProbe(self.owner());probe.attach(Channel());self.start(probe)
        task=probe.task;probe.cancel();await asyncio.gather(task,return_exceptions=True);await asyncio.sleep(0)
        self.assertIsNone(probe.session.manager.bandwidth_probe_owner)

    async def test_shutdown_stops_sending(self):
        probe=BandwidthProbe(self.owner());channel=Channel(stall=True);probe.attach(channel);self.start(probe)
        await asyncio.sleep(0);await probe.close();before=len(channel.sent);await asyncio.sleep(.01)
        self.assertEqual(len(channel.sent),before);self.assertEqual(channel.readyState,'closed')

    async def test_second_probe_and_http_speed_test_are_exclusive(self):
        owner=self.owner();owner.manager.speed_test=NS(run=NS(ended=None))
        probe=BandwidthProbe(owner);probe.attach(Channel());self.start(probe);self.assertIsNone(probe.task)
        owner.manager.speed_test=None;owner.manager.bandwidth_probe_owner=object()
        self.start(probe);self.assertIsNone(probe.task)

    async def test_unreliable_channel_is_rejected(self):
        probe=BandwidthProbe(self.owner());channel=Channel();channel.maxRetransmits=0;probe.attach(channel)
        self.assertEqual(channel.readyState,'closed');self.assertIsNone(probe.channel)

    async def test_receiving_binary_or_malformed_commands_does_nothing(self):
        probe=BandwidthProbe(self.owner());probe.attach(Channel())
        for raw in (b'abc','{}','[]','bad','x'*257,json.dumps({'type':'start','id':'a'*32,'seconds':999})):
            probe.receive(raw)
        self.assertIsNone(probe.task)

    async def test_cooldown_limits_repeated_traffic(self):
        probe=BandwidthProbe(self.owner(),byte_limit=1);probe.attach(Channel());self.start(probe);await probe.task
        self.start(probe);self.assertIsNone(probe.task)

    async def test_internal_sctp_queue_is_bounded_even_when_buffered_amount_is_zero(self):
        probe=BandwidthProbe(self.owner(),seconds=.03);channel=Channel();probe.attach(channel)
        self.start(probe);await probe.task
        self.assertEqual(probe.sent,WINDOW_BYTES)
        self.assertEqual(probe.acknowledged,0)

    async def test_valid_receiver_acknowledgement_opens_the_window(self):
        probe=BandwidthProbe(self.owner(),seconds=.3,byte_limit=WINDOW_BYTES+CHUNK_BYTES)
        probe.attach(Channel());self.start(probe)
        async with asyncio.timeout(.2):
            while probe.sent<WINDOW_BYTES:await asyncio.sleep(0)
        probe.receive(json.dumps({'type':'ack','id':'a'*32,'bytes':WINDOW_BYTES+1}))
        self.assertEqual(probe.acknowledged,0)
        probe.receive(json.dumps({'type':'ack','id':'a'*32,'bytes':WINDOW_BYTES}))
        await probe.task
        self.assertEqual(probe.sent,WINDOW_BYTES+CHUNK_BYTES)


if __name__=='__main__':unittest.main()
