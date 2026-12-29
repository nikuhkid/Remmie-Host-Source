import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
const source=fs.readFileSync(new URL('../viewer/app.js',import.meta.url),'utf8');
const context=vm.createContext({URLSearchParams,setTimeout,clearTimeout,performance,crypto:webcrypto,AbortController});
vm.runInContext(source.slice(source.indexOf('// AV1 staged capability helpers.'),source.indexOf('\nasync function requestJSON(')),context);
let count=0;
async function test(name,run){await run();console.log('PASS '+name);count++;}

await test('resolution before cadence; bandwidth is not inferred from decoder queries',async()=>{
 const calls=[];const caps={decodingInfo:async c=>{calls.push(c.video);return {supported:true,smooth:true};}};
 const result=await context.av1ReceiveProbe(caps);
 assert.equal(result.level,9);assert.equal(result.status,'supported');
 assert.deepEqual(calls.slice(0,3).map(c=>c.framerate),[30,30,30]);
 assert(calls.every(c=>c.bitrate===4000000));assert(!('bandwidthMbps' in result));
 assert(result.configurations.some(c=>c.width===1920 && c.fps===60));
});
await test('1080p30 and 720p60 never become an invented 1080p60 combination',async()=>{
 const result=await context.av1ReceiveProbe({decodingInfo:async c=>({
  supported:c.video.width<1920 || c.video.framerate<=30,smooth:true})});
 assert(!result.configurations.some(c=>c.width===1920 && c.fps===60));
 const best=context.selectAv1Configuration(result);
 assert.equal(best.width,1920);assert.equal(best.fps,30);
 const smaller=context.selectAv1Configuration(result,{width:1280,height:720,fps:60});
 assert.equal(smaller.width,1280);assert.equal(smaller.fps,60);assert.equal(smaller.level,8);
});
await test('unavailable and rejected API remain unknown; explicit refusals are unsupported',async()=>{
 assert.equal((await context.av1ReceiveProbe({})).status,'unknown');
 assert.equal((await context.av1ReceiveProbe({decodingInfo:async()=>{throw Error('no API');}})).status,'unknown');
 assert.equal((await context.av1ReceiveProbe({decodingInfo:async()=>({supported:false,smooth:false})})).status,'unsupported');
});
await test('host dimensions, FPS and bitrate ceiling constrain every query',async()=>{
 const calls=[];await context.av1ReceiveProbe({decodingInfo:async c=>{calls.push(c.video);return {supported:true,smooth:true};}},
  {width:960,height:540,fps:20,bitrate:2000000});
 assert(calls.every(c=>c.width<=960 && c.height<=540 && c.framerate<=20 && c.bitrate<=2000000));
 assert(calls.some(c=>c.framerate===20));
});
await test('a hung capability API is bounded and does not spawn repeated hanging queries',async()=>{
 let calls=0;const start=performance.now();
 const result=await context.av1ReceiveProbe({decodingInfo:()=>{calls++;return new Promise(()=>{});}});
 assert.equal(result.status,'unknown');assert.equal(calls,1);assert(performance.now()-start<1000);
});
await test('same-page capability results are reused only for matching owner limits',async()=>{
 let calls=0;const caps={decodingInfo:async()=>{calls++;return {supported:true,smooth:true};}};
 await context.av1ReceiveProbe(caps);const before=calls;await context.av1ReceiveProbe(caps);assert.equal(calls,before);
 await context.av1ReceiveProbe(caps,{fps:30});assert(calls>before);
});
await test('only AV1 Main-profile SDP is changed, including explicit fallback downgrade',async()=>{
 const sdp='a=rtpmap:45 AV1/90000\r\na=fmtp:45 level-idx=9;profile=0;tier=0\r\n'+
 'a=rtpmap:46 AV1/90000\r\na=fmtp:46 level-idx=9;profile=1;tier=0\r\na=fmtp:98 profile-level-id=42e01f\r\n';
 const offer=context.av1OfferLevel({type:'offer',sdp},5);
 assert(offer.sdp.includes('a=fmtp:45 level-idx=5;profile=0;tier=0'));
 assert(offer.sdp.includes('a=fmtp:46 level-idx=9;profile=1;tier=0'));
 assert(offer.sdp.includes('a=fmtp:98 profile-level-id=42e01f'));
 assert.throws(()=>context.av1OfferLevel({sdp},31));
});

vm.runInContext(source.slice(source.indexOf('// WebRTC bandwidth helpers.'),source.indexOf("bandwidthStart?.addEventListener")),context);
await test('network budget uses measured goodput and owner cap, not decoder reference bitrate',async()=>{
 assert.equal(context.provisionalVideoBudget(104.61,20),20);
 assert.equal(context.provisionalVideoBudget(10,20),6.5);
 assert.equal(context.provisionalVideoBudget(.1,20),null);
 assert.equal(context.provisionalVideoBudget(NaN,20),null);
});
await test('final decoder prediction remains separate from a network measurement',async()=>{
 let requested;const result=await context.av1BudgetPrediction({width:1920,height:1080,fps:60},20,
  {decodingInfo:async c=>{requested=c;return {supported:true,smooth:true};}});
 assert.equal(requested.video.bitrate,20000000);assert.equal(result,'supported');
 assert.equal(await context.av1BudgetPrediction({},20,{decodingInfo:async()=>{throw Error();}}),'unknown');
});

class Channel {
 constructor(mode){this.mode=mode;this.listeners={};this.readyState='connecting';queueMicrotask(()=>{this.readyState='open';this.emit('open');});}
 addEventListener(name,fn){(this.listeners[name] ||= []).push(fn);}
 emit(name,data){for(const fn of this.listeners[name] || [])fn(data);}
 send(raw){const value=JSON.parse(raw);if(value.type!=='start')return;
  const header=Uint8Array.from(value.id.match(/../g).map(x=>parseInt(x,16)));
  queueMicrotask(()=>{
   if(this.mode==='stall')return;
   this.emit('message',{data:JSON.stringify({type:'started',id:value.id,seconds:5,byteLimit:67108864})});
   const block=new Uint8Array(16+16384);block.set(header);if(this.mode==='wrong-id')block[0]^=1;
   this.emit('message',{data:block.buffer});
   this.emit('message',{data:JSON.stringify({type:'done',id:value.id,bytes:this.mode==='truncated'?1:16384,seconds:.25,reason:'byte-limit'})});
  });
 }
 close(){this.readyState='closed';this.emit('close');}
}
function session(mode='ok'){return {authorized:true,features:{bandwidthProbe:true},connectionMethod:{method:'turn-tcp'},
 peer:{createDataChannel:()=>new Channel(mode)}};}
await test('WebRTC measurement verifies the transfer and works without HTTP endpoints',async()=>{
 const result=await context.measureWebRTCBandwidth(session());
 assert.equal(result.bytes,16384);assert.equal(result.connectionMethod,'turn-tcp');
 assert.equal(result.mbps,16384*8/.25/1e6);
});
await test('corrupted identifiers and incomplete transfers cannot produce a speed result',async()=>{
 await assert.rejects(context.measureWebRTCBandwidth(session('wrong-id')),/Invalid bandwidth/);
 await assert.rejects(context.measureWebRTCBandwidth(session('truncated')),/incomplete/);
});
await test('cancel closes only the owned diagnostic data channel',async()=>{
 const abort=new AbortController();const promise=context.measureWebRTCBandwidth(session('stall'),{signal:abort.signal});
 abort.abort();await assert.rejects(promise,/cancelled/);
});
console.log(`${count} staged AV1 / WebRTC bandwidth checks passed`);
