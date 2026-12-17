'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {build,indexAt,Player}=require('../../frontend/js/video_composition.js');
const asset={id:'a',path:'assets/a.mp4',status:'ready',metadata:{duration_ms:10000,preview:'preview/a.mp4'}};
const selection=(start,end,a=asset)=>({status:a.status,asset:a,source_start_ms:start,source_end_ms:end});
function project(){return {duration_ms:5000,segments:[{id:'s1',position:0,text:'第一段',slots:[{id:'a',duration_ms:1500,start_ms:0,end_ms:1500,selection:selection(3000,4500)},{id:'b',duration_ms:1000,start_ms:1500,end_ms:2500,selection:null}]},{id:'s2',position:1,text:'第二段',slots:[{id:'c',duration_ms:2000,start_ms:2500,end_ms:4500,selection:selection(5000,7000)},{id:'d',duration_ms:500,start_ms:4500,end_ms:5000,selection:selection(0,500,{...asset,status:'missing'})}]}]};}
class Video {
 constructor(){this.events={};this.currentTime=0;this.duration=10;this.readyState=0;this.seeking=false;this.paused=true;}
 addEventListener(k,f){(this.events[k]??=[]).push(f);}
 fire(k){for(const f of this.events[k]||[])f();}
 load(){this.playbackRate=this.defaultPlaybackRate??1;} removeAttribute(k){delete this[k];} pause(){this.paused=true;}
 play(){this.paused=false;this.fire('playing');return Promise.resolve();}
 metadata(){this.readyState=2;this.fire('loadedmetadata');this.fire('seeked');}
}
function setup(p=project()){
 const host={replaceChildren(...children){this.children=children;}},videos=[],updates=[];let now=0,seq=0;const frames=new Map();
 const player=new Player({plan:build(p),host,mediaUrl:x=>x,onUpdate:v=>updates.push(v),createVideo:()=>{const v=new Video();videos.push(v);return v;},createPlaceholder:()=>({}),now:()=>now,requestFrame:fn=>{frames.set(++seq,fn);return seq;},cancelFrame:id=>frames.delete(id)});
 return {player,host,videos,updates,step:ms=>{now+=ms;const batch=[...frames.values()];frames.clear();batch.forEach(f=>f());}};
}
test('plan preserves all slots and time boundaries without mutation',()=>{const p=project(),raw=JSON.stringify(p),plan=build(p);assert.deepEqual(plan.shots.map(x=>x.kind),['video','empty','video','invalid']);assert.deepEqual([0,1499,1500,2499,2500,4500,5000].map(x=>indexAt(plan,x)),[0,0,1,1,2,3,3]);assert.equal(JSON.stringify(p),raw);});
test('reject discontinuous timeline, malformed source range becomes gap',()=>{const p=project();p.segments[0].slots[0].selection.source_end_ms=9000;assert.equal(build(p).shots[0].kind,'invalid');p.segments[0].slots[1].start_ms=1600;assert.throws(()=>build(p));});
test('seek global time maps to nonzero source start and does not autoplay',()=>{const {player,videos}=setup();player.seek(900);videos[0].metadata();assert.equal(videos[0].currentTime,3.9);assert.equal(player.position,900);assert.equal(player.state,'ready');assert.ok(videos[0].paused);});
test('accelerated source seeking playback pause and next shot share screen time',()=>{
 const p=project();p.segments[0].slots[0].selection={...selection(3000,5700),playback_rate:1.8};
 const {player,videos}=setup(p);player.seek(500,{resume:true});videos[0].metadata();assert.equal(videos[0].currentTime,3.9);assert.equal(videos[0].playbackRate,1.8);
 videos[0].currentTime=4.8;videos[0].fire('timeupdate');assert.equal(Math.round(player.position),1000);player.pause();assert.equal(Math.round(player.position),1000);
 player.play();videos[0].currentTime=5.7;videos[0].fire('timeupdate');assert.equal(player.index,1);assert.equal(player.position,1500);
});
test('continuous playback crosses video, blank, second video, invalid, end',()=>{const {player,videos,step}=setup();player.seek(0,{resume:true});videos[0].metadata();videos[0].currentTime=4.5;videos[0].fire('timeupdate');assert.equal(player.index,1);assert.equal(player.position,1500);step(500);assert.equal(player.position,2000);step(500);assert.equal(player.index,2);assert.equal(player.position,2500);videos[1].metadata();assert.equal(videos[1].currentTime,5);videos[1].currentTime=7;videos[1].fire('timeupdate');assert.equal(player.index,3);step(500);assert.equal(player.state,'ended');assert.equal(player.position,5000);assert.equal(player.playing,false);player.play();assert.equal(player.position,0);assert.equal(player.state,'loading');});
test('pausing a blank interval freezes time and resumes remaining duration',()=>{const {player,step}=setup();player.seek(1700,{resume:true});step(200);player.pause();assert.equal(player.position,1900);step(3000);assert.equal(player.position,1900);player.play();step(600);assert.equal(player.index,2);});
test('buffering does not advance wall time; pause preserves source offset',()=>{const {player,videos,step}=setup();player.seek(0,{resume:true});step(1000);assert.equal(player.position,0);videos[0].metadata();videos[0].currentTime=3.6;videos[0].fire('waiting');step(1000);assert.equal(Math.round(player.position),600);step(500);assert.equal(Math.round(player.position),600);player.pause();step(500);assert.equal(Math.round(player.position),600);assert.ok(videos[0].paused);});
test('stale media events cannot modify newly sought slot',()=>{const {player,videos}=setup();player.seek(0,{resume:true});const stale=videos[0];player.seek(2800,{resume:false});stale.metadata();stale.fire('error');assert.equal(player.index,2);assert.equal(player.state,'loading');videos[1].metadata();assert.equal(videos[1].currentTime,5.3);player.dispose();videos[1].fire('error');assert.equal(player.closed,true);});
test('media error pauses, retry reloads same position; short actual media rejected',()=>{const {player,videos}=setup();player.seek(500,{resume:true});videos[0].fire('error');assert.equal(player.state,'error');assert.equal(player.playing,false);player.play();assert.equal(player.position,500);videos[1].duration=3;videos[1].metadata();assert.equal(player.state,'error');});
test('continuous source across script segments plays without reloading or duplicating boundary',()=>{
 const p=project();p.segments[0].slots[1].selection=selection(4500,5500);const {player,videos}=setup(p);
 player.seek(0,{resume:true});videos[0].metadata();videos[0].currentTime=4.52;videos[0].fire('timeupdate');
 assert.equal(player.index,1);assert.equal(player.video,videos[0]);assert.equal(videos.length,2);assert.equal(Math.round(player.position),1520);
 videos[0].currentTime=5.5;videos[0].fire('timeupdate');assert.equal(player.index,2);assert.equal(videos.length,2);
});
test('canonical shot crosses sentences without becoming two playback shots',()=>{
 const p=project();p.segments[0].start_ms=0;p.segments[0].end_ms=2500;p.segments[1].start_ms=2500;p.segments[1].end_ms=5000;
 p.shots=[{id:'actual',start_ms:0,end_ms:5000,duration_ms:5000,selection:selection(1000,6000)}];
 const plan=build(p);assert.equal(plan.shots.length,1);assert.equal(plan.shots[0].segments.length,2);assert.equal(plan.shots[0].sourceStart,1000);
 p.shots[0].start_ms=1;assert.throws(()=>build(p));
});

