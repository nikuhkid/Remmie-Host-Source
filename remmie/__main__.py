import argparse
import asyncio
import getpass
import json
import logging
import re
import ssl
import sys
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web

from .lan import lan_address, lan_tls
from .session import DesktopHost, Password
from .signaling import broker_app, connect_outbound, local_app, validate_ice_servers


def broker_url(value):
    url = urlsplit(value)
    local_http = url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost")
    if (
        (url.scheme != "https" and not local_http) or not url.hostname
        or url.query or url.fragment or url.username is not None
        or not re.fullmatch(r"/api/[0-9a-f]{32}/?", url.path)
    ):
        raise ValueError("Use https://your-endpoint/api/<32 lowercase hex characters>/ for signaling")
    return value.rstrip("/") + "/"


def viewer_origin(value):
    url = urlsplit(value)
    if (
        (url.scheme != "https" and not (url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost")))
        or not url.hostname or url.path or url.query or url.fragment or url.username is not None
    ):
        raise ValueError("Use a viewer origin such as https://your-name.github.io, without a path or trailing slash")
    return value


def read_host_key():
    value = getpass.getpass("Signaling host key: ")
    if len(value) < 16 or not value.isascii() or not value.isprintable() or value.strip() != value:
        raise ValueError("Use a printable ASCII signaling key of at least 16 characters")
    return value


def run_host(args):
    if sys.platform != "win32":
        raise ValueError("The desktop host needs an interactive Windows session")
    from .windows import WindowsCapture, WindowsInput, enable_physical_coordinates
    from .clipboard import WindowsClipboard
    from .files import FileService
    from .audio import WindowsLoopback

    enable_physical_coordinates()
    signal_url = broker_url(args.broker) if args.broker else None
    address = lan_address(args.lan) if args.lan else None
    password = Password(getpass.getpass("Set a Remmie password for this run: "))
    host = DesktopHost(password, lambda: WindowsCapture(args.monitor, args.width, args.height),
                       WindowsInput(), args.fps, allow_input=bool(signal_url or address),
                       clipboard=WindowsClipboard(), files=FileService() if not signal_url else None, audio_factory=WindowsLoopback)
    if signal_url:
        host_key = read_host_key()

        async def run():
            try:
                await connect_outbound(host, signal_url, host_key)
            finally:
                await host.close()

        asyncio.run(run())
    elif address:
        tls = lan_tls(address)
        authority = str(address) if args.port == 443 else f"{address}:{args.port}"
        web.run_app(local_app(host, lan_authority=authority), host=str(address), port=args.port,
                    ssl_context=tls, access_log=None)
    else:
        web.run_app(local_app(host), host="127.0.0.1", port=args.port, access_log=None)


def run_broker(args):
    if not re.fullmatch(r"[0-9a-f]{32}", args.room):
        raise ValueError("The room must be 32 lowercase hex characters")
    origin = viewer_origin(args.viewer_origin)
    host_key = read_host_key()
    config = json.loads(args.ice_file.read_text(encoding="utf-8")) if args.ice_file else {"iceServers": []}
    servers = validate_ice_servers(config["iceServers"])
    if bool(args.cert) != bool(args.key):
        raise ValueError("Pass both --cert and --key for TLS")
    tls = None
    if args.cert:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(args.cert, args.key)
    if args.bind not in ("127.0.0.1", "::1") and tls is None:
        raise ValueError("A signaling listener outside loopback needs a TLS certificate and key")
    web.run_app(broker_app(args.room, host_key, origin, servers),
                host=args.bind, port=args.port, ssl_context=tls, access_log=None)


def main():
    parser = argparse.ArgumentParser(description="Remmie private desktop prototype")
    commands = parser.add_subparsers(dest="command", required=True)
    host = commands.add_parser("host", help="Share the current Windows desktop")
    host.add_argument("--port", type=int, default=8765, help="Preview or LAN viewer port")
    host.add_argument("--monitor", type=int, default=1, help="One-based monitor number")
    host.add_argument("--width", type=int, default=1280, help="Maximum stream width")
    host.add_argument("--height", type=int, default=720, help="Maximum stream height")
    host.add_argument("--fps", type=int, default=20)
    host_mode = host.add_mutually_exclusive_group()
    host_mode.add_argument("--broker", help="Use outbound signaling instead of the loopback viewer")
    host_mode.add_argument("--lan", metavar="IPV4", help="Serve an HTTPS control viewer on this LAN address")
    broker = commands.add_parser("broker", help="Run a single-room signaling endpoint")
    broker.add_argument("--room", required=True)
    broker.add_argument("--viewer-origin", required=True)
    broker.add_argument("--ice-file", type=Path)
    broker.add_argument("--bind", default="127.0.0.1")
    broker.add_argument("--port", type=int, default=8766)
    broker.add_argument("--cert", type=Path)
    broker.add_argument("--key", type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("aioice").setLevel(logging.WARNING)
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535")
    if args.command == "host" and (
        args.monitor < 1 or not 2 <= args.width <= 3840 or not 2 <= args.height <= 2160
        or not 1 <= args.fps <= 60
    ):
        parser.error("Choose a positive monitor number, a size up to 3840x2160 and 1–60 fps")
    try:
        with suppress(KeyboardInterrupt):
            (run_host if args.command == "host" else run_broker)(args)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Remmie: {error}\n")


if __name__ == "__main__":
    main()
