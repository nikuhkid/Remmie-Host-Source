"""Owned loopback browser: generated AV1/audio only, recorded input, no desktop capture."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import base64
import hashlib
import hmac
import secrets
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from aiohttp import ClientSession, ClientTimeout
from aiortc import AudioStreamTrack
from av import VideoFrame, AudioFrame
from remmie.session import DesktopHost, Password
from remmie.signaling import local_app
from remmie.host_config import defaults
from remmie.local_relay import free_port
from mobile_browser_tools import Browser, browser_socket, close_owned_browser, listen, EDGE

ROOT=Path(__file__).resolve().parents[1]
WORK=ROOT/'evidence'/'browser'
PASSWORD='isolated-staged-probe-only'
TURN='--turn-tcp' in sys.argv


class GeneratedCapture:
    max_width,max_height=1920,1080
    def __init__(self):self.frames=0;self.width,self.height=1920,1080
    def set_resolution(self,w,h):self.width,self.height=min(w,1920),min(h,1080)
    def grab(self):
        frame=VideoFrame(self.width,self.height,'yuv420p');self.frames+=1
        for plane,value in zip(frame.planes,(60+self.frames%150,90,160)):
            plane.update(bytes([value])*plane.buffer_size)
        return frame,(0,0,1920,1080)
    def close(self):pass


class RecordedInput:
    relative_mouse=True
    def __init__(self):self.events=[]
    def apply(self,message,bounds):self.events.append(message.copy())
    def release_all(self):pass


class GeneratedAudio:
    def __init__(self):self.samples=480
    def set_packet_samples(self,samples):self.samples=samples
    def grab(self):
        frame=AudioFrame(format='s16',layout='stereo',samples=self.samples)
        for plane in frame.planes:plane.update(bytes(plane.buffer_size))
        frame.sample_rate=48000
        return frame,'live'
    def close(self):pass


async def wait_for(predicate,timeout=10):
    async with asyncio.timeout(timeout):
        while not predicate():await asyncio.sleep(.03)


async def main():
    WORK.mkdir(parents=True,exist_ok=True)
    policy=defaults();policy['video'].update(resolution='1920x1080',preferred_codec='AV1',bitrate_mbps=20)
    policy['general']['profile']='gaming'
    recorded=RecordedInput()
    host=DesktopHost(Password(PASSWORD),GeneratedCapture,recorded,fps=60,policy=policy,audio_factory=GeneratedAudio)
    runner,url=await listen(local_app(host));profile=Path(tempfile.mkdtemp(prefix='remmie-staged-',dir=WORK))/'browser'
    turn_process=None;turn_log=None;turn_config=None
    if TURN:
        turn_port=free_port();secret=secrets.token_urlsafe(48)
        username=f'{int(time.time())+3600}:fixture-{secrets.token_hex(16)}'
        credential=base64.b64encode(hmac.new(secret.encode(),username.encode(),hashlib.sha1).digest()).decode()
        turn_config={'urls':f'turn:127.0.0.1:{turn_port}?transport=tcp','username':username,'credential':credential}
        folder=profile.parent
        config=folder/'turn.local.json'
        config.write_text(json.dumps({'admin':{'disabled':True},'apps':{'remmie_turn':{
            'listen':f'127.0.0.1:{turn_port}','relay_address':'127.0.0.1','secret':secret}},
            'logging':{'logs':{'default':{'level':'ERROR'}}}}))
        turn_log=(folder/'turn.log').open('w')
        env={**os.environ,'APPDATA':str(folder/'appdata'),'XDG_CONFIG_HOME':str(folder/'config'),
             'XDG_DATA_HOME':str(folder/'data')}
        turn_process=subprocess.Popen([r'C:\Program Files\RemmieHost\remmie-relay.exe','run','--config',str(config)],
            stdout=turn_log,stderr=subprocess.STDOUT,env=env,creationflags=subprocess.CREATE_NO_WINDOW)
        async with asyncio.timeout(5):
            while True:
                try:
                    reader,writer=await asyncio.open_connection('127.0.0.1',turn_port)
                    writer.close();await writer.wait_closed();break
                except OSError:await asyncio.sleep(.05)
    process=None;browser=None;checks=[];result={'scope':'Generated loopback media; no physical desktop/input or WAN',
        'capabilityAnswers':'Controlled predictions; real browser decoding and data channels',
        'transportFixture':'TURN/TCP media; direct loopback startup' if TURN else 'direct loopback', 'checks':checks}
    async def wait_ready():
        async with asyncio.timeout(30):
            while True:
                state=await browser.eval("({status:document.querySelector('#status')?.textContent,errors:window.fixtureErrors,width:document.querySelector('#desktop')?.videoWidth,ready:document.querySelector('#desktop')?.videoWidth===1920 && !document.querySelector('#bandwidth-start')?.disabled})")
                result['lastPage']=state
                if state['ready']:return
                await asyncio.sleep(.1)
    try:
        async with ClientSession(timeout=ClientTimeout(total=12)) as client:
            process=subprocess.Popen([str(EDGE),'--headless=new','--remote-debugging-port=0',f'--user-data-dir={profile}',
                '--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-sync',
                '--mute-audio','--autoplay-policy=no-user-gesture-required','about:blank'],
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
            async with await browser_socket(client,profile) as socket:
                browser=Browser(socket);await browser.call('Page.enable')
                await browser.call('Page.addScriptToEvaluateOnNewDocument',source="""
                    window.fixtureErrors=[];window.fixtureMixed=false;
                    window.fixtureClipboardText='';
                    Object.defineProperty(navigator,'clipboard',{value:{readText:async()=>fixtureClipboardText,
                      writeText:async text=>{fixtureClipboardText=text;}}});
                    window.fixturePeers=[];const NativePeer=window.RTCPeerConnection;
                    window.RTCPeerConnection=class extends NativePeer{constructor(config){
                      super(window.fixtureTurn?{...config,iceServers:[fixtureTurn],iceTransportPolicy:'relay'}:config);
                      fixturePeers.push(this)}};
                    addEventListener('error',e=>fixtureErrors.push(e.message));
                    Object.defineProperty(navigator.mediaCapabilities,'decodingInfo',{value:async config=>({
                      supported:!fixtureMixed || config.video.width<1920 || config.video.framerate<=30,smooth:true})});
                """+f'window.fixtureTurn={json.dumps(turn_config)};')
                await browser.call('Page.navigate',url=url)
                await browser.wait("document.readyState==='complete' && document.querySelector('#connect-form')")
                await browser.enter_password(PASSWORD)
                print('Browser fixture connecting to generated-media host',flush=True)
                await wait_ready()
                await wait_for(lambda:host.active and host.active.authenticated)
                owner=host.active
                assert owner.video_codec=='AV1' and owner.video_limits['fps']==60
                assert owner.encoder.maximum==20_000_000
                assert owner.encoder.source.maximum==20_000_000
                checks.append('AV1 1080p60 selected; real NVENC/browser video decode; 20 Mbps permitted ceiling')
                print(checks[-1],flush=True)
                frames_before=await browser.eval("document.querySelector('#desktop').getVideoPlaybackQuality().totalVideoFrames")
                await browser.eval("document.querySelector('#bandwidth-start').click()")
                await wait_for(lambda:getattr(host,'bandwidth_probe_owner',None) is not None)
                await browser.eval("document.querySelector('#desktop').focus()")
                await browser.press('keyDown',key='q',code='KeyQ',windowsVirtualKeyCode=81)
                await browser.press('keyUp',key='q',code='KeyQ',windowsVirtualKeyCode=81)
                await browser.wait("document.querySelector('#bandwidth-summary').textContent.includes('Provisional video budget:')",12)
                assert host.active is owner and host.active.authenticated
                assert any(e.get('code')=='KeyQ' for e in recorded.events),recorded.events
                result['bandwidthSummary']=await browser.eval("document.querySelector('#bandwidth-summary').textContent")
                result['mediaStats']=await browser.eval("""(async()=>{const pc=[...document.querySelector('#desktop').srcObject.getVideoTracks()];
                  const stats=await fixturePeers.at(-1).getStats();const audio=[...stats.values()].find(s=>s.type==='inbound-rtp' && s.kind==='audio');
                  const pair=[...stats.values()].find(s=>s.type==='candidate-pair' && s.nominated && s.state==='succeeded');
                  return {width:document.querySelector('#desktop').videoWidth,height:document.querySelector('#desktop').videoHeight,
                    videoFrames:document.querySelector('#desktop').getVideoPlaybackQuality().totalVideoFrames,
                    audioSamples:audio?.totalSamplesReceived || 0,
                    localCandidateType:stats.get(pair?.localCandidateId)?.candidateType,
                    audioTracks:document.querySelector('#desktop-audio')?.srcObject?.getAudioTracks().length || 0};})()""")
                assert result['mediaStats']['videoFrames']>frames_before+3
                assert result['mediaStats']['audioSamples']>0
                if TURN:assert result['mediaStats']['localCandidateType']=='relay'
                checks.append('Bounded same-peer bandwidth measurement completed while real video and recorded key input continued')
                print(checks[-1],flush=True)
                host.bandwidth_probe_last=float('-inf')  # Only this disposable fixture bypasses the production cooldown.
                await browser.eval("document.querySelector('#bandwidth-start').click()")
                await wait_for(lambda:getattr(host,'bandwidth_probe_owner',None) is not None)
                await browser.eval("document.querySelector('#bandwidth-cancel').click()")
                await browser.wait("document.querySelector('#bandwidth-summary').textContent.includes('cancelled')")
                await wait_for(lambda:getattr(host,'bandwidth_probe_owner',None) is None)
                assert host.active is owner
                checks.append('Cancel released the bandwidth slot and retained the media peer')
                # Refresh only the disposable viewer, then probe the mixed capability matrix.
                await browser.eval("document.querySelector('#disconnect').click()")
                await wait_for(lambda:host.active is None)
                await browser.call('Page.navigate',url=url)
                await browser.wait("document.readyState==='complete' && document.querySelector('#connect-form')")
                await browser.eval('window.fixtureMixed=true')
                await browser.enter_password(PASSWORD)
                await wait_ready()
                assert host.active.video_limits['fps']==30 and round(1/host.active.track.interval)==30
                checks.append('1080p30 plus 720p60 predictions selected 1080p30, never untested 1080p60')
                await browser.eval("document.querySelector('#video-resolution').value='1280x720';document.querySelector('#video-resolution').dispatchEvent(new Event('change'))")
                await browser.wait("document.querySelector('#desktop').videoWidth===1280",30)
                await wait_for(lambda:host.active and host.active.video_limits['fps']==60)
                assert host.active.video_limits['level']==8
                checks.append('Warm handover to the separately tested 720p60 / AV1 level 4.0 combination decoded successfully')
                errors=await browser.eval('fixtureErrors');assert not errors,errors
                checks.append('No uncaught page errors')
    except Exception as error:
        result['failure']=repr(error)
        result['host']=dict(active=host.active is not None,authenticated=bool(host.active and host.active.authenticated),
                            codec=host.active.video_codec if host.active else None)
        print(json.dumps(result,indent=2),flush=True)
        raise
    finally:
        try:
            await host.close()
        finally:
            try:await runner.cleanup()
            finally:
                if process:await close_owned_browser(WORK,profile,process)
                if turn_process:
                    turn_process.terminate();turn_process.wait(timeout=5);turn_log.close()
                result['ownedBrowserClosed']=True
                (ROOT/'evidence'/('browser-turn-checks.json' if TURN else 'browser-checks.json')).write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,indent=2))


if __name__=='__main__':
    with patch('aioice.ice.get_host_addresses',return_value=['127.0.0.1']):asyncio.run(main())
