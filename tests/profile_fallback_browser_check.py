"""Generated loopback media, real codec handovers and bounded bandwidth application.

Poor performance is injected as receiver counters; no real WAN quality claim.
"""
import asyncio,base64,hashlib,hmac,json,os,re,secrets,shutil,subprocess,sys,tempfile,time
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from aiohttp import ClientSession,ClientTimeout
from staged_probe_browser_check import GeneratedCapture,RecordedInput,GeneratedAudio
from mobile_browser_tools import Browser,browser_socket,close_owned_browser,listen,EDGE
from all_modes_browser_check import Clipboard,wait_for
from remmie.session import DesktopHost,Password,SessionError
from remmie.signaling import local_app
from remmie.host_config import defaults
from remmie.local_relay import free_port

WORK=ROOT/'evidence/browser';TURN='--turn-tcp' in sys.argv
FULL_HD='--1080p' in sys.argv
PUBLIC='--public' in sys.argv
class Pattern(GeneratedCapture):
    max_width,max_height=(1920,1080) if FULL_HD else (640,360)
    def __init__(self):self.frames=0;self.width,self.height=self.max_width,self.max_height
    def set_resolution(self,w,h):self.width,self.height=min(self.max_width,w),min(self.max_height,h)

BRIDGE="""
globalThis.fixtureProfile={
 state:()=>({route:active?.videoRoute,profile:active?.profile,automatic:active?.automaticProfile,
   presented:!!active?.presented,budget:active?.bandwidthResult?.applied || active?.readyMessage?.bandwidthBudget,
   busy:!!active?.bandwidthRun,peers:fixturePeers.filter(p=>p.connectionState!=='closed').length}),
 bad:()=>{const p=active.profileRecovery;const now=performance.now();p.quietUntil=0;p.nextAllowed=0;
   p.samples=[6000,4000,2000].map(age=>({bad:true,at:now-age}));
   observeProfilePerformance(active,{fps:2,freezes:2,decodeMs:200,jitterBufferMs:300});},
 settle:()=>{active.profileRecovery.quietUntil=Infinity;},
};
"""

