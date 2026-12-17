'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const window={};vm.runInNewContext(fs.readFileSync('frontend/js/video_shot_replacement.js','utf8'),{window});const {freeRanges,selectRange}=window.VideoShotReplacement;
const clip=(id,start,end,group=id)=>({clip_id:id,asset_id:id,source_start_ms:start,source_end_ms:end,visual_group_id:group,visual_conflicts:[]});
test('short selections fill the interval and the final long selection is centered and trimmed',()=>{
 let left=13583;const selected=[];
 for(const c of [clip('a',0,6000),clip('b',0,5000),clip('c',0,8000)]){const p=selectRange(c,[[c.source_start_ms,c.source_end_ms]],left);selected.push(p);left-=p.end-p.start;}
 assert.equal(left,0);assert.deepEqual(selected.map(p=>p.end-p.start),[6000,5000,2583]);assert.equal(selected[2].start,2709);assert.equal(selectRange(clip('d',0,8000),[[0,8000]],0),null);
});
test('availability excludes other shots and selected content while freeing the target',()=>{
 const candidate=clip('a',0,10000),target={id:'target',selection:{asset_id:'a',source_start_ms:2000,source_end_ms:6000}},other={id:'other',selection:{asset_id:'a',source_start_ms:6000,source_end_ms:9000}};
 assert.equal(JSON.stringify(freeRanges(candidate,[target,other],target)),JSON.stringify([[0,6000],[9000,10000]]));
 assert.equal(freeRanges(candidate,[target,other],target,[{candidate,start:0,end:1000}]).length,0);
 assert.equal(freeRanges(candidate,[target,{...other,visual_group_id:'a'}],target).length,0);
});
test('default crop uses an existing action range when it can contain the requested duration',()=>{
 const c={...clip('a',0,10000),action_ranges:[{start_ms:1000,end_ms:7000}]};const part=selectRange(c,[[0,10000]],4000);assert.equal(part.start,2000);assert.equal(part.end,6000);
});
test('slow folding keeps the complete source action and fills screen duration at its rate',()=>{
 const c={...clip('fold',1000,10000),presentation:{action:'fold',pace:'slow'},action_ranges:[{start_ms:1000,end_ms:10000}]};
 const part=selectRange(c,[[1000,10000]],5000);assert.equal(part.start,1000);assert.equal(part.end,10000);assert.equal(part.duration,5000);assert.equal(part.rate,1.8);
});
test('same-source offline timing preserves playable tail frames without changing cached asset metadata',()=>{
 const asset={fingerprint:'same',metadata:{duration_ms:53767}},candidate={fingerprint:'same',source_duration_ms:53769};const adjusted=window.VideoShotReplacement.previewAsset(asset,candidate);assert.equal(adjusted.metadata.duration_ms,53769);assert.equal(asset.metadata.duration_ms,53767);assert.throws(()=>window.VideoShotReplacement.previewAsset(asset,{...candidate,fingerprint:'changed'}),/源素材已变化/);
});
