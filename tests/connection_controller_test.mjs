import assert from 'node:assert/strict';
import {connections, viewerSource} from './viewer_fixture.mjs';
import vm from 'node:vm';
import {webcrypto} from 'node:crypto';
const source=viewerSource();
const moduleSource=connections(source);
const finishSource=source.slice(source.indexOf('function finish(session,'),source.indexOf('function heartbeat(session)'));
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function fixture({replacement=false,index=0,cleanup=Promise.resolve()}={}){
  const trace=[],nodes=new Map();
  const node=()=>({hidden:false,disabled:false,value:'',checked:true,textContent:'',classList:{remove(){},toggle(){}},setAttribute(){},replaceChildren(){},pause(){}});
  const document={body:node(),querySelector(id){if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);},fullscreenElement:null};
  const context={URL,crypto:webcrypto,AbortController,AbortSignal,DOMException,performance,document,
    measurement:null,mobileUI:null,selectedCodec:'auto',selectedFPS:null,selectedProfile:null,
    receiverOverride:false,smoothingOverride:false,desired:null,active:null,
    clearTimeout(){},clearInterval(){},setTimeout,Option:class{},
    connectionAttempt:(s,stage)=>trace.push(['attempt',stage]),
    cleanupConnectionAttempt:()=>cleanup,disposeSession:s=>trace.push(['dispose',s]),
    showDesktop:s=>trace.push(['show',s]),stopCapture(){},send:()=>false,desktopControls(){},
    show:(...args)=>trace.push(['status',...args]),forgetConnection:()=>{context.desired=null;trace.push(['forgot']);},
    reconnect:()=>trace.push(['reconnect']),connect:(...args)=>trace.push(['connect',...args]),
  };
  for(const name of ['receiverBuffer','codecSelect','profileSelect','fpsSelect','sessionMenu','menuToggle','workspace','video','audio',
    'audioStatus','performanceConnection','help','controlStatus','clipboardPanel','clipboardToggle','monitorSelect',
    'connectButton','disconnectButton','serverField','serverLabel','passwordField','performanceLive','empty'])context[name]=node();
  vm.createContext(context);vm.runInContext(moduleSource,context);
  const plan=vm.runInContext("new RemmieConnections.Plan(RemmieConnections.homeOrigin+'/api/','synthetic-test-password')",context);plan.index=index;
  const intent={password:'synthetic-test-password',plan,connected:false};
  const previous=replacement?{peer:{connectionState:'connected'},connectionPlan:plan,intent,requestedCodec:'VP8',effectiveFPS:10}:null;
  const session={intent,connectionPlan:plan,presented:false,handoverFrom:previous,abort:new AbortController(),peer:{close(){trace.push(['closed']);}}};
  context.desired=intent;context.active=session;vm.runInContext(finishSource,context);
  return {context,trace,session,previous,intent,plan};
}
{
  let release;const f=fixture({cleanup:new Promise(resolve=>{release=resolve;})});
  f.context.finish(f.session,'network reset','error',false,true);await tick();
  assert.equal(f.plan.current(),'turn-tcp');assert(!f.trace.some(r=>r[0]==='connect'));
  release();await tick();assert(f.trace.some(r=>r[0]==='connect'));
  assert.equal(f.intent.password,'synthetic-test-password');
  console.log('PASS failed original waits for cleanup, then automatically connects through Worker/TCP');
}
{
  const f=fixture({index:1});f.context.finish(f.session,'relay failed','error',false,true);await tick();
  assert.equal(f.context.desired,null);assert(!f.trace.some(r=>r[0]==='connect'||r[0]==='reconnect'));
  console.log('PASS a new connection stops after the two attempts instead of looping');
}
{
  const f=fixture();f.context.finish(f.session,'wrong password','error',false,false);await tick();
  assert.equal(f.context.desired,null);assert(!f.trace.some(r=>r[0]==='connect'));
  console.log('PASS an explicit password denial stops without a relay retry');
}
{
  const f=fixture({index:1});f.intent.connected=true;
  f.context.finish(f.session,'host restarting','error',false,true);await tick();
  assert.equal(f.context.desired,f.intent);assert.equal(f.plan.current(),'direct');
  assert(f.trace.some(r=>r[0]==='reconnect'));assert.equal(f.intent.password,'synthetic-test-password');
  console.log('PASS established-session recovery preserves the password and restarts original-first fallback');
}
{
  const f=fixture({replacement:true,index:1});f.context.finish(f.session,'codec switch failed','error',false,true);await tick();
  assert.equal(f.context.active,f.previous);assert(f.trace.some(r=>r[0]==='show'&&r[1]===f.previous));
  assert.equal(f.plan.current(),'turn-tcp');assert(!f.trace.some(r=>r[0]==='connect'||r[0]==='forgot'));
  console.log('PASS failed codec handover retains the existing picture and connection method');
}
{
  const f=fixture();f.intent.connected=true;f.session.retryCurrentOnly=true;
  f.context.finish(f.session,'host cleaning up previous connection','error',false,true);await tick();
  assert.equal(f.plan.current(),'direct');assert.equal(f.context.desired,f.intent);
  assert(f.trace.some(r=>r[0]==='reconnect'));assert(!f.trace.some(r=>r[0]==='connect'));
  console.log('PASS a busy established host retries without a new fallback attempt or losing credentials');
}
{
  const start=source.indexOf('function updatePerformanceConnection('),end=source.indexOf('function connectionRoute(',start);
  const context={performanceConnection:{textContent:''},RemmieConnections:{names:{direct:'Direct (UDP)','turn-tcp':'TURN/TCP'}}};
  vm.createContext(context);vm.runInContext(source.slice(start,end),context);
  const previous={authorized:true,presented:true,observedConnectionMethod:'direct',features:{}};
  context.updatePerformanceConnection({authorized:true,presented:false,observedConnectionMethod:'turn-tcp',features:{},handoverFrom:previous});
  assert.equal(context.performanceConnection.textContent,'Connection: Direct (UDP)');
  context.updatePerformanceConnection({authorized:true,presented:true,observedConnectionMethod:'turn-tcp',features:{}});
  assert.equal(context.performanceConnection.textContent,'Connection: TURN/TCP');
  console.log('PASS Performance reports the confirmed active session, including during handover');
}
