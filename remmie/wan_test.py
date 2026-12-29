import argparse
import asyncio
import getpass
import json
import logging
import re
import secrets
import subprocess
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from aiohttp import web

from .__main__ import viewer_origin
from .session import DesktopHost, Password
from .signaling import broker_app, connect_outbound, validate_ice_servers


STUN = [{"urls": "stun:stun.cloudflare.com:3478"}]
TUNNEL_URL = re.compile(rb"https://[a-z0-9-]+\.trycloudflare\.com\b")


async def tunnel_address(process):
    try:
        async with asyncio.timeout(45):
            async for line in process.stdout:
                match = TUNNEL_URL.search(line)
                if match:
                    return match.group().decode("ascii")
    except TimeoutError:
        raise RuntimeError("Cloudflare did not assign a test URL within 45 seconds") from None
    raise RuntimeError("Cloudflare exited before assigning a test URL")


async def drain_output(stream):
    async for _ in stream:
        pass


@asynccontextmanager
async def temporary_broker(executable, origin, room, host_key, ice_servers=STUN):
    runner = web.AppRunner(broker_app(room, host_key, origin, ice_servers), access_log=None)
    await runner.setup()
    process = None
    drain = None
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        port = runner.addresses[0][1]
        process = await asyncio.create_subprocess_exec(
            str(executable), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        address = await tunnel_address(process)
        drain = asyncio.create_task(drain_output(process.stdout))
        yield f"{address}/api/{room}/"
    finally:
        if process and process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            await process.wait()
        if drain:
            await drain
        await runner.cleanup()


async def run(executable, viewer, origin, host, ice_servers):
    room = secrets.token_hex(16)
    host_key = secrets.token_urlsafe(24)
    async with temporary_broker(executable, origin, room, host_key, ice_servers) as signal:
        phone_url = viewer.rstrip("/") + "/?" + urlencode({"signal": signal})
        print(f"Open on your phone after the host is online:\n{phone_url}\n", flush=True)
        print("Press Ctrl+C here to stop the host, broker, and tunnel.", flush=True)
        try:
            await connect_outbound(host, signal, host_key)
        finally:
            await host.close()


def main():
    parser = argparse.ArgumentParser(description="Run one Remmie test via a temporary Cloudflare Quick Tunnel")
    parser.add_argument("viewer", help="Deployed GitHub Pages viewer URL")
    parser.add_argument("--tunnel", required=True, type=Path, help="Path to portable cloudflared.exe")
    parser.add_argument("--ice-file", type=Path, help="Local JSON with STUN/TURN configuration")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("aioice").setLevel(logging.WARNING)
    try:
        page = urlsplit(args.viewer)
        if page.scheme != "https" or page.query or page.fragment:
            raise ValueError("Use the HTTPS viewer URL without a query string or fragment")
        origin = viewer_origin(f"{page.scheme}://{page.netloc}")
        executable = args.tunnel.resolve(strict=True)
        ice_servers = STUN
        if args.ice_file:
            config = json.loads(args.ice_file.read_text(encoding="utf-8"))
            ice_servers = validate_ice_servers(config.get("iceServers") if isinstance(config, dict) else None)

        from .windows import WindowsCapture, WindowsInput, enable_physical_coordinates
        from .clipboard import WindowsClipboard

        enable_physical_coordinates()
        password = Password(getpass.getpass("Set a Remmie password for this test: "))
        host = DesktopHost(password, lambda: WindowsCapture(1, 1280, 720), WindowsInput(),
                           clipboard=WindowsClipboard())
        with suppress(KeyboardInterrupt):
            asyncio.run(run(executable, args.viewer, origin, host, ice_servers))
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Remmie: {error}\n")


if __name__ == "__main__":
    main()
