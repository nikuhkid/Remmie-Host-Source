import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../viewer/app.js',import.meta.url),'utf8').replaceAll('\r\n','\n');
function part(start,end){const a=source.indexOf(start),b=source.indexOf(end,a);assert(a>=0&&b>a);return source.slice(a,b);}
function fixture({mouseDenied=false,fullscreenDenied=false,rawUnsupported=false,relativeCursor=true}={}){
  const trace=[],sent=[];
  class Target {
    constructor(){this.handlers={};this.hidden=false;this.disabled=false;this.attributes={};}
    addEventListener(type,handler){(this.handlers[type]??=[]).push(handler);}
    async emit(type,event={}){for(const handler of this.handlers[type]||[])await handler(event);}
    focus(){document.activeElement=this;trace.push(this===video?'video-focus':'menu-focus');}
    setAttribute(key,value){this.attributes[key]=value;}
  }
  const document=new Target(),video=new Target(),workspace=new Target(),menuToggle=new Target();
  const fullscreenButton=new Target(),releaseButton=new Target(),relativeButton=new Target(),window=new Target();
  const sessionMenu={hidden:false},controlStatus={textContent:''};
  document.pointerLockElement=null;document.fullscreenElement=null;video.videoWidth=1920;
  document.exitPointerLock=()=>{trace.push('mouse-unlock');document.pointerLockElement=null;queueMicrotask(()=>document.emit('pointerlockchange'));};
  document.exitFullscreen=async()=>{trace.push('fullscreen-exit');document.fullscreenElement=null;await document.emit('fullscreenchange');};
  video.requestPointerLock=options=>{
    trace.push(options?'mouse-raw':'mouse');
    if(mouseDenied)return Promise.reject(new Error('denied'));
    if(rawUnsupported&&options)return Promise.reject(Object.assign(new Error('raw unavailable'),{name:'NotSupportedError'}));
    document.pointerLockElement=video;queueMicrotask(()=>document.emit('pointerlockchange'));return Promise.resolve();
  };
  workspace.requestFullscreen=async()=>{trace.push('fullscreen');if(fullscreenDenied)throw Error('denied');document.fullscreenElement=workspace;await document.emit('fullscreenchange');};
  const keyboard={active:false,lock:async()=>{trace.push('keyboard');keyboard.active=true;},unlock:()=>{trace.push('keyboard-unlock');keyboard.active=false;}};
  const active={authorized:true,canInput:true,features:{relativeMouse:true,relativeCursor},permissions:{keyboard:true,mouse:true},
    peer:{connectionState:'connected'},buttons:new Set(),channel:{readyState:'open'}};
  const context=vm.createContext({document,video,workspace,menuToggle,sessionMenu,controlStatus,fullscreenButton,
    releaseButton,relativeButton,window,navigator:{keyboard},active,mobileUI:null,captureVersion:0,keyboardAttempt:0,mouseCaptureWanted:false,captureFailure:null,
    send:(session,message)=>sent.push(message),cancelAnimationFrame:()=>{},pasteClipboard:()=>{},heartbeat:()=>{},queueMicrotask});
  vm.runInContext(part('function syncRelativeCursor(','function requestControl(')+
    part('function releaseInput(','function finish(')+part('function inputSession(','function point(')+
    part('document.addEventListener("keydown", event => {\n  if (!active?.authorized','fullscreenButton.addEventListener(')+
    part('fullscreenButton.addEventListener(','shortcutButton.addEventListener(')+
    part('function setMenu(','menuToggle.addEventListener('),context);
  return {context,trace,sent,document,video,workspace,menuToggle,sessionMenu,fullscreenButton,relativeButton,keyboard,controlStatus};
}
const tick=()=>new Promise(resolve=>setImmediate(resolve));
{
  const f=fixture();await f.relativeButton.emit('click');await tick();
  assert(f.sent.some(m=>m.type==='relative-cursor'&&m.enabled===true));
  await f.relativeButton.emit('click');await tick();
  assert.equal(f.sent.filter(m=>m.type==='relative-cursor').at(-1).enabled,false);
  const legacy=fixture({relativeCursor:false});await legacy.relativeButton.emit('click');await tick();
  assert(!legacy.sent.some(m=>m.type==='relative-cursor'));
  console.log('PASS cursor mode follows actual pointer lock and preserves legacy hosts');
}
{
  const f=fixture();await f.fullscreenButton.emit('click');await tick();
  assert(f.trace.indexOf('mouse')<f.trace.indexOf('fullscreen'));
  assert.equal(f.document.fullscreenElement,f.workspace);assert.equal(f.document.pointerLockElement,f.video);
  assert(f.keyboard.active);assert(f.sessionMenu.hidden);assert.equal(f.document.activeElement,f.video);
  let prevented=false,stopped=false;
  await f.document.emit('keydown',{code:'KeyC',ctrlKey:true,altKey:true,preventDefault(){prevented=true;},stopPropagation(){stopped=true;}});await tick();
  assert(prevented&&stopped);assert.equal(f.document.pointerLockElement,null);assert(!f.keyboard.active);
  assert.equal(f.document.fullscreenElement,f.workspace);assert(f.sent.some(m=>m.type==='release'));
  console.log('PASS fullscreen requests mouse first, captures both, hides menu; Ctrl+Alt+C releases locally and keeps fullscreen');
}
{
  const f=fixture({rawUnsupported:true});await f.relativeButton.emit('click');await tick();
  assert.deepEqual(f.trace.filter(s=>s.startsWith('mouse')),['mouse-raw','mouse']);
  assert(f.sessionMenu.hidden);assert.equal(f.document.activeElement,f.video);
  assert(!f.trace.includes('menu-focus'));
  console.log('PASS manual relative mouse falls back from raw input and closes menu without stealing focus');
}
{
  const f=fixture({mouseDenied:true});await f.fullscreenButton.emit('click');await tick();
  assert.equal(f.document.fullscreenElement,f.workspace);assert.equal(f.document.pointerLockElement,null);
  assert(f.keyboard.active);
  console.log('PASS denied mouse capture does not prevent fullscreen/keyboard or claim mouse is locked');
}
{
  const f=fixture({fullscreenDenied:true});await f.fullscreenButton.emit('click');await tick();
  assert.equal(f.document.pointerLockElement,null);assert(!f.keyboard.active);
  assert(f.controlStatus.textContent.startsWith('Fullscreen unavailable'));
  console.log('PASS fullscreen rejection releases pending/acquired input capture');
}
{
  const f=fixture();let finish;
  f.document.fullscreenElement=f.workspace;
  f.keyboard.lock=()=>new Promise(resolve=>{finish=()=>{f.keyboard.active=true;resolve();};});
  const pending=f.context.captureKeyboard();f.context.stopCapture(f.context.active);finish();await pending;
  assert(!f.keyboard.active);
  console.log('PASS delayed keyboard permission cannot recapture after release');
}
{
  const f=fixture();await f.fullscreenButton.emit('click');await f.document.exitFullscreen();await tick();
  assert.equal(f.document.pointerLockElement,null);assert(!f.keyboard.active);
  console.log('PASS leaving fullscreen releases mouse, keyboard and held remote input');
}
