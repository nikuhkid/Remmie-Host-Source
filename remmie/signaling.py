import asyncio
import hmac
import html
import json
import logging
import secrets
from pathlib import Path

from aiohttp import ClientError, ClientSession, ClientTimeout, WSMsgType, web

from .session import SIGNAL_TIMEOUT, SessionError, description


LOG = logging.getLogger(__name__)
VIEWER_DIR = Path(__file__).resolve().parent.parent / "viewer"
BROKER_TIMEOUT = SIGNAL_TIMEOUT + 8


def validate_ice_servers(value):
    if not isinstance(value, list) or len(value) > 8:
        raise ValueError("iceServers must be a list of at most eight entries")
    for server in value:
        if not isinstance(server, dict) or set(server) - {"urls", "username", "credential"}:
            raise ValueError("Each ICE server accepts urls, username and credential")
        urls = server.get("urls")
        if isinstance(urls, str):
            urls = [urls]
        if not isinstance(urls, list) or not urls or not all(
            isinstance(url, str) and url.startswith(("stun:", "turn:", "turns:")) for url in urls
        ):
            raise ValueError("ICE server urls must contain STUN or TURN addresses")
        if any(key in server and not isinstance(server[key], str) for key in ("username", "credential")):
            raise ValueError("ICE server credentials must be strings")
    return value


async def read_json(request):
    if request.content_type != "application/json":
        raise SessionError("Expected application/json", 415)
    try:
        return await request.json()
    except (ValueError, RecursionError):
        raise SessionError("Invalid JSON", 400) from None


@web.middleware
async def errors(request, handler):
    try:
        return await handler(request)
    except SessionError as error:
        return web.json_response({"error": str(error)}, status=error.status)
    except web.HTTPException as error:
        return web.json_response({"error": error.reason}, status=error.status)


def add_viewer_routes(app,default_server=None):
    for name, route in (("index.html", "/"), ("app.js", "/app.js"), ("style.css", "/style.css")):
        async def asset(request, filename=name):
            if filename=='index.html' and default_server:
                origin=default_server(request)
                if origin:
                    text=(VIEWER_DIR/filename).read_text('utf-8')
                    text=text.replace('</head>',f'<meta name="remmie-host-endpoint" content="{html.escape(origin,quote=True)}">\n</head>',1)
                    return web.Response(text=text,content_type='text/html',headers={'Cache-Control':'no-store'})
            return web.FileResponse(VIEWER_DIR / filename, headers={"Cache-Control": "no-store"})
        app.router.add_get(route, asset)


