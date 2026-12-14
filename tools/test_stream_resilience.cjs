const assert=require('node:assert/strict');
const {Session,sources}=require('../assets/stream-resilience.js');
const good={url:'https://media.example/a.mp4',type:'mp4',verifiedAt:new Date().toISOString()};
assert.equal(sources({url:good.url,type:'mp4',fallbacks:[good,{...good,url:'https://media.example/old',verifiedAt:'2000-01-01'}]}).length,1);
let selected=[];
const item={url:'https://media.example/primary',type:'mp4',contentKind:'vod',sourceKey:'movie:1',fallbacks:[good]};
const s=new Session({item,onSource:(source)=>selected.push(source.url),onStatus:()=>{}});
s.start();assert.equal(selected.length,1);s.advance();assert.equal(selected[1],good.url);
let listeners={};const player={on:(e,f)=>listeners[e]=f,off:(e)=>delete listeners[e],currentTime:()=>123,duration:()=>1000};
s.attach(player);listeners.timeupdate();assert.equal(s.position,123);
s.autoplayError({name:'NotAllowedError'});assert.equal(s.paused,true);assert.equal(s.switching,false);
s.stop();assert.equal(Object.keys(listeners).length,0);assert.equal(s.timers.size,0);
let plays=0;const stopped=new Session({item,onSource:()=>plays++,onStatus:()=>{}});stopped.stop();stopped.start();assert.equal(plays,0);
// A real watchdog tick must recover a stalled source, but must respect pause.
let ticks=[];const watched=new Session({item,onSource:()=>{},onStatus:()=>{}});
watched.later=(fn)=>{ticks.push(fn);return 0;};watched.attach(player);watched.lastProgress=Date.now()-41000;ticks.shift()();assert.equal(watched.switching,true);watched.stop();
ticks=[];const paused=new Session({item,onSource:()=>{},onStatus:()=>{}});
paused.later=(fn)=>{ticks.push(fn);return 0;};paused.attach(player);paused.paused=true;paused.lastProgress=Date.now()-60000;ticks.shift()();assert.equal(paused.switching,false);paused.stop();
(async()=>{
  let resolve;const r=new Session({item,onSource:()=>{},onStatus:()=>{},refresh:()=>new Promise(done=>resolve=done)});
  r.queue=[];r.recoverCatalogue();r.stop();resolve({...item,url:'https://media.example/new'});await Promise.resolve();assert.equal(r.stopped,true);assert.equal(r.queue.length,0);
  const wrong=new Session({item,onSource:()=>{throw Error('Wrong title selected');},onStatus:()=>{},refresh:async()=>({...item,sourceKey:'movie:other'})});
  wrong.queue=[];await wrong.recoverCatalogue();assert.equal(wrong.queue.length,0);wrong.stop();
  console.log('Recovery tests passed: fallback, expiry, resume state, autoplay, cleanup and stale-request cancellation.');
})().catch(error=>{console.error(error);process.exitCode=1;});