test('next source is decoded before the cut and reused without loading again',()=>{
 const p=project();p.segments[0].slots[1].selection=selection(1000,2000,{...asset,id:'next'});
 const {player,videos,host,updates}=setup(p);player.seek(0,{resume:true});videos[0].metadata();
 const first=videos[0],warm=videos[1];warm.metadata();assert.equal(player.upcoming.ready,true);assert.equal(warm.currentTime,1);
 first.currentTime=4.5;first.fire('timeupdate');
 assert.equal(player.video,warm);assert.equal(player.state,'playing');assert.equal(host.children[0],warm);
 assert.ok(!updates.some(s=>s.index===1&&s.state==='loading'));assert.equal(first.src,undefined);
});
test('unprepared next source keeps the last visible frame until its seek completes',()=>{
 const p=project();p.segments[0].slots[1].selection=selection(1000,2000,{...asset,id:'next'});
 const {player,videos,host}=setup(p);player.seek(0,{resume:true});videos[0].metadata();const first=videos[0],warm=videos[1];
 first.currentTime=4.5;first.fire('timeupdate');assert.equal(player.state,'transitioning');assert.equal(host.children[0],first);assert.ok(first.src);
 player.pause();warm.metadata();assert.equal(player.state,'ready');assert.equal(host.children[0],warm);assert.ok(warm.paused);assert.equal(first.src,undefined);
});
test('near-EOF buffering advances within the final frame rather than stalling',()=>{
 const {player,videos}=setup();player.seek(0,{resume:true});videos[0].duration=4.5;videos[0].metadata();
 videos[0].currentTime=4.488;videos[0].fire('waiting');assert.equal(player.index,1);assert.equal(player.position,1500);
});
