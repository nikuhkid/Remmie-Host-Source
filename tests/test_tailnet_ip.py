"""Owned TLS/RTC fixture; no daemon/account/router/trust-store modifications."""
import asyncio,json,os,queue,ssl,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import aiohttp
from aiortc import RTCPeerConnection,RTCConfiguration,RTCSessionDescription
from remmie import host_config
from remmie.tailnet import Node,discover,primary_hostname,ipv4,bind_peer
from remmie.direct import caddyfile,run,wait_for_https
from remmie.local_network import ca_file,export_certificate
from remmie.session import DesktopHost,Password

class AddressTests(unittest.TestCase):
    def test_only_tailnet_ipv4_is_an_allowed_numeric_identity(self):
        for value in ('100.64.0.1','100.127.255.254'):self.assertTrue(ipv4(value))
        for value in ('192.168.1.2','8.8.8.8','100.128.0.1','::1','node.example.ts.net'):self.assertFalse(ipv4(value))
        config=host_config.defaults();config['network'].update(mode='tailscale',tailscale_hostname='100.90.80.70')
        self.assertEqual(host_config.validate(config)['network']['tailscale_hostname'],'100.90.80.70')
        config['network']['tailscale_hostname']='8.8.8.8'
        with self.assertRaises(ValueError):host_config.validate(config)

    def test_numeric_configuration_keeps_the_supervisor_on_canonical_trusted_dns(self):
        config=host_config.defaults();config['network'].update(mode='tailscale',tailscale_hostname='100.90.80.70')
        with patch('remmie.tailnet.discover',return_value=Node('node.example.ts.net','100.90.80.70',True)) as discovery:
            self.assertEqual(primary_hostname(config),'node.example.ts.net')
            self.assertEqual(discovery.call_args.kwargs['expected'],'100.90.80.70')

    def test_daemon_discovery_accepts_only_this_nodes_name_or_ip(self):
        with tempfile.TemporaryDirectory() as d:
            exe=Path(d)/'tailscale.exe';exe.touch();calls=[]
            status={'BackendState':'Running','Self':{'Online':True,'DNSName':'node.example.ts.net.'},'TailscaleIPs':['100.90.80.70'],'CertDomains':['node.example.ts.net']}
            def read(args,**kw):calls.append(args[1:]);return SimpleNamespace(returncode=0,stdout=json.dumps({'TCP':{}} if args[1]=='serve' else status))
            for expected in ('node.example.ts.net','100.90.80.70'):
                self.assertEqual(discover(str(exe),expected,run=read).hostname,'node.example.ts.net')
            with self.assertRaisesRegex(ValueError,'does not identify'):discover(str(exe),'100.90.80.71',run=read)
            self.assertTrue(all(c in (['status','--json'],['serve','status','--json']) for c in calls))

    def test_caddy_keeps_dns_manager_and_adds_an_ip_certificate_without_global_trust(self):
        config=caddyfile('node.example.ts.net','100.90.80.70','127.0.0.1:1234',Path('certs'),tailnet=Node('node.example.ts.net','100.90.80.70',True),public=False)
        self.assertIn('get_certificate tailscale',config);self.assertIn('https://100.90.80.70',config)
        self.assertIn('tls internal',config);self.assertIn('skip_install_trust',config)
        self.assertIn('X-Remmie-Endpoint ip',config);self.assertNotIn('issuer acme',config)

    def test_combined_local_and_tailscale_same_ip_does_not_duplicate_the_site(self):
        node=Node('node.example.ts.net','100.90.80.70',True)
        config=caddyfile(node.address,node.address,'127.0.0.1:1234',Path('certs'),tailnet=node,local_address=node.address,public=False)
        self.assertEqual(config.count('https://100.90.80.70 {'),1)

    def test_gui_copy_choices_use_own_node_and_do_not_modify_configuration(self):
        from remmie.host_app import HostApp
        class Value:
            def __init__(self,v):self.v=v
            def get(self):return self.v
        copied=[];notices=[]
        form=SimpleNamespace(vars={('network','tailscale_executable'):Value(''),('network','tailscale_hostname'):Value('100.90.80.70')},events=queue.Queue(),
            root=SimpleNamespace(clipboard_clear=lambda:None,clipboard_append=copied.append),notice=SimpleNamespace(configure=lambda **kw:notices.append(kw['text'])),run=lambda operation:operation())
        with patch('remmie.tailnet.discover',return_value=Node('node.example.ts.net','100.90.80.70',True)):
            for ip in (False,True):HostApp.copy_tailnet(form,ip=ip);form.events.get_nowait()[1]()
        self.assertEqual(copied,['node.example.ts.net','100.90.80.70']);self.assertIn('certificate',notices[-1])
        self.assertEqual(form.vars['network','tailscale_hostname'].get(),'100.90.80.70')

    def test_relay_firewall_rule_is_narrow_and_rollback_preserves_existing_rules(self):
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix='remmie-tailnet-fw-') as folder:
            result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(root/'tests/tailnet_ip_firewall_fixture.ps1'),'-Helper',str(root/'installer/TailscaleIp-Firewall.ps1'),'-Fixture',folder],capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr);self.assertIn('PASS:',result.stdout)

class AliasHttpsTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_certificates_both_origins_and_ip_authenticated_video(self):
        from staged_probe_browser_check import GeneratedCapture,RecordedInput,GeneratedAudio
        class Resolver(aiohttp.abc.AbstractResolver):
            async def resolve(self,host,port=0,family=0):return [{'hostname':host,'host':'127.0.0.1','port':port,'family':2,'proto':0,'flags':0}]
            async def close(self):pass
        with tempfile.TemporaryDirectory(prefix='remmie-tailnet-ip-') as folder:
            state=Path(folder);node=Node('node.example.ts.net','127.0.0.1',True)
            config=host_config.defaults();config['video'].update(resolution='640x360',fps=20,preferred_codec='H264',h264_encoder='software')
            host=DesktopHost(Password('isolated-ip-alias'),GeneratedCapture,RecordedInput(),fps=20,policy=config,audio_factory=GeneratedAudio)
            peer=RTCPeerConnection(RTCConfiguration(iceServers=[]));host.instance_id='aa1122';real_run=subprocess.run
            def adapt(*args,**kw):
                result=real_run(*args,**kw)
                if result.returncode==0 and 'adapt' in args[0]:
                    value=json.loads(result.stdout)
                    # The fixture has no tailnet/real domain: replace only the
                    # DNS certificate manager, keeping both actual site routes.
                    for policy in value['apps']['tls']['automation']['policies']:
                        if policy.pop('get_certificate',None):policy['issuers']=[{'module':'internal'}]
                    result.stdout=json.dumps(value)
                return result
            async def trusted_wait(name,address,process,**kw):await wait_for_https(name,address,process,trust_root=ca_file(state))
            def fixture_bind(peer,address):return bind_peer(peer,address,allow_loopback=True)
            with patch('remmie.direct.subprocess.run',side_effect=adapt),patch('remmie.direct.wait_for_https',side_effect=trusted_wait),patch('remmie.tailnet.bind_peer',side_effect=fixture_bind):
                task=asyncio.create_task(run(node.hostname,Path(r'C:\Program Files\RemmieHost\caddy.exe'),state,None,host,instance_id=host.instance_id,tailnet=node))
                try:
                    async with asyncio.timeout(25):
                        while not ca_file(state).exists():
                            if task.done():await task
                            await asyncio.sleep(.1)
                    context=ssl.create_default_context(cafile=str(ca_file(state)))
                    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=Resolver())) as client:
                        async with asyncio.timeout(25):
                            while True:
                                try:
                                    async with client.get('https://127.0.0.1/api/health',ssl=context) as response:
                                        if response.status==200:break
                                except (aiohttp.ClientError,OSError):pass
                                await asyncio.sleep(.1)
                        for origin in ('https://node.example.ts.net','https://127.0.0.1'):
                            async with client.get(origin+'/',ssl=context) as response:
                                self.assertEqual(response.status,200);self.assertIn('content="'+origin+'"',await response.text())
                            headers={'Origin':origin}
                            async with client.get(origin+'/api/ice',ssl=context,headers=headers) as response:
                                self.assertEqual(response.status,200);self.assertEqual((await response.json())['iceServers'],[])
                                self.assertEqual(response.headers['Access-Control-Allow-Origin'],origin)
                        with self.assertRaises(aiohttp.ClientConnectorCertificateError):await client.get('https://127.0.0.1/api/health')
                        async with client.options('https://127.0.0.1/api/offer',ssl=context,headers={'Origin':'https://nikuhkid.github.io','Access-Control-Request-Private-Network':'true'}) as response:
                            self.assertEqual(response.headers['Access-Control-Allow-Private-Network'],'true')
                        async with client.get('https://127.0.0.1/api/ice',ssl=context,headers={'Origin':'https://arbitrary.invalid'}) as response:self.assertEqual(response.status,403)
                        peer.addTransceiver('video',direction='recvonly');channel=peer.createDataChannel('remmie-control-v1');ready=asyncio.Event();picture=asyncio.Event()
                        @peer.on('track')
                        def track(track):
                            async def receive():
                                frame=await track.recv();self.assertEqual(frame.width,640);picture.set()
                            asyncio.create_task(receive())
                        @channel.on('open')
                        def opened():channel.send(json.dumps({'type':'auth','password':'isolated-ip-alias'}))
                        @channel.on('message')
                        def message(raw):
                            if json.loads(raw).get('type')=='ready':ready.set()
                        bind_peer(peer,'127.0.0.1',allow_loopback=True)
                        await peer.setLocalDescription(await peer.createOffer())
                        async with client.post('https://127.0.0.1/api/offer',ssl=context,json={'type':peer.localDescription.type,'sdp':peer.localDescription.sdp,'codec':'H264','h264Encoder':'software'}) as response:
                            self.assertEqual(response.status,200);answer=await response.json()
                        await peer.setRemoteDescription(RTCSessionDescription(**answer));await asyncio.wait_for(ready.wait(),15);await asyncio.wait_for(picture.wait(),15)
                        self.assertEqual(host.active.network_mode,'tailscale')
                        self.assertEqual(len(export_certificate(state,state/'public.cer')),64)
                        if os.environ.get('REMMIE_TEST_ALIAS_BROWSER')=='1':
                            await peer.close()
                            if host.active:await host.active.close_peer()
                            await self.browser_check(host)
                finally:
                    await peer.close();task.cancel();await asyncio.gather(task,return_exceptions=True)

    async def browser_check(self,host):
        from mobile_browser_tools import Browser,browser_socket,close_owned_browser,EDGE
        root=Path(__file__).resolve().parents[1];work=root/'evidence/browser';work.mkdir(parents=True,exist_ok=True)
        profile=Path(tempfile.mkdtemp(prefix='remmie-tailnet-ip-',dir=work))/'browser'
        process=subprocess.Popen([str(EDGE),'--headless=new','--remote-debugging-port=0',f'--user-data-dir={profile}','--no-first-run','--disable-background-networking','--disable-sync','--mute-audio','--autoplay-policy=no-user-gesture-required','about:blank'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        report={'scope':'Owned loopback Tailscale-alias simulation; internal test DNS certificate replaces the Tailscale manager; generated media; no OS trust changes','checks':[]}
        try:
            async with aiohttp.ClientSession() as client:
                async with await browser_socket(client,profile) as socket:
                    browser=Browser(socket);await browser.call('Page.enable');await browser.call('Security.enable');await browser.call('Security.setIgnoreCertificateErrors',ignore=True)
                    await browser.call('Page.addScriptToEvaluateOnNewDocument',source="window.fixtureErrors=[];addEventListener('error',e=>fixtureErrors.push(e.message));Object.defineProperty(navigator,'clipboard',{value:{read:async()=>[],readText:async()=>'',writeText:async()=>{}}});")
                    await browser.call('Page.navigate',url='https://127.0.0.1/')
                    await browser.wait("document.querySelector('#server')?.value==='https://127.0.0.1'")
                    self.assertTrue(await browser.eval('isSecureContext && !!crypto.subtle'));report['checks'].append('IP viewer keeps its IP endpoint and secure browser APIs')
                    await browser.enter_password('isolated-ip-alias')
                    await browser.wait("document.querySelector('#desktop').videoWidth>0 && document.querySelector('#status').dataset.state==='connected'",30)
                    self.assertTrue(host.active.authenticated);self.assertEqual(host.active.network_mode,'tailscale');report['checks'].append('Browser authenticates and decodes IP video on the Tailscale path')
                    self.assertFalse(await browser.eval('fixtureErrors'));report['checks'].append('No browser script errors')
                    await browser.eval("document.querySelector('#disconnect').click()")
            report['passed']=True
        finally:
            await close_owned_browser(work,profile,process);report['ownedProcessesClosed']=True
            (root/'evidence/tailnet-ip-browser.json').write_text(json.dumps(report,indent=2)+'\n')

if __name__=='__main__':unittest.main()
