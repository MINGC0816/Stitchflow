'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
// Minimal DOM contract fixture. This verifies event/request behavior, not visual layout.
class Element {
 constructor(tag,text='',cls=''){this.tag=tag;this.textContent=text||'';this.className=cls||'';this.children=[];this.dataset={};this.attrs={};this.hidden=false;this.value='';this.isConnected=true;}
 append(...nodes){this.children.push(...nodes);} replaceChildren(...nodes){this.children=[...nodes];}
 setAttribute(k,v){this.attrs[k]=v;} add(option){this.children.push(option);if(!this.value)this.value=option.value;}
 focus(){} pause(){} querySelectorAll(selector){return walk(this).filter(n=>selector==='video'?n.tag==='video':selector==='button[data-clip-id]'?n.tag==='button'&&n.dataset.clipId:selector==='button'?n.tag==='button':false);}
 querySelector(selector){return walk(this).find(n=>selector==='.cs-use'?n.className.includes('cs-use'):false)||null;}
}
function walk(node){return node.children.flatMap(c=>[c,...walk(c)]);}
const settle=()=>new Promise(resolve=>setImmediate(resolve));
function setup(initialJob){
 const requests=[];let drawer,job=initialJob;
 const context={window:{},document:{body:{}},Option:function(text,value){return Object.assign(new Element('option',text),{value});},MutationObserver:class{observe(){}disconnect(){}},localStorage:{getItem(){return null;},setItem(){}},requestAnimationFrame(){return 1;},cancelAnimationFrame(){},setTimeout(){throw new Error('Unexpected progress polling');},clearTimeout(){},
 UI:{el:(...args)=>new Element(...args),formatClock:x=>String(x),uuid:()=> 'fixture-key',qs:()=>'',openDrawer:(title,body)=>{drawer=body;},closeDrawer(){},toast(){},request:async(url,options)=>{
  requests.push({url,options});if(options?.method==='POST')return {search_id:'search1'};
  if(url.includes('/assets/'))return {path:'assets/a.mp4',metadata:{}};return job;
 }}};
 vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../../frontend/js/content-search.js'),'utf8'),context);
 return {open:context.window.ContentSearch.open,requests,get root(){return drawer;},setJob:value=>{job=value;}};
}
function result(version='v2.0.retrieval'){
 const candidate={clip_id:'analysis:C1',analysis_id:'analysis',start_frame_id:'F000002',asset_id:'a',asset_name:'真实素材.mp4',start_ms:1000,end_ms:3000,visual_content:'实际画面描述',suitable_contents:[],reason:'文字不足以淘汰，待视觉确认',recall_sources:['usage','visual']};
 return {status:'done',input:{script:'原文。',brief:'',retrieval_mode:'dual'},result:{version,units:[{id:'U1',original_text:'原文。',candidates:[candidate]}]}};
}
test('submit never polls; explicit read shows actual ranges and V2 cannot be adopted as a shot',async()=>{
 const fixture=setup({status:'running'});await fixture.open({script:'原文。',onChoose:()=>{throw new Error('V2 recall cannot be adopted');}});
 const submit=walk(fixture.root).find(n=>n.tag==='button'&&n.textContent==='查找片段');await submit.onclick();
 assert.equal(fixture.requests.length,1);assert.equal(fixture.requests[0].options.body.retrieval_mode,'dual');
 const read=walk(fixture.root).find(n=>n.tag==='button'&&n.textContent==='读取结果');assert.equal(read.hidden,false);await read.onclick();assert.equal(fixture.requests.length,2);
 fixture.setJob(result());await read.onclick();await settle();
 assert.equal(read.hidden,true);assert.ok(walk(fixture.root).some(n=>n.textContent.includes('初始候选')));
 assert.ok(walk(fixture.root).some(n=>n.textContent.includes('用途 + 画面')));
 assert.equal(walk(fixture.root).find(n=>n.tag==='video').src,'/production-media/assets/a.mp4');
 assert.equal(walk(fixture.root).find(n=>n.tag==='img').src,'/api/production/visual-runs/analysis/frames/F000002');
 assert.ok(!walk(fixture.root).some(n=>n.className.includes('cs-use')));
});
test('usage-only is explicit, project anchor durations are sent, legacy history stays readable',async()=>{
 const fixture=setup(result('production.contents.1'));const snapshot={segments:[{id:'stored',text:'原文。',duration_ms:1234}]};
 await fixture.open({script:'原文。',projectSnapshot:snapshot});
 const mode=walk(fixture.root).find(n=>n.tag==='select');mode.value='usage_only';await walk(fixture.root).find(n=>n.tag==='button'&&n.textContent==='查找片段').onclick();
 assert.equal(fixture.requests[0].options.body.retrieval_mode,'usage_only');assert.equal(fixture.requests[0].options.body.project_snapshot,snapshot);
 await walk(fixture.root).find(n=>n.tag==='button'&&n.textContent==='读取结果').onclick();await settle();
 assert.ok(walk(fixture.root).some(n=>n.textContent==='原文。'));
});
test('historical stale source stays readable without loading replacement media',async()=>{
 const job=result();job.result.units[0].candidates[0].source_state='changed';job.result.source_stale_count=1;
 const fixture=setup(job);await fixture.open({searchId:'old'});await settle();
 assert.equal(fixture.requests.length,1);assert.ok(!walk(fixture.root).some(n=>n.tag==='video'));
 assert.ok(walk(fixture.root).some(n=>n.textContent.includes('源素材已变化')));
});
