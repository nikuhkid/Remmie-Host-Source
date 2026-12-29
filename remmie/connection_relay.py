"""Standalone startup relay. No desktop access, credentials in logs, or generic proxy."""
import argparse
import asyncio
import hmac
import json
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path

from aiohttp import web, WSMsgType

from .connection_methods import METHODS, TOKEN, turn_servers

LIMIT = 65536
OPERATIONS = {'ice', 'offer', 'cancel'}


@dataclass
class Job:
    id: str
    method: str
    operation: str
    payload: dict
    attempt: str
    future: asyncio.Future
    created: float = field(default_factory=time.monotonic)
    queued: bool = False


class Relay:
    def __init__(self, config, *, timeout=30):
        self.config, self.timeout = config, timeout
        self.jobs = {}
        self.queue = asyncio.Queue(maxsize=64)
        self.last_host = 0
        for key in ('host_key', 'viewer_key'):
            if not isinstance(config.get(key), str) or len(config[key]) < 32:
                raise ValueError('Independent host/viewer keys of at least 32 characters are required')
        if hmac.compare_digest(config['host_key'], config['viewer_key']):
            raise ValueError('Host and viewer keys must differ')
        if not TOKEN.fullmatch(config.get('room', '')): raise ValueError('Invalid relay room')

    def prune(self):
        for key, job in list(self.jobs.items()):
            if time.monotonic() - job.created > self.timeout + 5:
                if not job.future.done(): job.future.set_result({'status': 504, 'body': {'error': 'Relay request expired'}})
                self.jobs.pop(key)

    def create(self, body, method):
        self.prune()
        operation, payload, attempt = body.get('operation'), body.get('payload', {}), body.get('attempt')
        if operation not in OPERATIONS or not isinstance(payload, dict): raise web.HTTPBadRequest()
        if not isinstance(attempt, str) or not TOKEN.fullmatch(attempt): raise web.HTTPBadRequest()
        if len(self.jobs) >= 64: raise web.HTTPTooManyRequests()
        if time.monotonic() - self.last_host > 30: raise web.HTTPServiceUnavailable(reason='Host relay agent is offline')
        job = Job(secrets.token_urlsafe(24), method, operation, payload, attempt,
                  asyncio.get_running_loop().create_future())
        self.jobs[job.id] = job
        return job

    def activate(self, job):
        if not job.queued:
            try: self.queue.put_nowait(job.id)
            except asyncio.QueueFull: raise web.HTTPTooManyRequests()
            job.queued = True

    async def result(self, job, wait):
        self.activate(job)
        if job.future.done(): return job.future.result()
        if wait:
            try: return await asyncio.wait_for(asyncio.shield(job.future), wait)
            except TimeoutError: pass
        if time.monotonic() - job.created > self.timeout:
            raise web.HTTPGatewayTimeout(reason='Host did not answer')
        return None


async def body(request):
    try: value = json.loads(await request.text())
    except (ValueError, UnicodeError, RecursionError): raise web.HTTPBadRequest()
    if not isinstance(value, dict): raise web.HTTPBadRequest()
    return value


