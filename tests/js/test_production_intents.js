'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
class Element{
 constructor(tag,text='',className=''){Object.assign(this,{tag,_text:String(text??''),className:className||'',children:[],value:'',dataset:{},style:{},attributes:{},isConnected:true,readyState:0});this.classList={toggle(){}};}
 set textContent(value){this._text=String(value);this.children=[];}get textContent(){return this._text+this.children.map(n=>n.textContent).join('');}
 append(...nodes){this.children.push(...nodes.map(n=>typeof n==='object'?n:new Element('text',n)));}prepend(...nodes){this.children.unshift(...nodes);}
 before(...nodes){this.beforeNodes=nodes;}
 replaceChildren(...nodes){this._text='';this.children=[];this.append(...nodes);}add(node){this.append(node);}
 setAttribute(key,value){this.attributes[key]=value;}getAttribute(key){return this.attributes[key]??this[key]??null;}removeAttribute(key){delete this.attributes[key];this[key]='';}
 addEventListener(){}querySelectorAll(selector){return walk(this).filter(n=>selector==='.production-clip'&&n.className.split(' ').includes('production-clip'));}
 play(){this.played=true;return Promise.resolve();}pause(){this.paused=true;}load(){}
}
const walk=root=>[root,...root.children.flatMap(walk)];
function fixture({pending=false}={}){
 const elements=new Map(),get=id=>{if(!elements.has(id))elements.set(id,new Element('div'));return elements.get(id);};
 const requests=[],errors=[];let drawer,finished=!pending,resolve;
 const asset={id:'a',name:'包装.mp4',path:'assets/a.mp4',status:'ready',tags:[],category:'',description:'',visual_status:pending?'missing':'done',visual_clip_count:1,metadata:{duration_ms:4000,orientation:'portrait',width:360,height:640,fps:30,size:1000,codec:'h264',cover:'cover.jpg'}};
 const use={content:'认真准备每份订单',visual_basis:'整理袋口并贴签',matching_reason:'用包装细节承接认真准备',editing_method:'保留贴签动作完成',experience_ids:[],evidence_frame_ids:['F000002']};
 const clip={id:'r:C1',analysis_id:'r',start_ms:1000,end_ms:3000,visual_content:'双手处理包装袋',suitable_contents:[use]};
 const result=()=>({items:[clip],latest_analysis:finished?{id:'r',status:'done'}:null,analysis:finished?{id:'r',status:'done',updated_at:'now'}:null,history:[],quality_observations:[],needs_update:!finished,actual_mode:'references'});
 const ctx={URLSearchParams,URL,location:{search:'',href:'http://fixture.invalid/production-assets'},history:{replaceState(){}},window:{addEventListener(){}},document:{getElementById:get,querySelector:get},Option:function(t,v){return Object.assign(new Element('option',t),{value:v});},localStorage:{getItem(){return null;}},setTimeout(){throw Error('Unexpected timer');},setInterval(){throw Error('Unexpected polling');},clearTimeout(){},confirm:()=>true,
 UI:{el:(...args)=>new Element(...args),setNav(){},qs:v=>new URLSearchParams(v).toString(),formatClock:String,formatDate:String,localAnalysisDate:String,pagination(){},pagedList:(root,items,render)=>{for(const item of items)render(root,item);},openDrawer:(title,body)=>{drawer=body;},closeDrawer(){},toast:(message,error)=>{if(error)errors.push(message);},request:async(url,options)=>{
  requests.push({url,options});if(url.includes('folder-import'))return {job:null};
  if(url.includes('/assets?'))return {items:[{...asset,visual_status:finished?'done':'missing'}],total:1,library_total:1,total_pages:1,page:1,page_size:20};
  if(url==='/api/production/assets/a')return asset;if(url.includes('/assets/a/clips'))return result();
  if(url==='/api/production/visual-runs?wait=1')return new Promise(done=>{resolve=()=>{finished=true;done({items:[{analysis_id:'r',status:'done'}]});};});
  throw Error('Unexpected request '+url);
 }}};
 let source=fs.readFileSync(path.join(__dirname,'../../frontend/js/production.js'),'utf8');
 const marker="  load().then(()=>{if(params.get('search_id'))";source=source.slice(0,source.lastIndexOf(marker))+"globalThis.testing={detail};load();readFolder();})();";
 vm.runInNewContext(source,ctx);
 return {open:()=>ctx.testing.detail('a'),requests,errors,get root(){return drawer;},complete:()=>resolve()};
}
test('intent methods render and the actual clip range controls playback',async()=>{
 const f=fixture();await f.open();assert.deepEqual(f.errors,[]);
 for(const text of ['可承接的文案意思','画面依据','为什么合适','怎样剪辑','用包装细节承接认真准备'])assert.ok(f.root.textContent.includes(text));
 const player=walk(f.root).find(n=>n.tag==='video');player.readyState=1;
 walk(f.root).find(n=>n.tag==='button'&&n.textContent==='播放片段').onclick();assert.equal(player.currentTime,1);
 player.currentTime=3.4;player.ontimeupdate();assert.equal(player.currentTime,3);assert.equal(player.paused,true);
});
test('pending footage uses one completion request and then a single result read',async()=>{
 const f=fixture({pending:true});await f.open();const button=walk(f.root).find(n=>n.tag==='button'&&n.textContent==='反写文案意图');assert.ok(button);
 const work=button.onclick();await Promise.resolve();
 const post=f.requests.find(r=>r.options?.method==='POST');assert.equal(post.url,'/api/production/visual-runs?wait=1');assert.equal(post.options.body.force,false);
 f.complete();await work;assert.deepEqual(f.errors,[]);
 assert.equal(f.requests.filter(r=>r.url.includes('/assets/a/clips')).length,2);
 assert.equal(f.requests.filter(r=>r.url.includes('/visual-runs/')&&!r.options).length,0);
});
