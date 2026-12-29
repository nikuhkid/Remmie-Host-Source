"""Opt-in, bounded host-to-viewer goodput over the existing WebRTC peer.

This is SCTP data-channel throughput under current media load, not raw UDP
capacity, an ISP speed, or a guarantee of a sustainable video bitrate.
"""
import asyncio
import json
import re
import time

LABEL = 'remmie-bandwidth-v1'
SECONDS = 5
MAX_BYTES = 64 * 1024**2
CHUNK_BYTES = 16 * 1024
HIGH_WATER = 128 * 1024
LOW_WATER = 32 * 1024
WINDOW_BYTES = 1024 * 1024
COOLDOWN = 15
IDENTIFIER = re.compile(r'^[a-f0-9]{32}$')


class BandwidthProbe:
    def __init__(self, session, *, seconds=SECONDS, byte_limit=MAX_BYTES):
        if not 0 < seconds <= SECONDS or not 0 < byte_limit <= MAX_BYTES:
            raise ValueError('Bandwidth probe exceeds its hard limits')
        self.session, self.seconds, self.byte_limit = session, seconds, byte_limit
        self.channel = self.task = None
        self.wake = asyncio.Event()
        self.identifier = None
        self.sent = self.acknowledged = 0

    def attach(self, channel):
        if (not channel.ordered or channel.maxRetransmits is not None
                or channel.maxPacketLifeTime is not None
                or self.channel and self.channel.readyState != 'closed'):
            channel.close()
            return
        self.channel = channel
        channel.bufferedAmountLowThreshold = LOW_WATER
        channel.on('bufferedamountlow', self.wake.set)
        channel.on('message', self.receive)
        channel.on('close', self.cancel)

    def current(self):
        owner = self.session
        return (owner.authenticated and not owner.close_task and owner.manager.active is owner
                and not owner.handover_from and not owner.manager.desktop_locked())

    def reply(self, **fields):
        if self.channel and self.channel.readyState == 'open':
            self.channel.send(json.dumps(fields))

    def receive(self, raw):
        if not isinstance(raw, str) or len(raw) > 256:
            return
        try:
            value = json.loads(raw)
        except (ValueError, RecursionError):
            return
        if not isinstance(value, dict) or set(value) not in ({'type', 'id'}, {'type', 'id', 'bytes'}):
            return
        identifier = value['id']
        if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
            return
        if value['type'] == 'ack':
            amount=value.get('bytes')
            if (self.task and identifier==self.identifier and self.current() and type(amount) is int
                    and self.acknowledged<amount<=self.sent):
                self.acknowledged=amount
                self.wake.set()
            return
        if set(value) != {'type','id'}:
            return
        if value['type'] == 'cancel' and identifier == self.identifier:
            self.cancel()
            return
        if value['type'] != 'start':
            return
        manager = self.session.manager
        busy = (self.task is not None or getattr(manager, 'bandwidth_probe_owner', None)
                or self.session.file_tasks or self.session.control_task
                or getattr(manager, 'candidate', None))
        speed = getattr(manager, 'speed_test', None)
        busy = busy or bool(speed and speed.run and speed.run.ended is None)
        if not self.current() or busy:
            self.reply(type='error', id=identifier, message='Finish the current operation before testing bandwidth.')
            return
        if time.monotonic() - getattr(manager, 'bandwidth_probe_last', float('-inf')) < COOLDOWN:
            self.reply(type='error', id=identifier, message='Wait 15 seconds between bandwidth tests.')
            return
        manager.bandwidth_probe_owner = self
        manager.bandwidth_probe_last = time.monotonic()
        self.identifier = identifier
        self.sent = self.acknowledged = 0
        self.task = asyncio.create_task(self.run(identifier))
        self.task.add_done_callback(self.finished)

    def finished(self, task):
        if getattr(self.session.manager, 'bandwidth_probe_owner', None) is self:
            self.session.manager.bandwidth_probe_owner = None
        if self.task is task:
            self.task = None
        if not task.cancelled():
            task.exception()  # Retrieve failures; never leave an unobserved background task.

    async def run(self, identifier):
        started, sent = time.monotonic(), 0
        reason = 'time-limit'
        header = bytes.fromhex(identifier)
        packet = header + bytes(CHUNK_BYTES)
        try:
            self.reply(type='started', id=identifier, seconds=self.seconds, byteLimit=self.byte_limit)
            while time.monotonic() - started < self.seconds:
                if not self.current() or self.channel.readyState != 'open':
                    return
                if sent >= self.byte_limit:
                    reason = 'byte-limit'
                    break
                if self.channel.bufferedAmount > HIGH_WATER or sent-self.acknowledged>=WINDOW_BYTES:
                    self.wake.clear()
                    if self.channel.bufferedAmount > HIGH_WATER or sent-self.acknowledged>=WINDOW_BYTES:
                        remaining = self.seconds - (time.monotonic() - started)
                        if remaining <= 0:
                            break
                        try:
                            await asyncio.wait_for(self.wake.wait(), remaining)
                        except TimeoutError:
                            break
                    continue
                amount = min(CHUNK_BYTES, self.byte_limit - sent)
                sent += amount
                self.sent = sent
                self.channel.send(packet if amount == CHUNK_BYTES else header + bytes(amount))
                # Give audio, control and the SCTP sender a scheduling opportunity.
                await asyncio.sleep(0)
            seconds=time.monotonic()-started
            self.session.completed_bandwidth={'id':identifier,'bytes':sent,'seconds':seconds,
                'bps':sent*8/max(seconds,.001),'completed':time.monotonic()}
            self.reply(type='done', id=identifier, bytes=sent,
                       seconds=seconds, reason=reason)
        except (ConnectionError, OSError):
            pass
        finally:
            if getattr(self.session.manager, 'bandwidth_probe_owner', None) is self:
                self.session.manager.bandwidth_probe_owner = None
            self.task = None

    def cancel(self):
        if self.task:
            self.task.cancel()
        self.wake.set()

    async def close(self):
        task = self.task
        self.cancel()
        if task:
            await asyncio.gather(task, return_exceptions=True)
        if self.channel and self.channel.readyState != 'closed':
            self.channel.close()
