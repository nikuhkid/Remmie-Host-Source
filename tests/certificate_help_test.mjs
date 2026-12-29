import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
for (const folder of ['viewer','viewer-public']) {
  const source=fs.readFileSync(new URL(`../${folder}/app.js`,import.meta.url),'utf8');
  const start=source.indexOf('const RemmieConnectionHelp =');
  const end=source.indexOf('\nfunction hideConnectionHelp()',start);
  const context=vm.createContext({URL});vm.runInContext(source.slice(start,end)+'\nglobalThis.help=RemmieConnectionHelp;',context);
  const describe=(address,name='TypeError')=>context.help.describe(address,{name});
  for(const ip of ['100.64.0.1','100.127.255.254','192.168.1.2','10.2.3.4','172.16.0.1','127.0.0.1'])assert(describe(`https://${ip}/api/`).privateCertificate,ip);
  for(const host of ['node.example.ts.net','example.com','8.8.8.8','100.128.0.1','172.32.0.1'])assert.equal(describe(`https://${host}/api/`).privateCertificate,false,host);
  assert(describe('https://100.90.80.70').tailnetRange);assert(!describe('https://192.168.1.2').tailnetRange);
  for(const name of ['AbortError','TimeoutError','Error'])assert.equal(describe('https://100.90.80.70',name),null);
  assert.equal(describe('http://127.0.0.1'),null);assert.equal(describe('bad url'),null);
  assert.equal(describe('https://host.example/api/secret?password=not-a-real-password').origin,'https://host.example');
  const html=fs.readFileSync(new URL(`../${folder}/index.html`,import.meta.url),'utf8');
  assert(/id="connection-help"[^>]*hidden/.test(html));assert(html.includes('may use the host'));
  assert(!html.match(/<input[^>]*id="server"[^>]*>/)[0].includes('placeholder='));assert(html.includes('noopener noreferrer'));
}
console.log('PASS private-address guidance, ordinary DNS/public IP handling, conditional failure, no certificate diagnosis, no secrets, both viewer variants');