def local_app(host, *, lan_authority=None, public_origin=None, viewer_origin=None,tailnet_origin=None,tailnet_ip_origin=None,local_origin=None):
    def connection_path(request):
        path=request.headers.get('X-Remmie-Access',getattr(host,'default_network_mode','public'))
        if path not in getattr(host,'network_modes',frozenset(('public',))):
            raise SessionError('This connection path is unavailable',503)
        return path
    @web.middleware
    async def same_origin(request, handler):
        if lan_authority:
            allowed = request.scheme == "https" and request.host == lan_authority
        else:
            allowed = request.host.split(":", 1)[0] in ("127.0.0.1", "localhost")
        if not allowed:
            return web.json_response({"error": "Host is not allowed."}, status=403)
        origin = request.headers.get("Origin")
        origins = {f"{request.scheme}://{request.host}", public_origin, viewer_origin,tailnet_origin,tailnet_ip_origin,local_origin}
        if origin and origin not in origins:
            return web.json_response({"error": "Viewer origin is not allowed."}, status=403)
        response = await handler(request)
        if origin and not response.prepared:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
        return response

    async def preflight(request):
        headers={
            "Access-Control-Allow-Methods": "GET, POST, PUT",
            "Access-Control-Allow-Headers": "Content-Type, Authorization",
        }
        if (local_origin or tailnet_origin) and request.headers.get('Access-Control-Request-Private-Network')=='true':
            headers['Access-Control-Allow-Private-Network']='true'
        return web.Response(status=204, headers=headers)

    async def health(request):
        return web.json_response({
            "service": "Remmie", "signaling": "ready", "instance": getattr(host, "instance_id", None),
        })

    async def ice(request):
        from aiortc import RTCRtpSender
        codecs = sorted({c.mimeType.split("/")[1] for c in RTCRtpSender.getCapabilities("video").codecs
                         if c.mimeType.lower() != "video/rtx"})
        path=connection_path(request)
        from .video_codecs import video_probe_limits
        from .profiles import profile_capabilities
        return web.json_response({"iceServers": host.ice_servers if path=='public' else [], "videoCodecs": codecs,
                                  "videoEncoders": host.codec_backends, "audio": host.audio_factory is not None,
                                  "videoProbeLimits":video_probe_limits(host),**profile_capabilities(host)})

    async def offer(request):
        if lan_authority and request.remote == lan_authority.split(":", 1)[0]:
            raise SessionError("Open the LAN viewer on another device.", 403)
        LOG.info("Viewer offer received")
        path=connection_path(request)
        payload=await read_json(request)
        answer = await host.accept_offer(payload,network_mode=path) if path!='public' else await host.accept_offer(payload)
        LOG.info("WebRTC answer ready")
        return web.json_response(answer)

    async def close_host(app):
        await host.close()

    async def cancel_connection(request):
        value = await read_json(request)
        if not isinstance(value, dict): raise SessionError('Invalid cancellation', 400)
        return web.json_response(await host.cancel_connection_attempt(value.get('attempt'), value.get('cancelKey')))

    app = web.Application(client_max_size=65536, middlewares=[same_origin, errors])
    app.on_shutdown.append(close_host)
    async def cors_headers(request, response):
        origin = request.headers.get("Origin")
        if origin and origin in {f"{request.scheme}://{request.host}", public_origin, viewer_origin,tailnet_origin,tailnet_ip_origin,local_origin}:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
        response.headers["Cache-Control"] = "no-store"
        if request.path.startswith("/api/speed-test/") and origin:
            response.headers["Timing-Allow-Origin"] = origin
    app.on_response_prepare.append(cors_headers)
    from .speedtest import SpeedTestService
    host.speed_test = SpeedTestService(host)
    host.speed_test.routes(app, preflight)
    def hosted_origin(request):
        path=connection_path(request)
        if path=='tailscale':return tailnet_ip_origin if request.headers.get('X-Remmie-Endpoint')=='ip' else tailnet_origin
        return local_origin if path=='local' else public_origin
    add_viewer_routes(app,hosted_origin)
    app.router.add_get("/api/ice", ice)
    app.router.add_get("/api/health", health)
    app.router.add_post("/api/offer", offer)
    app.router.add_options("/api/offer", preflight)
    app.router.add_post('/api/connection-cancel', cancel_connection)
    app.router.add_options('/api/connection-cancel', preflight)
    if host.files is not None:
        host.files.routes(app, host, read_json)
        app.router.add_options("/api/files/{tail:.*}", preflight)
    return app