def create_app(config, *, timeout=30, app=None, relay_factory=Relay, viewer_authorize=None):
    relay = relay_factory(config, timeout=timeout)
    origins = set(config.get('viewer_origins', []))

    @web.middleware
    async def cors(request, handler):
        origin = request.headers.get('Origin')
        if origin and origin not in origins: raise web.HTTPForbidden()
        try: response = await handler(request)
        except web.HTTPException as error:
            response = web.json_response({'error': error.reason}, status=error.status)
        if origin and not response.prepared:
            response.headers['Access-Control-Allow-Origin'] = origin
            response.headers['Vary'] = 'Origin'
        if not response.prepared: response.headers['Cache-Control'] = 'no-store'
        return response

    app = app if app is not None else web.Application(client_max_size=LIMIT, middlewares=[cors])
    app['relay'] = relay
    prefix = '/api/relay/' + config['room']

    def authorize(value, role):
        if role == 'viewer' and viewer_authorize is not None:
            if not viewer_authorize(value): raise web.HTTPUnauthorized()
            return
        supplied = value if isinstance(value, str) else ''
        if not hmac.compare_digest(supplied.encode(), config[role + '_key'].encode()):
            raise web.HTTPUnauthorized()

    def job_for(value):
        relay.prune()
        job = relay.jobs.get(value.get('id'))
        if job is None: raise web.HTTPNotFound()
        return job

    async def request_job(request):
        value = await body(request); authorize(value.get('key'), 'viewer')
        method = value.get('method')
        if method not in METHODS - {'direct', 'websocket'}: raise web.HTTPBadRequest()
        job = relay.create(value, method)
        if method in ('turn-tls', 'turn-tcp'):
            result = await relay.result(job, timeout)
            if result is None: raise web.HTTPGatewayTimeout()
            return web.json_response(result)
        return web.json_response({'id': job.id}, status=202)

    async def poll(request):
        value = await body(request); authorize(value.get('key'), 'viewer'); job = job_for(value)
        wait = 15 if job.method == 'https-long-poll' else 0
        if job.method not in ('https-poll', 'https-long-poll'): raise web.HTTPBadRequest()
        result = await relay.result(job, wait)
        return web.json_response(result) if result is not None else web.json_response({'pending': True}, status=202)

    async def events(request):
        value = await body(request); authorize(value.get('key'), 'viewer'); job = job_for(value)
        if job.method != 'https-sse': raise web.HTTPBadRequest()
        headers = {'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no', 'Content-Type': 'text/event-stream'}
        if request.headers.get('Origin'):
            headers.update({'Access-Control-Allow-Origin': request.headers['Origin'], 'Vary': 'Origin'})
        stream = web.StreamResponse(headers=headers); await stream.prepare(request)
        while True:
            try: result = await relay.result(job, min(timeout, 5))
            except web.HTTPException as error: result = {'status': error.status, 'body': {'error': error.reason}}
            if result is not None:
                await stream.write(('event: result\ndata: ' + json.dumps(result) + '\n\n').encode()); break
            await stream.write(b': keepalive\n\n')
        return stream

    async def websocket(request):
        socket = web.WebSocketResponse(max_msg_size=LIMIT, heartbeat=15)
        await socket.prepare(request)
        try:
            message = await socket.receive(timeout=8)
            if message.type != WSMsgType.TEXT: return socket
            value = message.json()
            if not isinstance(value, dict): raise web.HTTPBadRequest()
            authorize(value.get('key'), 'viewer')
            job = relay.create(value, 'websocket')
            result = await relay.result(job, timeout)
            await socket.send_json(result or {'status': 504, 'body': {'error': 'Host did not answer'}})
        except (web.HTTPException, ValueError, TimeoutError):
            await socket.send_json({'status': 401, 'body': {'error': 'Relay exchange refused'}})
        finally: await socket.close()
        return socket

    def host_auth(request):
        authorize(request.headers.get('Authorization', '').removeprefix('Bearer '), 'host')

    async def host_pull(request):
        host_auth(request); relay.last_host = time.monotonic(); relay.prune()
        try:
            while True:
                key = await asyncio.wait_for(relay.queue.get(), 10)
                job = relay.jobs.get(key)
                if job is not None and not job.future.done(): break
        except TimeoutError: return web.json_response({'pending': True}, status=202)
        return web.json_response(dict(id=job.id, method=job.method, operation=job.operation,
                                      payload=job.payload, attempt=job.attempt))

    async def host_reply(request):
        host_auth(request); value = await body(request); job = job_for(value)
        status, result = value.get('status'), value.get('body')
        if type(status) is not int or status not in (200, 400, 401, 403, 409, 429, 500, 502, 503, 504) or not isinstance(result, dict):
            raise web.HTTPBadRequest()
        if job.operation == 'ice' and status == 200:
            kind = 'tcp' if job.method == 'turn-tcp' else 'tls'
            servers = turn_servers(config.get('ice_servers', []), kind)
            if not servers:
                status, result = 503, {'error': 'Required TURN/' + kind.upper() + ' endpoint is not configured'}
            else: result = {**result, 'iceServers': servers, 'iceTransportPolicy': 'relay', 'connectionMethod': job.method}
        if not job.future.done(): job.future.set_result({'status': status, 'body': result})
        return web.json_response({'ok': True})

    async def close(app):
        for job in relay.jobs.values():
            if not job.future.done(): job.future.cancel()
    app.on_cleanup.append(close)
    app.router.add_post(prefix + '/requests', request_job)
    app.router.add_post(prefix + '/poll', poll)
    app.router.add_post(prefix + '/events', events)
    app.router.add_get(prefix + '/ws', websocket)
    if viewer_authorize is None:
        app.router.add_get(prefix + '/host/pull', host_pull)
        app.router.add_post(prefix + '/host/reply', host_reply)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--bind', default='127.0.0.1'); parser.add_argument('--port', type=int, default=8080)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding='utf-8'))
    # TLS belongs on the public reverse proxy. Access logs would expose routing metadata.
    web.run_app(create_app(config), host=args.bind, port=args.port, access_log=None, print=None)


if __name__ == '__main__': main()
