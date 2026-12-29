"""Owned Chromium phone/tablet emulation; synthetic video, RAM clipboard, recorded input."""
import asyncio
import base64
import json
import subprocess
import sys
import tempfile
from unittest.mock import patch
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from mobile_browser_tools import Browser, EDGE, RecordingInput, browser_socket, listen, close_owned_browser
from remmie.session import DesktopHost, Password
from remmie.signaling import local_app
from remmie.host_config import defaults
from remmie.host_runtime import PolicyInput
from av import VideoFrame
from aiohttp import ClientSession, ClientTimeout

WORK = PROJECT / 'mobile-fixtures.local'
WORK.mkdir(exist_ok=True)
PASSWORD = 'isolated-mobile-fixture-only'


class Pattern:
    max_width, max_height = 1280, 720
    def grab(self):
        frame = VideoFrame(640, 360, 'yuv420p')
        for plane, value in zip(frame.planes, (65, 145, 110)):
            plane.update(bytes([value]) * plane.buffer_size)
        return frame, (0, 0, 1920, 1080)
    def set_resolution(self, width, height): pass
    def close(self): pass


class SilentPlayback:
    def __init__(self):self.samples=960
    def set_packet_samples(self,samples):self.samples=samples
    def grab(self):
        from remmie.audio import silence
        return silence(self.samples),'capturing'
    def close(self):pass


class Clipboard:
    def __init__(self): self.text = ''; self.writes = []
    def set_text(self, text): self.text = text; self.writes.append(text)
    def get_text(self): return self.text
    def close(self): pass


async def viewport(browser, width, height):
    await browser.call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=2, mobile=True)
    await browser.call('Emulation.setTouchEmulationEnabled', enabled=True, maxTouchPoints=5)
    await asyncio.sleep(.2)


async def center(browser, selector):
    await browser.eval(f"document.querySelector({json.dumps(selector)}).scrollIntoView({{block:'nearest',inline:'nearest'}})")
    return await browser.eval(f"(()=>{{const r=document.querySelector({json.dumps(selector)}).getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]}})()")


async def touch(browser, kind, points):
    await browser.call('Input.dispatchTouchEvent', type=kind,
                       touchPoints=[{'id': i, 'x': x, 'y': y, 'radiusX': 2, 'radiusY': 2} for i, x, y in points])


async def tap(browser, selector=None, x=None, y=None):
    if selector: x, y = await center(browser, selector)
    await touch(browser, 'touchStart', [(1, x, y)])
    await touch(browser, 'touchEnd', [])
    await asyncio.sleep(.1)


async def screenshot(browser, path):
    shot = await browser.call('Page.captureScreenshot', format='png', captureBeyondViewport=False)
    path.write_bytes(base64.b64decode(shot['data']))


async def wait_for(predicate, timeout=8):
    async with asyncio.timeout(timeout):
        while not predicate(): await asyncio.sleep(.03)


def buttons(recorder):
    return [event for event in recorder.events if event[0] == 'mouse' and event[1] in (2, 4, 8, 16)]


class EditInput(RecordingInput):
    def __init__(self):
        super().__init__();self.edits=[];self.documents={'left':'','right':''};self.focused='left'
    def apply(self,message,bounds):
        if message.get('type')=='button' and message.get('button')==0 and message.get('pressed'):
            self.focused='right' if message.get('x',0)>.5 else 'left'
        super().apply(message,bounds)
    def text_input(self,text='',erase=0,keys=()):
        super().text_input(text=text,erase=erase,keys=keys)
        self.edits.append({'text':text,'erase':erase,'keys':list(keys)})
        value=self.documents[self.focused]
        if erase:value=value[:-erase]
        value+=text.replace('\r\n','\n').replace('\r','\n')
        if list(keys)==['Enter']:value+='\n'
        if list(keys)==['Backspace']:value=value[:-1]
        self.documents[self.focused]=value


async def gesture(browser,starts,ends):
    await touch(browser,'touchStart',[(i+1,x,y) for i,(x,y) in enumerate(starts)])
    await touch(browser,'touchMove',[(i+1,x,y) for i,(x,y) in enumerate(ends)])
    await asyncio.sleep(.08)
    await touch(browser,'touchEnd',[])
    await asyncio.sleep(.1)