class SignalBroker:
    def __init__(self, host_key):
        self.host_key = host_key.encode("utf-8")
        self.socket = None
        self.pending = None

    async def exchange(self, offer):
        socket = self.socket
        if socket is None or not socket.prepared or socket.closed:
            raise SessionError("The host is offline.", 503)
        if self.pending is not None:
            raise SessionError("A connection attempt is already in progress.", 409)
        request_id = secrets.token_hex(16)
        reply = asyncio.get_running_loop().create_future()
        self.pending = (request_id, reply)
        try:
            await socket.send_json({"type": "offer", "id": request_id, "description": offer})
            response = await asyncio.wait_for(reply, BROKER_TIMEOUT)
            if response.get("type") == "error":
                status = response.get("status")
                if status not in (400, 409, 429, 502, 503):
                    status = 502
                raise SessionError(str(response.get("error", "The host refused the connection.")), status)
            return description(response.get("description"), "answer")
        except TimeoutError:
            raise SessionError("The host did not answer in time.", 504) from None
        except (OSError, ClientError):
            raise SessionError("The host lost its connection to signaling.", 503) from None
        finally:
            self.pending = None

    async def accept_host(self, request):
        authorization = request.headers.get("Authorization", "")
        if not hmac.compare_digest(authorization.encode("utf-8"), b"Bearer " + self.host_key):
            raise web.HTTPUnauthorized()
        if self.socket is not None:
            raise SessionError("A host is already registered.", 409)
        socket = web.WebSocketResponse(heartbeat=25, max_msg_size=65536)
        self.socket = socket
        try:
            await socket.prepare(request)
            async for message in socket:
                if message.type != WSMsgType.TEXT or self.pending is None:
                    continue
                try:
                    response = message.json()
                except (ValueError, RecursionError):
                    continue
                request_id, reply = self.pending
                if isinstance(response, dict) and response.get("id") == request_id and not reply.done():
                    reply.set_result(response)
        finally:
            self.socket = None
            if self.pending and not self.pending[1].done():
                self.pending[1].set_result({"type": "error", "status": 503, "error": "The host went offline."})
        return socket


def broker_app(room, host_key, viewer_origin, ice_servers):
    broker = SignalBroker(host_key)
    route = f"/api/{room}"

    @web.middleware
    async def cors(request, handler):
        origin = request.headers.get("Origin")
        if origin is not None and origin != viewer_origin:
            return web.json_response({"error": "Viewer origin is not allowed."}, status=403)
        response = await handler(request)
        if origin:
            response.headers["Access-Control-Allow-Origin"] = viewer_origin
            response.headers["Vary"] = "Origin"
        if not response.prepared:
            response.headers["Cache-Control"] = "no-store"
        return response

    async def preflight(request):
        return web.Response(status=204, headers={
            "Access-Control-Allow-Methods": "GET, POST",
            "Access-Control-Allow-Headers": "Content-Type",
        })

    async def ice(request):
        return web.json_response({"iceServers": ice_servers})

    async def offer(request):
        payload = description(await read_json(request), "offer")
        return web.json_response(await broker.exchange(payload))

    async def close_socket(app):
        if broker.socket is not None:
            await broker.socket.close()

    app = web.Application(client_max_size=65536, middlewares=[cors, errors])
    app.on_shutdown.append(close_socket)
    app.router.add_get(f"{route}/ice", ice)
    app.router.add_post(f"{route}/offer", offer)
    app.router.add_options(f"{route}/offer", preflight)
    app.router.add_get(f"{route}/host", broker.accept_host)
    return app


async def connect_outbound(host, base_url, host_key):
    timeout = ClientTimeout(total=10)
    async with ClientSession(timeout=timeout) as client:
        while True:
            try:
                async with client.get(base_url + "ice", allow_redirects=False) as response:
                    if response.status != 200:
                        raise SessionError("Could not retrieve ICE configuration", response.status)
                    config = await response.json()
                    host.ice_servers = validate_ice_servers(config["iceServers"])
                async with client.ws_connect(base_url + "host", heartbeat=25, headers={
                    "Authorization": f"Bearer {host_key}",
                }, max_msg_size=65536) as socket:
                    LOG.info("The host is online through the signaling endpoint")
                    async for message in socket:
                        if message.type != WSMsgType.TEXT:
                            continue
                        payload = message.json()
                        if not isinstance(payload, dict) or payload.get("type") != "offer":
                            continue
                        request_id = payload.get("id")
                        if not isinstance(request_id, str):
                            continue
                        try:
                            answer = await host.accept_offer(payload.get("description"))
                            reply = {"type": "answer", "id": request_id, "description": answer}
                        except SessionError as error:
                            reply = {"type": "error", "id": request_id, "status": error.status, "error": str(error)}
                        await socket.send_json(reply)
            except (ClientError, OSError, TimeoutError, SessionError, ValueError, KeyError, TypeError):
                LOG.warning("Signaling is unavailable. Check the URL and host key.")
            await asyncio.sleep(3)
