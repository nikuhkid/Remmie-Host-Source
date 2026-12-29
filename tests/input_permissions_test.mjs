import assert from 'node:assert/strict';import fs from 'node:fs';import vm from 'node:vm';
for(const folder of ['viewer','viewer-public']){
 const s=fs.readFileSync(new URL(`../${folder}/app.js`,import.meta.url),'utf8');const a=s.indexOf('const RemmieInputPolicy ='),b=s.indexOf('\nconst RemmieConnectionHelp',a);
 const context=vm.createContext({});vm.runInContext(s.slice(a,b)+'\nglobalThis.policy=RemmieInputPolicy;',context);
 const permits=(permissions,inputOptions,message)=>context.policy.permits({permissions,inputOptions},message);
 for(const type of ['key','shortcut','text-input'])assert(!permits({keyboard:false,mouse:true},{},{type}));
 for(const type of ['move','relative-move','button','wheel'])assert(!permits({keyboard:true,mouse:false},{},{type}));
 assert(permits({keyboard:false,mouse:false},{},{type:'release'}));assert(permits({keyboard:false,mouse:false},{},{type:'ping'}));
 assert(permits({keyboard:true},{immersiveKeyboard:false},{type:'key'}));assert(!permits({keyboard:true},{immersiveKeyboard:false},{type:'shortcut'}));
 for(const type of ['move','button','wheel'])assert(permits({mouse:true},{immersiveMouse:false},{type}));
 for(const type of ['relative-move','button','wheel'])assert(!permits({mouse:true},{immersiveMouse:false},{type,relative:true}));
 assert(permits({}, {},{type:'key'}));assert(permits({}, {},{type:'relative-move'}));
 assert(s.includes('session.inputOptions?.immersiveMouse === false'));assert(s.includes('features?.immersiveKeyboard === false'));
}
console.log('PASS independent hard mouse/keyboard limits, ordinary input without immersive capture, releases/heartbeat and legacy hosts');
