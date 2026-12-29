"""Owned Chromium, generated video and recorded input; no real desktop actions."""
import asyncio,json,os,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from aiohttp import ClientSession
from mobile_browser_tools import Browser,browser_socket,listen,close_owned_browser,EDGE
from mobile_browser_check import Pattern
from test_input_permissions import Device
from remmie.host_control import Control
from remmie.host_runtime import PolicyInput,monitor
from remmie.session import DesktopHost,Password
from remmie.signaling import local_app
from remmie.supervisor import write_json
from remmie.winprocess import process_identity

async def main():
 work=ROOT/'evidence/browser';work.mkdir(parents=True,exist_ok=True);folder=Path(tempfile.mkdtemp(prefix='remmie-permissions-',dir=work));profile=folder/'browser'
 control=Control(folder);assert control.data==folder.resolve(),'Fixture may not use an external state root'
 config=control.configuration();config['video'].update(preferred_codec='H264',h264_encoder='software',resolution='640x360',fps=10);control.save(config)
 device=Device();host=DesktopHost(Password('isolated-browser-policy'),Pattern,PolicyInput(device),fps=10,policy=config);host.config_path=control.config_path;host.instance_id='browser-policy-fixture'
 control.state.mkdir();write_json(control.state/'status.local.json',{'supervisor':process_identity(os.getpid()),'phase':'running','ready':True,'instance':host.instance_id})
 task=asyncio.create_task(monitor(host,folder/'direct.local',host.instance_id));runner,origin=await listen(local_app(host))
 process=subprocess.Popen([str(EDGE),'--headless=new','--remote-debugging-port=0',f'--user-data-dir={profile}','--no-first-run','--disable-background-networking','--disable-sync','--mute-audio','--autoplay-policy=no-user-gesture-required','about:blank'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
 report={'scope':'Owned browser and localhost WebRTC; generated capture, recording device, no native input or clipboard changes','checks':[]}
 try:
  async with ClientSession() as client:
   async with await browser_socket(client,profile) as socket:
    browser=Browser(socket);await browser.call('Page.enable')
    await browser.call('Page.addScriptToEvaluateOnNewDocument',source="Object.defineProperty(navigator,'clipboard',{value:{read:async()=>[],readText:async()=>'',writeText:async()=>{}}});")
    await browser.call('Page.navigate',url=origin);await browser.wait("document.readyState==='complete' && !!document.querySelector('#connect')")
    await browser.enter_password('isolated-browser-policy')
    await browser.wait("document.querySelector('#status').dataset.state==='connected' && document.querySelector('#desktop').videoWidth>0",30)
    await browser.wait("!document.querySelector('#send-shortcut').disabled && !document.querySelector('#relative').disabled")
    report['checks'].append('Browser authenticates and decodes video with ordinary and immersive input available')
    async def key():
     await browser.eval("document.querySelector('#desktop').focus()")
     await browser.press('keyDown',key='a',code='KeyA',windowsVirtualKeyCode=65);await browser.press('keyUp',key='a',code='KeyA',windowsVirtualKeyCode=65)
     await asyncio.sleep(.15)
    async def mouse():
     position=await browser.eval("(()=>{const r=document.querySelector('#desktop').getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2}})()")
     await browser.call('Input.dispatchMouseEvent',type='mouseMoved',**position)
     await browser.call('Input.dispatchMouseEvent',type='mousePressed',button='left',buttons=1,clickCount=1,**position)
     await browser.call('Input.dispatchMouseEvent',type='mouseReleased',button='left',buttons=0,clickCount=1,**position)
     await asyncio.sleep(.15)
    def presses(kind):return sum(m['type']==kind and m.get('pressed',True) for m in device.events)
    async def policy(**changes):
     values={**control.configuration()['input'],**changes};assert await asyncio.to_thread(control.set_input_policy,values)
    await key();await mouse();assert presses('key') and presses('button')
    report['checks'].append('Real browser key and mouse events reach only the recording device')
    await policy(keyboard=False);await browser.wait("document.querySelector('#send-shortcut').disabled && !document.querySelector('#relative').disabled")
    count=presses('key');await key();assert presses('key')==count
    count=presses('button');await mouse();assert presses('button')>count
    report['checks'].append('Keyboard denial disables keyboard controls and blocks keys while mouse input remains available')
    await policy(keyboard=True,mouse=False);await browser.wait("!document.querySelector('#send-shortcut').disabled && document.querySelector('#relative').disabled")
    count=presses('button');await mouse();assert presses('button')==count
    count=presses('key');await key();assert presses('key')>count
    report['checks'].append('Mouse denial blocks clicks while keyboard input remains available')
    await policy(mouse=True,immersive_keyboard=False,immersive_mouse=False);await browser.wait("document.querySelector('#send-shortcut').disabled && document.querySelector('#relative').disabled")
    k,m=presses('key'),presses('button');await key();await mouse();assert presses('key')>k and presses('button')>m
    report['checks'].append('Immersive controls are disabled independently; ordinary keyboard and mouse still work')
    await policy(keyboard=False,mouse=False);await asyncio.sleep(.2)
    k,m=presses('key'),presses('button');frames=await browser.eval("document.querySelector('#desktop').getVideoPlaybackQuality().totalVideoFrames")
    await key();await mouse();await asyncio.sleep(.3)
    assert (presses('key'),presses('button'))==(k,m)
    assert await browser.eval("document.querySelector('#desktop').getVideoPlaybackQuality().totalVideoFrames>"+str(frames))
    report['checks'].append('Both input devices can be denied without stopping the video stream or reconnecting')
    await policy(keyboard=True,mouse=True,immersive_keyboard=True,immersive_mouse=True);await browser.wait("!document.querySelector('#send-shortcut').disabled && !document.querySelector('#relative').disabled")
    await key();assert presses('key')>k;assert host.instance_id=='browser-policy-fixture'
    report['checks'].append('Re-enabling input restores controls on the same host and peer connection')
    assert await browser.eval("document.querySelector('#connection-help').hidden")
    await browser.eval("document.querySelector('#disconnect').click()")
  report['passed']=True
 finally:
  await close_owned_browser(work,profile,process);await runner.cleanup();task.cancel();await asyncio.gather(task,return_exceptions=True);report['ownedProcessesClosed']=True
  (ROOT/'evidence/input-permissions-browser.json').write_text(json.dumps(report,indent=2)+'\n')
 print(json.dumps(report))

if __name__=='__main__':asyncio.run(main())
