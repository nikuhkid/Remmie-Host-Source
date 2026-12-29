// Offline test fixture. Addresses are reserved for examples.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {handleRequest} from './gateway.mjs';

const prefix='/api/relay/remmie-local-connection-v1/';
const origin='https://nikuhkid.github.io';
const body={key:'k'.repeat(43),method:'turn-tcp',operation:'ice',payload:{},attempt:'a'.repeat(32)};
const request=(path,value=body,headers={})=>new Request('https://gateway.example'+path,{method:'POST',
  headers:{Origin:origin,'Content-Type':'text/plain',...headers},body:JSON.stringify(value)});

test('preserves independent GET gateway and home health checks',async()=>{
  let calls=0;const deps={fetcher:async()=>{calls++;return Response.json({service:'Remmie',signaling:'ready'});}};
  assert.match(await(await handleRequest(new Request('https://gateway.example/'),deps)).text(),/^GATEWAY OK/);
  assert.equal(calls,0);
  assert.match(await(await handleRequest(new Request('https://gateway.example/health'),deps)).text(),/^HOME OK/);
  assert.equal(calls,1);
});

test('forwards only a fixed home startup path, with isolated headers and correct CORS',async()=>{
  let call;const response=await handleRequest(request(prefix+'requests',body,{Cookie:'PRIVATE',Authorization:'PRIVATE'}),{
    fetcher:async(...args)=>{call=args;return Response.json({status:200,body:{iceTransportPolicy:'relay'}});},
  });
  assert.equal(response.status,200);assert.equal(response.headers.get('access-control-allow-origin'),origin);
  assert.equal(call[0],'https://host.example.invalid'+prefix+'requests');
  assert.deepEqual(call[1].headers,{'Content-Type':'text/plain;charset=UTF-8',Accept:'application/json',Origin:origin});
  assert.equal(call[1].redirect,'manual');assert.equal(call[1].cache,'no-store');
  assert.match(response.headers.get('cache-control'),/no-store/);
});

test('authorization and all three TCP operations preserve the required JSON payload',async()=>{
  for(const [path,value] of [[prefix+'authorize',{password:'synthetic-test-password'}],
    ...['ice','offer','cancel'].map(operation=>[prefix+'requests',{...body,operation,payload:{synthetic:true}}])]){
    let forwarded;const response=await handleRequest(request(path,value),{fetcher:async(_url,options)=>{
      forwarded=JSON.parse(options.body);return Response.json(path.endsWith('authorize')?{key:'x'.repeat(43),expiresIn:180}:{status:200,body:{ok:true}});
    }});
    assert.equal(response.status,200);assert.deepEqual(forwarded,value);
  }
});

test('foreign origins, arbitrary paths, other protocols and extra target parameters cannot reach home',async()=>{
  const deps={fetcher:()=>assert.fail('must not forward')};
  for(const r of [request(prefix+'requests',body,{Origin:'https://evil.example'}),request('/api/offer'),
    request(prefix+'requests',{...body,method:'turn-tls'}),request(prefix+'requests',{...body,target:'https://evil.example'}),
    request(prefix+'requests',{...body,payload:[]}),request(prefix+'authorize',{password:'p',url:'https://evil.example'})]){
    assert([400,403,404].includes((await handleRequest(r,deps)).status));
  }
});

test('preflight allows only the expected browser origin and POST',async()=>{
  const response=await handleRequest(new Request('https://gateway.example'+prefix+'authorize',{method:'OPTIONS',headers:{Origin:origin}}));
  assert.equal(response.status,204);assert.equal(response.headers.get('access-control-allow-origin'),origin);
  assert.equal(response.headers.get('access-control-allow-methods'),'POST, OPTIONS');
});

test('password denial, busy host and rate limit statuses are preserved',async()=>{
  for(const status of [401,409,429]){
    const response=await handleRequest(request(prefix+'authorize',{password:'synthetic'}),{fetcher:async()=>Response.json({error:'Host refused'},{status})});
    assert.equal(response.status,status);assert.equal((await response.json()).error,'Host refused');
  }
});

test('redirects, non-JSON responses and oversized payloads fail without exposing upstream bodies',async()=>{
  for(const response of [new Response('PRIVATE',{status:302,headers:{Location:'https://evil.example'}}),
    new Response('PRIVATE'),new Response('x'.repeat(131073))]){
    const result=await handleRequest(request(prefix+'requests'),{fetcher:async()=>response});
    assert.equal(result.status,502);assert(!(await result.text()).includes('PRIVATE'));
  }
  const oversized=await handleRequest(request(prefix+'authorize',{password:'x'.repeat(65537)}),{fetcher:()=>assert.fail('must not forward')});
  assert.equal(oversized.status,400);
});

test('deadline returns a bounded timeout rather than a hung offer',async()=>{
  const result=await handleRequest(request(prefix+'requests'),{timeoutMs:2,fetcher:async(_url,{signal})=>
    new Promise((_resolve,reject)=>signal.addEventListener('abort',()=>reject(Error('PRIVATE')),{once:true}))});
  assert.equal(result.status,504);assert(!(await result.text()).includes('PRIVATE'));
});
