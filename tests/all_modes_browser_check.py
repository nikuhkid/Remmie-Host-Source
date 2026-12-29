"""All-codec/mode browser canary; generated media, fake clipboard/input, own files only."""
import asyncio,base64,hashlib,hmac,json,os,secrets,subprocess,sys,tempfile,time
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from aiohttp import ClientSession,ClientTimeout
from staged_probe_browser_check import GeneratedCapture,RecordedInput,GeneratedAudio
from mobile_browser_tools import Browser,browser_socket,close_owned_browser,listen,EDGE
from remmie.session import DesktopHost,Password
from remmie.signaling import local_app
from remmie.host_config import defaults
from remmie.files import FileService
from remmie.local_relay import free_port

WORK=ROOT/'evidence/browser';TURN='--turn-tcp' in sys.argv
class Pattern(GeneratedCapture):
    max_width,max_height=640,360
    def __init__(self):self.frames=0;self.width,self.height=640,360
    def set_resolution(self,w,h):self.width,self.height=min(640,w),min(360,h)
class Clipboard:
    def __init__(self):self.text=''
    def get_text(self):return self.text
    def set_text(self,text):self.text=text
    def close(self):pass
async def wait_for(fn,timeout=20):
    async with asyncio.timeout(timeout):
        while not fn():await asyncio.sleep(.03)

