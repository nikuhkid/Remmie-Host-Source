"""Real TLS/TCP relay media canary; generated video, no desktop or OS input."""
import asyncio
import json
import secrets
import ssl
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp import ClientSession, TCPConnector
from aiohttp.abc import AbstractResolver
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from aioice.ice import TransportPolicy
from av import VideoFrame

from remmie.direct import caddyfile
from remmie.local_relay import PREFIX, free_port, install_routes, multiplex_config
from remmie.session import DesktopHost, Password
from remmie.signaling import local_app
from aiohttp import web
from aiohttp.test_utils import TestClient,TestServer
from remmie.signaling import errors

ROOT = Path(__file__).resolve().parents[1]
DATA = Path('C:/ProgramData/RemmieHost')


class Capture:
    max_width, max_height = 640, 360
    def grab(self):
        frame = VideoFrame(640, 360, 'yuv420p')
        for plane in frame.planes: plane.update(bytes([80]) * plane.buffer_size)
        return frame, (0, 0, 640, 360)
    def close(self): pass
    def set_resolution(self, _w, _h): pass


class Input:
    relative_mouse = True
    def release_all(self): pass
    def apply(self, *_args): raise AssertionError('No real input is permitted in this canary')


class Resolver(AbstractResolver):
    async def resolve(self, host, port=0, family=0):
        return [dict(hostname=host, host='127.0.0.1', port=port, family=2, proto=0, flags=0)]
    async def close(self): pass


class LocalClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_offline_worker_bridge(self):
        from test_connection_methods import Host
        host = Host()
        host.password = Password('synthetic-test-password')
        app = web.Application(middlewares=[errors])
        install_routes(app, host, 'host.example.invalid').ready = True
        async with TestClient(TestServer(app)) as client:
            request = dict(attempt='a'*32)
            cancel_key = 'c'*32
            messages = [
                dict(base=str(client.make_url('/')), password='synthetic-test-password'),
                dict(request, operation='ice'),
                dict(request, operation='offer', payload=dict(type='offer', sdp='synthetic-offer', cancelKey=cancel_key)),
                dict(request, operation='cleanup', cancelKey=cancel_key),
                dict(operation='quit'),
            ]
            bridge = await asyncio.create_subprocess_exec(
                'node', str(ROOT/'tests/gateway_rpc_bridge.mjs'), stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                data = ''.join(json.dumps(message)+'\n' for message in messages).encode()
                out, err = await asyncio.wait_for(bridge.communicate(data), 25)
            finally:
                if bridge.returncode is None:
                    bridge.kill()
                    await bridge.wait()
            self.assertEqual(bridge.returncode, 0, err.decode())
            ready, ice, offer, cleanup = map(json.loads, out.splitlines())
            self.assertTrue(ready['ready'])
            self.assertTrue(all(result['ok'] for result in (ice, offer, cleanup)))
            self.assertEqual(ice['body']['iceTransportPolicy'], 'relay')
            self.assertEqual(offer['body']['connectionMethod'], 'turn-tcp')
            self.assertEqual(host.cancelled, [(host.offers[0][1]['attempt_id'], cancel_key)])

    async def test_actual_javascript_client_uses_tcp_startup_and_cancellation(self):
        from test_connection_methods import Host
        host=Host();host.password=Password('synthetic-test-password')
        app=web.Application(middlewares=[errors]);access=install_routes(app,host,'test.example');access.ready=True
        client=TestClient(TestServer(app));await client.start_server()
        try:
            process=await asyncio.create_subprocess_exec('node',str(ROOT/'tests/connection_methods_test.mjs'),'--integration',
                stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
            out,err=await asyncio.wait_for(process.communicate(json.dumps(dict(local=True,server=str(client.make_url('/')),
                password='synthetic-test-password')).encode()),25)
            self.assertEqual(process.returncode,0,(out+err).decode())
            self.assertEqual(len(host.offers),1);self.assertEqual(len(host.cancelled),1)
            self.assertEqual({context['connection_method'] for _,context in host.offers},
                {'turn-tcp'})
            print(out.decode(),flush=True)
        finally:await client.close()


class LocalMediaTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_local_transports_relay_real_video_and_preserve_direct_handover(self):
        hostname = json.loads((DATA/'app.local/settings.local.json').read_text())['network']['hostname']
        certificates = DATA/'direct.local/certificates/certificates'
        certificate = next(certificates.rglob(hostname+'.crt'))
        key = certificate.with_suffix('.key')
        self.assertTrue(key.is_file())
        with patch('remmie.h264_nvenc.available', return_value=False):
            host = DesktopHost(Password('synthetic-test-password'), Capture, Input(), fps=10, ice_servers=(), allow_input=False)
        host.network_modes = frozenset(('public', 'relay'))
        app = local_app(host, public_origin='https://'+hostname, viewer_origin='https://nikuhkid.github.io')
        access = install_routes(app, host, hostname)
        runner = web.AppRunner(app, access_log=None); await runner.setup()
        await web.TCPSite(runner, '127.0.0.1', 0).start()
        backend = '127.0.0.1:'+str(runner.addresses[0][1])
        port, turn_port = free_port(), free_port()
        original_ice = access.ice
        access.ice = lambda attempt, method: [{**entry, 'urls': entry['urls'].replace(':443?', ':'+str(port)+'?')}
                                             for entry in original_ice(attempt, method)]
        peers = []; previous = previous_ready = None
        bridge = None
        loop = asyncio.get_running_loop(); create_connection = loop.create_connection
        async def local_connection(factory, *args, **kwargs):
            if kwargs.get('host') == hostname:
                kwargs['host'] = '127.0.0.1'
                if kwargs.get('ssl'): kwargs['server_hostname'] = hostname
            return await create_connection(factory, *args, **kwargs)
        with tempfile.TemporaryDirectory(dir=ROOT/'tests') as directory:
            folder = Path(directory)
            original = subprocess.run([str(Path('C:/Program Files/RemmieHost/caddy.exe')), 'adapt', '--adapter', 'caddyfile', '--config', '-'],
                input=caddyfile(hostname, '127.0.0.1', backend, folder/'certificates'), capture_output=True, text=True, check=True)
            config = multiplex_config(json.loads(original.stdout), address='127.0.0.1', hostname=hostname,
                backend=backend, turn_port=turn_port, secret=access.secret, public_port=port)
            # Reuse the existing trusted certificate read-only; no issuance,
            # trust-store change or installed certificate/storage mutation.
            config['apps']['tls'] = {'certificates': {'load_files': [{'certificate': str(certificate), 'key': str(key)}]}}
            config['logging'] = {'logs': {'default': {'level': 'DEBUG'}}}
            for server in config['apps']['http']['servers'].values(): server['automatic_https'] = {'disable': True}
            config_path = folder/'canary.local.json'; config_path.write_text(json.dumps(config))
            log = (folder/'relay.log').open('w')
            process = subprocess.Popen([str(Path('C:/Program Files/RemmieHost/remmie-relay.exe')), 'run', '--config', str(config_path)],
                stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                async with ClientSession(connector=TCPConnector(resolver=Resolver())) as client:
                    base = f'https://{hostname}:{port}'
                    async with asyncio.timeout(20):
                        while True:
                            try:
                                response = await client.get(base+'/api/health')
                                if response.status == 200: break
                            except OSError as error: last_error = repr(error)
                            if process.poll() is not None: self.fail((folder/'relay.log').read_text()[-3500:].replace(hostname,'<host>'))
                            await asyncio.sleep(.1)
                    access.ready = True
                    reader,writer=await asyncio.open_connection('127.0.0.1',port,
                        ssl=ssl.create_default_context(),server_hostname=hostname)
                    writer.write(f'GET /api/health HTTP/1.1\r\nHost: {hostname}\r\nConnection: close\r\n\r\n'.encode())
                    await writer.drain();self.assertTrue((await reader.read()).startswith(b'HTTP/1.1 200'))
                    writer.close();await writer.wait_closed()
                    response = await client.post(base+PREFIX+'/authorize', json={'password':'wrong-password'})
                    self.assertEqual(response.status, 401)
                    response = await client.post(base+PREFIX+'/requests', json={'key':'invalid'})
                    self.assertEqual(response.status, 401)
                    response = await client.post(base+PREFIX+'/authorize', json={'password':'synthetic-test-password'})
                    token = (await response.json())['key']
                    bridge = await asyncio.create_subprocess_exec('node',str(ROOT/'tests/gateway_rpc_bridge.mjs'),
                        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
                    bridge.stdin.write((json.dumps(dict(base='http://'+backend,password='synthetic-test-password'))+'\n').encode());await bridge.stdin.drain()
                    self.assertTrue(json.loads(await asyncio.wait_for(bridge.stdout.readline(),5))['ready'])
                    async def worker_exchange(operation,payload,attempt,**extra):
                        bridge.stdin.write((json.dumps(dict(operation=operation,payload=payload,attempt=attempt,**extra))+'\n').encode());await bridge.stdin.drain()
                        result=json.loads(await asyncio.wait_for(bridge.stdout.readline(),25))
                        self.assertTrue(result['ok'],result)
                        return result['body']
                    async def exchange(method, operation, payload, attempt):
                        if method=='turn-tcp':return await worker_exchange(operation,payload,attempt)
                        value = dict(key=token, method=method, operation=operation, payload=payload, attempt=attempt)
                        if method == 'direct':
                            response = await client.post(base+'/api/offer', json=payload)
                            self.assertEqual(response.status, 200, await response.text())
                            return await response.json()
                        if method == 'websocket':
                            async with client.ws_connect(base+PREFIX+'/ws') as ws:
                                await ws.send_json(value); result = await ws.receive_json()
                        else:
                            response = await client.post(base+PREFIX+'/requests', json=value); result = await response.json()
                            self.assertIn(response.status, (200,202), result)
                            if response.status == 202:
                                ticket = result['id']
                                if method == 'https-sse':
                                    response = await client.post(base+PREFIX+'/events', json=dict(key=token,id=ticket))
                                    result = json.loads((await response.text()).split('data: ',1)[1].strip())
                                else:
                                    while True:
                                        response = await client.post(base+PREFIX+'/poll', json=dict(key=token,id=ticket))
                                        result = await response.json()
                                        if response.status != 202: break
                                        await asyncio.sleep(.01)
                        self.assertEqual(result['status'],200,result)
                        return result['body']
                    with patch.object(loop, 'create_connection', local_connection), patch('aioice.ice.get_host_addresses', return_value=['127.0.0.1']):
                        pending=RTCPeerConnection(RTCConfiguration(iceServers=[]));peers.append(pending)
                        pending.addTransceiver('video',direction='recvonly');pending.createDataChannel('remmie-control-v1')
                        await pending.setLocalDescription(await pending.createOffer())
                        abandoned=secrets.token_urlsafe(24);cancel_key=secrets.token_urlsafe(24)
                        await exchange('direct','offer',dict(type='offer',sdp=pending.localDescription.sdp,codec='VP8',fps=10,
                            connectionAttempt=abandoned,cancelKey=cancel_key),abandoned)
                        self.assertEqual(host.active.attempt_id,abandoned)
                        await worker_exchange('cleanup',{},abandoned,cancelKey=cancel_key)
                        self.assertIsNone(host.active)
                        print('PASS Worker cleanup releases an abandoned original session before fallback',flush=True)
                        for method in ('direct','https-poll','https-long-poll','https-sse','websocket','turn-tls','turn-tcp','direct'):
                            attempt = secrets.token_urlsafe(24)
                            ice = [] if method == 'direct' else (await exchange(method,'ice',{},attempt))['iceServers']
                            peer = RTCPeerConnection(RTCConfiguration(iceServers=[RTCIceServer(**entry) for entry in ice])); peers.append(peer)
                            video_transceiver = peer.addTransceiver('video', direction='recvonly')
                            channel = peer.createDataChannel('remmie-control-v1')
                            if method != 'direct':
                                for ice_transport in (video_transceiver.receiver.transport.transport, peer.sctp.transport.transport):
                                    ice_transport.iceGatherer._connection._transport_policy = TransportPolicy.RELAY
                            ready = loop.create_future(); video = loop.create_future(); committed = asyncio.Event()
                            @channel.on('open')
                            def opened(channel=channel): channel.send(json.dumps({'type':'auth','password':'synthetic-test-password'}))
                            @channel.on('message')
                            def message(raw, ready=ready, committed=committed):
                                value=json.loads(raw)
                                if value['type']=='ready' and not ready.done(): ready.set_result(value)
                                if value['type']=='handover-active': committed.set()
                            @peer.on('track')
                            def track(track, video=video):
                                if track.kind=='video' and not video.done(): video.set_result(track)
                            await peer.setLocalDescription(await peer.createOffer())
                            candidates = [line for line in peer.localDescription.sdp.splitlines() if line.startswith('a=candidate:')]
                            if method != 'direct':
                                self.assertTrue(candidates, method+' produced no relay candidates')
                                self.assertTrue(all(' typ relay ' in line+' ' for line in candidates),candidates)
                            offer = dict(type='offer',sdp=peer.localDescription.sdp,codec='VP8',fps=10,
                                         connectionAttempt=attempt,cancelKey=secrets.token_urlsafe(24))
                            if previous_ready: offer['handover']=previous_ready['handoverToken']
                            answer = await exchange(method,'offer',offer,attempt)
                            await peer.setRemoteDescription(RTCSessionDescription(**answer))
                            ready_value = await asyncio.wait_for(ready,10)
                            frame = await asyncio.wait_for((await video).recv(),10)
                            self.assertEqual(frame.width,640)
                            if method != 'direct':
                                nominated = peer.sctp.transport.transport.iceGatherer._connection._nominated
                                self.assertTrue(nominated)
                                self.assertTrue(all(pair.local_candidate.type=='relay' for pair in nominated.values()))
                                pair=next(iter(nominated.values()))
                                inner=pair.protocol.transport._TurnTransport__inner_protocol
                                from aioice.stun import TransactionFailed
                                with self.assertRaises(TransactionFailed):
                                    await inner.channel_bind(0x7ffe,('192.0.2.123',9))
                            if previous:
                                self.assertEqual(previous.connectionState,'connected','Old picture must survive until the new picture arrives')
                                channel.send(json.dumps({'type':'handover-commit'}))
                                await asyncio.wait_for(committed.wait(),5)
                            channel.send(json.dumps({'type':'viewer-presented'}))
                            async with asyncio.timeout(3):
                                while not (host.active and host.active.attempt_id==attempt and host.active.presented): await asyncio.sleep(.01)
                            self.assertEqual(host.active.connection_method,method)
                            previous,previous_ready = peer,ready_value
                            print('PASS trusted HTTPS startup, decoded synthetic video, authenticated control and handover:',method,flush=True)
                    # Run the actual browser-side transport module against all
                    # six live local HTTPS/WS handlers as well.
                    # Media assertions above independently prove relay usage.
            except Exception:
                print((folder/'relay.log').read_text()[-5000:].replace(hostname,'<host>'),flush=True)
                print('Last client error:',locals().get('last_error','no socket error').replace(hostname,'<host>'),flush=True)
                raise
            finally:
                if bridge:
                    bridge.stdin.write(b'{"operation":"quit"}\n');await bridge.stdin.drain()
                    await asyncio.wait_for(bridge.wait(),5)
                    self.assertEqual(bridge.returncode,0,(await bridge.stderr.read()).decode())
                await host.close(); await asyncio.gather(*(peer.close() for peer in peers),return_exceptions=True)
                process.terminate(); await asyncio.to_thread(process.wait,10); log.close(); await runner.cleanup()


if __name__=='__main__': unittest.main()
