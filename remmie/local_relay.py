"""Same-home HTTPS startup transports and a restricted, local TURN endpoint.

No relay URL or key is supplied by the user. Short-lived startup capabilities
are issued over trusted HTTPS using the existing password verifier. The legacy
/api/ice and /api/offer handlers are unchanged.
"""
import asyncio
import base64
import copy
import hashlib
import hmac
import secrets
import socket
import time
from collections import deque

from aiohttp import web

from .connection_relay import Relay, body, create_app
from .relay_agent import dispatch
from .session import SessionError

ROOM = 'remmie-local-connection-v1'
PREFIX = '/api/relay/' + ROOM


def free_port():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        return listener.getsockname()[1]


def multiplex_config(original, *, address, hostname, backend, turn_port, secret,
                     public_port=443, https_port=None, http_port=None):
    """Preserve Caddy's HTTP/TLS and certificate management behind L4.

    ALPN HTTP and ACME clients are passed through byte-for-byte. Other TLS
    clients are terminated using the same managed certificate and classified
    from the STUN header. This also covers TURN clients without ALPN.
    """
    result = copy.deepcopy(original)
    https_port, http_port = https_port or free_port(), http_port or free_port()
    servers = result['apps']['http']['servers']
    selected = None
    for server in servers.values():
        listen = server.get('listen', [])
        if f'{address}:443' in listen:
            selected = server
            server['listen'] = [f'127.0.0.1:{https_port}' if item == f'{address}:443' else item for item in listen]
            break
    if selected is None: raise ValueError('Public HTTPS listener was not found')
    selected['protocols'] = ['h1', 'h2']
    selected.setdefault('tls_connection_policies', [{}])
    for policy in result['apps'].get('tls', {}).get('automation', {}).get('policies', []):
        for issuer in policy.get('issuers', []):
            if issuer.get('module') == 'acme':
                issuer.setdefault('challenges', {}).setdefault('tls-alpn', {})['alternate_port'] = https_port
    plain = copy.deepcopy(selected)
    plain['listen'] = [f'127.0.0.1:{http_port}']
    plain.pop('tls_connection_policies', None)
    plain['automatic_https'] = {'disable': True}
    plain['protocols'] = ['h1', 'h2c']
    servers['remmie_plain'] = plain
    # The new port is internal only. Keep ACME's public TLS-ALPN port at 443.
    def proxy(port):
        return {'handler': 'proxy', 'upstreams': [{'dial': [f'127.0.0.1:{port}']}]}
    result['apps']['layer4'] = {'servers': {'remmie': {
        'listen': [f'{address}:{public_port}'],
        'matching_timeout': '5s',
        'routes': [
            {'match': [{'remmie_stun': {}}], 'handle': [proxy(turn_port)]},
            {'match': [{'tls': {'alpn': ['h2', 'http/1.1', 'acme-tls/1']}}],
             'handle': [proxy(https_port)]},
            {'match': [{'tls': {}}], 'handle': [
                {'handler': 'tls', 'handshake_timeout': '8s', 'connection_policies': [
                    {'match': {'sni': [hostname]}, 'alpn': ['stun.turn', 'webrtc', 'h2', 'http/1.1']}]},
                {'handler': 'subroute', 'routes': [
                    {'match': [{'remmie_stun': {}}], 'handle': [proxy(turn_port)]},
                    {'handle': [proxy(http_port)]},
                ]},
            ]},
        ],
    }}}
    result['apps']['remmie_turn'] = {'listen': f'127.0.0.1:{turn_port}',
                                    'relay_address': address, 'secret': secret}
    return result


class LocalAccess:
    def __init__(self, host, hostname):
        self.host, self.hostname = host, hostname
        self.secret = secrets.token_urlsafe(48)
        self.ready = False
        self.tokens = {}
        self.failures = deque(maxlen=16)
        self.checking = False

    def authorized(self, token):
        now = time.monotonic()
        self.tokens = {key: expiry for key, expiry in self.tokens.items() if expiry > now}
        return isinstance(token, str) and token in self.tokens

    async def authorize(self, request):
        if not self.ready: raise SessionError('Local relay is unavailable; use Existing connection.', 503)
        value = await body(request)
        now = time.monotonic()
        while self.failures and self.failures[0] < now - 60: self.failures.popleft()
        if self.checking or len(self.failures) >= 8: raise SessionError('Wait before trying again.', 429)
        self.checking = True
        try:
            valid = await asyncio.to_thread(self.host.password.matches, value.get('password'))
        finally: self.checking = False
        if not valid:
            self.failures.append(now)
            raise SessionError('Incorrect Remmie password.', 401)
        self.authorized(None)  # prune expired capabilities before adding one
        if len(self.tokens) >= 32: raise SessionError('Too many connection attempts.', 429)
        key = secrets.token_urlsafe(32)
        self.tokens[key] = now + 180
        return web.json_response({'key': key, 'expiresIn': 180})

    def ice(self, attempt, method):
        # Credentials are restricted further by the TURN permission handler:
        # they can only reach the local host, never arbitrary Internet peers.
        username = f'{int(time.time()) + 43200}:{attempt}'
        credential = base64.b64encode(hmac.new(self.secret.encode(), username.encode(), hashlib.sha1).digest()).decode()
        scheme = 'turn' if method == 'turn-tcp' else 'turns'
        return [{'urls': f'{scheme}:{self.hostname}:443?transport=tcp',
                 'username': username, 'credential': credential}]


def install_routes(app, host, hostname):
    access = LocalAccess(host, hostname)
    class LocalRelay(Relay):
        def create(self, value, method):
            if not access.ready: raise web.HTTPServiceUnavailable()
            self.last_host = time.monotonic()
            return super().create(value, method)

        def activate(self, job):
            if job.queued: return
            job.queued = True
            async def run():
                try:
                    value = await asyncio.wait_for(dispatch(host, vars(job)), self.timeout)
                    if job.operation == 'ice':
                        value = {**value, 'iceServers': access.ice(job.attempt, job.method),
                                 'iceTransportPolicy': 'relay', 'connectionMethod': job.method}
                    result = {'status': 200, 'body': value}
                except SessionError as error:
                    result = {'status': error.status, 'body': {'error': str(error)}}
                except (TimeoutError, OSError, ValueError):
                    result = {'status': 503, 'body': {'error': 'Connection method unavailable'}}
                if not job.future.done(): job.future.set_result(result)
            task = asyncio.create_task(run()); tasks.add(task)
            def completed(item):
                tasks.discard(item)
                if not item.cancelled(): item.exception()
            task.add_done_callback(completed)

    tasks = set()
    config = {'room': ROOM, 'host_key': secrets.token_urlsafe(48), 'viewer_key': secrets.token_urlsafe(48)}
    create_app(config, app=app, relay_factory=LocalRelay, viewer_authorize=access.authorized)
    app.router.add_post(PREFIX + '/authorize', access.authorize)
    async def close(_app):
        for task in list(tasks): task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        access.tokens.clear()
    app.on_cleanup.append(close)
    return access
