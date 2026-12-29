import asyncio
import copy
import inspect
import json
import tempfile
import unittest
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch

from aiohttp import web,ClientSession
from aiortc import RTCPeerConnection,RTCConfiguration
from remmie.tailnet import Node,bind_peer,discover,primary_hostname
from remmie.host_config import defaults,validate,save,load
from remmie.direct import caddyfile,run as run_host
from remmie.signaling import local_app
from remmie.supervisor import clean_mapping

WORK=Path(__file__).resolve().parents[1]/'tailnet-fixtures.local';WORK.mkdir(exist_ok=True)

def status():return {'BackendState':'Running','Self':{'Online':True,'DNSName':'node.example.ts.net.'},
    'TailscaleIPs':['fd7a:115c:a1e0::1','100.90.80.70'],'CertDomains':['node.example.ts.net']}


class TailnetTests(unittest.TestCase):
    def test_reads_only_the_current_node_and_selects_its_tailnet_ipv4(self):
        data=status();data['Peer']={'secret':{'DNSName':'someone-else.example.ts.net'}}
        self.assertEqual(Node.parse(data),Node('node.example.ts.net','100.90.80.70',True))

    def test_disconnected_invalid_names_and_non_tailnet_addresses_are_rejected(self):
        for field,value in (('BackendState','Stopped'),('TailscaleIPs',['192.168.1.2']),('Self',{'Online':False}),
                            ('Self',{'Online':True,'DNSName':'node.example.com'})):
            data=status();data[field]=value
            with self.subTest(field=field,value=value),self.assertRaises(ValueError):Node.parse(data)

    def test_discovery_is_status_only_and_checks_certificate_eligibility_and_identity(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            exe=Path(folder)/'tailscale.exe';exe.touch();calls=[];data=status()
            def run(args,**kwargs):calls.append((args,kwargs));return SimpleNamespace(returncode=0,stdout=json.dumps(data))
            self.assertTrue(discover(str(exe),run=run).https_enabled)
            self.assertEqual(calls[0][0],[str(exe),'status','--json'])
            self.assertEqual(calls[0][1]['timeout'],8)
            with self.assertRaises(ValueError):discover(str(exe),'other.example.ts.net',run=run)
            data['CertDomains']=[]
            self.assertFalse(discover(str(exe),require_https=False,run=run).https_enabled)
            with self.assertRaisesRegex(ValueError,'Enable HTTPS'):discover(str(exe),run=run)

    def test_discovery_never_echoes_raw_daemon_output_on_failure(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            exe=Path(folder)/'tailscale.exe';exe.touch()
            def run(*args,**kwargs):return SimpleNamespace(returncode=1,stdout='private-auth-material')
            with self.assertRaises(ValueError) as error:discover(str(exe),run=run)
            self.assertNotIn('private-auth-material',str(error.exception))

    def test_an_existing_serve_listener_is_rejected_without_changing_it(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            exe=Path(folder)/'tailscale.exe';exe.touch();calls=[]
            def run(args,**kwargs):
                calls.append(args[1:]);value={'TCP':{'443':{'HTTPS':True}}} if args[1]=='serve' else status()
                return SimpleNamespace(returncode=0,stdout=json.dumps(value))
            with self.assertRaisesRegex(ValueError,'already owns port 443'):discover(str(exe),run=run)
            self.assertEqual(calls,[['status','--json'],['serve','status','--json']])

    def test_legacy_configuration_migrates_in_memory_and_keeps_public_mode(self):
        config=defaults()
        for key in ('mode','tailscale_hostname','tailscale_executable'):config['network'].pop(key)
        before=copy.deepcopy(config);value=validate(config)
        self.assertEqual(config,before);self.assertEqual(value['network']['mode'],'public')
        self.assertEqual(value['network']['ice_servers'],before['network']['ice_servers'])

    def test_primary_hostname_and_invalid_network_options(self):
        c=defaults();c['network']['hostname']='public.example.com';c['network']['tailscale_hostname']='node.example.ts.net'
        for mode,expected in (('public','public.example.com'),('both','public.example.com'),('tailscale','node.example.ts.net')):
            c['network']['mode']=mode;self.assertEqual(primary_hostname(validate(c)),expected)
        for key,value in (('mode','anything'),('tailscale_hostname','https://node.example.ts.net'),('tailscale_executable','relative.exe')):
            bad=defaults();bad['network'][key]=value
            with self.assertRaises(ValueError):validate(bad)

    def test_network_sidecar_keeps_legacy_files_free_of_new_keys_and_survives_ordinary_saves(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            path=Path(folder)/'settings.local.json';config=defaults()
            config['network'].update(mode='both',tailscale_hostname='node.example.ts.net')
            save(path,config)
            base=json.loads(path.read_text());advanced=json.loads(path.with_name('advanced-'+path.name).read_text())
            self.assertEqual(set(base['network']),{'hostname','caddy','ice_servers'});self.assertNotIn('network',advanced['values'])
            self.assertEqual(load(path),config)
            # An already-open old GUI writes only the old base/advanced files.
            base['general']['name']='ordinary change';path.write_text(json.dumps(base))
            self.assertEqual(load(path)['network']['mode'],'both')

    def test_host_form_maps_friendly_modes_to_valid_configuration(self):
        from remmie.host_app import HostApp,FIELDS
        from remmie.tailnet import MODES
        class Value:
            def __init__(self,value):self.value=value
            def get(self):return self.value
        config=defaults();variables={}
        for module,key,_,kind,_,_,_ in FIELDS:
            value=config[module][key]
            if kind=='networkmode':value='LAN / Public DNS'
            elif kind in ('json','codecs'):value=json.dumps(value)
            variables[module,key]=Value(value)
        form=SimpleNamespace(config=config,vars=variables,password=Value(''),confirm=Value(''))
        for friendly,mode in MODES.items():
            variables['network','mode'].value=friendly
            self.assertEqual(HostApp.collect(form)['network']['mode'],mode)

    def test_new_network_choices_work_in_a_hidden_read_only_host_window(self):
        import tkinter as tk
        from remmie.host_app import HostApp
        from remmie.host_control import Control
        with tempfile.TemporaryDirectory(dir=WORK) as folder,patch.dict(os.environ,{'REMMIE_STATE_ROOT':folder}):
            root=tk.Tk();root.withdraw()
            try:
                app=HostApp(root,Control(folder,observe=folder));app.render('Network');root.update_idletasks()
                self.assertEqual(app.vars['network','mode'].get(),'LAN / Public DNS')
                app.vars['network','mode'].set('Tailscale only');app.vars['network','tailscale_hostname'].set('node.example.ts.net')
                self.assertEqual(app.collect()['network']['mode'],'tailscale')
                self.assertFalse((Path(folder)/'app.local/settings.local.json').exists())
            finally:root.destroy()

    def test_private_preflight_never_discovers_a_router_or_starts_https(self):
        from remmie.direct import main
        from remmie.session import Password
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            folder=Path(folder);exe=folder/'fixture.exe';exe.touch();config=defaults()
            config['network'].update(mode='tailscale',tailscale_hostname='node.example.ts.net',tailscale_executable=str(exe),caddy=str(exe))
            config['access']['password_verifier']=Password('isolated-network-preflight').record()
            path=folder/'settings.local.json';save(path,config)
            args=['direct','node.example.ts.net','--caddy',str(exe),'--check','--config',str(path),'--state-dir',str(folder/'state')]
            with patch.object(sys,'argv',args),patch('remmie.tailnet.discover',return_value=Node('node.example.ts.net','100.90.80.70',True)),\
                 patch('remmie.direct.inspect_gateway') as router,patch('remmie.direct.asyncio.create_subprocess_exec') as start:
                main();router.assert_not_called();start.assert_not_called()

    def test_private_cleanup_never_discovers_or_modifies_a_router(self):
        with patch('remmie.supervisor.gateway') as gateway:
            clean_mapping({'mapping_description':None,'lan_address':'100.90.80.70'})
            gateway.assert_not_called()

    def test_caddy_configs_mark_each_upstream_path_and_private_only_has_no_public_issuer(self):
        node=Node('node.example.ts.net','100.90.80.70',True)
        mixed=caddyfile('public.example.com','192.168.1.2','127.0.0.1:1234',Path('storage'),tailnet=node)
        self.assertIn('bind 192.168.1.2',mixed);self.assertIn('bind 100.90.80.70',mixed)
        self.assertIn('header_up X-Remmie-Access public',mixed);self.assertIn('header_up X-Remmie-Access tailscale',mixed)
        private=caddyfile(node.hostname,node.address,'127.0.0.1:1234',Path('storage'),tailnet=node,public=False)
        self.assertIn('get_certificate tailscale',private);self.assertNotIn('issuer acme',private);self.assertNotIn('acme_ca',private)
        self.assertNotIn('public.example.com',private)


class IceTests(unittest.IsolatedAsyncioTestCase):
    def fixture(self):
        calls=[]
        class Connection:
            _local_candidates_start=False
            async def get_component_candidates(self,component,addresses,timeout=5):calls.append((component,addresses,timeout));return []
        connection=Connection();transport=SimpleNamespace(iceGatherer=SimpleNamespace(_connection=connection))
        class Peer:
            sctp=None
            def getTransceivers(self):return [SimpleNamespace(sender=SimpleNamespace(transport=SimpleNamespace(transport=transport)))]
        # Real aiortc transports are hashable; SimpleNamespace is not.
        class Transport:pass
        hashable=Transport();hashable.iceGatherer=transport.iceGatherer;transport=hashable
        return Peer(),connection,calls

    async def test_private_binding_is_per_connection_and_does_not_modify_a_public_peer(self):
        peer,connection,calls=self.fixture();public,untouched,_=self.fixture()
        original=untouched.get_component_candidates.__func__
        self.assertEqual(bind_peer(peer,'100.90.80.70'),1)
        await connection.get_component_candidates(1,['192.168.1.2','100.90.80.70','::1'])
        self.assertEqual(calls,[(1,['100.90.80.70'],5)])
        self.assertIs(untouched.get_component_candidates.__func__,original)
        self.assertEqual(bind_peer(peer,'100.90.80.70'),0)
        with self.assertRaises(RuntimeError):bind_peer(peer,'100.90.80.71')

    async def test_missing_address_or_unsupported_runtime_fails_closed(self):
        peer,connection,calls=self.fixture();bind_peer(peer,'100.90.80.70')
        with self.assertRaisesRegex(RuntimeError,'unavailable'):await connection.get_component_candidates(1,['192.168.1.2'])
        self.assertEqual(calls,[])
        peer,connection,calls=self.fixture();connection._local_candidates_start=True
        with self.assertRaisesRegex(RuntimeError,'before selecting'):bind_peer(peer,'100.90.80.70')
        peer,connection,calls=self.fixture();connection.get_component_candidates=lambda arbitrary:None
        with self.assertRaisesRegex(RuntimeError,'runtime'):bind_peer(peer,'100.90.80.70')

    async def test_real_owned_loopback_ice_uses_only_the_selected_address_and_carries_data(self):
        viewer=RTCPeerConnection(RTCConfiguration(iceServers=[]));host=RTCPeerConnection(RTCConfiguration(iceServers=[]))
        opened=asyncio.Event();received=asyncio.Event()
        channel=viewer.createDataChannel('isolated-bind-test')
        viewer.addTransceiver('video',direction='recvonly');viewer.addTransceiver('audio',direction='recvonly')
        @channel.on('open')
        def on_open():opened.set()
        @host.on('datachannel')
        def on_channel(remote):
            @remote.on('message')
            def on_message(value):
                if value=='owned-loopback':received.set()
        try:
            with patch('aioice.ice.get_host_addresses',return_value=['127.0.0.1']):
                await viewer.setLocalDescription(await viewer.createOffer())
                await host.setRemoteDescription(viewer.localDescription)
                self.assertGreaterEqual(bind_peer(host,'127.0.0.1'),1)
                await host.setLocalDescription(await host.createAnswer())
                candidates=[line for line in host.localDescription.sdp.splitlines() if line.startswith('a=candidate:')]
                self.assertTrue(candidates);self.assertTrue(all(' 127.0.0.1 ' in line for line in candidates))
                await viewer.setRemoteDescription(host.localDescription)
                await asyncio.wait_for(opened.wait(),5);channel.send('owned-loopback');await asyncio.wait_for(received.wait(),5)
        finally:await viewer.close();await host.close()


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_runtime_has_no_router_calls_and_hybrid_retains_public_lease(self):
        for public in (False,True):
            with self.subTest(public=public),tempfile.TemporaryDirectory(dir=WORK) as folder:
                node=Node('node.example.ts.net','100.90.80.70',True);host=SimpleNamespace()
                runner=SimpleNamespace(setup=AsyncMock(),cleanup=AsyncMock(),addresses=[('127.0.0.1',1234)])
                process=SimpleNamespace(returncode=0,wait=AsyncMock(return_value=0),stdout=None)
                gateway=SimpleNamespace(lanaddr='192.168.1.2') if public else None
                with patch('remmie.direct.web.AppRunner',return_value=runner),patch('remmie.direct.local_app'),\
                     patch('remmie.direct.web.TCPSite',return_value=SimpleNamespace(start=AsyncMock())),\
                     patch('remmie.direct.subprocess.run',return_value=SimpleNamespace(returncode=0,stdout='{}')),\
                     patch('remmie.direct.asyncio.create_subprocess_exec',AsyncMock(return_value=process)),\
                     patch('remmie.direct.caddy_output',AsyncMock()),patch('remmie.direct.wait_for_https',AsyncMock()),\
                     patch('remmie.direct.set_mapping') as create,patch('remmie.direct.renew_mapping',AsyncMock()) as renew,\
                     patch('remmie.direct.remove_mapping') as remove:
                    with self.assertRaisesRegex(RuntimeError,'stopped'):
                        await run_host('public.example.com' if public else node.hostname,Path('caddy.exe'),Path(folder),gateway,host,tailnet=node)
                    self.assertEqual(create.call_count,int(public));self.assertEqual(renew.call_count,int(public));self.assertEqual(remove.call_count,int(public))
                    self.assertEqual(host.default_network_mode,'public' if public else 'tailscale')
                    self.assertEqual(host.tailnet_address,node.address)


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.paths=[]
        async def accept(payload,**kwargs):self.paths.append(kwargs.get('network_mode','public'));return {'type':'answer','sdp':'isolated'}
        async def close():pass
        self.host=SimpleNamespace(active=None,files=None,ice_servers=[{'urls':'stun:example.invalid'}],codec_backends={},audio_factory=None,
            close=close,accept_offer=accept,network_modes=frozenset(('public','tailscale')),default_network_mode='public')
        self.runner=web.AppRunner(local_app(self.host,public_origin='https://public.example.com',tailnet_origin='https://node.example.ts.net',viewer_origin='https://viewer.example.com'))
        await self.runner.setup();site=web.TCPSite(self.runner,'127.0.0.1',0);await site.start()
        self.url='http://127.0.0.1:'+str(self.runner.addresses[0][1]);self.client=ClientSession()

    async def asyncTearDown(self):await self.client.close();await self.runner.cleanup()

    async def test_private_api_omits_public_ice_and_uses_explicit_offer_path(self):
        async with self.client.get(self.url+'/api/ice') as response:self.assertTrue((await response.json())['iceServers'])
        headers={'X-Remmie-Access':'tailscale','Origin':'https://viewer.example.com'}
        async with self.client.get(self.url+'/api/ice',headers=headers) as response:
            self.assertEqual((await response.json())['iceServers'],[]);self.assertEqual(response.headers['Access-Control-Allow-Origin'],headers['Origin'])
        async with self.client.post(self.url+'/api/offer',headers=headers,json={'type':'offer','sdp':'isolated'}) as response:self.assertEqual(response.status,200)
        self.assertEqual(self.paths,['tailscale'])

    async def test_hosted_html_hints_only_the_corresponding_configured_endpoint(self):
        async with self.client.get(self.url+'/') as response:text=await response.text()
        self.assertIn('content="https://public.example.com"',text)
        async with self.client.get(self.url+'/',headers={'X-Remmie-Access':'tailscale'}) as response:text=await response.text()
        self.assertIn('content="https://node.example.ts.net"',text);self.assertNotIn('content="https://public.example.com"',text)

    async def test_unconfigured_path_and_untrusted_origins_are_rejected(self):
        self.host.network_modes=frozenset(('public',))
        async with self.client.get(self.url+'/api/ice',headers={'X-Remmie-Access':'tailscale'}) as response:self.assertEqual(response.status,503)
        async with self.client.get(self.url+'/api/ice',headers={'Origin':'https://arbitrary.example'}) as response:self.assertEqual(response.status,403)


if __name__=='__main__':unittest.main()
