"""Optional outbound host mailbox agent; only runs while Remmie is sharing."""
import asyncio
import json
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import ClientSession, ClientTimeout, ClientError

from .connection_methods import METHODS, TOKEN
from .session import SessionError


def load_config(path):
    if not Path(path).exists(): return None
    value = json.loads(Path(path).read_text(encoding='utf-8'))
    if value.get('enabled') is not True: return None
    url = urlsplit(value.get('url', ''))
    development = value.get('development') is True and url.hostname in ('127.0.0.1', 'localhost')
    if ((url.scheme != 'https' and not (development and url.scheme == 'http'))
            or not url.hostname or url.username or url.password or url.query or url.fragment
            or not url.path.startswith('/api/relay/') or not TOKEN.fullmatch(url.path.rstrip('/').split('/')[-1])):
        raise ValueError('Relay requires a trusted HTTPS room URL')
    if not isinstance(value.get('host_key'), str) or len(value['host_key']) < 32:
        raise ValueError('Relay host key is missing')
    return value


async def dispatch(host, job):
    method, attempt = job.get('method'), job.get('attempt')
    operation, payload = job.get('operation'), job.get('payload')
    if method not in METHODS - {'direct'} or not isinstance(attempt, str) or not TOKEN.fullmatch(attempt) or not isinstance(payload, dict):
        raise SessionError('Invalid relay operation', 400)
    if operation == 'ice':
        host.connection_attempts.record(attempt, method, 'setup')
        from aiortc import RTCRtpSender
        from .video_codecs import video_probe_limits
        from .profiles import profile_capabilities
        return {'videoCodecs': sorted({c.mimeType.split('/')[1] for c in RTCRtpSender.getCapabilities('video').codecs
                                     if c.mimeType.lower() != 'video/rtx'}),
                'videoEncoders': host.codec_backends, 'audio': host.audio_factory is not None,
                'videoProbeLimits':video_probe_limits(host),**profile_capabilities(host)}
    if operation == 'offer':
        result = await host.accept_offer(payload, network_mode='relay', connection_method=method, attempt_id=attempt)
        host.connection_attempts.record(attempt, method, 'setup')
        return result
    if operation == 'cancel':
        return await host.cancel_connection_attempt(attempt, payload.get('cancelKey'))
    raise SessionError('Unsupported relay operation', 400)


async def run_agent(host, config):
    base = config['url'].rstrip('/') + '/'
    headers = {'Authorization': 'Bearer ' + config['host_key']}
    tasks = set()
    async with ClientSession(timeout=ClientTimeout(total=15), headers=headers) as client:
        async def handle(job):
            try:
                result = await asyncio.wait_for(dispatch(host, job), 25)
                reply = dict(id=job['id'], status=200, body=result)
            except SessionError as error:
                reply = dict(id=job['id'], status=error.status, body={'error': str(error)})
            except (TimeoutError, OSError, ValueError):
                reply = dict(id=job['id'], status=503, body={'error': 'Host could not complete relay operation'})
            async with client.post(base + 'host/reply', json=reply, allow_redirects=False) as response:
                await response.read()
        try:
            while True:
                try:
                    async with client.get(base + 'host/pull', allow_redirects=False) as response:
                        if response.status == 202: continue
                        if response.status != 200:
                            await asyncio.sleep(2); continue
                        job = await response.json()
                    if len(tasks) >= 8: await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    task = asyncio.create_task(handle(job)); tasks.add(task)
                    def completed(item):
                        tasks.discard(item)
                        if not item.cancelled(): item.exception()
                    task.add_done_callback(completed)
                except (ClientError, OSError, ValueError, TimeoutError):
                    await asyncio.sleep(2)
        finally:
            for task in tasks: task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
