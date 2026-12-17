'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const source=name=>fs.readFileSync(path.join(__dirname,'../../frontend/js',name),'utf8');
function fixture(response){
  const requests=[];
  const ctx=vm.createContext({URLSearchParams,localStorage:{getItem:()=>null,removeItem(){}},UI:{setNav(){},qs:p=>new URLSearchParams(p).toString(),request:async(url)=>{requests.push(url);if(url.startsWith('/api/reference-av/tasks?'))return response;if(url.startsWith('/api/manage/videos/')){const id=decodeURIComponent(url.split('/').pop());if(id==='missing')throw Error('视频不存在');return {video_id:id,source_title:'实际视频 '+id}}if(url.startsWith('/api/reference-av/batches/'))return {batch_id:'b1',failed:[{video_id:'v1',error:'fixture'}]};throw Error(url)}}});
  vm.runInContext(source('reference_av.js').split('function openTaskRecords(){')[0]+'\nglobalThis.load=loadReferenceTaskPage;',ctx);
  return {load:(params={})=>ctx.load('/api/reference-av/tasks',{page:1,page_size:10,status:'',q:'',...params}),requests};
}
function task(i){return {run_id:'r'+i,video_id:'v'+i,kind:'preprocess',label:'参考视频预处理',status:i%2?'done':'running',created_at:`2026-12-02T00:${String(i).padStart(2,'0')}:00`,updated_at:'2026-12-02T01:00:00'}}
test('original items-only response renders titles, types and pagination; later pages resolve by exact ID',async()=>{
  const {load,requests}=fixture({items:Array.from({length:25},(_,i)=>task(i))});
  const first=await load();assert.equal(first.total,25);assert.equal(first.total_pages,3);assert.equal(first.items.length,10);assert.equal(first.items[0].object_name,'实际视频 v24');assert.equal(first.items[0].task_type,'参考视频预处理');assert.equal(first.items[1].completed_at,'2026-12-02T01:00:00');assert.equal(requests.filter(x=>x.includes('/manage/videos/')).length,10);
  const second=await load({page:2});assert.equal(second.items[0].object_name,'实际视频 v14');assert.equal(second.page,2);assert.equal((await load({page:99})).page,3);
});
test('legacy status and full-title search work beyond current page, with reusable title lookups',async()=>{
  const {load,requests}=fixture({items:Array.from({length:25},(_,i)=>task(i))});
  const filtered=await load({q:'实际视频 v17',status:'done'});assert.equal(filtered.total,1);assert.equal(filtered.items[0].video_id,'v17');const count=requests.filter(x=>x.includes('/manage/videos/')).length;await load({q:'实际视频 v17',status:'done'});assert.equal(requests.filter(x=>x.includes('/manage/videos/')).length,count);assert.equal((await load({q:'实际视频 v17',status:'running'})).total,0);
});
test('modern response keeps server total and reconstructs missing total_pages without rejecting records',async()=>{
  const {load,requests}=fixture({items:[{...task(1),object_name:'后端标题',task_type:'音画学习'}],total:105,page:11,page_size:10});
  const data=await load({page:11});assert.equal(data.total_pages,11);assert.equal(data.items[0].object_name,'后端标题');assert.equal(requests.length,1);
});
test('raw type identifiers, unavailable titles, batch details, empty and malformed responses',async()=>{
  const {load}=fixture({items:[{learning_id:'l1',video_id:'missing',status:'done'},{visual_run_id:'vis',object_id:'v1',status:'done'},{batch_id:'b1',status:'partial'},{task:'build',id:'idx',status:'done'}]});
  const data=await load();assert.equal(data.items[0].object_name,'missing');assert.equal(data.items[0].task_type,'音画学习');assert.equal(data.items[1].task_type,'画面知识');assert.equal(data.items[2].object_name,'批量参考视频');assert.equal(data.items[2].failed[0].video_id,'v1');assert.equal(data.items[3].task_type,'参考视觉索引');assert.equal((await fixture({items:[]}).load()).total_pages,1);await assert.rejects(fixture({error:'bad'}).load(),/数据格式无效/);
});
