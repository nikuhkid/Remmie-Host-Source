import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../viewer/app.js',import.meta.url),'utf8');
const start=source.indexOf('function speedResultText('),end=source.indexOf('\nspeedStart.addEventListener(',start);
assert(start>=0&&end>start);
function fixture({direction='download',ticket={},server={},failCleanup=false,stall=false}={}) {
  let clock=0,calls=0,stopped=0,aborted=0;
  const session={authorized:true,speedToken:'fixture-only',base:new URL('https://host.invalid/api/')};
  const run={abort:new AbortController(),protocols:new Set()};
  const context=vm.createContext({URL,Uint8Array,AbortController,Response,DOMException,Promise,Set,Number,
    active:session,speedSummary:{textContent:''},setTimeout,clearTimeout,
    performance:{now:()=>clock+=10,getEntriesByName:()=>[{nextHopProtocol:'h2'}]},
    requestJSON:async(base,path,options)=>{
      assert.equal(options.headers.Authorization,'Bearer fixture-only');
      if(path.endsWith('/start'))return {id:'a'.repeat(32),direction,duration_limit_seconds:1,
        byte_limit:8,block_bytes:8,streams:2,...ticket};
      assert(path.endsWith('/finish'));stopped++;
      if(failCleanup)throw Error('finish unavailable');
      return {bytes:5,elapsed_seconds:.25,reason:'byte-limit',...server};
    },
    fetch:async(url,options)=>{
      calls++;assert.equal(new URL(url).origin,'https://host.invalid');assert.equal(options.redirect,'error');
      assert.equal(options.credentials,'omit');
      if(stall)return new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>{
        aborted++;reject(new DOMException('Aborted','AbortError'));
      },{once:true}));
      if(direction==='upload') {
        assert.equal(options.method,'POST');assert.equal(options.body.byteLength,8);
        return new Response(JSON.stringify({bytes:8}),{headers:{'Content-Type':'application/json'}});
      }
      return calls===1 ? new Response(new Uint8Array(8)) : new Response(null,{status:204});
    }});
  vm.runInContext(source.slice(start,end),context);
  return {context,session,run,counts:()=>({calls,stopped,aborted}),phase:()=>context.speedPhase(session,run,direction,new Uint8Array(8))};
}
{
  const f=fixture();const result=await f.phase();
  assert.equal(result.bytes,8);assert.equal(result.measurement,'Bytes read by the viewer / viewer elapsed time');
  assert(f.run.protocols.has('h2'));assert.equal(f.counts().stopped,1);
  console.log('PASS download reports browser-consumed bytes, not server offered bytes; finish and protocol metadata retained');
}
{
  const f=fixture({direction:'upload'});const result=await f.phase();
  assert.equal(result.bytes,5);assert.equal(result.seconds,.25);assert.equal(result.mbps,.00016);
  assert.equal(f.counts().calls,1);
  console.log('PASS upload uses host received-byte/time counters rather than queued browser bytes');
}
{
  for(const ticket of [{duration_limit_seconds:20},{byte_limit:2**30},{block_bytes:2**24},{streams:5},{id:'../outside'}]) {
    const f=fixture({ticket});await assert.rejects(f.phase(),/invalid speed-test limits/);assert.equal(f.counts().calls,0);
  }
  console.log('PASS browser rejects oversized limits, excess parallelism and invalid test paths before transferring data');
}
{
  const f=fixture({stall:true});const pending=f.phase();
  setTimeout(()=>f.run.abort.abort(),25);
  await assert.rejects(pending,/cancelled/);
  assert.equal(f.counts().aborted,2);assert.equal(f.counts().stopped,1);
  console.log('PASS cancellation aborts all transfer workers and still requests server cleanup');
}
{
  const f=fixture({stall:true,server:{bytes:0,reason:'time-limit'}});const result=await f.phase();
  assert.equal(result.bytes,0);assert.equal(f.counts().aborted,2);assert.equal(f.counts().stopped,1);
  console.log('PASS browser deadline bounds stalled requests and cleans up without a successful body transfer');
}
{
  const f=fixture({failCleanup:true});await assert.rejects(f.phase(),/finish unavailable/);
  const text=f.context.speedResultText({download:{mbps:8,bytes:1000000,seconds:1,byteLimitReached:false},error:'cancelled'});
  assert(text.includes('host → viewer'));assert(text.includes('Incomplete: cancelled'));assert(text.includes('Not maximum ISP speed, UDP capacity'));
  assert(!text.includes('fixture-only'));
  console.log('PASS cleanup failure remains an error and copy text identifies direction, partial status and measurement limits without credentials');
}