async def view_state(browser):
    return await browser.eval("(()=>{const m=new DOMMatrix(getComputedStyle(document.querySelector('#desktop')).transform);return {scale:m.a,x:m.e,y:m.f}})()")


async def main():
    tailnet_fixture='--tailnet-loopback' in sys.argv
    selected_path=patch('aioice.ice.get_host_addresses',return_value=['127.0.0.1']) if tailnet_fixture else None
    if selected_path:selected_path.start()
    policy=defaults();policy['video']['preferred_codec']='VP8'
    recorder,clipboard=EditInput(),Clipboard()
    host=DesktopHost(Password(PASSWORD),Pattern,PolicyInput(recorder),fps=20,policy=policy,clipboard=clipboard,
        audio_factory=SilentPlayback if tailnet_fixture else None)
    if tailnet_fixture:
        host.network_modes=frozenset(('tailscale',));host.default_network_mode='tailscale';host.tailnet_address='127.0.0.1'
    runner,url=await listen(local_app(host))
    profile=Path(tempfile.mkdtemp(prefix='remmie-mobile-v2-',dir=WORK))/'browser'
    process=None;checks=[];layouts=[]
    try:
        async with ClientSession(timeout=ClientTimeout(total=12)) as client:
            process=subprocess.Popen([str(EDGE),'--headless=new','--remote-debugging-port=0',f'--user-data-dir={profile}',
                '--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-sync',
                '--mute-audio','--autoplay-policy=no-user-gesture-required','--window-size=1100,900','about:blank'],
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
            async with await browser_socket(client,profile) as socket:
                browser=Browser(socket);await browser.call('Page.enable');await viewport(browser,390,844)
                await browser.call('Page.addScriptToEvaluateOnNewDocument',source="""window.fixtureErrors=[];window.fixtureClipboardWrites=[];window.fixturePeers=[];
                    const NativePeer=window.RTCPeerConnection;window.RTCPeerConnection=class extends NativePeer{constructor(...a){super(...a);fixturePeers.push(this)}};
                    addEventListener('error',e=>fixtureErrors.push(e.message));Object.defineProperty(navigator,'clipboard',{value:{
                    readText:async()=>'',writeText:async text=>{fixtureClipboardWrites.push(text)}}});""")
                await browser.call('Page.navigate',url=url)
                await browser.wait("document.readyState==='complete' && !!document.querySelector('#password')")
                assert await browser.eval("document.querySelector('#mobile-toolbar').hidden && !/Remmie|remote desktop/i.test(document.body.innerText)")
                checks.append('Anonymous pre-connection page remains unchanged')
                await browser.enter_password(PASSWORD)
                try:await browser.wait("document.querySelector('#status').dataset.state==='connected' && !document.querySelector('#mobile-toolbar').hidden",timeout=25)
                except TimeoutError:raise AssertionError(await browser.eval("({status:document.querySelector('#status').textContent,errors:fixtureErrors})"))
                x,y=await center(browser,'#desktop')
                if tailnet_fixture:
                    await browser.wait("document.querySelector('#route').textContent.includes('Tailscale')")
                    assert 'unverified' in await browser.eval("document.querySelector('#route').textContent")
                    candidates=[line for line in host.active.peer.localDescription.sdp.splitlines() if line.startswith('a=candidate:')]
                    assert candidates and all(' 127.0.0.1 ' in line for line in candidates),candidates
                    checks.append('Bound private ICE path carries video/control and distinguishes the unverified VPN route')
                    await browser.wait("(async()=>[...(await fixturePeers[0].getStats()).values()].some(s=>s.type==='inbound-rtp'&&s.kind==='audio'&&s.packetsReceived>0&&s.totalSamplesReceived>0))()")
                    checks.append('Private bound path also receives and decodes synthetic Opus audio without using real playback capture')
                    await browser.eval("document.querySelector('#video-codec').value='VP9';document.querySelector('#video-codec').dispatchEvent(new Event('change'))")
                    await wait_for(lambda:host.active is not None and host.active.video_codec=='VP9' and host.active.presented and host.candidate is None)
                    candidates=[line for line in host.active.peer.localDescription.sdp.splitlines() if line.startswith('a=candidate:')]
                    assert candidates and all(' 127.0.0.1 ' in line for line in candidates)
                    checks.append('Private codec handover retains selected-interface ICE, decoded video and the production input policy')
                before=len(buttons(recorder));await tap(browser,x=x,y=y)
                await wait_for(lambda:len(buttons(recorder))>=before+2)
                assert [e[1] for e in buttons(recorder)[before:]]==[2,4]
                checks.append('Native phone tap still produces exactly one left-click pair')
                before=len(buttons(recorder));await touch(browser,'touchStart',[(1,x,y)]);await asyncio.sleep(.65);await touch(browser,'touchEnd',[])
                await wait_for(lambda:len(buttons(recorder))>=before+2)
                assert [e[1] for e in buttons(recorder)[before:]]==[8,16]
                checks.append('Native long press is right-click, never left-drag or duplicate click')
                await gesture(browser,[(x-50,y),(x+50,y)],[(x-100,y),(x+100,y)])
                state=await view_state(browser);assert 1.8<state['scale']<2.2,state
                assert await browser.eval("!document.querySelector('#mobile-zoom-reset').hidden")
                checks.append('Pinch scales the actual video locally and exposes Reset zoom')
                await screenshot(browser,WORK/'zoomed-phone.png')
                await browser.eval("document.querySelector('#touch-mode').value='direct';document.querySelector('#touch-mode').dispatchEvent(new Event('change'))")
                for span in (40,140):
                    before=await view_state(browser);wheel_before=sum(e[0]=='mouse' and e[1]==0x0800 for e in recorder.events)
                    buttons_before=len(buttons(recorder))
                    await gesture(browser,[(x-span/2,y),(x+span/2,y)],[(x-span/2+30,y),(x+span/2+30,y)])
                    after=await view_state(browser);assert after['x']>before['x']+10,(before,after)
                    assert sum(e[0]=='mouse' and e[1]==0x0800 for e in recorder.events)==wheel_before
                    assert len(buttons(recorder))==buttons_before
                checks.append('Direct two-finger swipes pan the zoomed image at either spacing without host scroll or clicks')
                before=await view_state(browser);wheel_before=sum(e[0]=='mouse' and e[1]==0x0800 for e in recorder.events)
                buttons_before=len(buttons(recorder))
                await gesture(browser,[(x,y)],[(x,y-40)])
                await wait_for(lambda:sum(e[0]=='mouse' and e[1]==0x0800 for e in recorder.events)>wheel_before)
                after=await view_state(browser);assert all(abs(after[k]-before[k])<1 for k in ('x','y','scale')),(before,after)
                assert len(buttons(recorder))==buttons_before
                checks.append('Direct one-finger swipe scrolls while zoomed without clicking or panning the view')
                await browser.eval("document.querySelector('#touch-mode').value='trackpad';document.querySelector('#touch-mode').dispatchEvent(new Event('change'))")
                for span in (40,140):
                    before=await view_state(browser);wheel_before=sum(e[0]=='mouse' and e[1]==0x0800 for e in recorder.events)
                    await gesture(browser,[(x-span/2,y),(x+span/2,y)],[(x-span/2,y-40),(x+span/2,y-40)])
                    await wait_for(lambda:sum(e[0]=='mouse' and e[1]==0x0800 for e in recorder.events)>wheel_before)
                    after=await view_state(browser);assert abs(after['scale']-before['scale'])<.01 and abs(after['x']-before['x'])<1,(before,after)
                checks.append('Trackpad two-finger swipes scroll while zoomed regardless of finger spacing')
                await tap(browser,'#mobile-zoom-reset');assert abs((await view_state(browser))['scale']-1)<.01
                checks.append('Reset zoom restores the fitted view')
                await browser.eval("document.querySelector('#touch-mode').value='direct';document.querySelector('#touch-mode').dispatchEvent(new Event('change'))")
                wheel_before=sum(e[0]=='mouse' and e[1]==0x0800 for e in recorder.events);buttons_before=len(buttons(recorder))
                await gesture(browser,[(x,y)],[(x,y-40)])
                await wait_for(lambda:sum(e[0]=='mouse' and e[1]==0x0800 for e in recorder.events)>wheel_before)
                assert len(buttons(recorder))==buttons_before
                checks.append('Direct one-finger swipe also scrolls at fit size without a click')
                buttons_before=len(buttons(recorder));await touch(browser,'touchStart',[(1,x,y)]);await asyncio.sleep(.65);await touch(browser,'touchEnd',[])
                await wait_for(lambda:len(buttons(recorder))>=buttons_before+2)
                assert [e[1] for e in buttons(recorder)[buttons_before:]]==[8,16]
                checks.append('Direct long press remains exactly one right-click')
                await tap(browser,'#touch-drag');assert 0 in recorder.buttons
                wheel_before=sum(e[0]=='mouse' and e[1]==0x0800 for e in recorder.events)
                await gesture(browser,[(x,y)],[(x+25,y+15)]);assert 0 in recorder.buttons
                assert sum(e[0]=='mouse' and e[1]==0x0800 for e in recorder.events)==wheel_before
                await tap(browser,'#touch-drag');await wait_for(lambda:not recorder.buttons)
                checks.append('Explicit direct drag remains held across touch lifts and suppresses scroll until released')
                # Select the synthetic left target, then retain proxy focus on
                # subsequent remote taps, just as a focused phone IME needs.
                await tap(browser,x=100,y=y)
                await tap(browser,'#mobile-keyboard-toggle')
                await browser.wait("document.activeElement.id==='mobile-input-proxy' && document.querySelector('#mobile-keyboard-toggle').getAttribute('aria-pressed')==='true'")
                assert await browser.eval("!document.querySelector('#mobile-text') && document.querySelector('#mobile-input-proxy').getBoundingClientRect().width<=2")
                await browser.call('Input.insertText',text='Olá 🙂')
                await wait_for(lambda:recorder.documents['left']=='Olá 🙂')
                assert not clipboard.writes
                assert await browser.eval('fixtureClipboardWrites.length===0')
                checks.append('Phone keyboard types Unicode directly through text-input with no visible textbox and no clipboard writes')
                await browser.call('Input.imeSetComposition',text='ni',selectionStart=2,selectionEnd=2)
                await wait_for(lambda:recorder.documents['left'].endswith('ni'))
                await browser.call('Input.insertText',text='你')
                await wait_for(lambda:recorder.documents['left']=='Olá 🙂你')
                await asyncio.sleep(.1);assert recorder.documents['left']=='Olá 🙂你',recorder.documents
                checks.append('Native Chromium IME replacement reaches the host once without duplicated composition text')
                await browser.call('Input.dispatchKeyEvent',type='rawKeyDown',key='Backspace',code='Backspace',windowsVirtualKeyCode=8)
                await browser.call('Input.dispatchKeyEvent',type='keyUp',key='Backspace',code='Backspace',windowsVirtualKeyCode=8)
                await wait_for(lambda:recorder.documents['left']=='Olá 🙂')
                await browser.call('Input.dispatchKeyEvent',type='rawKeyDown',key='Enter',code='Enter',windowsVirtualKeyCode=13)
                await browser.call('Input.dispatchKeyEvent',type='keyUp',key='Enter',code='Enter',windowsVirtualKeyCode=13)
                await browser.call('Input.insertText',text='Next')
                await wait_for(lambda:recorder.documents['left']=='Olá 🙂\nNext')
                checks.append('Native Backspace and Enter preserve input ordering after Unicode edits')
                await tap(browser,x=290,y=y)
                assert await browser.eval("document.activeElement.id==='mobile-input-proxy'")
                await browser.call('Input.insertText',text='right field')
                await wait_for(lambda:recorder.documents['right']=='right field')
                assert recorder.documents['left']=='Olá 🙂\nNext'
                checks.append('Remote taps retain the phone keyboard and reset editing context for the new target')
                await viewport(browser,390,400)
                assert await browser.eval("document.activeElement.id==='mobile-input-proxy' && document.querySelector('#mobile-keyboard-toggle').getAttribute('aria-pressed')==='true'")
                await browser.call('Input.insertText',text='!');await wait_for(lambda:recorder.documents['right']=='right field!')
                checks.append('Keyboard-sized viewport changes keep direct typing focused and usable')
                await tap(browser,'#mobile-keys-toggle');await tap(browser,'[data-mobile-mod="ControlLeft"]');await tap(browser,'[data-mobile-key="KeyA"]')
                await wait_for(lambda:any(e['keys']==['ControlLeft','KeyA'] for e in recorder.edits))
                assert await browser.eval("document.querySelector('[data-mobile-mod=ControlLeft]').getAttribute('aria-pressed')==='false'")
                assert not recorder.keys
                await tap(browser,'#mobile-keyboard-close')
                checks.append('Special keys use one paired native chord and clear modifiers')
                await tap(browser,'#mobile-keyboard-toggle')
                for width,height,label in ((320,568,'small-phone'),(390,844,'phone'),(844,390,'landscape'),(800,1280,'tablet')):
                    await viewport(browser,width,height)
                    layout=await browser.eval("""(()=>{const bar=document.querySelector('#mobile-toolbar').getBoundingClientRect(),s=document.querySelector('.screen').getBoundingClientRect();return {
                      width:innerWidth,height:innerHeight,barBottom:bar.bottom,screenBottom:s.bottom,barTop:bar.top,
                      overflow:document.documentElement.scrollWidth>innerWidth,controls:[...document.querySelector('#mobile-toolbar').children].map(e=>({width:e.getBoundingClientRect().width,height:e.getBoundingClientRect().height}))}})()""")
                    assert not layout['overflow'] and layout['screenBottom']<=layout['barTop']+.5 and layout['barBottom']<=height+.5,layout
                    assert all(c['width']>=44 and c['height']>=44 for c in layout['controls']),layout
                    layouts.append({'label':label,**layout})
                    if label in ('phone','landscape'):await screenshot(browser,WORK/('gestures-'+label+'.png'))
                checks.append('Phone, landscape and tablet layouts keep controls reachable after zoom and keyboard use')
                host.active.permissions['keyboard']=False;host.active.permissions['mouse']=False
                host.active.send('permissions',permissions=host.active.permissions)
                await browser.wait("document.querySelector('#mobile-keyboard-toggle').disabled && document.querySelector('#mobile-keys-toggle').disabled && document.querySelector('#touch-drag').disabled")
                checks.append('Permission revocation stops native typing and disables remote input controls')
                await browser.eval("document.querySelector('#disconnect').click()")
                await browser.wait("document.querySelector('#mobile-toolbar').hidden && document.querySelector('#mobile-zoom-reset').hidden")
                await wait_for(lambda:host.active is None)
                assert not recorder.keys and not recorder.buttons
                assert not clipboard.writes and await browser.eval('fixtureClipboardWrites.length===0')
                assert await browser.eval('fixtureErrors.length===0')
                checks.append('Disconnect cancels controls and acknowledgements without clipboard activity or runtime errors')
                await browser.call('Browser.close')
        result={'scope':'Owned Chromium touch/IME emulation, synthetic video, recorded Win32 events and modeled focused fields; no real SendInput, clipboard, installed worker or WAN test',
                'checks':checks,'layouts':layouts,'nativeEdits':len(recorder.edits),'clipboardWrites':len(clipboard.writes),
                'nativeWorkerActuallyInjected':False,'realPhoneAcceptancePending':True,'hostRestartPerformed':False}
        result['connectionPath']='owned-loopback-tailscale-simulation' if tailnet_fixture else 'public-regression'
        (WORK/('tailnet-browser-checks.json' if tailnet_fixture else 'browser-checks.json')).write_text(json.dumps(result,indent=2)+'\n','utf-8')
        print(json.dumps({'checksPassed':len(checks),'checks':checks,'nativeEdits':len(recorder.edits),'clipboardWrites':len(clipboard.writes)}),flush=True)
    finally:
        await host.close();await runner.cleanup();await close_owned_browser(WORK,profile,process)
        if selected_path:selected_path.stop()


if __name__=='__main__':asyncio.run(main())
