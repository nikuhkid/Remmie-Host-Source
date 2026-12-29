"""Owned HTTPS/HTTP2/CORS browser fixture; no live host, desktop or WAN traffic."""
import asyncio,base64,hashlib,ipaddress,json,os,re,socket,ssl,subprocess,tempfile
from datetime import datetime,timedelta,timezone
from pathlib import Path

import argparse,sys
PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT))
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--work-root',type=Path,required=True)
parser.add_argument('--caddy',type=Path,required=True)
parser.add_argument('--edge',type=Path,default=Path(r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'))
args=parser.parse_args()
WORK=args.work_root.resolve();WORK.mkdir(parents=True,exist_ok=True)
EDGE=args.edge;CADDY=args.caddy
PASSWORD='isolated-speed-fixture-only'
from aiohttp import ClientSession,ClientTimeout,web
from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from av import VideoFrame
class Pattern:
    def __init__(self, frames):
        self.frames = frames

    def grab(self):
        self.frames.append(1)
        frame = VideoFrame(320, 180, "yuv420p")
        for plane, value in zip(frame.planes, (145, 54, 34)):
            plane.update(bytes([value]) * plane.buffer_size)
        return frame, (0, 0, 1920, 1080)

    def close(self):
        pass


async def listen(app, address="127.0.0.1", port=0, tls=None):
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, address, port, ssl_context=tls)
    await site.start()
    scheme = "https" if tls else "http"
    return runner, f"{scheme}://{address}:{runner.addresses[0][1]}"


class Browser:
    def __init__(self, socket):
        self.socket = socket
        self.request_id = 0

    async def call(self, method, **params):
        self.request_id += 1
        await self.socket.send_json({"id": self.request_id, "method": method, "params": params})
        while True:
            reply = await self.socket.receive_json(timeout=10)
            if reply.get("id") == self.request_id:
                if "error" in reply:
                    raise AssertionError(reply["error"])
                return reply.get("result", {})

    async def eval(self, expression):
        result = await self.call("Runtime.evaluate", expression=expression, returnByValue=True)
        if "exceptionDetails" in result:
            raise AssertionError(result["exceptionDetails"].get("text", "JavaScript error"))
        return result["result"].get("value")

    async def wait(self, expression, timeout=16):
        async with asyncio.timeout(timeout):
            while True:
                result = await self.eval(expression)
                if result:
                    return result
                await asyncio.sleep(0.10)

    async def enter_password(self, value):
        # Explicit fixture destination for viewer versions requiring a server field.
        await self.eval("(() => { const field = document.querySelector('#server'); if (field && !field.value) "
                        "field.value = new URL(location.href).searchParams.get('signal') || location.origin; })()")
        await self.eval(
            f"document.querySelector('#password').value = {json.dumps(value)};"
            "document.querySelector('#connect-form').requestSubmit();"
        )

    async def press(self, kind, **fields):
        await self.call("Input.dispatchKeyEvent", type=kind, **fields)


async def close_owned_browser(profile, process=None):
    """Edge can outlive its launcher; close only this validated fixture root."""
    profile=Path(profile).resolve()
    if profile.parent.parent != WORK or profile.name!='browser' or not profile.parent.name.startswith('remmie-'):
        raise ValueError('Refusing cleanup outside an owned Remmie fixture')
    script=PROJECT/'tests/Close-OwnedBrowser.ps1'
    shell=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
    result=await asyncio.to_thread(subprocess.run,[str(shell),'-NoProfile','-ExecutionPolicy','Bypass','-File',str(script),
        '-WorkRoot',str(WORK),'-FixtureProfile',str(profile)],capture_output=True,text=True,creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:raise RuntimeError('Owned browser cleanup failed: '+result.stderr.strip())
    if process and process.poll() is None:process.terminate();process.wait(timeout=5)
    return json.loads(result.stdout)


async def browser_socket(client, profile):
    port_path = profile / "DevToolsActivePort"
    async with asyncio.timeout(15):
        while not port_path.exists():
            await asyncio.sleep(0.1)
        port = port_path.read_text().splitlines()[0]
        async with client.get(f"http://127.0.0.1:{port}/json/list") as response:
            targets = await response.json()
    url = next(target["webSocketDebuggerUrl"] for target in targets if target["type"] == "page")
    return client.ws_connect(url)



from remmie.session import DesktopHost,Password
from remmie.signaling import local_app,add_viewer_routes


def test_certificate(folder):
    key=ec.generate_private_key(ec.SECP256R1());now=datetime.now(timezone.utc)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Remmie isolated speed-test fixture')])
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
        .not_valid_after(now+timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),critical=False)
        .sign(key,hashes.SHA256()))
    cert_path=folder/'fixture-cert.pem';key_path=folder/'fixture-key.pem'
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(cert_path,key_path)
    pin=base64.b64encode(hashlib.sha256(key.public_key().public_bytes(serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo)).digest()).decode()
    return context,cert_path,key_path,pin


