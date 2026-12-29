import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../viewer/app.js',import.meta.url),'utf8').replaceAll('\r\n','\n');
const start=source.indexOf('class MobileViewport {'),end=source.indexOf('class MobileControls {',start);
assert(start>=0&&end>start);
function runtime(){
  const timers=new Map();let next=0;
  const context=vm.createContext({TextEncoder,performance:{now:()=>0},
    setTimeout:fn=>{timers.set(++next,fn);return next;},clearTimeout:id=>timers.delete(id)});
  vm.runInContext(source.slice(start,end)+'\nglobalThis.models={MobileViewport,TouchController,DirectKeyboard,nativeTextDelta,nativeTextChunks};',context);
  return {context,models:context.models,timers};
}
function fixture(){
  const r=runtime();let clock=0,timer=0,current={id:1},frame=0;
  const tasks=new Map(),frames=new Map(),messages=[];
  const view=new r.models.MobileViewport();view.update({width:400,height:200,left:0,top:0,contentWidth:400,contentHeight:200});
  const locate=(e,clamp=false)=>{const p=view.point(e.clientX,e.clientY);if(!clamp&&(p.x<0||p.x>1||p.y<0||p.y>1))return null;return{x:Math.max(0,Math.min(1,p.x)),y:Math.max(0,Math.min(1,p.y))};};
  const touch=new r.models.TouchController({current:()=>current,emit:(s,m)=>messages.push({...m,session:s.id}),locate,
    extent:()=>({width:400*view.zoom,height:200*view.zoom}),pan:(x,y)=>view.pan(x,y),pinch:(f,a,b)=>view.pinch(f,a,b),
    frame:fn=>{frames.set(++frame,fn);return frame;},cancelFrame:id=>frames.delete(id),
    later:(fn,ms)=>{tasks.set(++timer,{fn,due:clock+ms});return timer;},cancel:id=>tasks.delete(id),now:()=>clock});
  const event=(id,x,y)=>({pointerId:id,clientX:x,clientY:y});
  return {touch,view,messages,event,...r,flush(){for(const [id,fn] of [...frames]){frames.delete(id);fn();}},
    advance(ms){clock+=ms;for(const [id,t] of [...tasks])if(t.due<=clock){tasks.delete(id);t.fn();}},swap(){current={id:2};}};
}
const buttons=f=>f.messages.filter(m=>m.type==='button').map(m=>[m.button,m.pressed]);
const wheel=f=>f.messages.filter(m=>m.type==='wheel');
const close=(actual,expected)=>assert(Math.abs(actual-expected)<1e-8,`${actual} != ${expected}`);
{
  const f=fixture();f.touch.down(f.event(1,100,80));assert.equal(f.messages.length,0);f.touch.up(f.event(1,100,80));
  assert.deepEqual(buttons(f),[[0,true],[0,false]]);
  console.log('PASS tap remains one click on release');
}
{
  const f=fixture();f.touch.down(f.event(1,100,80));f.touch.move(f.event(1,200,120));f.touch.up(f.event(1,200,120));
  assert.deepEqual(buttons(f),[]);close(f.touch.cursor.x,.75);close(f.touch.cursor.y,.7);
  console.log('PASS trackpad moves without a held mouse button');
}
{
  const f=fixture();f.touch.setMode('direct');assert.equal(f.touch.down(f.event(1,-5,10)),false);
  f.touch.down(f.event(2,100,50));f.touch.up(f.event(2,100,50));close(f.touch.cursor.x,.25);close(f.touch.cursor.y,.25);
  console.log('PASS direct touch maps content coordinates and rejects blank space');
}
{
  for(const mode of ['trackpad','direct']){
    const f=fixture();f.touch.setMode(mode);f.touch.down(f.event(1,100,80));f.advance(499);assert.equal(buttons(f).length,0);f.advance(1);
    f.touch.move(f.event(1,150,90));f.touch.up(f.event(1,150,90));assert.deepEqual(buttons(f),[[2,true],[2,false]]);assert.equal(wheel(f).length,0);
  }
  console.log('PASS long press right-clicks once in either mode without a drag or scroll');
}
{
  for(const mode of ['trackpad','direct']){
    const f=fixture();f.touch.setMode(mode);f.touch.toggleDrag();f.touch.down(f.event(1,100,80));f.touch.move(f.event(1,150,90));f.touch.up(f.event(1,150,90));
    assert.deepEqual(buttons(f),[[0,true]]);assert.equal(wheel(f).length,0);assert(f.messages.some(m=>m.type==='move'));
    f.touch.toggleDrag();assert.deepEqual(buttons(f),[[0,true],[0,false]]);
  }
  console.log('PASS explicit drag stays paired across finger lifts and overrides direct-touch scrolling');
}
for(const zoom of [1,2]){
  const f=fixture();f.touch.setMode('direct');if(zoom>1)f.view.pinch(zoom,{x:200,y:100},{x:200,y:100});
  const before=[f.view.x,f.view.y],target=f.view.point(100,100);
  f.touch.down(f.event(1,100,100));f.touch.move(f.event(1,100,96));assert.equal(wheel(f).length,0);
  f.touch.move(f.event(1,100,80));f.touch.move(f.event(1,100,60));f.touch.up(f.event(1,100,60));
  assert.deepEqual(buttons(f),[]);assert.equal(wheel(f).reduce((n,m)=>n+m.dy,0),-120);
  assert(wheel(f).every(m=>m.x===target.x&&m.y===target.y));assert.deepEqual([f.view.x,f.view.y],before);
  assert.equal(f.messages.filter(m=>m.type==='move').length,0);f.advance(600);assert.deepEqual(buttons(f),[]);
  f.touch.down(f.event(1,100,100));f.touch.move(f.event(1,100,96));f.touch.move(f.event(1,100,80));f.touch.up(f.event(1,100,80));
  assert.equal(wheel(f).reduce((n,m)=>n+m.dy,0),-180);assert.deepEqual(buttons(f),[]);
  console.log(`PASS direct one-finger swipe scrolls the initial target at ${zoom}x without a click or view pan`);
}
{
  const f=fixture();f.touch.setMode('direct');f.touch.down(f.event(1,100,100));f.touch.move(f.event(1,104,103));f.touch.up(f.event(1,104,103));
  assert.deepEqual(buttons(f),[[0,true],[0,false]]);assert.equal(wheel(f).length,0);
  f.messages.length=0;f.touch.down(f.event(1,100,100));f.touch.move(f.event(1,140,120));f.touch.up(f.event(1,140,120));
  assert.equal(wheel(f).reduce((n,m)=>n+m.dx,0),-120);assert.equal(wheel(f).reduce((n,m)=>n+m.dy,0),60);assert.deepEqual(buttons(f),[]);
  console.log('PASS direct touch tolerates tap jitter and converts deliberate movement into horizontal and vertical scrolling');
}
for(const zoom of [1,2]){
  for(const span of [40,140]){
    const f=fixture();if(zoom>1)f.view.pinch(zoom,{x:200,y:100},{x:200,y:100});const prior=[f.view.x,f.view.y];
    f.touch.down(f.event(1,200-span/2,100));f.touch.down(f.event(2,200+span/2,100));
    f.touch.move(f.event(1,200-span/2,60));f.touch.move(f.event(2,200+span/2,60));f.flush();f.touch.up(f.event(1,200-span/2,60));f.touch.up(f.event(2,200+span/2,60));
    assert.deepEqual(buttons(f),[]);assert.equal(wheel(f).reduce((n,m)=>n+m.dy,0),-120);assert.deepEqual([f.view.x,f.view.y],prior);assert.equal(f.view.zoom,zoom);
  }
  console.log(`PASS trackpad two-finger swipes scroll at ${zoom}x regardless of finger spacing`);
}
for(const zoom of [1,2]){
  for(const span of [40,140]){
    const f=fixture();f.touch.setMode('direct');if(zoom>1)f.view.pinch(zoom,{x:200,y:100},{x:200,y:100});
    f.touch.down(f.event(1,200-span/2,100));f.touch.down(f.event(2,200+span/2,100));
    f.touch.move(f.event(1,250-span/2,120));f.touch.move(f.event(2,250+span/2,120));f.flush();
    f.touch.up(f.event(1,250-span/2,120));f.touch.up(f.event(2,250+span/2,120));
    close(f.view.x,zoom===1?0:-150);close(f.view.y,zoom===1?0:-80);assert.equal(wheel(f).length,0);assert.deepEqual(buttons(f),[]);
  }
  console.log(`PASS direct two-finger swipes pan at ${zoom}x without remote scrolling regardless of finger spacing`);
}
{
  for(const mode of ['trackpad','direct']){
    const f=fixture();f.touch.setMode(mode);f.touch.down(f.event(1,150,100));f.touch.down(f.event(2,250,100));f.touch.move(f.event(1,100,100));f.touch.move(f.event(2,300,100));f.flush();
    close(f.view.zoom,2);close(f.view.point(200,100).x,.5);assert.equal(wheel(f).length,0);assert.deepEqual(buttons(f),[]);
    f.touch.move(f.event(1,130,100));f.touch.move(f.event(2,330,100));f.flush();close(f.view.point(230,100).x,.5);
  }
  console.log('PASS pinch anchors content and continues panning in both modes without injected mouse actions');
}
{
  const f=fixture();f.touch.setMode('direct');f.view.pinch(2,{x:200,y:100},{x:200,y:100});
  f.touch.down(f.event(1,170,100));f.touch.move(f.event(1,170,80));const count=wheel(f).length;
  f.touch.down(f.event(2,230,80));f.touch.move(f.event(1,200,90));f.touch.move(f.event(2,260,90));f.flush();assert.equal(wheel(f).length,count);
  f.touch.up(f.event(1,200,90));f.touch.move(f.event(2,260,70));f.touch.up(f.event(2,260,70));assert.equal(wheel(f).length,count);assert.deepEqual(buttons(f),[]);
  console.log('PASS adding a second finger switches direct scroll to view pan and a remaining finger cannot resume stale scroll or click');
}
{
  const f=fixture();f.view.pinch(100,{x:200,y:100},{x:200,y:100});assert.equal(f.view.zoom,8);
  f.view.pan(1e6,-1e6);close(f.view.x,0);close(f.view.y,-1400);f.view.reset();assert.equal(f.view.zoom,1);close(f.view.x,0);
  f.touch.down(f.event(1,100,80));f.swap();f.advance(600);f.touch.up(f.event(1,100,80));assert.deepEqual(buttons(f),[]);
  console.log('PASS zoom bounds/reset and session invalidation cancel stale gestures');
}
{
  const f=fixture();f.view.update({width:390,height:787,left:0,top:283.8125,contentWidth:390,contentHeight:219.375});
  f.view.pinch(2,{x:195,y:393.5},{x:195,y:393.5});f.view.pan(0,300);
  close(f.view.y+283.8125*2,(787-219.375*2)/2);
  console.log('PASS letterboxing stays centered on axes which cannot pan');
}

