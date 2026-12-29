import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../viewer/app.js',import.meta.url),'utf8');
const context={active:{hostTimings:null}};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('function audioPerformanceInterval('),source.indexOf('function updatePerformance(')),context);
function report(t,{audio=true,id='audio',reset=false}={}){
 const values=[['video',{id:'video',type:'inbound-rtp',kind:'video',timestamp:t*1000,bytesReceived:t*1000000,
  framesDecoded:t*30,framesDropped:0,packetsReceived:t*100,packetsLost:0,totalDecodeTime:t*.06,
  jitterBufferDelay:t*1.2,jitterBufferEmittedCount:t*30,freezeCount:0,decoderImplementation:'test-decoder',powerEfficientDecoder:true}]];
 if(audio)values.push(['audio',{id,type:'inbound-rtp',kind:'audio',timestamp:t*1000,bytesReceived:reset?1:t*24000,
  packetsReceived:t*50,packetsLost:t-1,totalSamplesReceived:t*48000,concealedSamples:(t-1)*480,
  concealmentEvents:(t-1)*2,jitterBufferDelay:t*480,jitterBufferEmittedCount:t*48000}]);
 return new Map(values);
}
const first=context.performanceInterval(report(1),null);
const next=context.performanceInterval(report(2),first.baseline);
const result=context.summarizePerformance([next.sample]);
assert.equal(result.fps,30);assert.equal(result.videoPayloadMbps,8);
assert.equal(result.audio.payloadMbps,.192);assert.equal(result.audio.concealedSamplesPercent,1);
assert.equal(result.audio.concealmentEvents,2);assert.equal(result.audio.jitterBufferMs,10);
assert.ok(Math.abs(result.audio.packetLossPercent-100/51)<1e-9);
assert.equal(result.decoder,'test-decoder');
console.log('PASS audio/video rate, loss, concealment and jitter deltas');
const missingFirst=context.performanceInterval(report(1,{audio:false}),null);
const missing=context.performanceInterval(report(2,{audio:false}),missingFirst.baseline);
assert.equal(context.summarizePerformance([missing.sample]).audio.payloadMbps,null);
assert.equal(context.summarizePerformance([missing.sample]).audio.concealmentEvents,null);
console.log('PASS absent audio statistics remain unavailable');
const changed=context.performanceInterval(report(2,{id:'replacement'}),first.baseline);
assert.equal(changed.sample.audio,null);
assert.ok(context.performanceInterval(report(3,{id:'replacement'}),changed.baseline).sample.audio);
console.log('PASS audio stream replacement establishes a new baseline');
assert.equal(context.performanceInterval(report(2,{reset:true}),first.baseline).sample.audio,null);
console.log('PASS reset audio byte counters are not counted as traffic');
