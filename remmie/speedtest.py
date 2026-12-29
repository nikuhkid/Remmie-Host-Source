"""Authenticated, bounded HTTP goodput probe; random bytes stay in memory."""
import asyncio
import hmac
import os
import secrets
import time
from dataclasses import dataclass, field

from aiohttp import web

from .session import SessionError


MAX_SECONDS = 10
MAX_BYTES = 256 * 1024**2
BLOCK_BYTES = 1024**2
CHUNK_BYTES = 64 * 1024
MAX_STREAMS = 4


@dataclass
class Run:
    owner: object
    direction: str
    seconds: float
    byte_limit: int
    identifier: str = field(default_factory=lambda: secrets.token_hex(16))
    started: float = field(default_factory=time.monotonic)
    reserved: int = 0
    transferred: int = 0
    ended: float | None = None
    reason: str | None = None
    tasks: set = field(default_factory=set)
    timer: object = None

    def stop(self, reason):
        if self.ended is None:
            self.ended = min(time.monotonic(), self.started + self.seconds)
            self.reason = reason
            if self.timer:
                self.timer.cancel()
            for task in tuple(self.tasks):
                task.cancel()

    def result(self):
        elapsed = max(0, (self.ended or time.monotonic()) - self.started)
        return {"id": self.identifier, "direction": self.direction,
                "bytes": self.transferred, "reserved_bytes": self.reserved,
                "elapsed_seconds": elapsed,
                "mbps": self.transferred * 8 / elapsed / 1e6 if elapsed else 0,
                "reason": self.reason, "active_requests": len(self.tasks),
                "duration_limit_seconds": self.seconds, "byte_limit": self.byte_limit}


