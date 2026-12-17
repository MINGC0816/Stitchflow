'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {captionClauses,buildCaptions,captionAt,build}=require('../../frontend/js/video_composition.js');
test('Chinese sentences display one clause at a time with exact original segment boundaries',()=>{
 const segments=[{id:'a',text:'附近盛世花城的小姐姐，之前只去万象城买衣服，现在一周来我家逛了三次。',start_ms:0,end_ms:9000}],before=JSON.stringify(segments),cues=buildCaptions(segments);
 assert.equal(cues.length,3);assert.deepEqual(cues.map(c=>c.text),['附近盛世花城的小姐姐，','之前只去万象城买衣服，','现在一周来我家逛了三次。']);assert.equal(cues[0].start_ms,0);assert.equal(cues.at(-1).end_ms,9000);assert.equal(JSON.stringify(segments),before);
 for(let i=0;i<cues.length;i++){assert.equal(captionAt(cues,cues[i].start_ms),cues[i]);if(i)assert.equal(cues[i-1].end_ms,cues[i].start_ms);}assert.equal(captionAt(cues,9000),null);
});
test('short introductions stay with the following clause and quotes stay attached',()=>{
 assert.deepEqual(captionClauses('她说，穿上很舒服。'),['她说，穿上很舒服。']);assert.deepEqual(captionClauses('她说：“穿上很舒服！”我很开心。'),['她说：“穿上很舒服！”','我很开心。']);
});
test('long unpunctuated clauses are shortened while preserving text and numeric values',()=>{
 const text='我们认真挑选每一件衣服然后根据她的日常需要搭配出一整套适合出门的穿搭';const parts=captionClauses(text);assert.ok(parts.length>1);assert.equal(parts.join(''),text);assert.ok(parts.every(p=>Array.from(p).length<=18));assert.deepEqual(captionClauses('9:16竖屏，价格199.50元。'),['9:16竖屏，','价格199.50元。']);
});
test('short segment avoids flashing and gaps/end show no caption',()=>{
 const cues=buildCaptions([{id:'a',text:'好，来了，试试。',start_ms:500,end_ms:1100},{id:'b',text:'下次再来。',start_ms:2000,end_ms:3000}]);assert.equal(cues.filter(c=>c.segment_id==='a').length,1);assert.equal(captionAt(cues,0),null);assert.equal(captionAt(cues,1500),null);assert.equal(captionAt(cues,3000),null);
});
test('caption timing is independent from cross-sentence shot boundaries and supports seeking',()=>{
 const p={duration_ms:8000,segments:[{id:'a',text:'认真挑选，一起搭配。',start_ms:0,end_ms:4000},{id:'b',text:'整理装好，下次再来。',start_ms:4000,end_ms:8000}],shots:[{id:'shot',start_ms:0,end_ms:8000,duration_ms:8000,selection:null}]};const plan=build(p);assert.equal(plan.shots.length,1);assert.equal(plan.captions.length,4);assert.equal(captionAt(plan.captions,5000).segment_id,'b');assert.equal(captionAt(plan.captions,100).segment_id,'a');
});
