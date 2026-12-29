import asyncio
import io
import unittest
from types import SimpleNamespace

from aiohttp import ClientTimeout
from aiohttp.test_utils import TestClient, TestServer

from remmie.signaling import local_app
from remmie.speedtest import SpeedTestService, MAX_BYTES, MAX_SECONDS, BLOCK_BYTES


class SpeedTestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        async def close():
            pass
        self.owner = SimpleNamespace(authenticated=True, close_task=None, speed_token="fixture-speed-only",
                                     file_tasks=set(), control_task=None, handover_from=None)
        self.host = SimpleNamespace(active=self.owner, candidate=None, desktop_locked=lambda: False,
                                    files=None, close=close)
        self.app = local_app(self.host, viewer_origin="https://viewer.invalid")
        self.service = self.host.speed_test
        self.service.seconds = 2
        self.service.byte_limit = 2 * BLOCK_BYTES + 123
        self.client = TestClient(TestServer(self.app), timeout=ClientTimeout(total=3))
        await self.client.start_server()
        self.headers = {"Authorization": "Bearer fixture-speed-only"}

    async def asyncTearDown(self):
        await self.client.close()

    async def start(self, direction="download", **fields):
        response = await self.client.post("/api/speed-test/start", headers=self.headers,
                                          json={"direction": direction, **fields})
        return response, await response.json()

    async def finish(self, ticket):
        response = await self.client.post(f"/api/speed-test/{ticket['id']}/finish", headers=self.headers)
        self.assertEqual(response.status, 200)
        return await response.json()

    async def wait_for(self, predicate):
        async with asyncio.timeout(2):
            while not predicate():
                await asyncio.sleep(.005)

    async def test_hard_defaults_and_no_client_override(self):
        service = SpeedTestService(self.host)
        self.assertEqual((service.seconds, service.byte_limit), (10, 256 * 1024**2))
        for kwargs in ({"seconds": MAX_SECONDS + 1}, {"byte_limit": MAX_BYTES + 1}, {"seconds": 0}):
            with self.assertRaises(ValueError):
                SpeedTestService(self.host, **kwargs)
        response, _ = await self.start(seconds=100)
        self.assertEqual(response.status, 400)
        self.assertIsNone(self.service.run)

    async def test_authentication_and_origin_checks_precede_transfer(self):
        response = await self.client.post("/api/speed-test/start", json={"direction": "download"})
        self.assertEqual(response.status, 401)
        response = await self.client.post("/api/speed-test/start", headers={**self.headers, "Origin": "https://other.invalid"},
                                          json={"direction": "download"})
        self.assertEqual(response.status, 403)
        self.host.desktop_locked = lambda: True
        response, _ = await self.start()
        self.assertEqual(response.status, 403)
        self.assertIsNone(self.service.run)

    async def test_parallel_downloads_share_one_byte_cap(self):
        _, ticket = await self.start()
        async def download():
            response = await self.client.get(f"/api/speed-test/{ticket['id']}/download", headers=self.headers)
            self.assertIn(response.status, (200, 204))
            if response.status == 200:
                self.assertEqual(response.headers["Content-Encoding"], "identity")
            return len(await response.read())
        sizes = await asyncio.gather(*(download() for _ in range(4)))
        self.assertEqual(sum(sizes), self.service.byte_limit)
        result = await self.finish(ticket)
        self.assertEqual(result["bytes"], self.service.byte_limit)
        self.assertEqual(result["reserved_bytes"], self.service.byte_limit)
        self.assertEqual(result["active_requests"], 0)
        self.assertEqual(result["reason"], "byte-limit")

    async def test_parallel_uploads_count_host_received_bytes_and_cap(self):
        self.service.byte_limit = 4 * 65536
        _, ticket = await self.start("upload")
        async def upload():
            response = await self.client.post(f"/api/speed-test/{ticket['id']}/upload", headers={**self.headers,
                "Content-Type": "application/octet-stream"}, data=b"x" * 65536)
            self.assertEqual(response.status, 200)
            self.assertEqual((await response.json())["bytes"], 65536)
        await asyncio.gather(*(upload() for _ in range(4)))
        extra = await self.client.post(f"/api/speed-test/{ticket['id']}/upload", headers={**self.headers,
            "Content-Type": "application/octet-stream"}, data=b"x")
        self.assertEqual(extra.status, 204)
        result = await self.finish(ticket)
        self.assertEqual(result["bytes"], 4 * 65536)
        self.assertEqual(result["reason"], "byte-limit")

    async def test_wrong_direction_stale_ids_and_revoked_owner(self):
        _, ticket = await self.start()
        response = await self.client.post(f"/api/speed-test/{ticket['id']}/upload", headers=self.headers, data=b"x")
        self.assertEqual(response.status, 409)
        response = await self.client.get("/api/speed-test/stale/download", headers=self.headers)
        self.assertEqual(response.status, 404)
        self.owner.speed_token = None
        response = await self.client.get(f"/api/speed-test/{ticket['id']}/download", headers=self.headers)
        self.assertEqual(response.status, 401)

    async def test_busy_and_racing_starts_do_not_create_two_runs(self):
        replies = await asyncio.gather(self.start(), self.start())
        self.assertEqual(sorted(response.status for response, _ in replies), [200, 409])
        ticket = next(data for response, data in replies if response.status == 200)
        self.assertEqual(ticket["id"], self.service.run.identifier)
        await self.finish(ticket)
        self.owner.file_tasks.add(object())
        response, _ = await self.start()
        self.assertEqual(response.status, 409)

    async def test_upload_size_and_content_type_are_bounded(self):
        _, ticket = await self.start("upload")
        url = f"/api/speed-test/{ticket['id']}/upload"
        response = await self.client.post(url, headers=self.headers, data="text")
        self.assertEqual(response.status, 415)
        response = await self.client.post(url, headers={**self.headers, "Content-Type": "application/octet-stream"},
                                          data=io.BytesIO(b"x" * (BLOCK_BYTES + 1)))
        self.assertEqual(response.status, 413)
        self.assertEqual(self.service.run.reserved, 0)

    async def test_streaming_responses_preserve_cross_origin_headers(self):
        headers = {**self.headers, "Origin": "https://viewer.invalid"}
        preflight = await self.client.options("/api/speed-test/start", headers={"Origin": "https://viewer.invalid",
            "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"})
        self.assertEqual(preflight.status, 204)
        self.assertEqual(preflight.headers["Access-Control-Allow-Origin"], "https://viewer.invalid")
        _, ticket = await self.start()
        response = await self.client.get(f"/api/speed-test/{ticket['id']}/download", headers=headers)
        self.assertEqual(response.headers["Access-Control-Allow-Origin"], "https://viewer.invalid")
        self.assertEqual(response.headers["Timing-Allow-Origin"], "https://viewer.invalid")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        await response.read()

    async def slow_upload(self):
        self.service.byte_limit = MAX_BYTES
        _, ticket = await self.start("upload")
        gate = asyncio.Event()
        async def body():
            yield b"x" * 65536
            await gate.wait()
            yield b"x" * (BLOCK_BYTES - 65536)
        task = asyncio.create_task(self.client.post(f"/api/speed-test/{ticket['id']}/upload", headers={**self.headers,
            "Content-Type": "application/octet-stream", "Content-Length": str(BLOCK_BYTES)}, data=body()))
        await self.wait_for(lambda: bool(self.service.run.tasks) and self.service.run.transferred > 0)
        return ticket, task, gate

    async def test_watchdog_stops_a_stalled_upload(self):
        self.service.seconds = .15
        ticket, task, gate = await self.slow_upload()
        await self.wait_for(lambda: self.service.run.ended is not None and not self.service.run.tasks)
        self.assertEqual(self.service.run.reason, "time-limit")
        self.assertLessEqual(self.service.run.result()["elapsed_seconds"], .15)
        task.cancel(); gate.set()
        await asyncio.gather(task, return_exceptions=True)
        result = await self.finish(ticket)
        self.assertEqual(result["bytes"], 65536)

    async def test_cancel_and_session_shutdown_release_active_requests(self):
        ticket, task, gate = await self.slow_upload()
        result = await self.finish(ticket)
        self.assertEqual(result["active_requests"], 0)
        task.cancel(); gate.set(); await asyncio.gather(task, return_exceptions=True)
        ticket, task, gate = await self.slow_upload()
        self.owner.speed_token = None
        tasks = self.service.cancel_owner(self.owner)
        await asyncio.gather(*tasks, return_exceptions=True)
        self.assertFalse(self.service.run.tasks)
        self.assertEqual(self.service.run.reason, "session-ended")
        task.cancel(); gate.set(); await asyncio.gather(task, return_exceptions=True)

    async def test_fifth_parallel_request_is_rejected(self):
        self.service.byte_limit = MAX_BYTES
        _, ticket = await self.start("upload")
        gate = asyncio.Event()
        async def body():
            yield b"x"
            await gate.wait()
            yield b"x" * (BLOCK_BYTES - 1)
        tasks = [asyncio.create_task(self.client.post(f"/api/speed-test/{ticket['id']}/upload", headers={**self.headers,
            "Content-Type": "application/octet-stream", "Content-Length": str(BLOCK_BYTES)}, data=body())) for _ in range(4)]
        try:
            await self.wait_for(lambda: len(self.service.run.tasks) == 4)
            response = await self.client.post(f"/api/speed-test/{ticket['id']}/upload", headers={**self.headers,
                "Content-Type": "application/octet-stream"}, data=b"x")
            self.assertEqual(response.status, 429)
            result = await self.finish(ticket)
            self.assertEqual(result["active_requests"], 0)
        finally:
            for task in tasks: task.cancel()
            gate.set()
            await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    unittest.main()
