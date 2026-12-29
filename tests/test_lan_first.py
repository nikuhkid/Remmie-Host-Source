import asyncio,json,os,ssl,socket,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
import aiohttp
from aiortc import RTCPeerConnection,RTCConfiguration,RTCSessionDescription
from remmie import host_config
from remmie.host_control import Control
from remmie.session import DesktopHost,Password
from remmie.local_network import uses_local,address,automatic_address,ca_file,export_certificate
from remmie.tailnet import primary_hostname,bind_peer
from remmie.direct import caddyfile,run
from remmie.supervisor import healthy

class FirstRunTests(unittest.TestCase):
    def test_fresh_host_requires_password_not_dns(self):
        with tempfile.TemporaryDirectory() as d:
            value=host_config.defaults();p=Path(d)/'caddy.exe';p.touch();value['network']['caddy']=str(p)
            self.assertFalse(value['network']['hostname']);self.assertIsNone(value['access']['password_verifier'])
            with self.assertRaisesRegex(ValueError,'password'):host_config.validate(value,ready=True)
            value['access']['password_verifier']=Password('test-password-only').record()
            self.assertEqual(host_config.validate(value,ready=True)['network']['hostname'],'')
            with patch('remmie.local_network.automatic_address',return_value='192.168.40.2'):
                self.assertEqual(primary_hostname(value),'192.168.40.2')
    def test_unconfigured_start_never_enables_sharing_or_calls_the_service(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'REMMIE_STATE_ROOT':str(Path(d)/'data')}):
            root=Path(d)/'app';root.mkdir();(root/'installed.marker').touch();(root/'caddy.exe').touch()
            control=Control(root)
            with patch('remmie.service_bridge.service_command') as command:
                with self.assertRaisesRegex(ValueError,'password'):control.start()
                command.assert_not_called()
            self.assertFalse(control.desired_path.exists())
    def test_configured_password_and_empty_dns_can_start_the_installed_controller(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'REMMIE_STATE_ROOT':str(Path(d)/'data')}):
            root=Path(d)/'app';root.mkdir();(root/'installed.marker').touch();(root/'caddy.exe').touch()
            control=Control(root);value=control.configuration();value['access']['password_verifier']=Password('test-password-only').record();control.save(value)
            with patch('remmie.service_bridge.service_command') as command:
                control.start();command.assert_called_once_with('start')
    def test_explicit_addresses_existing_dns_and_tailscale_remain_distinct(self):
        value=host_config.defaults()
        for name in ('10.1.2.3','100.64.5.6','127.0.0.1','localhost'):
            value['network']['hostname']=name;self.assertTrue(uses_local(value));self.assertEqual(address(value),'127.0.0.1' if name=='localhost' else name)
        value['network']['hostname']='example.invalid';self.assertFalse(uses_local(value));self.assertEqual(primary_hostname(value),'example.invalid')
        value['network'].update(mode='tailscale',tailscale_hostname='node.example.ts.net');self.assertFalse(uses_local(value));self.assertEqual(primary_hostname(value),'node.example.ts.net')
        with patch('remmie.local_network.socket.socket',side_effect=OSError):self.assertEqual(automatic_address(),'127.0.0.1')
    def test_local_tls_disables_automatic_trust_and_uses_no_public_issuer(self):
        config=caddyfile('127.0.0.1','127.0.0.1','127.0.0.1:12345',Path('certs'),public=False,local_address='127.0.0.1')
        self.assertIn('skip_install_trust',config);self.assertIn('tls internal',config)
        self.assertIn('X-Remmie-Access local',config);self.assertNotIn('issuer acme',config)

class LocalHttpsTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_local_https_password_video_and_health_without_dns_or_router(self):
        from staged_probe_browser_check import GeneratedCapture,RecordedInput,GeneratedAudio
        from cryptography import x509
        try:
            probe=socket.socket();probe.bind(('127.0.0.1',443));probe.close()
        except OSError:self.skipTest('Owned loopback port 443 is already in use')
        with tempfile.TemporaryDirectory(prefix='remmie-lan-test-') as d:
            state=Path(d);policy=host_config.defaults();policy['video'].update(resolution='640x360',fps=30,preferred_codec='H264',h264_encoder='software')
            host=DesktopHost(Password('isolated-lan-password'),GeneratedCapture,RecordedInput(),fps=30,policy=policy,audio_factory=GeneratedAudio)
            host.instance_id='aabbccddeeff';peer=RTCPeerConnection(RTCConfiguration(iceServers=[]))
            task=asyncio.create_task(run('127.0.0.1',Path(os.environ.get('REMMIE_TEST_CADDY',r'C:\Program Files\RemmieHost\caddy.exe')),state,None,host,instance_id=host.instance_id,local_address='127.0.0.1'))
            try:
                async with asyncio.timeout(25):
                    while not (state/'runtime.local.json').exists() or not ca_file(state).exists():
                        if task.done():await task
                        await asyncio.sleep(.1)
                trust=ssl.create_default_context(cafile=str(ca_file(state)))
                async with aiohttp.ClientSession() as client:
                    async with asyncio.timeout(25):
                        while True:
                            try:
                                async with client.get('https://127.0.0.1/api/health',ssl=trust) as response:
                                    if response.status==200:break
                            except (OSError,aiohttp.ClientError):pass
                            await asyncio.sleep(.1)
                    with self.assertRaises(aiohttp.ClientConnectorCertificateError):
                        await client.get('https://127.0.0.1/api/health')
                    async with client.get('https://127.0.0.1/api/ice',ssl=trust,headers={'Origin':'https://nikuhkid.github.io'}) as response:
                        self.assertEqual(response.headers['Access-Control-Allow-Origin'],'https://nikuhkid.github.io');self.assertEqual((await response.json())['iceServers'],[])
                    async with client.options('https://127.0.0.1/api/offer',ssl=trust,headers={'Origin':'https://nikuhkid.github.io','Access-Control-Request-Private-Network':'true'}) as response:
                        self.assertEqual(response.headers['Access-Control-Allow-Private-Network'],'true')
                    async with client.get('https://127.0.0.1/',ssl=trust) as response:
                        self.assertIn('name="remmie-host-endpoint" content="https://127.0.0.1"',await response.text())
                    peer.addTransceiver('video',direction='recvonly');channel=peer.createDataChannel('remmie-control-v1');ready=asyncio.Event();picture=asyncio.Event()
                    @peer.on('track')
                    def track(track):
                        async def receive():
                            frame=await track.recv()
                            if frame.width>0:picture.set()
                        asyncio.create_task(receive())
                    @channel.on('open')
                    def opened():channel.send(json.dumps({'type':'auth','password':'isolated-lan-password'}))
                    @channel.on('message')
                    def message(raw):
                        if json.loads(raw).get('type')=='ready':ready.set()
                    bind_peer(peer,'127.0.0.1',allow_loopback=True)
                    await peer.setLocalDescription(await peer.createOffer())
                    async with client.post('https://127.0.0.1/api/offer',ssl=trust,json={**{'type':peer.localDescription.type,'sdp':peer.localDescription.sdp},'codec':'H264','h264Encoder':'software'}) as response:
                        self.assertEqual(response.status,200);answer=await response.json()
                    await peer.setRemoteDescription(RTCSessionDescription(**answer));await asyncio.wait_for(ready.wait(),15);await asyncio.wait_for(picture.wait(),15)
                record=json.loads((state/'runtime.local.json').read_text());self.assertIsNone(record['mapping_description']);self.assertEqual(host.active.network_mode,'local')
                self.assertTrue(await asyncio.to_thread(healthy,{'health_url':'https://127.0.0.2/api/health','local_https':True,'local_ca_file':str(ca_file(state))},host.instance_id,record))
                exported=state/'export.cer';fingerprint=export_certificate(state,exported)
                self.assertEqual(len(fingerprint),64);self.assertTrue(x509.load_der_x509_certificate(exported.read_bytes()))
                with self.assertRaises(ValueError):export_certificate(state,ca_file(state).with_suffix('.key'))
            finally:
                await peer.close();task.cancel()
                await asyncio.gather(task,return_exceptions=True)

if __name__=='__main__':unittest.main()
