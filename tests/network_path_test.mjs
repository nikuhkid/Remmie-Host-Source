import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../viewer/app.js',import.meta.url),'utf8').replaceAll('\r\n','\n');
function form(url,meta){
  const serverField={value:''},location={href:url,origin:new URL(url).origin};
  const context=vm.createContext({URL,serverField,location,document:{querySelector:()=>meta?{content:meta}:null}});
  vm.runInContext(source.slice(source.indexOf('function signalingBase('),source.indexOf('function videoCodecSupported(')),context);
  return serverField.value;
}
assert.equal(form('https://viewer.example/',''), '');
assert.equal(form('https://viewer.example/','https://node.example.ts.net'),'');
console.log('PASS public/manual form remains blank and rejects a cross-origin host hint');
assert.equal(form('https://node.example.ts.net/','https://node.example.ts.net'),'https://node.example.ts.net');
assert.equal(form('https://node.example.ts.net/?signal=https://explicit.example','https://node.example.ts.net'),'https://explicit.example');
console.log('PASS self-hosted form accepts only its own origin while preserving an explicit manual link');
const context=vm.createContext({});
vm.runInContext(source.slice(source.indexOf('function connectionRoute('),source.indexOf('async function showRoute(')),context);
assert.equal(context.connectionRoute(['host','srflx'],'public'),'Direct connection');
assert.equal(context.connectionRoute(['host','relay'],'public'),'Relayed connection');
console.log('PASS public route labels retain their existing direct/TURN meaning');
for(const types of [['host','host'],['host','relay']])assert.match(context.connectionRoute(types,'tailscale'),/Tailscale.*unverified/);
console.log('PASS a private ICE path never claims the underlying Tailscale VPN is relay-free');
