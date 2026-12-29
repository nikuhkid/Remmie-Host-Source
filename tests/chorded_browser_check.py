"""Actual Chromium button events -> WebRTC -> production input policy -> recording Win32 backend."""
import asyncio,json,subprocess,sys,tempfile,traceback
from pathlib import Path
from aiohttp import ClientSession,ClientTimeout
PROJECT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(PROJECT))
from mobile_browser_tools import Browser,EDGE,RecordingInput,browser_socket,listen,close_owned_browser
from mobile_browser_check import Pattern,Clipboard,SilentPlayback,wait_for
from remmie.session import DesktopHost,Password
from remmie.signaling import local_app
from remmie.host_runtime import PolicyInput
from remmie.host_config import defaults

WORK=PROJECT/'chord-fixtures.local';WORK.mkdir(exist_ok=True)
BASELINE='--baseline' in sys.argv

class Chords(RecordingInput):
    def __init__(self):super().__init__();self.transitions=[];self.releases=[]
    def apply(self,message,bounds):
        super().apply(message,bounds)
        if message.get('type')=='button':self.transitions.append({'button':message['button'],'pressed':message['pressed'],'held':sorted(self.buttons)})
    def release_all(self):
        if self.buttons:self.releases.append({'held':sorted(self.buttons),'callers':[f.name for f in traceback.extract_stack()[-7:-1]]})
        super().release_all()