class SpeedTestService:
    def __init__(self, host, *, seconds=MAX_SECONDS, byte_limit=MAX_BYTES):
        if not 0 < seconds <= MAX_SECONDS or not 0 < byte_limit <= MAX_BYTES:
            raise ValueError("Speed test exceeds its hard limits")
        self.host, self.seconds, self.byte_limit = host, seconds, byte_limit
        self.run = None
        self.payload = os.urandom(CHUNK_BYTES)

    def owner(self, request):
        session = self.host.active
        token = getattr(session, "speed_token", None)
        if (not session or not session.authenticated or session.close_task or not token
                or not hmac.compare_digest(request.headers.get("Authorization", "").encode(),
                                           ("Bearer " + token).encode())):
            raise SessionError("Connect before measuring connection speed.", 401)
        if self.host.desktop_locked():
            raise SessionError("Speed testing is unavailable on the Windows secure desktop.", 403)
        return session

    def cancel_owner(self, owner):
        run = self.run
        if run and run.owner is owner:
            tasks = list(run.tasks)
            run.stop("session-ended")
            return tasks
        return []

    def check_run(self, request, direction=None):
        owner = self.owner(request)
        run = self.run
        if not run or run.owner is not owner or request.match_info["id"] != run.identifier:
            raise SessionError("This speed test is no longer available.", 404)
        if direction and run.direction != direction:
            raise SessionError("Wrong speed-test direction.", 409)
        return run

    def check_live(self, run):
        if (self.host.active is not run.owner or not run.owner.authenticated
                or run.owner.close_task or not run.owner.speed_token):
            run.stop("session-ended")
        elif time.monotonic() >= run.started + run.seconds:
            run.stop("time-limit")
        return run.ended is None

    def enter(self, run, size):
        if not self.check_live(run):
            return 0
        if len(run.tasks) >= MAX_STREAMS:
            raise SessionError("At most four speed-test requests may run together.", 429)
        amount = min(size, run.byte_limit - run.reserved)
        if amount <= 0:
            return 0
        # Reserve before awaiting: concurrent requests share one hard byte budget.
        run.reserved += amount
        run.tasks.add(asyncio.current_task())
        return amount

    def leave(self, run):
        run.tasks.discard(asyncio.current_task())
        if run.reserved >= run.byte_limit and not run.tasks:
            run.stop("byte-limit")

    async def start(self, request):
        self.owner(request)
        from .signaling import read_json
        payload = await read_json(request)
        if not isinstance(payload, dict) or set(payload) != {"direction"} or payload["direction"] not in ("download", "upload"):
            raise SessionError("Choose download or upload.", 400)
        # No await between the final owner/busy checks and claiming the one slot.
        owner = self.owner(request)
        if getattr(self.host,'bandwidth_probe_owner',None):
            raise SessionError('Wait for the WebRTC bandwidth measurement to finish.',409)
        if (owner.file_tasks or owner.control_task or owner.handover_from
                or getattr(self.host, "candidate", None)):
            raise SessionError("Finish the current operation before testing speed.", 409)
        if self.run and self.check_live(self.run):
            raise SessionError("A speed test is already running.", 409)
        if self.run and self.run.tasks:
            raise SessionError("The previous speed test is still stopping.", 409)
        self.run = Run(owner, payload["direction"], self.seconds, self.byte_limit)
        run = self.run
        run.timer = asyncio.get_running_loop().call_later(self.seconds, run.stop, "time-limit")
        return web.json_response({**run.result(), "block_bytes": BLOCK_BYTES, "streams": MAX_STREAMS})

    async def download(self, request):
        run = self.check_run(request, "download")
        amount = self.enter(run, BLOCK_BYTES)
        if not amount:
            return web.Response(status=204)
        response = web.StreamResponse(headers={"Content-Type": "application/octet-stream",
            "Content-Length": str(amount), "Content-Encoding": "identity",
            "Cache-Control": "no-store, no-transform", "X-Content-Type-Options": "nosniff"})
        try:
            await response.prepare(request)
            remaining = amount
            while remaining and self.check_live(run):
                block = self.payload[:min(remaining, CHUNK_BYTES)]
                await response.write(block)
                run.transferred += len(block)
                remaining -= len(block)
            await response.write_eof()
            return response
        except (ConnectionError, asyncio.CancelledError):
            raise
        finally:
            self.leave(run)

    async def upload(self, request):
        run = self.check_run(request, "upload")
        size = request.content_length
        if request.content_type != "application/octet-stream":
            raise SessionError("Expected binary test data.", 415)
        if type(size) is not int or not 0 < size <= BLOCK_BYTES:
            raise SessionError("Test blocks must declare a size of at most 1 MiB.", 413)
        # An upload must fit its reservation: a peer cannot overrun the global cap.
        if size > run.byte_limit - run.reserved:
            return web.Response(status=204)
        amount = self.enter(run, size)
        if not amount:
            return web.Response(status=204)
        received = 0
        try:
            async for block in request.content.iter_chunked(CHUNK_BYTES):
                if not self.check_live(run):
                    break
                received += len(block)
                if received > amount:
                    raise SessionError("Test block exceeded its declared size.", 400)
                run.transferred += len(block)
            if received != amount:
                raise SessionError("The test block was interrupted.", 400)
            return web.json_response({"bytes": received})
        finally:
            self.leave(run)

    async def finish(self, request):
        run = self.check_run(request)
        tasks = list(run.tasks)
        run.stop("stopped")
        await asyncio.gather(*tasks, return_exceptions=True)
        return web.json_response(run.result())

    async def close(self, app):
        if self.run:
            tasks = list(self.run.tasks)
            self.run.stop("shutdown")
            await asyncio.gather(*tasks, return_exceptions=True)

    def routes(self, app, preflight):
        app.router.add_post("/api/speed-test/start", self.start)
        app.router.add_get("/api/speed-test/{id}/download", self.download, allow_head=False)
        app.router.add_post("/api/speed-test/{id}/upload", self.upload)
        app.router.add_post("/api/speed-test/{id}/finish", self.finish)
        app.router.add_options("/api/speed-test/{tail:.*}", preflight)
        app.on_shutdown.append(self.close)
