// Offline test fixture. Addresses are reserved for examples.
// Connection startup only. TURN/TCP media connects to the host, not this Worker.
import {handleRequest as healthProbe} from './health-probe.mjs';

const HOME = 'https://host.example.invalid';
const PREFIX = '/api/relay/remmie-local-connection-v1/';
const ORIGINS = new Set(['https://nikuhkid.github.io', HOME]);
const TOKEN = /^[A-Za-z0-9_-]{16,128}$/;

async function readBounded(stream, limit) {
  if (!stream) throw Error('missing body');
  const reader=stream.getReader(), decoder=new TextDecoder();
  let total=0, text='';
  try {
    while (true) {
      const {value,done}=await reader.read();
      if(done)break;
      total+=value.byteLength;
      if(total>limit)throw Error('body limit');
      text+=decoder.decode(value,{stream:true});
    }
    return JSON.parse(text+decoder.decode());
  } finally {await reader.cancel().catch(()=>{});}
}

export async function handleRequest(request, {fetcher=fetch, timeoutMs=28000}={}) {
  const url=new URL(request.url);
  if(request.method==='GET')return healthProbe(request,{fetcher});
  const origin=request.headers.get('Origin');
  const allowedOrigin=ORIGINS.has(origin);
  const headers={
    'Content-Type':'application/json; charset=utf-8',
    'Cache-Control':'no-store, max-age=0',
    'X-Content-Type-Options':'nosniff',
    'Referrer-Policy':'no-referrer',
    'Vary':'Origin',
    ...(allowedOrigin?{'Access-Control-Allow-Origin':origin}:{}),
  };
  const reply=(body,status=200)=>new Response(JSON.stringify(body),{status,headers});
  if(![PREFIX+'authorize',PREFIX+'requests'].includes(url.pathname))return reply({error:'Not found'},404);
  if(!allowedOrigin)return reply({error:'Viewer origin is not allowed'},403);
  if(request.method==='OPTIONS')return new Response(null,{status:204,headers:{...headers,
    'Access-Control-Allow-Methods':'POST, OPTIONS','Access-Control-Allow-Headers':'Content-Type'}});
  if(request.method!=='POST')return reply({error:'Method not allowed'},405);
  let value;
  try {value=await readBounded(request.body,65536);}
  catch {return reply({error:'Invalid connection request'},400);}
  if(!value||typeof value!=='object'||Array.isArray(value))return reply({error:'Invalid connection request'},400);
  if(url.pathname.endsWith('/authorize')) {
    if(Object.keys(value).some(k=>k!=='password')||typeof value.password!=='string'||new TextEncoder().encode(value.password).length>256)
      return reply({error:'Invalid authentication request'},400);
  } else if(Object.keys(value).some(k=>!['key','method','operation','payload','attempt'].includes(k))||
      value.method!=='turn-tcp'||!['ice','offer','cancel'].includes(value.operation)||
      typeof value.key!=='string'||value.key.length<32||value.key.length>256||
      typeof value.attempt!=='string'||!TOKEN.test(value.attempt)||!value.payload||
      typeof value.payload!=='object'||Array.isArray(value.payload)) {
    return reply({error:'Invalid TURN/TCP startup request'},400);
  }
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),timeoutMs);
  const disconnected=()=>controller.abort();
  if(request.signal.aborted)disconnected();else request.signal.addEventListener('abort',disconnected,{once:true});
  try {
    const response=await fetcher(HOME+url.pathname,{
      method:'POST',headers:{'Content-Type':'text/plain;charset=UTF-8','Accept':'application/json','Origin':origin},
      body:JSON.stringify(value),signal:controller.signal,redirect:'manual',cache:'no-store',
    });
    if(response.status>=300&&response.status<400){await response.body?.cancel();return reply({error:'Home redirected the connection request'},502);}
    let body;
    try {body=await readBounded(response.body,131072);}
    catch {return reply({error:'Home returned an invalid connection response'},502);}
    if(!body||typeof body!=='object'||Array.isArray(body))return reply({error:'Home returned an invalid connection response'},502);
    return reply(body,response.status);
  } catch {
    return reply({error:controller.signal.aborted?'Connection startup timed out':'Home connection service is unreachable'},controller.signal.aborted?504:502);
  } finally {
    clearTimeout(timer);request.signal.removeEventListener('abort',disconnected);
  }
}

export default {fetch:request=>handleRequest(request)};
