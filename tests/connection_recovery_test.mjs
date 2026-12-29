import assert from 'node:assert/strict';
import {connections, viewerSource} from './viewer_fixture.mjs';
import vm from 'node:vm';
import {webcrypto} from 'node:crypto';
const source=connections(viewerSource());
function fixture(fetcher){
  const context=vm.createContext({crypto:webcrypto,URL,fetch:fetcher,AbortController,AbortSignal,DOMException,setTimeout,clearTimeout});
  vm.runInContext(source+'\nglobalThis.api=RemmieConnections;',context);return context.api;
}
const api=fixture(fetch);
assert(api.retryPolicy('direct',403,false).recover);
assert(!api.retryPolicy('turn-tcp',401,true).recover);
for(const status of [409,429]){
  assert(api.retryPolicy('direct',status,true).recover);assert(api.retryPolicy('direct',status,true).sameMethodOnly);
  assert(!api.retryPolicy('direct',status,false).recover);
}
console.log('PASS direct HTTP rejection falls back, while established-session busy/rate-limit responses recover without method switching');
{
  const trace=[];
  const api=fixture(async(url,options)=>{
    const body=JSON.parse(options.body),path=new URL(url).pathname.split('/').at(-1);trace.push([path,body.key]);
    if(path==='authorize')return Response.json({key:'new-key-'.repeat(6),expiresIn:180});
    return body.key==='expired-key'.repeat(4)?Response.json({error:'Unauthorized'},{status:401}):Response.json({status:200,body:{ok:true}});
  });
  const plan=new api.Plan(api.homeOrigin+'/api/','synthetic-test-password');
  plan.relay.key='expired-key'.repeat(4);plan.relay.expires=Date.now()+60000;
  const method=new api.Method('turn-tcp',plan.relay);assert((await method.rpc('ice')).ok);
  assert.deepEqual(trace.map(row=>row[0]),['requests','authorize','requests']);
  console.log('PASS a host-invalidated cached capability is renewed once using the existing password');
}
{
  let calls=0;
  const api=fixture(async(url)=>{
    calls++;
    return new URL(url).pathname.endsWith('authorize')?Response.json({key:'new-key-'.repeat(6),expiresIn:180}):Response.json({error:'Unauthorized'},{status:401});
  });
  const plan=new api.Plan(api.homeOrigin+'/api/','synthetic-test-password');
  const method=new api.Method('turn-tcp',plan.relay);
  await assert.rejects(method.rpc('ice'),e=>e.status===401);assert.equal(calls,4);
  console.log('PASS repeated capability rejection is bounded rather than looping');
}
{
  let calls=0;
  const api=fixture(async()=>{calls++;return Response.json({error:'Incorrect password'},{status:401});});
  const plan=new api.Plan(api.homeOrigin+'/api/','synthetic-test-password');
  await assert.rejects(new api.Method('turn-tcp',plan.relay).rpc('ice'),e=>e.status===401);
  assert.equal(calls,1);
  console.log('PASS an incorrect password is refused without repeated authorization attempts');
}
