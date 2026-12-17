'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
class Element{
 constructor(tag,text='',cls=''){this.tag=tag;this.textContent=text||'';this.className=cls||'';this.children=[];this.dataset={};this.style={setProperty(){}};this.value='';this.isConnected=true;this.classList={add(){},remove(){},toggle(){}};}
 append(...nodes){for(const n of nodes){n.parentNode=this;this.children.push(n);}}prepend(...nodes){this.children.unshift(...nodes);}replaceChildren(...nodes){this.children=[];this.append(...nodes);}after(){}insertBefore(n,ref){n.parentNode=this;this.children.splice(this.children.indexOf(ref),0,n);}addEventListener(){}removeAttribute(k){delete this[k];}setAttribute(k,v){this[k]=v;}add(option){this.append(option);if(!this.value)this.value=option.value;}
 querySelectorAll(){return [];}querySelector(cls){return walk(this).find(n=>'.'+n.className===cls)||new Element('div');}pause(){}focus(){}scrollIntoView(){}get firstChild(){return this.children[0];}get lastChild(){return this.children.at(-1);}
}
function walk(n){return n.children.flatMap(c=>[c,...walk(c)]);}
function setup(ratio='16:9'){
 const elements=new Map(),requests=[];let drawer,actions;
 const get=id=>{if(!elements.has(id)){const e=new Element('div');e.id=id;e.parentNode=new Element('menu');elements.set(id,e);}return elements.get(id);};
 const project={id:'p',revision:1,script:'真实原文。',duration_ms:2000,aspect_ratio:ratio,store_id:'gaoxin',template_id:'customer_story',unresolved_issues:[]};
 const ctx={console,URLSearchParams,location:{search:'',href:''},window:{addEventListener(){},innerWidth:1200},document:{addEventListener(){},getElementById:get,querySelector:()=>new Element('div'),body:new Element('body'),createTextNode:text=>new Element('text',text)},Option:function(text,value){return Object.assign(new Element('option',text),{value});},localStorage:{getItem(){return null;},setItem(){}},requestAnimationFrame:()=>1,cancelAnimationFrame(){},setTimeout(){throw new Error('Unexpected timer');},setInterval(){throw new Error('Unexpected progress polling');},clearTimeout(){},confirm:()=>true,
 UI:{el:(...args)=>new Element(...args),setNav(){},formatDate:x=>x,statusLabel:x=>x,localAnalysisDate:x=>x,qs:()=>'',uuid:()=> 'fixture-request',closeDrawer(){},toast(){},openDrawer:(title,body,buttons)=>{drawer=body;actions=buttons;const shade=new Element('div'),shell=new Element('section'),main=new Element('div',null,'drawer-body'),footer=new Element('div',null,'drawer-footer'),close=new Element('button',null,'modal-close');main.append(body);footer.append(...buttons.map(a=>Object.assign(new Element('button',a.label),{onclick:a.onclick})));shell.append(close,main,footer);shade.append(shell);return shell;},field:(label,value)=>{const input=new Element('input');input.value=value;const wrap=new Element('label',label);wrap.append(input);return {wrap,input};},checkbox:(label,value)=>{const input=new Element('input');input.type='checkbox';input.checked=value;const wrap=new Element('label',label);wrap.append(input);return {wrap,input};},request:async(url,options)=>{
 requests.push({url,options});if(url==='/api/video-projects/options')return {stores:[{id:'gaoxin',name:'高新店'}],templates:[{id:'customer_story',name:'顾客到店故事'}]};if(url.startsWith('/api/production/assets')){const orientation=new URLSearchParams(url.split('?')[1]).get('orientation');const items=['portrait','landscape','square'].map(id=>({id,name:'素材',status:'ready',visual_status:'done',metadata:{duration_ms:3000,orientation:id}})).filter(a=>!orientation||a.id===orientation);return {items,total:items.length,total_pages:1};}
 if(url.endsWith('/visual-plans')&&options)return {plan_id:'r'};if(url.endsWith('/visual-plans'))return {items:[]};
 if(url.endsWith('/export-check'))return {ready:false,revision:1,duration_ms:2000,total_frames:60,issues:[{label:'空槽',error:'需补齐'}]};
 if(url.endsWith('/exports?'))return {items:[],page:1,total_pages:1};if(url==='/api/video-projects/sources?')return {items:[],page:1,total_pages:1};
 if(url==='/api/video-projects'&&options)return {id:'new'};throw new Error('Unexpected request '+url);
 }}};
 let source=fs.readFileSync(path.join(__dirname,'../../frontend/js/video_projects.js'),'utf8');const marker='(async()=>{try{if(query.has(\'id\'))';assert.ok(source.includes(marker));
 source=source.slice(0,source.lastIndexOf(marker))+"globalThis.testing={visualDialog,createDialog,openExport,setProject:p=>{project=p;}};})();";
 vm.runInNewContext(source,ctx);ctx.testing.setProject(project);
 return {api:ctx.testing,requests,get root(){return drawer;},get actions(){return actions;},ctx};
}
test('quick matching creates a reviewable draft with dual retrieval and explicit adoption',async()=>{
 const f=setup();await f.api.visualDialog();const select=walk(f.root).find(n=>n.tag==='select');assert.equal(select.value,'dual');
 await f.actions.find(a=>a.primary).onclick();const submission=f.requests.find(r=>r.options?.method==='POST');
 assert.equal(submission.options.body.retrieval_mode,'dual');assert.equal(submission.options.body.matching_profile,'fast');assert.equal(f.requests.filter(r=>r.url.endsWith('/apply')).length,0);
});
test('new project exposes ratio/rate and export uses manual final-result reading',async()=>{
 const f=setup();await f.api.createDialog({title:'已有文案',session_id:'s',version_id:'v',content:'原文。'});
 const primary=f.actions.find(a=>a.primary);assert.equal(f.requests.filter(r=>r.options?.method==='POST').length,0);await primary.onclick();assert.equal(f.requests.filter(r=>r.options?.method==='POST').length,0);const selects=walk(f.root).filter(n=>n.tag==='select');selects[0].value='16:9';selects.find(n=>n['aria-label']==='项目店铺').value='gaoxin';await primary.onclick();
 const created=f.requests.find(r=>r.url==='/api/video-projects'&&r.options);assert.equal(created.options.body.aspect_ratio,'16:9');assert.equal(created.options.body.speech_rate,4);
 await f.api.openExport();assert.ok(walk(f.root).some(n=>n.textContent==='读取导出结果'));assert.ok(walk(f.root).some(n=>n.textContent.includes('16:9 横屏')));
});

test('automatic match scopes footage to project ratio before preparing and submitting',async()=>{
 for(const [ratio,orientation] of [['9:16','portrait'],['16:9','landscape']]){
  const f=setup(ratio);await f.api.visualDialog();await f.actions.find(a=>a.primary).onclick();
  const reads=f.requests.filter(r=>r.url.startsWith('/api/production/assets'));
  assert.ok(reads.length);assert.ok(reads.every(r=>new URLSearchParams(r.url.split('?')[1]).get('orientation')===orientation));
  assert.ok(reads.every(r=>new URLSearchParams(r.url.split('?')[1]).get('for_video')==='1'));
  const submission=f.requests.find(r=>r.options?.method==='POST');
  assert.deepEqual(Array.from(submission.options.body.asset_ids),[orientation]);
 }
});
