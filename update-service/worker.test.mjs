import test from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto,generateKeyPairSync,sign,createHash} from 'node:crypto';
import {makeWorker} from './worker.mjs';

const token='a'.repeat(43),{privateKey,publicKey}=generateKeyPairSync('ed25519');
const publicRaw=publicKey.export({type:'spki',format:'der'}).subarray(-32).toString('base64');
const bytes=Buffer.from('owned fake installer');
const metadata={format:1,product:'RemmieHost',platform:'windows-x64',version:'0.4.2',sequence:200,notes:'Fixture',
  asset_id:2,filename:'Remmie-Host-0.4.2-windows-x64-setup.exe',bytes:bytes.length,sha256:createHash('sha256').update(bytes).digest('hex')};
function envelope(value=metadata){const raw=Buffer.from(JSON.stringify(value));return {payload:raw.toString('base64'),signature:sign(null,raw,privateKey).toString('base64')};}
const env={GITHUB_REPOSITORY:'owner/private-repo',GITHUB_TOKEN:'publisher-only-test-token',APP_KEY_SHA256:createHash('sha256').update(token).digest('hex'),PUBLIC_KEY:publicRaw};
const request=(path='/v1/latest',credential=token)=>new Request('https://updates.example.test'+path,{headers:credential?{Authorization:'Bearer '+credential}:{}});
function fixture(options={}){
  const calls=[];
  const fetcher=async (url,init={})=>{
    calls.push({url,init});
    if(url.endsWith('/releases/latest'))return Response.json({assets:[{id:1,name:'remmie-update.json'},
      {id:2,name:metadata.filename,size:bytes.length},{id:3,name:'private-documents.zip',size:10}]},{status:options.githubStatus || 200});
    if(url.endsWith('/assets/1'))return Response.json(options.envelope || envelope());
    if(url.endsWith('/assets/2')){
      if(options.redirect)return new Response(null,{status:302,headers:{Location:options.redirect}});
      return new Response(bytes,{headers:{'Content-Type':'application/octet-stream'}});
    }
    if(url.startsWith('https://release-assets.githubusercontent.com/'))return new Response(bytes);
    throw Error('Unexpected upstream fetch');
  };
  return {worker:makeWorker(fetcher,webcrypto),calls};
}

test('anonymous and wrong installation keys cannot query GitHub or discover packages',async()=>{
  for(const key of [null,'b'.repeat(43)]){
    const {worker,calls}=fixture();assert.equal((await worker.fetch(request('/v1/latest',key),env)).status,401);assert.equal(calls.length,0);
  }
});
test('valid installation gets only the signed manifest, never the publisher token',async()=>{
  const {worker,calls}=fixture();const result=await worker.fetch(request(),env);assert.equal(result.status,200);
  const text=await result.text();assert.deepEqual(JSON.parse(text),envelope());assert.ok(!text.includes(env.GITHUB_TOKEN));
  assert.ok(calls.every(c=>c.init.headers.Authorization==='Bearer '+env.GITHUB_TOKEN));
});
test('only the exact signed package can be downloaded, not unrelated private assets',async()=>{
  const {worker}=fixture();assert.equal((await worker.fetch(request('/v1/package/3'),env)).status,404);
  const binary=await worker.fetch(request('/v1/package/2'),env);assert.equal(binary.status,200);
  assert.equal(Buffer.from(await binary.arrayBuffer()).toString(),bytes.toString());assert.match(binary.headers.get('cache-control'),/no-store/);
});
test('tampered manifest does not authorize metadata or installer access',async()=>{
  const bad=envelope();bad.payload=Buffer.from(JSON.stringify({...metadata,asset_id:3})).toString('base64');
  const {worker}=fixture({envelope:bad});assert.equal((await worker.fetch(request(),env)).status,503);
});
test('publisher credential is stripped before a private release asset CDN redirect',async()=>{
  const {worker,calls}=fixture({redirect:'https://release-assets.githubusercontent.com/owned?temporary=fixture'});
  assert.equal((await worker.fetch(request('/v1/package/2'),env)).status,200);
  const cdn=calls.find(c=>c.url.startsWith('https://release-assets.githubusercontent.com/'));
  assert.equal(cdn.init.headers,undefined);assert.equal(cdn.init.redirect,'error');
});
test('untrusted redirect and upstream access failures stay generic',async()=>{
  const {worker}=fixture({redirect:'https://attacker.example.test/steal'});
  assert.equal((await worker.fetch(request('/v1/package/2'),env)).status,503);
  const failed=fixture({githubStatus:403});assert.equal((await failed.worker.fetch(request(),env)).status,503);
});
test('unexpected methods, paths and query strings are rejected',async()=>{
  const {worker,calls}=fixture();
  for(const path of ['/v1/latest?token=secret','/v1/package/../../contents/private','/arbitrary'])assert.equal((await worker.fetch(request(path),env)).status,404);
  assert.equal((await worker.fetch(new Request('https://updates.example.test/v1/latest',{method:'POST'}),env)).status,405);assert.equal(calls.length,0);
});
test('missing publisher configuration cannot fall back to public releases',async()=>{
  const {worker,calls}=fixture();assert.equal((await worker.fetch(request(),{...env,GITHUB_TOKEN:''})).status,503);assert.equal(calls.length,0);
});