async def wait_for(predicate,seconds=8):
    async with asyncio.timeout(seconds):
        while not predicate():await asyncio.sleep(.02)


async def main():
    folder=Path(tempfile.mkdtemp(prefix='remmie-speed-probe-',dir=WORK));profile=folder/'browser'
    browser_process=caddy_process=None;host_runner=viewer_runner=None;host=None;browser_cleanup=None
    checks=[];finished=[];frames=[];recorded=[]
    class Input:
        relative_mouse=True
        def apply(self,message,bounds):recorded.append(dict(message))
        def release_all(self):pass
    try:
        tls,cert,key,pin=test_certificate(folder)
        viewer_app=web.Application();add_viewer_routes(viewer_app)
        viewer_runner,viewer_origin=await listen(viewer_app,tls=tls)
        host=DesktopHost(Password(PASSWORD),lambda:Pattern(frames),Input())
        app=local_app(host,viewer_origin=viewer_origin)
        service=host.speed_test;service.seconds=2;service.byte_limit=8*1024**2
        async def observe_finish(request,response):
            if request.path.startswith('/api/speed-test/') and request.path.endswith('/finish') and response.status==200:
                item=service.run.result();finished.append({k:item[k] for k in ('direction','bytes','reserved_bytes','elapsed_seconds','reason','active_requests')})
        app.on_response_prepare.append(observe_finish)
        host_runner,backend=await listen(app)
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1',0));port=reservation.getsockname()[1]
        endpoint=f'https://127.0.0.1:{port}'
        config=folder/'Caddyfile'
        config.write_text('''{
    admin off
    persist_config off
    auto_https disable_redirects
    servers {
        protocols h1 h2
    }
}
'''+endpoint+' {\n    bind 127.0.0.1\n    tls '+json.dumps(cert.as_posix())+' '+json.dumps(key.as_posix())+
            '\n    reverse_proxy '+backend+' {\n        header_up Host '+backend.split('://')[1]+'\n    }\n}\n')
        with (folder/'caddy.local.log').open('w') as log:
            caddy_process=subprocess.Popen([str(CADDY),'run','--config',str(config),'--adapter','caddyfile'],
                stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
        async with ClientSession(timeout=ClientTimeout(total=10)) as client:
            async with asyncio.timeout(8):
                while True:
                    try:
                        async with client.get(endpoint+'/api/health',ssl=False) as response:
                            if response.status==200:break
                    except (OSError,ConnectionError):pass
                    if caddy_process.poll() is not None:raise RuntimeError('Owned Caddy fixture exited')
                    await asyncio.sleep(.05)
            browser_process=subprocess.Popen([str(EDGE),'--headless=new','--remote-debugging-port=0',f'--user-data-dir={profile}',
                '--no-first-run','--disable-background-networking','--disable-sync','--mute-audio','--window-size=1280,1000',
                '--ignore-certificate-errors-spki-list='+pin,'about:blank'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
            async with await browser_socket(client,profile) as socket_connection:
                browser=Browser(socket_connection)
                await browser.call('Network.enable',maxPostDataSize=1)
                await browser.call('Page.navigate',url=viewer_origin)
                await browser.wait("document.readyState==='complete' && !!document.querySelector('#speed-start')")
                assert await browser.eval("document.querySelector('#session-menu').hidden && !/remmie|remote\\s*desktop|webrtc/i.test(document.body.innerText)")
                checks.append('Disconnected page remains neutral; no new visible product or remote-desktop wording')
                await browser.eval(f"document.querySelector('#server').value={json.dumps(endpoint)}")
                await browser.enter_password(PASSWORD)
                await browser.wait("document.querySelector('#status').dataset.state==='connected' && !document.querySelector('#speed-start').disabled",timeout=35)
                assert host.files is None
                checks.append('Speed testing is available after actual WebRTC authentication even with file transfer disabled')
                await browser.eval("document.querySelector('#session-toggle').click();document.querySelector('#performance-panel').open=true;document.querySelector('#speed-start').click()")
                await browser.wait("!document.querySelector('#speed-copy').disabled",timeout=15)
                text=await browser.eval("document.querySelector('#speed-summary').textContent")
                assert 'Incomplete:' not in text,text
                assert 'Download · host → viewer:' in text and 'Upload · viewer → host:' in text,text
                assert 'HTTP protocol: h2' in text,text
                assert len(finished)==2 and all(x['bytes']==8*1024**2 and x['active_requests']==0 for x in finished),finished
                checks.append('Actual browser completes both receiver-counted HTTPS directions through Caddy HTTP/2 with real cross-origin preflights')
                await browser.eval("Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async value=>{globalThis.fixtureCopied=value}}});document.querySelector('#speed-copy').click()")
                await browser.wait("typeof fixtureCopied==='string'")
                assert await browser.eval("fixtureCopied===document.querySelector('#speed-summary').textContent")
                assert 'fixture-speed' not in text
                checks.append('Copy speed result exports the visible bounded result into an isolated clipboard stub, without touching the Windows clipboard')
                await browser.eval("document.querySelector('#speed-summary').scrollIntoView({block:'end'})")
                shot=await browser.call('Page.captureScreenshot',format='png')
                screenshot=folder/'speed-result.png';screenshot.write_bytes(base64.b64decode(shot['data']))
                service.seconds=3
                await browser.call('Network.emulateNetworkConditions',offline=False,latency=10,downloadThroughput=256000,uploadThroughput=256000)
                before=len(frames)
                await browser.eval("document.querySelector('#speed-start').click()")
                await browser.wait("!document.querySelector('#speed-cancel').disabled && document.querySelector('#speed-summary').textContent.includes('Download:')")
                assert await browser.eval("document.querySelector('#stream-profile').disabled && document.querySelector('#video-codec').disabled && document.querySelector('#performance-start').disabled")
                await browser.eval("document.querySelector('#desktop').focus()")
                await browser.press('rawKeyDown',key='F8',code='F8',windowsVirtualKeyCode=119)
                await browser.press('keyUp',key='F8',code='F8',windowsVirtualKeyCode=119)
                await wait_for(lambda:any(e.get('code')=='F8' for e in recorded))
                assert len(frames)>before
                checks.append('Synthetic desktop media and actual browser control-channel input continue during a throttled test; mode changes and competing measurements are disabled')
                await browser.eval("document.querySelector('#speed-cancel').click()")
                await browser.wait("document.querySelector('#speed-cancel').disabled && document.querySelector('#speed-summary').textContent.includes('cancelled')",timeout=8)
                await wait_for(lambda:not service.run.tasks)
                assert host.active and host.active.authenticated
                checks.append('Cancel stops transfer workers and host tasks while preserving the connected WebRTC session')
                await browser.eval("document.querySelector('#speed-start').click()")
                await browser.wait("!document.querySelector('#speed-cancel').disabled && document.querySelector('#speed-summary').textContent.includes('Download:')")
                await browser.eval("document.querySelector('#disconnect').click()")
                await wait_for(lambda:host.active is None and not service.run.tasks)
                assert service.run.reason=='session-ended',service.run.reason
                checks.append('Disconnect invalidates speed-test ownership and cancels active host requests')
                await browser.call('Network.emulateNetworkConditions',offline=False,latency=0,downloadThroughput=-1,uploadThroughput=-1)
                host.speed_test=None
                await browser.enter_password(PASSWORD)
                await browser.wait("document.querySelector('#status').dataset.state==='connected'",timeout=35)
                assert await browser.eval("document.querySelector('#speed-start').disabled")
                checks.append('A host that does not advertise the feature keeps the new test disabled')
        result={'scope':'Owned loopback synthetic-media WebRTC session, separate HTTPS viewer origin, private loopback Caddy HTTP/2, dummy data; not a live WAN measurement',
            'passed':checks,'testDirectionByteLimit':8*1024**2,'directionResults':finished,
            'screenshot':str(screenshot),'liveHostChanged':False,'windowsClipboardChanged':False,'nativeInputInjected':False}
    finally:
        if browser_process:browser_cleanup=await close_owned_browser(profile,browser_process)
        if host_runner:await host_runner.cleanup()
        if viewer_runner:await viewer_runner.cleanup()
        if caddy_process and caddy_process.poll() is None:
            caddy_process.terminate();await asyncio.to_thread(caddy_process.wait,5)
        if 'result' in locals():
            result['browserCleanup']=browser_cleanup;result['ownedCaddyStopped']=caddy_process.poll() is not None
            (WORK/'remmie-speedtest-browser.local.json').write_text(json.dumps(result,indent=2))
            print(json.dumps(result),flush=True)


if __name__=='__main__':asyncio.run(main())