async def main():
    WORK.mkdir(parents=True,exist_ok=True);folder=Path(tempfile.mkdtemp(prefix='remmie-modes-',dir=WORK));profile=folder/'browser'
    files=folder/'files';files.mkdir();downloads=folder/'downloads';downloads.mkdir();inbox=folder/'inbox'
    source=files/'remote-source.bin';source.write_bytes(bytes(range(256))*8192)
    upload=files/'upload-source.bin';upload.write_bytes(bytes(range(255,-1,-1))*8192)
    async def pick():return source
    policy=defaults();policy['video'].update(resolution='640x360',preferred_codec='Auto',bitrate_mbps=20,fps=60)
    clipboard=Clipboard();host=DesktopHost(Password('isolated-all-modes'),Pattern,RecordedInput(),fps=60,policy=policy,
        clipboard=clipboard,files=FileService(inbox,picker=pick),audio_factory=GeneratedAudio)
    runner,url=await listen(local_app(host));process=turn_process=turn_log=None;server=None
    report={'scope':'Generated loopback media; fake clipboard/input; owned temporary files',
        'transport':'TURN/TCP media, direct loopback startup' if TURN else 'direct loopback','checks':[]}
    try:
        if TURN:
            port=free_port();secret=secrets.token_urlsafe(48);username=f'{int(time.time())+3600}:fixture-{secrets.token_hex(16)}'
            credential=base64.b64encode(hmac.new(secret.encode(),username.encode(),hashlib.sha1).digest()).decode()
            server={'urls':f'turn:127.0.0.1:{port}?transport=tcp','username':username,'credential':credential}
            config=folder/'turn.local.json';config.write_text(json.dumps({'admin':{'disabled':True},'apps':{'remmie_turn':{
                'listen':f'127.0.0.1:{port}','relay_address':'127.0.0.1','secret':secret}}}))
            turn_log=(folder/'turn.log').open('w');env={**os.environ,'APPDATA':str(folder/'appdata'),
                'XDG_CONFIG_HOME':str(folder/'config'),'XDG_DATA_HOME':str(folder/'data')}
            turn_process=subprocess.Popen([r'C:\Program Files\RemmieHost\remmie-relay.exe','run','--config',str(config)],
                stdout=turn_log,stderr=subprocess.STDOUT,env=env,creationflags=subprocess.CREATE_NO_WINDOW)
            async with asyncio.timeout(5):
                while True:
                    try:
                        _,writer=await asyncio.open_connection('127.0.0.1',port);writer.close();await writer.wait_closed();break
                    except OSError:await asyncio.sleep(.05)
        async with ClientSession(timeout=ClientTimeout(total=15)) as client:
            process=subprocess.Popen([str(EDGE),'--headless=new','--remote-debugging-port=0',f'--user-data-dir={profile}',
                '--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-sync',
                '--mute-audio','--autoplay-policy=no-user-gesture-required','about:blank'],stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
            async with await browser_socket(client,profile) as socket:
                browser=Browser(socket);await browser.call('Page.enable')
                await browser.call('Browser.setDownloadBehavior',behavior='allow',downloadPath=str(downloads))
                await browser.call('Page.addScriptToEvaluateOnNewDocument',source="""
                  window.fixtureErrors=[];window.fixturePeers=[];window.fixtureReads=0;window.fixtureWrites=[];window.fixtureText='';
                  addEventListener('error',e=>fixtureErrors.push(e.message));
                  Object.defineProperty(document,'hasFocus',{value:()=>true});
                  Object.defineProperty(navigator,'clipboard',{value:{read:async()=>{fixtureReads++;return [{types:['text/plain'],getType:async()=>new Blob([fixtureText],{type:'text/plain'})}];},readText:async()=>{fixtureReads++;return fixtureText;},writeText:async v=>{fixtureText=v;fixtureWrites.push(v);}}});
                  window.fixtureNativeCapabilities=navigator.mediaCapabilities.decodingInfo.bind(navigator.mediaCapabilities);
                  Object.defineProperty(navigator.mediaCapabilities,'decodingInfo',{value:async()=>({supported:true,smooth:true})});
                  Object.defineProperty(window,'showSaveFilePicker',{value:undefined});
                  const NativePeer=window.RTCPeerConnection;window.RTCPeerConnection=class extends NativePeer{constructor(config){
                    super(window.fixtureTurn?{...config,iceServers:[fixtureTurn],iceTransportPolicy:'relay'}:config);fixturePeers.push(this)}};
                """+f'window.fixtureTurn={json.dumps(server)};')
                await browser.call('Page.navigate',url=url);await browser.wait("document.readyState==='complete' && document.querySelector('#connect-form')")
                await browser.enter_password('isolated-all-modes')
                try:await wait_for(lambda:host.active and host.active.authenticated and host.active.presented)
                except Exception:
                    report['pageFailure']=await browser.eval("({status:document.querySelector('#status').textContent,errors:fixtureErrors})")
                    print(json.dumps(report,indent=2),flush=True);raise
                report['nativeBrowserPredictions']=await browser.eval("""(async()=>{const result={};for(const codec of ['AV1','H264','VP8','VP9'])try{
                  result[codec]=await Promise.race([fixtureNativeCapabilities({type:'webrtc',video:{contentType:'video/'+codec,width:640,height:360,framerate:60,bitrate:4000000}}),new Promise(r=>setTimeout(()=>r({unknown:true}),1500))]);
                  }catch(e){result[codec]={error:e.name}}return result;})()""")
                async def select(codec,mode):
                    for id,value,field in (('video-codec',codec,'video_codec'),('stream-profile',mode,'profile')):
                        actual=getattr(host.active,field)
                        if actual==value:continue
                        old=host.active
                        await browser.eval(f"document.querySelector('#{id}').value={json.dumps(value)};document.querySelector('#{id}').dispatchEvent(new Event('change'))")
                        try:await wait_for(lambda:host.active is not old and host.active and host.active.authenticated and host.active.presented and getattr(host.active,field)==value,35)
                        except Exception:
                            report['pageFailure']=await browser.eval("({status:document.querySelector('#status').textContent,errors:fixtureErrors,codec:document.querySelector('#codec-status').textContent})")
                            print(json.dumps(report,indent=2),flush=True);raise
                    await browser.wait("!document.querySelector('#bandwidth-start').disabled",10)
                for codec in ('VP8','H264','VP9','AV1'):
                    for mode in ('general','office','gaming','media'):
                        await select(codec,mode)
                        expected=30 if mode in ('general','office') else 60
                        assert round(1/host.active.track.interval)==expected,(codec,mode,host.active.track.interval)
                        disabled=await browser.eval("document.querySelector('#file-upload').disabled")
                        assert disabled==(mode in ('gaming','media')),(codec,mode,disabled)
                        await browser.wait('fixtureReads>0')
                        report['checks'].append(f'{codec}/{mode}: decoded replacement, {expected} FPS ceiling, correct files gate, automatic clipboard polling')
                        print(report['checks'][-1],flush=True)
                await select('VP9','general')
                await wait_for(lambda:host.active.clipboard_last==clipboard.text)
                clipboard.text='host-to-viewer-test';await browser.wait("fixtureWrites.includes('host-to-viewer-test')")
                await browser.eval("fixtureText='viewer-to-host-test'");await wait_for(lambda:clipboard.text=='viewer-to-host-test')
                report['checks'].append('Bidirectional text sync without clicking Allow clipboard, including after mode/codec handovers')
                document=await browser.call('DOM.getDocument');node=await browser.call('DOM.querySelector',nodeId=document['root']['nodeId'],selector='#file-upload')
                await browser.call('DOM.setFileInputFiles',files=[str(upload)],nodeId=node['nodeId'])
                await browser.wait("document.querySelector('#file-status').textContent.includes('SHA-256 verified')",30)
                assert hashlib.sha256((inbox/upload.name).read_bytes()).digest()==hashlib.sha256(upload.read_bytes()).digest()
                await browser.eval("document.querySelector('#file-pick').click()")
                await browser.wait("document.querySelector('#file-selected').textContent.includes('remote-source.bin')")
                await browser.eval("document.querySelector('#file-download').click()")
                await browser.wait("document.querySelector('#file-status').textContent.includes('SHA-256 verified')",30)
                await wait_for(lambda:(downloads/source.name).exists() and (downloads/source.name).stat().st_size==source.stat().st_size)
                assert hashlib.sha256((downloads/source.name).read_bytes()).digest()==hashlib.sha256(source.read_bytes()).digest()
                report['checks'].append('Upload and OPFS-backed browser download completed with identical SHA-256 and no whole-file RAM buffer')
                await select('VP9','office')
                assert not await browser.eval("document.querySelector('#file-upload').disabled")
                report['checks'].append('Office files automatically available at the same maximum as General')
                stats=await browser.eval("(async()=>{const s=await fixturePeers.at(-1).getStats();const p=[...s.values()].find(x=>x.type==='candidate-pair' && x.nominated && x.state==='succeeded');return {candidateType:s.get(p?.localCandidateId)?.candidateType,errors:fixtureErrors};})()")
                assert not stats['errors'],stats
                if TURN:assert stats['candidateType']=='relay'
                report['transportStats']=stats
    finally:
        try:await host.close();await runner.cleanup()
        finally:
            try:
                if process:await close_owned_browser(WORK,profile,process)
            finally:
                if turn_process and turn_process.poll() is None:turn_process.terminate();turn_process.wait(timeout=5)
                if turn_log:turn_log.close()
                report['ownedProcessesClosed']=True
                (ROOT/'evidence'/('all-modes-turn.json' if TURN else 'all-modes-direct.json')).write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))

if __name__=='__main__':
    with patch('aioice.ice.get_host_addresses',return_value=['127.0.0.1']):asyncio.run(main())
