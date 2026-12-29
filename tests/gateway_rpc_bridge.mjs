// Fixture driver: actual browser transport + Worker handler + loopback host.
// Only the reserved test destination may be redirected to the loopback host.
import {connections, viewerSource, homeOrigin, gatewayOrigin} from './viewer_fixture.mjs';
import vm from 'node:vm';
import readline from 'node:readline';
import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
import {handleRequest} from './fixtures/worker/gateway.mjs';

const lines=readline.createInterface({input:process.stdin,crlfDelay:Infinity});
let config,api,relay;
const methods=new Map();
for await(const line of lines){
  const message=JSON.parse(line);
  if(!config){
    config=message;
    const throughGateway=async(url,options)=>{
      assert.equal(new URL(url).origin,gatewayOrigin);
      const request=new Request(url,{...options,headers:{...options.headers,Origin:'https://nikuhkid.github.io'}});
      const response=await handleRequest(request,{fetcher:async(target,upstream)=>{
        assert.equal(new URL(target).origin,homeOrigin);
        return fetch(new URL(new URL(target).pathname,config.base),upstream);
      }});
      assert.equal(response.headers.get('access-control-allow-origin'),'https://nikuhkid.github.io');
      return response;
    };
    const context=vm.createContext({crypto:webcrypto,URL,fetch:throughGateway,AbortController,AbortSignal,DOMException,setTimeout,clearTimeout});
    vm.runInContext(connections(viewerSource())+'\nglobalThis.api=RemmieConnections;',context);
    api=context.api;const plan=new api.Plan(homeOrigin+'/api/',config.password);
    assert.equal(plan.current(),'direct');assert(plan.next());assert.equal(plan.current(),'turn-tcp');relay=plan.relay;
    process.stdout.write(JSON.stringify({ready:true})+'\n');continue;
  }
  if(message.operation==='quit')break;
  try{
    let method=methods.get(message.attempt);
    if(!method){method=new api.Method('turn-tcp',relay);method.id=message.attempt;methods.set(message.attempt,method);}
    let result;
    if(message.operation==='cleanup'){
      method.offered=true;method.cancelKey=message.cancelKey;
      await method.cleanup();result={cleaned:true};
    }else result=await method.rpc(message.operation,message.payload||{});
    process.stdout.write(JSON.stringify({ok:true,body:result})+'\n');
  }catch(error){process.stdout.write(JSON.stringify({ok:false,error:error.message,status:error.status})+'\n');}
}
lines.close();
