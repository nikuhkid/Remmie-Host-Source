import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../viewer/app.js',import.meta.url),'utf8').replaceAll('\r\n','\n');
function part(start,end){const a=source.indexOf(start),b=source.indexOf(end,a);assert(a>=0&&b>a);return source.slice(a,b);}
function fixture(relative=false){
  const sent=[],frames=[];
  const document={activeElement:null,pointerLockElement:null};
  const video={handlers:{},videoWidth:1920,videoHeight:1080,focus(){document.activeElement=video;},
    getBoundingClientRect:()=>({left:0,top:0,width:960,height:540}),setPointerCapture(){},
    addEventListener(type,handler){(this.handlers[type]??=[]).push(handler);}};
  document.activeElement=video;if(relative)document.pointerLockElement=video;
  const session={authorized:true,canInput:true,peer:{connectionState:'connected'},buttons:new Set(),
    buttonPointerId:null,channel:{readyState:'open',bufferedAmount:0}};
  const context=vm.createContext({document,video,active:session,mobileUI:null,
    captureKeyboard(){},send:(_session,message)=>{sent.push(message);return true;},
    requestAnimationFrame:callback=>(frames.push(callback),frames.length),cancelAnimationFrame(){}});
  const start=source.includes('function syncPointerButtons(')?'function syncPointerButtons(':'video.addEventListener("pointermove",';
  vm.runInContext(part('function releaseInput(','function finish(')+part('function inputSession(','function point(')+
    part('function point(',start)+part(start,'function nativeWheelDelta('),context);
  function emit(type,fields={}){
    const event={pointerType:'mouse',pointerId:1,button:-1,buttons:0,clientX:480,clientY:270,movementX:0,movementY:0,preventDefault(){},...fields};
    for(const handler of video.handlers[type]||[])handler(event);
  }
  const transitions=()=>sent.filter(m=>m.type==='button').map(m=>[m.button,m.pressed]);
  return {context,session,sent,emit,transitions,video,document};
}
let checks=0;
function check(label,fn){fn();checks++;console.log('PASS '+label);}
for(const relative of [false,true]){
  const mode=relative?'relative':'absolute';
  check(`${mode}: aim, repeated fire and left release preserve the right hold`,()=>{
    const f=fixture(relative);
    f.emit('pointerdown',{button:2,buttons:2});
    for(let i=0;i<2;i++){
      f.emit('pointermove',{button:0,buttons:3});
      assert.deepEqual([...f.session.buttons].sort(),[0,2]);
      f.emit('pointermove',{button:0,buttons:2});
      assert.deepEqual([...f.session.buttons],[2]);
    }
    f.emit('pointerup',{button:2,buttons:0});
    assert.deepEqual(f.transitions(),[[2,true],[0,true],[0,false],[0,true],[0,false],[2,false]]);
    assert.equal(f.session.buttonPointerId,null);
    assert(f.sent.filter(m=>m.type==='button').every(m=>m.relative===relative));
  });
  check(`${mode}: release the first button while the second stays held`,()=>{
    const f=fixture(relative);f.emit('pointerdown',{button:0,buttons:1});
    f.emit('pointermove',{button:2,buttons:3});f.emit('pointermove',{button:0,buttons:2});
    assert.deepEqual([...f.session.buttons],[2]);
    f.emit('pointerup',{button:2,buttons:0});
    assert.deepEqual(f.transitions(),[[0,true],[2,true],[0,false],[2,false]]);
  });
}
check('three-button chords preserve every unchanged button and deduplicate movement',()=>{
  const f=fixture();f.emit('pointerdown',{button:2,buttons:2});
  f.emit('pointermove',{button:1,buttons:6});f.emit('pointermove',{button:0,buttons:7});
  f.emit('pointermove',{buttons:7});f.emit('pointermove',{button:2,buttons:5});
  assert.deepEqual([...f.session.buttons].sort(),[0,1]);
  f.emit('pointermove',{button:0,buttons:4});f.emit('pointerup',{button:1,buttons:0});
  assert.deepEqual(f.transitions(),[[2,true],[1,true],[0,true],[2,false],[0,false],[1,false]]);
});
check('captured absolute chords release outside the displayed image',()=>{
  const f=fixture();f.emit('pointerdown',{button:2,buttons:2});
  f.emit('pointermove',{button:0,buttons:3,clientX:1200,clientY:800});
  f.emit('pointermove',{button:0,buttons:2,clientX:1200,clientY:800});
  f.emit('pointerup',{button:2,buttons:0,clientX:1200,clientY:800});
  assert.equal(f.session.buttons.size,0);
  assert(f.sent.filter(m=>m.type==='button').every(m=>m.x>=0&&m.x<=1&&m.y>=0&&m.y<=1));
});
check('another pointer and touch cannot alter the owning mouse chord',()=>{
  const f=fixture();f.emit('pointerdown',{button:2,buttons:2});
  f.emit('pointermove',{pointerId:42,button:0,buttons:3});
  f.emit('pointerdown',{pointerId:42,button:0,buttons:1});
  f.emit('pointerup',{pointerId:42,button:0,buttons:0});
  f.emit('lostpointercapture',{pointerId:42});f.emit('pointercancel',{pointerId:42});
  f.emit('pointermove',{pointerType:'touch',buttons:1});
  assert.deepEqual(f.transitions(),[[2,true]]);assert.deepEqual([...f.session.buttons],[2]);
});
check('release, cancellation and lost capture clear ownership without replay',()=>{
  for(const action of ['release','pointercancel','lostpointercapture']){
    const f=fixture();f.emit('pointerdown',{button:2,buttons:2});f.emit('pointermove',{button:0,buttons:3});
    if(action==='release')f.context.releaseInput(f.session);else f.emit(action);
    assert.equal(f.session.buttons.size,0);assert.equal(f.session.buttonPointerId,null);
    const before=f.transitions().length;f.emit('pointermove',{buttons:3});f.emit('pointerup',{button:2,buttons:0});
    assert.equal(f.transitions().length,before);assert(f.sent.some(m=>m.type==='release'));
  }
});
check('unsupported or invalid state never creates a button hold',()=>{
  const f=fixture();f.emit('pointerdown',{button:3,buttons:8});
  assert.equal(f.transitions().length,0);
  f.emit('pointerdown',{button:2,buttons:2});
  for(const buttons of [NaN,-1,undefined])f.emit('pointermove',{buttons});
  assert.deepEqual(f.transitions(),[[2,true]]);
});
check('codec handover transfers pointer ownership with the held-button set',()=>{
  const f=fixture(true);f.emit('pointerdown',{button:2,buttons:2});
  const old=f.session,newSession={...old,buttons:new Set(),buttonPointerId:null};
  f.context.old=old;f.context.session=newSession;
  vm.runInContext(part('session.buttons = old.buttons;','session.clip = old.clip'),f.context);
  f.context.active=newSession;
  f.emit('pointermove',{button:0,buttons:3});f.emit('pointermove',{button:0,buttons:2});f.emit('pointerup',{button:2,buttons:0});
  assert.deepEqual(f.transitions(),[[2,true],[0,true],[0,false],[2,false]]);
});
console.log(`Chorded mouse checks: ${checks}`);
