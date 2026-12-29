import assert from 'node:assert/strict';
import {connections, viewerSource} from './viewer_fixture.mjs';
import vm from 'node:vm';
import {webcrypto} from 'node:crypto';

const source=connections(viewerSource());
const context=vm.createContext({crypto:webcrypto,URL,fetch,AbortController,AbortSignal,DOMException,setTimeout,clearTimeout});
vm.runInContext(source+'\nglobalThis.api=RemmieConnections;',context);
const api=context.api;
for (const folder of ['viewer','viewer-public']) {
  const plain=vm.runInNewContext(connections(viewerSource(folder,false))+'\nRemmieConnections', {URL});
  assert.deepEqual(Array.from(new plain.Plan(api.homeOrigin+'/api/','test').methods),['direct']);
  const configured=vm.runInNewContext(connections(viewerSource(folder))+'\nRemmieConnections', {URL});
  assert.equal(new URL(configured.endpoint(api.homeOrigin+'/api/','test').url).origin,api.gatewayOrigin);
  for (const url of [api.homeOrigin+'.other.invalid',api.homeOrigin+':8443',api.homeOrigin+'/?query',
    api.homeOrigin+'/#fragment',api.homeOrigin.replace('https://','https://user@'),api.homeOrigin.replace('https:','http:')]) {
    assert.equal(configured.endpoint(url,'test'),null);
  }
}
const plan=new api.Plan(api.homeOrigin+'/api/','synthetic-test-password');
assert.deepEqual(Array.from(plan.methods),['direct','turn-tcp']);
assert.equal(plan.current(),'direct');assert(plan.next());assert.equal(plan.current(),'turn-tcp');assert(!plan.next());
plan.reset();assert.equal(plan.current(),'direct');
assert.equal(new URL(plan.relay.url).origin,api.gatewayOrigin);
assert.deepEqual(Array.from(new api.Plan('https://different.example/api/','synthetic-test-password').methods),['direct']);
assert.equal(api.endpoint(api.homeOrigin+'/api/private-token','synthetic-test-password'),null);
assert.equal(api.endpoint('https://other.example','synthetic-test-password'),null);
for(let n=0;n<40;n++)plan.record('a'.repeat(16)+n,'direct','failed',503);
assert.equal(plan.attempts.length,32);assert(!JSON.stringify(plan.attempts).includes('synthetic-test-password'));
console.log('PASS original first, one Worker/TCP fallback, bounded exhaustion, and protected destination binding');

const tcp={iceTransportPolicy:'relay',iceServers:[{urls:'turn:host.example:443?transport=tcp',username:'u',credential:'p'}]};
assert(api.relayConfiguration(tcp));
for(const iceServers of [[],[null],[{urls:['stun:host.example'],username:'u',credential:'p'}],
  [{urls:'turn:host.example?transport=udp',username:'u',credential:'p'}],
  [{urls:'turns:host.example?transport=tcp',username:'u',credential:'p'}],[{urls:{length:1},username:'u',credential:'p'}]]){
  assert(!api.relayConfiguration({...tcp,iceServers}));
}
assert(!api.relayConfiguration({...tcp,iceTransportPolicy:'all'}));
console.log('PASS fallback requires relay-only TURN over TCP and rejects TLS, UDP and malformed configurations');

if(process.argv.includes('--integration')){
  let input='';for await(const chunk of process.stdin)input+=chunk;
  const config=JSON.parse(input);
  const relay=config.local?{url:new URL('/api/relay/remmie-local-connection-v1/',config.server).href,password:config.password,key:null,expires:0}:
    {url:config.link.split('#')[0],key:config.link.split('#')[1],expires:Date.now()+60000};
  const method=new api.Method('turn-tcp',relay);
  const ice=await method.rpc('ice');assert(api.relayConfiguration(ice));
  method.offered=true;
  const answer=await method.rpc('offer',{type:'offer',sdp:'synthetic-offer',cancelKey:method.cancelKey});
  assert.equal(answer.type,'answer');assert.equal(answer.connectionMethod,'turn-tcp');
  await method.cleanup();
  console.log('PASS actual TURN/TCP client startup, offer and cancellation');
  const abort=new AbortController();abort.abort(new DOMException('cancel','AbortError'));
  await assert.rejects(method.rpc('ice',{},abort.signal),e=>e.name==='AbortError');
  console.log('PASS cancellation prevents an aborted fallback request');
}
