/* Private GitHub releases, accessed using an installer-carried application key. */
const MAX_METADATA = 65536;
const ASSET_HOSTS = new Set(['release-assets.githubusercontent.com', 'objects.githubusercontent.com', 'github-releases.githubusercontent.com']);
const reply = (status, message) => new Response(message, {status, headers: {'Cache-Control':'no-store','Content-Type':'text/plain; charset=utf-8'}});

async function boundedJSON(response) {
  if (!response.ok || Number(response.headers.get('content-length') || 0)>MAX_METADATA) throw Error('Upstream metadata unavailable');
  const reader=response.body.getReader(); let count=0; const parts=[];
  try { for (;;) { const {value,done}=await reader.read(); if(done)break; count+=value.byteLength; if(count>MAX_METADATA)throw Error('Oversized metadata'); parts.push(value); } }
  finally { await reader.cancel().catch(()=>{}); }
  const bytes=new Uint8Array(count);let offset=0;for(const part of parts){bytes.set(part,offset);offset+=part.length;}
  return JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes));
}

export function makeWorker(upstream=fetch, cryptoAPI=globalThis.crypto) {
  async function github(env,path,accept='application/vnd.github+json') {
    if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(env.GITHUB_REPOSITORY || '')) throw Error('Publisher not configured');
    return upstream(`https://api.github.com/repos/${env.GITHUB_REPOSITORY}${path}`,{method:'GET',redirect:'manual',headers:{
      'Authorization':`Bearer ${env.GITHUB_TOKEN}`,'User-Agent':'Remmie-private-updates','Accept':accept,'X-GitHub-Api-Version':'2022-11-28'}});
  }
  async function asset(env,id) {
    const response=await github(env,`/releases/assets/${id}`,'application/octet-stream');
    if ([301,302,303,307,308].includes(response.status)) {
      const target=new URL(response.headers.get('location'));
      if(target.protocol!=='https:' || target.port && target.port!=='443' || target.username || target.password || !ASSET_HOSTS.has(target.hostname))throw Error('Unexpected asset redirect');
      // The publisher's GitHub credential is never sent to the asset CDN.
      return upstream(target.href,{method:'GET',redirect:'error'});
    }
    return response;
  }
  async function catalogue(env) {
    const response=await github(env,'/releases/latest');
    const release=await boundedJSON(response);
    if(release.draft || release.prerelease || !Array.isArray(release.assets))return null;
    const feed=release.assets.find(a=>a.name==='remmie-update.json');
    if(!feed)return null;
    if(!Number.isSafeInteger(feed.id) || feed.id<1)throw Error('Invalid feed asset');
    const envelope=await boundedJSON(await asset(env,feed.id));
    if(!envelope || typeof envelope.payload!=='string' || typeof envelope.signature!=='string')throw Error('Invalid signed feed');
    const raw=Uint8Array.from(atob(envelope.payload),c=>c.charCodeAt(0));
    const key=await cryptoAPI.subtle.importKey('raw',Uint8Array.from(atob(env.PUBLIC_KEY),c=>c.charCodeAt(0)),{name:'Ed25519'},false,['verify']);
    if(!await cryptoAPI.subtle.verify('Ed25519',key,Uint8Array.from(atob(envelope.signature),c=>c.charCodeAt(0)),raw))throw Error('Invalid publisher signature');
    const manifest=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(raw));
    const selected=release.assets.find(a=>a.id===manifest.asset_id && a.name===manifest.filename && a.size===manifest.bytes);
    if(manifest.product!=='RemmieHost' || manifest.platform!=='windows-x64' || !selected ||
       !Number.isSafeInteger(selected.id) || !/^Remmie-Host-\d+\.\d+\.\d+-windows-x64-setup\.exe$/.test(selected.name))throw Error('Invalid update package');
    return {envelope,selected};
  }
  return {async fetch(request,env) {
    try {
      const url=new URL(request.url);
      if(request.method!=='GET')return reply(405,'Method not allowed');
      if(url.search || !/^\/v1\/(?:latest|package\/[1-9][0-9]*)$/.test(url.pathname))return reply(404,'Not found');
      if(!/^[a-f0-9]{64}$/.test(env.APP_KEY_SHA256 || '') || !env.GITHUB_TOKEN || !env.PUBLIC_KEY)return reply(503,'Update service unavailable');
      const token=/^Bearer ([A-Za-z0-9_-]{43,128})$/.exec(request.headers.get('Authorization') || '');
      if(!token)return reply(401,'Update access denied');
      const digest=new Uint8Array(await cryptoAPI.subtle.digest('SHA-256',new TextEncoder().encode(token[1])));
      let difference=0;for(let i=0;i<32;i++)difference|=digest[i]^parseInt(env.APP_KEY_SHA256.slice(i*2,i*2+2),16);
      if(difference)return reply(401,'Update access denied');
      const item=await catalogue(env);
      if(!item)return url.pathname==='/v1/latest'?new Response(null,{status:204,headers:{'Cache-Control':'no-store'}}):reply(404,'Package unavailable');
      if(url.pathname==='/v1/latest')return Response.json(item.envelope,{headers:{'Cache-Control':'no-store'}});
      if(url.pathname!==`/v1/package/${item.selected.id}`)return reply(404,'Package unavailable');
      const binary=await asset(env,item.selected.id);
      if(!binary.ok || /json/i.test(binary.headers.get('content-type') || ''))throw Error('Package unavailable');
      return new Response(binary.body,{status:200,headers:{'Content-Type':'application/octet-stream',
        'Cache-Control':'private, no-store, no-transform','Content-Length':String(item.selected.size),
        'Content-Disposition':`attachment; filename="${item.selected.name}"`}});
    } catch {return reply(503,'Update service temporarily unavailable');}
  }};
}

export default makeWorker();
