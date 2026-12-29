"""Owned browser, generated video/audio and isolated test-certificate acceptance.

No operating-system certificate trust or real desktop/input/clipboard changes.
"""
import asyncio,base64,hashlib,json,ssl,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from aiohttp import ClientSession
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from remmie.direct import run
from remmie.session import DesktopHost,Password
from remmie.host_config import defaults
from remmie.local_network import ca_file
from staged_probe_browser_check import GeneratedCapture,GeneratedAudio,RecordedInput
from mobile_browser_tools import Browser,browser_socket,close_owned_browser,EDGE

async def main():
    work=ROOT/'evidence/browser';work.mkdir(parents=True,exist_ok=True)
    folder=Path(tempfile.mkdtemp(prefix='remmie-lan-',dir=work));profile=folder/'browser';state=folder/'state'
    policy=defaults();policy['video'].update(resolution='640x360',fps=30,preferred_codec='H264',h264_encoder='software')
    host=DesktopHost(Password('isolated-lan-browser'),GeneratedCapture,RecordedInput(),fps=30,policy=policy,audio_factory=GeneratedAudio)
    host.instance_id='001122334455';process=None;report={'scope':'Owned loopback TLS/browser; generated media; no WAN or real input','checks':[]}
    task=asyncio.create_task(run('127.0.0.1',Path(r'C:\Program Files\RemmieHost\caddy.exe'),state,None,host,instance_id=host.instance_id,local_address='127.0.0.1'))
    try:
        async with asyncio.timeout(25):
            while not ca_file(state).is_file():
                if task.done():await task
                await asyncio.sleep(.1)
        context=ssl.create_default_context(cafile=str(ca_file(state)))
        async def certificate():
            reader,writer=await asyncio.open_connection('127.0.0.1',443,ssl=context,server_hostname='127.0.0.1')
            der=writer.get_extra_info('ssl_object').getpeercert(binary_form=True);writer.close();await writer.wait_closed();return der
        async with asyncio.timeout(25):
            while True:
                try:der=await certificate();break
                except OSError:await asyncio.sleep(.1)
        spki=x509.load_der_x509_certificate(der).public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        pin=base64.b64encode(hashlib.sha256(spki).digest()).decode()
        process=subprocess.Popen([str(EDGE),'--headless=new','--remote-debugging-port=0',f'--user-data-dir={profile}',
            '--no-first-run','--disable-background-networking','--disable-sync','--mute-audio',
            '--autoplay-policy=no-user-gesture-required','--ignore-certificate-errors-spki-list='+pin,'about:blank'],
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        async with ClientSession() as client:
            async with await browser_socket(client,profile) as socket:
                browser=Browser(socket);await browser.call('Page.enable')
                await browser.call('Security.enable')
                await browser.call('Security.setIgnoreCertificateErrors',ignore=True)
                await browser.call('Page.addScriptToEvaluateOnNewDocument',source="""
                  window.fixtureErrors=[];addEventListener('error',e=>fixtureErrors.push(e.message));
                  Object.defineProperty(navigator,'clipboard',{value:{read:async()=>[],readText:async()=>'',writeText:async()=>{}}});
                """)
                await browser.call('Page.navigate',url='https://127.0.0.1/')
                try:await browser.wait("!!document.querySelector('#server') && !!document.querySelector('#server').value")
                except Exception:
                    report['failure']=await browser.eval("({url:location.href,title:document.title,ready:document.readyState,server:document.querySelector('#server')?.value,text:document.body?.innerText.slice(0,400),secure:isSecureContext,errors:fixtureErrors,resources:performance.getEntriesByType('resource').map(r=>({name:r.name,duration:r.duration}))})")
                    raise
                assert await browser.eval("isSecureContext && !!crypto.subtle && !!crypto.randomUUID")
                report['checks'].append('Secure context and WebCrypto work in the owned browser with test-certificate acceptance; Python separately verifies the real CA chain')
                assert await browser.eval("document.querySelector('#server').value==='https://127.0.0.1'")
                report['checks'].append('Bundled viewer discovers its DNS-free HTTPS endpoint automatically')
                await browser.enter_password('isolated-lan-browser')
                await browser.wait("document.querySelector('#desktop').videoWidth>0 && document.querySelector('#status').dataset.state==='connected'",30)
                assert host.active and host.active.authenticated and host.active.network_mode=='local'
                report['checks'].append('Password-authenticated browser decodes video over the local IP endpoint')
                assert not await browser.eval('fixtureErrors')
                report['checks'].append('No browser script errors')
                await browser.eval("document.querySelector('#disconnect').click()")
        report['passed']=True
    finally:
        task.cancel();await asyncio.gather(task,return_exceptions=True)
        if process:await close_owned_browser(work,profile,process)
        report['ownedProcessesClosed']=True
        (ROOT/'evidence/lan-browser.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report))

if __name__=='__main__':asyncio.run(main())
