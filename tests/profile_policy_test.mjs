import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const app=fs.readFileSync(new URL('../viewer/app.js',import.meta.url),'utf8');
const start=app.indexOf('const RemmieProfilePolicy =');
const end=app.indexOf('\n})();',start)+6;
const context=vm.createContext({});vm.runInContext(app.slice(start,end)+'\nglobalThis.policy=RemmieProfilePolicy;',context);
const {Recovery,budget}=context.policy;
const order=['h264-hardware','av1','h264-software','vp9'];
const support=Object.fromEntries(order.map(x=>[x,true]));
{
 const p=new Recovery('gaming',order,support);p.adopt(order[0],0);
 const bad={fps:10,freezes:1,decodeMs:30,jitterBufferMs:250};
 assert(!p.observe(bad,60,1000));
 for(const at of [6000,8000,10000])assert(!p.observe(bad,60,at));
 assert(p.observe(bad,60,12000));
 assert.equal(p.advance(order[0],12000),'av1');
 assert.equal(p.advance('av1',13000),null);
 assert.equal(p.advance('av1',33000),'h264-software');
 assert.equal(p.advance('h264-software',54000),'vp9');
 assert.equal(p.advance('vp9',75000),null);
 console.log('PASS sustained bad windows, exact chain, cooldown and terminal VP9');
}
{
 const p=new Recovery('gaming',order,{...support,av1:false});p.adopt(order[0],0);
 assert.equal(p.advance(order[0],100,true),'h264-software');
 const office=new Recovery('office',['vp9'],{vp9:true});assert.equal(office.advance('vp9',100,true),null);
 const vp8=new Recovery('office',['vp8'],{vp8:true});assert.equal(vp8.order.length,0);
 console.log('PASS unsupported routes skipped, Office has no alternate, VP8 never enters automatic policy');
}
{
 const p=new Recovery('general',['h264-software','vp9'],support);p.adopt('h264-software',0);
 for(const at of [6000,8000,10000])assert(!p.observe({fps:5},30,at));
 assert(!p.observe({fps:5},30,12000,true));
 assert(!p.observe({fps:5},30,14000));
 assert(!p.observe({fps:30,freezes:0},30,16000));
 assert(!p.observe({fps:null},30,18000));
 assert.equal(p.samples.length,0);
 for(const at of [20000,22000,24000])assert(!p.observe({fps:5},30,at));
 assert(!p.observe({fps:5},30,40000));assert.equal(p.samples.length,1);
 assert.equal(budget(10,5,50),10);assert.equal(budget(100,0,8),8);assert.equal(budget(.1,0,50),null);
 console.log('PASS measurements/hidden or busy work reset bad-window evidence; safe combined bandwidth arithmetic');
}