class Field {
  constructor(){this.value='';this.handlers={};this.focused=false;}
  addEventListener(name,fn){this.handlers[name]=fn;}
  focus(){this.focused=true;}
  blur(){const was=this.focused;this.focused=false;if(was)this.handlers.blur?.();}
  setSelectionRange(){}
}
function typing(){
  const r=runtime(),sent=[],statuses=[],field=new Field();let session={features:{directText:true},permissions:{keyboard:true},channel:{bufferedAmount:0}};
  const keyboard=new r.models.DirectKeyboard({field,current:()=>session,emit:(s,m)=>{sent.push({...m});return true;},status:(m,e)=>statuses.push({m,e})});
  keyboard.start();
  return {...r,sent,statuses,field,keyboard,session,type(value,type='insertText'){field.value=keyboard.anchor+value;keyboard.input({inputType:type});},
    swap(){session={features:{directText:true},permissions:{keyboard:true},channel:{bufferedAmount:0}};},done(){keyboard.stop(true);}};
}
{
  const f=typing();f.type('Olá 🙂\n世界');assert.equal(f.sent.length,1);assert.equal(f.sent[0].text,'Olá 🙂\n世界');
  f.keyboard.result(f.session,{id:f.sent[0].id,ok:true});assert.equal(f.keyboard.pending.size,0);assert.equal(f.field.focused,true);f.done();
  console.log('PASS direct Unicode typing uses text-input without clipboard or a visible editor');
}
{
  const f=typing();f.field.handlers.compositionstart();f.type('ni','insertCompositionText');f.type('你','insertCompositionText');
  assert.equal(f.sent[1].erase,2);assert.equal(f.sent[1].text,'你');const count=f.sent.length;
  f.field.handlers.compositionend();f.type('你','insertText');assert.equal(f.sent.length,count);f.done();
  console.log('PASS IME replacement edits stream once and composition end cannot duplicate them');
}
{
  const f=typing();f.type('teh');f.type('the','insertReplacementText');assert.equal(f.sent[1].erase,2);assert.equal(f.sent[1].text,'he');
  f.keyboard.key('Backspace');assert.equal(f.sent.at(-1).erase,1);f.keyboard.key('Enter');assert.deepEqual([...f.sent.at(-1).keys],['Enter']);f.done();
  console.log('PASS autocorrect, backspace and Enter preserve ordered edit intentions');
}
{
  const f=typing();f.type('🙂'.repeat(40));assert.equal(f.sent.length,2);assert(f.sent.every(m=>m.text.length<=64));assert.equal(f.sent.map(m=>m.text).join(''),'🙂'.repeat(40));f.done();
  console.log('PASS native text chunks never split UTF-16 surrogate pairs');
}
{
  const f=typing();f.type('a');const prior=f.sent.length;f.swap();f.type('ab');assert.equal(f.sent.length,prior);assert(!f.keyboard.active);assert.equal(f.keyboard.pending.size,0);f.done();
  console.log('PASS old-session edits are stopped without replay on a new connection');
}
{
  const f=typing();f.type('x');f.keyboard.result(f.session,{id:f.sent[0].id,ok:false,message:'denied'});assert(!f.keyboard.active);assert.equal(f.sent.length,1);
  f.keyboard.start();f.type('y');for(const fn of [...f.timers.values()])fn();assert(!f.keyboard.active);assert.equal(f.sent.length,2);f.done();
  console.log('PASS rejection and missing acknowledgement pause typing without automatic resend');
}
{
  const f=typing();for(let i=1;i<=32;i++)f.type('x'.repeat(i));assert.equal(f.sent.length,32);f.type('x'.repeat(33));assert.equal(f.sent.length,32);assert(!f.keyboard.active);f.done();
  console.log('PASS outstanding native edits are bounded and overflow does not silently queue input');
}
