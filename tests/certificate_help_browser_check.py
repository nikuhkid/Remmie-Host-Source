"""Real untrusted TLS fetch in an owned browser; no certificate bypass/trust writes."""
import asyncio,datetime,ipaddress,json,ssl,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from aiohttp import web,ClientSession
from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from mobile_browser_tools import Browser,browser_socket,close_owned_browser,EDGE

async def main():
 work=ROOT/'evidence/browser';work.mkdir(parents=True,exist_ok=True)
 folder=Path(tempfile.mkdtemp(prefix='remmie-help-',dir=work));profile=folder/'browser'
 key=ec.generate_private_key(ec.SECP256R1());name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Owned untrusted TLS fixture')]);now=datetime.datetime.now(datetime.timezone.utc)
 cert=x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(minutes=5)).not_valid_after(now+datetime.timedelta(days=1)).add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),False).sign(key,hashes.SHA256())
 certificate=folder/'test-certificate.pem';private_key=folder/'test-private.key'
 certificate.write_bytes(cert.public_bytes(serialization.Encoding.PEM));private_key.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
 context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(certificate,private_key)
 async def asset(request):return web.FileResponse(ROOT/'viewer'/(request.match_info.get('name') or 'index.html'))
 app=web.Application();app.router.add_get('/',asset);app.router.add_get('/{name:app.js|style.css}',asset)
 app.router.add_get('/api/ice',lambda request:web.json_response({'error':'Fixture access denied'},status=401))
 runner=web.AppRunner(app);await runner.setup();http=web.TCPSite(runner,'127.0.0.1',0);await http.start()
 origin='http://127.0.0.1:'+str(runner.addresses[0][1])
 tls=web.AppRunner(web.Application());await tls.setup();await web.TCPSite(tls,'127.0.0.1',0,ssl_context=context).start()
 untrusted='https://127.0.0.1:'+str(tls.addresses[0][1]);report={'scope':'Owned localhost pages and untrusted HTTPS server; no browser certificate bypass, OS trust changes, media or real input','checks':[]}
 process=subprocess.Popen([str(EDGE),'--headless=new','--remote-debugging-port=0',f'--user-data-dir={profile}','--no-first-run','--disable-background-networking','--disable-sync','--mute-audio','about:blank'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
 try:
  async with ClientSession() as client:
   async with await browser_socket(client,profile) as socket:
    browser=Browser(socket);await browser.call('Page.enable');await browser.call('Page.navigate',url=origin)
    await browser.wait("document.readyState==='complete' && !!document.querySelector('#connection-help')")
    assert await browser.eval("document.querySelector('#connection-help').hidden && !document.querySelector('#server').placeholder")
    report['checks'].append('Anonymous initial form; certificate guidance hidden until an attempt fails')
    await browser.eval("document.querySelector('#server').value="+json.dumps(untrusted)+";document.querySelector('#password').value='fixture-password';document.querySelector('#connect-form').requestSubmit()")
    await browser.wait("!document.querySelector('#connection-help').hidden",30)
    assert await browser.eval("!document.querySelector('[data-certificate-help]').hidden && document.querySelector('[data-tailnet-help]').hidden")
    assert await browser.eval("document.querySelector('#connection-help a').href==="+json.dumps(untrusted+'/'))
    assert not await browser.eval("document.querySelector('#connection-help').innerText.includes('fixture-password')")
    report['checks'].append('Real browser certificate rejection shows private-certificate guidance without diagnosing the exact cause or exposing a password')
    await browser.eval("document.querySelector('#connection-help-dismiss').click()")
    assert await browser.eval("document.querySelector('#connection-help').hidden")
    report['checks'].append('Dismiss works')
    await browser.eval("document.querySelector('#server').value="+json.dumps(origin)+";document.querySelector('#server').dispatchEvent(new Event('input'));document.querySelector('#password').value='fixture-password';document.querySelector('#connect-form').requestSubmit()")
    await browser.wait("document.querySelector('#status').innerText.includes('Fixture access denied')",20)
    assert await browser.eval("document.querySelector('#connection-help').hidden")
    report['checks'].append('Server editing clears guidance; a real HTTP denial does not trigger certificate instructions')
  report['passed']=True
 finally:
  await close_owned_browser(work,profile,process);await runner.cleanup();await tls.cleanup();report['ownedProcessesClosed']=True
  (ROOT/'evidence/certificate-help-browser.json').write_text(json.dumps(report,indent=2)+'\n')
 print(json.dumps(report))

if __name__=='__main__':asyncio.run(main())
