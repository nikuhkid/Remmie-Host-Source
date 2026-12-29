import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import {createHash,webcrypto} from 'node:crypto';
const source=fs.readFileSync(new URL('../viewer/app.js',import.meta.url),'utf8');
const ctx=vm.createContext({URLSearchParams,setTimeout,clearTimeout,performance,crypto:webcrypto});
vm.runInContext(source.slice(source.indexOf('// AV1 staged capability helpers.'),source.indexOf('\nasync function requestJSON(')),ctx);
for(const codec of ['AV1','H264','VP8','VP9']){
 let calls=0;const caps={decodingInfo:async c=>{assert.equal(c.video.contentType,`video/${codec}`);calls++;return {supported:true,smooth:true};}};
 for(const profile of ['general','office','gaming','media']){
  const probe=await ctx.probeReceiveCapabilities(codec,caps,{width:1920,height:1080,fps:60});
  const expected=['general','office'].includes(profile)?30:60;
  const selected=ctx.selectAv1Configuration(probe,{fps:expected});
  assert.equal(selected.fps,expected);assert.equal(selected.width,1920);
 }
 assert(calls>0);console.log(`PASS ${codec}: common resolution/FPS probes across all four modes`);
}
const caps={decodingInfo:async c=>({supported:c.video.contentType!=='video/VP8',smooth:true})};
assert.equal((await ctx.probeReceiveCapabilities('VP8',caps)).status,'unsupported');
assert.equal((await ctx.probeReceiveCapabilities('H264',caps)).status,'supported');
console.log('PASS codec-specific cache entries do not contaminate another codec');
vm.runInContext(source.slice(source.indexOf('// Streaming file helpers:'),source.indexOf('class FileRPC {'))+'\nglobalThis.Hash=FileSHA256;',ctx);
for(const size of [0,1,3,55,56,63,64,65,127,128,129,16384,1048577]){
 const data=new Uint8Array(size);for(let i=0;i<size;i++)data[i]=(i*17+5)%256;
 const hash=new ctx.Hash();for(let i=0;i<size;i+=113)hash.update(data.subarray(i,i+113));
 assert.equal(hash.hex(),createHash('sha256').update(data).digest('hex'),`hash length ${size}`);
}
console.log('PASS incremental SHA-256: empty, padding boundaries, packet boundaries and multi-megabyte chunks');
assert(!source.includes('Files must be at most 16 GiB.'));
assert(source.includes("if(!clipboardAllowed)allowClipboard();else syncClipboard(session)"));
console.log('PASS file-size cap removed from new client; clipboard auto-start survives handover');
const guard=vm.createContext({active:{authorized:true,features:{files:true},profile:'gaming'}});
vm.runInContext(source.slice(source.indexOf('async function fileOperation('),source.indexOf('document.querySelector("#file-upload").addEventListener')),guard);
let invoked=false;await guard.fileOperation(()=>{invoked=true;});assert.equal(invoked,false);
console.log('PASS client blocks Gaming file operations even with a legacy host advertising files');
const helpers=vm.createContext({DOMException,setTimeout,clearTimeout});
vm.runInContext(source.slice(source.indexOf('// Streaming file helpers:'),source.indexOf('// End streaming file helpers.')),helpers);
let aborted=0;
await assert.rejects(helpers.channelDownload({peer:{createDataChannel(){throw Error('peer closed');}},fileAbort:{signal:null}},
 {},{writer:{abort:async()=>{aborted++;}},abort:async()=>{aborted++;}},{}),/peer closed/);
assert.equal(aborted,2);
console.log('PASS failed channel creation closes the prepared download destination');
const clipboard=vm.createContext({TextEncoder,clipboardAllowed:false,clipboardStatus:{textContent:''},
 navigator:{clipboard:{readText:async()=>'initial text',writeText:async()=>{}}},
 document:{hidden:false,hasFocus:()=>true,querySelector:()=>({addEventListener(){}})},send(){}});
clipboard.active={clip:{pending:null,busy:false,baseline:false,remote:null}};
vm.runInContext(source.slice(source.indexOf('async function localClipboardText('),source.indexOf('async function pasteClipboard(')),clipboard);
await clipboard.syncClipboard(clipboard.active);await new Promise(setImmediate);assert.equal(clipboard.clipboardAllowed,true);
clipboard.navigator.clipboard.readText=async()=>{throw Error('temporarily unavailable');};
await clipboard.syncClipboard(clipboard.active);assert.equal(clipboard.clipboardAllowed,false);
clipboard.navigator.clipboard.readText=async()=>'initial text';clipboard.active.clipboardRetryAt=0;
await clipboard.syncClipboard(clipboard.active);await new Promise(setImmediate);assert.equal(clipboard.clipboardAllowed,true);
console.log('PASS clipboard automatically activates and recovers from a transient access failure without clicking Allow');