async def main():
    policy=defaults();policy['video']['preferred_codec']='VP8'
    device,clipboard=Chords(),Clipboard()
    host=DesktopHost(Password('isolated-chord-fixture'),Pattern,PolicyInput(device),fps=20,policy=policy,clipboard=clipboard,audio_factory=SilentPlayback)
    runner,url=await listen(local_app(host));profile=Path(tempfile.mkdtemp(prefix='remmie-chord-',dir=WORK))/'browser'
    process=None;checks=[];pointer_events=[]
    try:
        async with ClientSession(timeout=ClientTimeout(total=15)) as client:
            process=subprocess.Popen([str(EDGE),'--headless=new','--remote-debugging-port=0',f'--user-data-dir={profile}',
                '--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-sync','--mute-audio',
                '--autoplay-policy=no-user-gesture-required','--window-size=1100,900','about:blank'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
            async with await browser_socket(client,profile) as socket:
                browser=Browser(socket);await browser.call('Page.enable')
                await browser.call('Page.addScriptToEvaluateOnNewDocument',source="window.fixturePointers=[];window.fixtureReleases=[];window.fixtureErrors=[];const nativeSend=RTCDataChannel.prototype.send;RTCDataChannel.prototype.send=function(raw){try{if(JSON.parse(raw).type==='release')fixtureReleases.push(new Error().stack)}catch{}return nativeSend.call(this,raw)};addEventListener('error',e=>fixtureErrors.push(e.message));Object.defineProperty(navigator,'clipboard',{value:{readText:async()=>'',writeText:async()=>{}}});addEventListener('DOMContentLoaded',()=>{const v=document.querySelector('#desktop');for(const t of ['pointerdown','pointermove','pointerup','gotpointercapture','lostpointercapture','pointercancel'])v.addEventListener(t,e=>fixturePointers.push({type:e.type,button:e.button,buttons:e.buttons}),true)});")
                await browser.call('Page.navigate',url=url);await browser.wait("!!document.querySelector('#password')")
                await browser.call('Page.bringToFront')
                await browser.enter_password('isolated-chord-fixture')
                try:await browser.wait("document.querySelector('#status').dataset.state==='connected'",timeout=25)
                except TimeoutError:
                    raise AssertionError(await browser.eval("({status:document.querySelector('#status').textContent,errors:fixtureErrors})"))
                x,y=await browser.eval("(()=>{const r=document.querySelector('#desktop').getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()")
                async def mouse(kind,button,buttons):
                    await browser.call('Input.dispatchMouseEvent',type=kind,x=x,y=y,button=button,buttons=buttons,clickCount=1)
                await browser.eval("document.querySelector('#desktop').focus()")
                await mouse('mousePressed','right',2);await wait_for(lambda:device.buttons=={2})
                await mouse('mousePressed','left',3);await asyncio.sleep(.15)
                pointer_events=await browser.eval('fixturePointers')
                if BASELINE:
                    assert device.buttons=={2},device.buttons
                    assert any(e['type']=='pointermove' and e['button']==0 and e['buttons']==3 for e in pointer_events)
                    result={'baselineDefectReproduced':True,'browserReportsBothButtons':True,'hostOnlyRightHeld':True,'pointerEvents':pointer_events,'nativeInputInjected':False}
                    (WORK/'baseline.json').write_text(json.dumps(result,indent=2)+'\n','utf-8');print(json.dumps(result),flush=True);return
                assert device.buttons=={0,2},device.buttons
                await mouse('mouseReleased','left',2);await wait_for(lambda:device.buttons=={2})
                await mouse('mouseReleased','right',0);await wait_for(lambda:not device.buttons)
                assert [(t['button'],t['pressed']) for t in device.transitions]==[(2,True),(0,True),(0,False),(2,False)]
                checks.append('Actual Chromium stationary chord events deliver right down, left down/up, then right up without losing aim')
                await mouse('mousePressed','left',1);await mouse('mousePressed','right',3);await wait_for(lambda:device.buttons=={0,2})
                await mouse('mouseReleased','left',2);await wait_for(lambda:device.buttons=={2})
                await mouse('mouseReleased','right',0);await wait_for(lambda:not device.buttons)
                checks.append('Reverse press order and first-button release retain the remaining native button state')
                async def click(selector):
                    await browser.eval(f"document.querySelector({json.dumps(selector)}).scrollIntoView({{block:'center'}})")
                    cx,cy=await browser.eval(f"(()=>{{const r=document.querySelector({json.dumps(selector)}).getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]}})()")
                    await browser.call('Input.dispatchMouseEvent',type='mouseMoved',x=cx,y=cy)
                    await browser.call('Input.dispatchMouseEvent',type='mousePressed',x=cx,y=cy,button='left',buttons=1,clickCount=1)
                    await browser.call('Input.dispatchMouseEvent',type='mouseReleased',x=cx,y=cy,button='left',buttons=0,clickCount=1)
                await click('#session-toggle');await click('#fullscreen')
                await browser.wait("document.fullscreenElement && document.pointerLockElement===document.querySelector('#desktop') && document.querySelector('#relative').getAttribute('aria-pressed')==='true'")
                await asyncio.sleep(.3)
                x,y=await browser.eval("(()=>{const r=document.querySelector('#desktop').getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()")
                start=len(device.transitions)
                await mouse('mousePressed','right',2)
                for _ in range(2):
                    await mouse('mousePressed','left',3);await wait_for(lambda:device.buttons=={0,2})
                    await mouse('mouseReleased','left',2);await wait_for(lambda:device.buttons=={2})
                await mouse('mouseReleased','right',0);await wait_for(lambda:not device.buttons)
                assert [(t['button'],t['pressed']) for t in device.transitions[start:]]==[(2,True),(0,True),(0,False),(0,True),(0,False),(2,False)]
                checks.append('Real pointer lock preserves a held right button across repeated fire without cursor movement')
                await mouse('mousePressed','right',2);await mouse('mousePressed','left',3);await wait_for(lambda:device.buttons=={0,2})
                old_track=await browser.eval("document.querySelector('#desktop').srcObject.getVideoTracks()[0].id")
                await browser.call('Runtime.evaluate',expression="document.querySelector('#video-codec').value='VP9';document.querySelector('#video-codec').dispatchEvent(new Event('change'))",awaitPromise=True)
                await wait_for(lambda:host.active is not None and host.active.video_codec=='VP9' and host.candidate is None and host.active.presented,timeout=20)
                await browser.wait("document.querySelector('#desktop').srcObject.getVideoTracks()[0].id!=="+json.dumps(old_track))
                await mouse('mouseReleased','left',2)
                try:await wait_for(lambda:device.buttons=={2})
                except TimeoutError:
                    details=await browser.eval("({pointers:fixturePointers,releaseStacks:fixtureReleases,focused:document.activeElement?.id,locked:document.pointerLockElement?.id,status:document.querySelector('#status').textContent})")
                    raise AssertionError({'afterHandover':details,'held':sorted(device.buttons),'nativeTransitions':device.transitions,'releases':device.releases})
                await mouse('mouseReleased','right',0);await wait_for(lambda:not device.buttons)
                checks.append('Actual codec handover retains ownership so releasing fire does not release aim or leave buttons stuck')
                await mouse('mousePressed','right',2);await mouse('mousePressed','left',3);await wait_for(lambda:device.buttons=={0,2})
                await browser.eval("document.querySelector('#disconnect').click()")
                await wait_for(lambda:host.active is None and not device.buttons)
                checks.append('Disconnect releases both held buttons through the production policy')
                assert not clipboard.writes
                result={'checks':checks,'checksPassed':len(checks),'nativeTransitions':device.transitions,
                    'pointerEvents':pointer_events,'pointerLockActuallyAcquired':True,'windowFocusEmulated':False,'nativeInputInjected':False,
                    'clipboardWrites':0,'gameplayAcceptance':'Deferred','hostRestartPerformed':False,'installedHostChanged':False}
                (WORK/'browser-checks.json').write_text(json.dumps(result,indent=2)+'\n','utf-8')
                print(json.dumps({'checksPassed':len(checks),'checks':checks,'pointerLockActuallyAcquired':True,'nativeInputInjected':False}),flush=True)
                await browser.call('Browser.close')
    finally:
        await host.close();await runner.cleanup();await close_owned_browser(WORK,profile,process)

if __name__=='__main__':asyncio.run(main())