async def main():
    WORK.mkdir(parents=True,exist_ok=True)
    folder=Path(tempfile.mkdtemp(prefix='remmie-profiles-',dir=WORK));profile=folder/'browser'
    assets=folder/'viewer';assets.mkdir()
    source_assets=ROOT/('viewer-public' if PUBLIC else 'viewer')
    for name in ('index.html','style.css'):shutil.copy2(source_assets/name,assets/name)
    (assets/'app.js').write_text((source_assets/'app.js').read_text('utf-8')+BRIDGE,encoding='utf-8')
    policy=defaults();policy['video'].update(resolution='1920x1080' if FULL_HD else '640x360',preferred_codec='Auto',bitrate_mbps=20,fps=60)
    host=DesktopHost(Password('isolated-profile-test'),Pattern,RecordedInput(),fps=60,policy=policy,
                     clipboard=Clipboard(),audio_factory=GeneratedAudio)
    process=turn_process=turn_log=None;server=None;runner=None
    report={'scope':'Real browser decoding, generated media, synthetic poor receiver counters; no WAN or physical input',
            'transport':'loopback TURN/TCP' if TURN else 'direct loopback',
            'resolution':[Pattern.max_width,Pattern.max_height],'publicEntrance':PUBLIC,'checks':[]}
    original_offer=host.accept_offer;failures=[]
    async def offer(payload,**options):
        if failures and payload.get('videoRoute')==failures[0]:
            failures.pop(0);raise SessionError('Isolated codec startup failure',502)
        return await original_offer(payload,**options)
    host.accept_offer=offer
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
        with patch('remmie.signaling.VIEWER_DIR',assets):
            runner,url=await listen(local_app(host))
            async with ClientSession(timeout=ClientTimeout(total=15)) as client:
                process=subprocess.Popen([str(EDGE),'--headless=new','--remote-debugging-port=0',f'--user-data-dir={profile}',
                    '--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-sync',
                    '--mute-audio','--autoplay-policy=no-user-gesture-required','about:blank'],stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
                async with await browser_socket(client,profile) as socket:
                    browser=Browser(socket);await browser.call('Page.enable')
                    await browser.call('Page.addScriptToEvaluateOnNewDocument',source="""
                      window.fixtureErrors=[];window.fixturePeers=[];
                      addEventListener('error',e=>fixtureErrors.push(e.message));
                      Object.defineProperty(document,'hasFocus',{value:()=>true});
                      Object.defineProperty(navigator,'clipboard',{value:{read:async()=>[],readText:async()=>'',writeText:async()=>{}}});
                      Object.defineProperty(navigator.mediaCapabilities,'decodingInfo',{value:async()=>({supported:true,smooth:true})});
                      const NativePeer=window.RTCPeerConnection;window.RTCPeerConnection=class extends NativePeer{constructor(config){
                        super(window.fixtureTurn?{...config,iceServers:[fixtureTurn],iceTransportPolicy:'relay'}:config);fixturePeers.push(this)}};
                    """+f'window.fixtureTurn={json.dumps(server)};')
                    async def state():return await browser.eval('fixtureProfile.state()')
                    async def ready(route):
                        try:
                            await wait_for(lambda:host.active and host.active.authenticated and host.active.presented and host.active.video_route==route,35)
                            await browser.wait(f"fixtureProfile.state().route==={json.dumps(route)} && fixtureProfile.state().presented",10)
                            await browser.wait('!fixtureProfile.state().busy && !!fixtureProfile.state().budget',20)
                        except Exception:
                            report['failure']=await browser.eval("({state:fixtureProfile.state(),status:document.querySelector('#status').textContent,codec:document.querySelector('#codec-status').textContent,bandwidth:document.querySelector('#bandwidth-summary').textContent,errors:fixtureErrors})")
                            raise
                    async def change(id,value):
                        await browser.eval(f"document.querySelector('#{id}').value={json.dumps(value)};document.querySelector('#{id}').dispatchEvent(new Event('change'))")
                    def checked(text):report['checks'].append(text);print('PASS '+text,flush=True)
                    await browser.call('Page.navigate',url=url)
                    if PUBLIC:
                        await browser.wait("document.querySelectorAll('#breach-matrix button').length===36",30)
                        assert await browser.eval("document.querySelector('#connection-card').hidden && document.querySelector('#connection-card').inert")
                        cells=await browser.eval("[...document.querySelectorAll('#breach-matrix button')].map(x=>x.textContent.trim())")
                        boards=json.loads(re.search(r'const BREACH_BOARDS = (.*?);\n',(source_assets/'app.js').read_text('utf-8')).group(1))
                        board=next(b for b in boards if b['cells']==cells)
                        solutions=json.loads(Path(os.environ['REMMIE_BOARD_FIXTURE']).read_text())
                        solution=next(s for s in solutions if s['id']==board['id'])['path']
                        for cell in solution:
                            assert await browser.eval(f"(()=>{{const b=document.querySelector('[data-cell=\"{cell}\"]');if(b.disabled)return false;b.click();return true}})()")
                        await browser.wait("!document.querySelector('#breach-gate')",25)
                        checked('Preserved public entrance unlocks normally before the connection form')
                    await browser.wait("document.readyState==='complete' && window.fixtureProfile")
                    failures.append('h264-software')
                    await browser.enter_password('isolated-profile-test');await ready('vp9')
                    checked('Cold General encoder setup failure advances to VP9 on the same connection path')
                    assert host.active.encoder.network_ceiling and host.active.encoder.network_ceiling<=20_000_000
                    checked('Authenticated automatic bandwidth probe applied an owner-bounded encoder ceiling')
                    await browser.eval('fixtureProfile.settle()')
                    await change('stream-profile','gaming');await ready('h264-hardware')
                    assert host.active.automatic_profile and 'NVENC' in host.active.video_backend
                    budget=host.active.bandwidth_budget['bps']
                    checked('Gaming begins with real NVENC H264')
                    for route in ('av1','h264-software','vp9'):
                        old=host.active
                        await browser.eval('fixtureProfile.bad()');await ready(route)
                        await wait_for(lambda:old.close_task and old.close_task.done() and host.candidate is None,10)
                        assert host.active.bandwidth_budget['bps']<=budget
                        checked(f'Sustained-counter trigger commits {route}; previous peer closes and measured ceiling survives')
                    old=host.active;await browser.eval('fixtureProfile.bad()');await asyncio.sleep(.3)
                    assert host.active is old
                    checked('Terminal VP9 does not loop or use VP8')
                    await change('stream-profile','office');await ready('vp9');await browser.eval('fixtureProfile.settle()')
                    old=host.active;await browser.eval('fixtureProfile.bad()');await asyncio.sleep(.3);assert host.active is old
                    assert round(1/host.active.track.interval)==30
                    checked('Office stays VP9 with a 30 FPS ceiling even after synthetic poor samples')
                    await change('stream-profile','media');await ready('av1');await browser.eval('fixtureProfile.settle()')
                    checked('Media starts AV1 at its supported geometry/FPS')
                    await change('stream-profile','general');await ready('h264-software');await browser.eval('fixtureProfile.settle()')
                    assert 'libx264' in host.active.video_backend
                    checked('General starts real software H264')
                    if PUBLIC:
                        await change('stream-profile','gaming');await ready('h264-hardware');await browser.eval('fixtureProfile.settle()')
                        old=host.active;failures.append('av1')
                        await browser.eval('fixtureProfile.bad()');await ready('h264-software')
                        assert not failures and old.close_task
                        checked('Failed AV1 candidate keeps the old stream until the next software-H264 replacement commits')
                    await change('video-codec','H264-hardware');await ready('h264-hardware')
                    assert not host.active.automatic_profile and 'NVENC' in host.active.video_backend
                    checked('Explicit H264 Hardware uses NVENC and pauses profile recovery')
                    await change('video-codec','H264');await ready('h264-software')
                    assert not host.active.automatic_profile and 'libx264' in host.active.video_backend
                    checked('Explicit H264 Software uses libx264 and pauses profile recovery')
                    await change('video-codec','VP8');await ready('vp8')
                    assert not host.active.automatic_profile
                    checked('VP8 remains explicitly selectable and pauses automatic fallback')
                    stats=await browser.eval("(async()=>{const s=await fixturePeers.at(-1).getStats();const p=[...s.values()].find(x=>x.type==='candidate-pair'&&x.nominated&&x.state==='succeeded');return {candidateType:s.get(p?.localCandidateId)?.candidateType,errors:fixtureErrors,peers:fixtureProfile.state().peers};})()")
                    assert not stats['errors'],stats
                    assert stats['peers']==1,stats
                    if TURN:assert stats['candidateType']=='relay',stats
                    report['transportStats']=stats;checked('One live browser peer remains; no browser script errors')
    finally:
        try:await host.close()
        finally:
            if runner:await runner.cleanup()
            try:
                if process:await close_owned_browser(WORK,profile,process)
            finally:
                if turn_process and turn_process.poll() is None:turn_process.terminate();turn_process.wait(timeout=5)
                if turn_log:turn_log.close()
                report['ownedProcessesClosed']=True
                name='profile-fallback-public.json' if PUBLIC else 'profile-fallback-'+('turn' if TURN else 'direct')+('-1080p' if FULL_HD else '')+'.json'
                (ROOT/'evidence'/name).write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))

if __name__=='__main__':
    with patch('aioice.ice.get_host_addresses',return_value=['127.0.0.1']):asyncio.run(main())
