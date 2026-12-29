"""Real HTTP/WS startup exchanges with synthetic hosts; no desktop or input."""
import asyncio
import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace as NS

from aiohttp import ClientSession
from aiohttp.test_utils import TestClient, TestServer

from remmie.connection_methods import Attempts, METHODS, turn_servers, format_attempts
from remmie.connection_relay import create_app
from remmie.relay_agent import run_agent, load_config
from remmie.session import DesktopHost, Password

ROOM='r'*24
HOST_KEY='test-host-key-'+'h'*40
VIEWER_KEY='test-viewer-key-'+'v'*40
ATTEMPT='a'*32


class Host:
    def __init__(self):
        self.connection_attempts=Attempts();self.codec_backends={'VP8':'CPU'}
        self.audio_factory=None;self.offers=[];self.cancelled=[]
    async def accept_offer(self,payload,**context):
        self.offers.append((payload,context))
        return dict(type='answer',sdp='synthetic-answer',connectionMethod=context['connection_method'])
    async def cancel_connection_attempt(self,attempt,key):
        self.cancelled.append((attempt,key));return {'cancelled':True}


class MethodUnitTests(unittest.TestCase):
    def test_host_summary_includes_every_method_and_distinguishes_unseen_failures(self):
        attempts=Attempts()
        for method in METHODS:
            attempts.record(ATTEMPT+method.replace('-',''),method,'failed',source='client')
        summary=format_attempts(attempts.report())
        self.assertEqual(len(summary.splitlines()),7)
        self.assertEqual(summary.count('host not observed · client failed'),7)
        attempts.record(ATTEMPT+'direct','direct','connected')
        self.assertIn('host connected',format_attempts(attempts.report()))
    def test_attempts_are_bounded_and_cannot_store_secrets_or_unknown_methods(self):
        attempts=Attempts()
        for n in range(100):attempts.record('a'*16+str(n),'direct','failed',code=503)
        self.assertEqual(len(attempts.report()),64)
        self.assertFalse(attempts.record('a'*16,'not-real','connected'))
        attempts.import_client([{'id':ATTEMPT,'method':'https-poll','stage':'failed','password':'secret','sdp':'secret','url':'secret'}])
        self.assertNotIn('secret',json.dumps(attempts.report()))
        self.assertEqual(attempts.report()[-1]['source'],'client')
    def test_tcp_and_tls_never_return_udp_or_stun_fallbacks(self):
        servers=[dict(urls=['stun:example.com','turn:example.com?transport=udp','turn:example.com:443?transport=tcp','turns:example.com:443?transport=tcp'],username='u',credential='c')]
        self.assertEqual(turn_servers(servers,'tls')[0]['urls'],['turns:example.com:443?transport=tcp'])
        self.assertEqual(turn_servers(servers,'tcp')[0]['urls'],['turn:example.com:443?transport=tcp'])
        self.assertFalse(turn_servers([{'urls':'turns:example.com:443?transport=tcp'}],'tls'))
    def test_host_config_is_opt_in_and_https_only_except_explicit_loopback_tests(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'relay.json';self.assertIsNone(load_config(path))
            path.write_text('{"enabled":false}');self.assertIsNone(load_config(path))
            for url in ('http://example.com/api/relay/'+ROOM,'https://user:pass@example.com/api/relay/'+ROOM,'https://example.com/api/relay/'+ROOM+'#secret'):
                path.write_text(json.dumps(dict(enabled=True,url=url,host_key=HOST_KEY)))
                with self.assertRaises(ValueError):load_config(path)


class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        config=dict(room=ROOM,host_key=HOST_KEY,viewer_key=VIEWER_KEY,viewer_origins=['https://viewer.example'],ice_servers=[
            dict(urls=['turns:tls.example:443?transport=tcp','turn:tcp.example:443?transport=tcp'],username='test',credential='test')])
        self.app=create_app(config,timeout=2)
        self.client=TestClient(TestServer(self.app));await self.client.start_server()
        self.url=str(self.client.make_url('/api/relay/'+ROOM+'/'))
        self.host=Host();self.agent=asyncio.create_task(run_agent(self.host,dict(url=self.url,host_key=HOST_KEY)))
        async with asyncio.timeout(2):
            while not self.app['relay'].last_host:await asyncio.sleep(.005)
    async def asyncTearDown(self):
        self.agent.cancel()
        await asyncio.gather(self.agent,return_exceptions=True)
        await self.client.close()
    async def post(self,path,value,**kwargs):
        return await self.client.post('/api/relay/'+ROOM+'/'+path,json=value,**kwargs)
    async def test_viewer_and_host_roles_are_separate_and_cors_is_enforced(self):
        request=dict(key=HOST_KEY,method='https-poll',operation='ice',payload={},attempt=ATTEMPT)
        response=await self.post('requests',request);self.assertEqual(response.status,401)
        request['key']=VIEWER_KEY
        response=await self.post('requests',request,headers={'Origin':'https://evil.example'});self.assertEqual(response.status,403)
        async with ClientSession() as client:
            response=await client.get(self.url+'host/pull',headers={'Authorization':'Bearer '+VIEWER_KEY})
            self.assertEqual(response.status,401)
    async def test_method_transport_mismatch_is_rejected(self):
        response=await self.post('requests',dict(key=VIEWER_KEY,method='https-sse',operation='ice',payload={},attempt=ATTEMPT))
        ticket=await response.json()
        response=await self.post('poll',dict(key=VIEWER_KEY,id=ticket['id']))
        self.assertEqual(response.status,400)
        self.assertFalse(self.app['relay'].jobs[ticket['id']].queued)
    async def test_missing_turn_is_unavailable_instead_of_silently_using_udp(self):
        self.app['relay'].config['ice_servers']=[]
        response=await self.post('requests',dict(key=VIEWER_KEY,method='turn-tls',operation='ice',payload={},attempt=ATTEMPT))
        result=await response.json();self.assertEqual(result['status'],503)
        self.assertNotIn('iceServers',result['body'])
    async def test_node_client_exercises_tcp_startup_and_cancellation(self):
        script=Path(__file__).with_name('connection_methods_test.mjs')
        process=await asyncio.create_subprocess_exec('node',str(script),'--integration',
            stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
        stdout,stderr=await asyncio.wait_for(process.communicate(json.dumps({'link':self.url+'#'+VIEWER_KEY}).encode()),25)
        self.assertEqual(process.returncode,0,(stdout+stderr).decode())
        self.assertEqual({context['connection_method'] for _,context in self.host.offers},{'turn-tcp'})
        self.assertEqual(len(self.host.cancelled),1)
        self.assertIn('PASS cancellation',stdout.decode())
    async def test_offline_host_and_invalid_operations_fail_without_executing(self):
        self.app['relay'].last_host=0
        request=dict(key=VIEWER_KEY,method='https-poll',operation='ice',payload={},attempt=ATTEMPT)
        response=await self.post('requests',request);self.assertEqual(response.status,503)
        request['operation']='arbitrary-url'
        response=await self.post('requests',request);self.assertEqual(response.status,400)


class CancellationTests(unittest.IsolatedAsyncioTestCase):
    async def test_stale_or_wrong_cancel_cannot_disconnect_authenticated_active_session(self):
        ended=[]
        async def end():ended.append(True)
        session=NS(attempt_id=ATTEMPT,cancel_key='k'*32,authenticated=True,presented=True,end=end,connection_method='https-poll')
        host=NS(active=session,candidate=None,connection_attempts=Attempts())
        result=await DesktopHost.cancel_connection_attempt(host,ATTEMPT,'k'*32)
        self.assertFalse(result['cancelled']);self.assertFalse(ended)
        host.candidate=session
        result=await DesktopHost.cancel_connection_attempt(host,ATTEMPT,'wrong')
        self.assertFalse(result['cancelled']);self.assertFalse(ended)
        result=await DesktopHost.cancel_connection_attempt(host,ATTEMPT,'k'*32)
        self.assertTrue(result['cancelled']);self.assertEqual(ended,[True])


class RealSessionTests(unittest.IsolatedAsyncioTestCase):
    """Exercise real auth/video/handover; media uses loopback ICE, not a TURN server."""
    asyncSetUp=RelayTests.asyncSetUp
    asyncTearDown=RelayTests.asyncTearDown
    post=RelayTests.post
    async def test_real_authenticated_video_and_handover_across_every_startup_method(self):
        from aiortc import RTCPeerConnection, RTCConfiguration, RTCSessionDescription
        from av import VideoFrame
        import secrets
        class Capture:
            max_width,max_height=640,360
            def grab(self):
                frame=VideoFrame(640,360,'yuv420p')
                for plane in frame.planes:plane.update(bytes([80])*plane.buffer_size)
                return frame,(0,0,640,360)
            def close(self):pass
            def set_resolution(self,w,h):pass
        class Input:
            relative_mouse=True
            def release_all(self):pass
            def apply(self,*args):raise AssertionError('Test must not inject input')
        self.agent.cancel();await asyncio.gather(self.agent,return_exceptions=True)
        with patch('remmie.h264_nvenc.available',return_value=False):
            host=DesktopHost(Password('synthetic-test-password'),Capture,Input(),fps=10,ice_servers=(),allow_input=False)
        host.network_modes=frozenset(('public','relay'))
        self.host=host
        self.agent=asyncio.create_task(run_agent(host,dict(url=self.url,host_key=HOST_KEY)))
        peers=[];previous=None;previous_ready=None

        async def exchange(method,operation,payload,attempt):
            value=dict(key=VIEWER_KEY,method=method,operation=operation,payload=payload,attempt=attempt)
            if method=='websocket':
                async with self.client.ws_connect('/api/relay/'+ROOM+'/ws') as socket:
                    await socket.send_json(value);result=await socket.receive_json()
            else:
                response=await self.post('requests',value);result=await response.json()
                if response.status==202:
                    if method=='https-sse':
                        response=await self.post('events',dict(key=VIEWER_KEY,id=result['id']))
                        result=json.loads((await response.text()).split('data: ',1)[1].strip())
                    else:
                        ticket=result['id']
                        while True:
                            response=await self.post('poll',dict(key=VIEWER_KEY,id=ticket));result=await response.json()
                            if response.status!=202:break
                            await asyncio.sleep(.01)
            self.assertEqual(result['status'],200,result)
            return result['body']
        try:
            for method in ('https-poll','https-long-poll','https-sse','websocket','turn-tls','turn-tcp'):
                peer=RTCPeerConnection(RTCConfiguration(iceServers=[]));peers.append(peer)
                peer.addTransceiver('video',direction='recvonly')
                channel=peer.createDataChannel('remmie-control-v1')
                ready=asyncio.get_running_loop().create_future()
                committed=asyncio.Event();video=asyncio.get_running_loop().create_future()
                @channel.on('open')
                def opened(channel=channel):channel.send(json.dumps({'type':'auth','password':'synthetic-test-password'}))
                @channel.on('message')
                def message(raw,ready=ready,committed=committed):
                    value=json.loads(raw)
                    if value['type']=='ready' and not ready.done():ready.set_result(value)
                    if value['type']=='handover-active':committed.set()
                @peer.on('track')
                def track(track,video=video):
                    if track.kind=='video' and not video.done():video.set_result(track)
                await peer.setLocalDescription(await peer.createOffer())
                attempt=secrets.token_urlsafe(24)
                offer=dict(type=peer.localDescription.type,sdp=peer.localDescription.sdp,codec='VP8',fps=10,cancelKey=secrets.token_urlsafe(24))
                if previous_ready:offer['handover']=previous_ready['handoverToken']
                answer=await exchange(method,'offer',offer,attempt)
                await peer.setRemoteDescription(RTCSessionDescription(**answer))
                ready_value=await asyncio.wait_for(ready,5)
                receiver=await asyncio.wait_for(video,5)
                frame=await asyncio.wait_for(receiver.recv(),5)
                self.assertEqual(frame.width,640)
                if previous:
                    self.assertEqual(previous.connectionState,'connected','Old stream must survive until replacement video arrives')
                    channel.send(json.dumps({'type':'handover-commit'}))
                    await asyncio.wait_for(committed.wait(),5)
                channel.send(json.dumps({'type':'viewer-presented'}))
                async with asyncio.timeout(3):
                    while not(host.active and host.active.attempt_id==attempt and host.active.presented):await asyncio.sleep(.01)
                self.assertEqual(host.active.connection_method,method)
                previous,previous_ready=peer,ready_value
            self.assertEqual({r['method'] for r in host.connection_attempts.report() if r['stage']=='connected'},METHODS-{'direct'})
        finally:
            await host.close()
            await asyncio.gather(*(peer.close() for peer in peers),return_exceptions=True)
    async def test_authenticated_attempt_without_video_can_be_replaced(self):
        ended=[]
        async def end():ended.append(True)
        session=NS(attempt_id=ATTEMPT,cancel_key='k'*32,authenticated=True,presented=False,end=end,connection_method='https-poll')
        host=NS(active=session,candidate=None,connection_attempts=Attempts())
        result=await DesktopHost.cancel_connection_attempt(host,ATTEMPT,'k'*32)
        self.assertTrue(result['cancelled']);self.assertEqual(ended,[True])


if __name__=='__main__':unittest.main()
