/* One selected timeline interval, filled by explicit source ranges. */
(function(global){
'use strict';
const E=(...args)=>UI.el(...args),sec=n=>(n/1000).toFixed(3).replace(/0+$/,'').replace(/\.$/,''),media=p=>'/production-media/'+String(p).split('/').map(encodeURIComponent).join('/');
const button=(text,fn,cls='')=>{const b=E('button',text,cls);b.type='button';b.onclick=fn;return b;};
function conflicts(a,b){return Boolean(a.visual_group_id&&a.visual_group_id===b.visual_group_id||(a.visual_conflicts||[]).includes(b.visual_key||b.clip_id)||(b.visual_conflicts||[]).includes(a.visual_key||a.clip_id));}
function freeRanges(candidate,shots,target,parts=[]){
 const others=shots.filter(s=>s.id!==target.id&&s.selection);
 if(others.some(s=>conflicts(candidate,s))||parts.some(p=>conflicts(candidate,p.candidate)))return [];
 let ranges=[[candidate.source_start_ms,candidate.source_end_ms]];
 const used=[...others.map(s=>({asset_id:s.selection.asset_id,start:s.selection.source_start_ms,end:s.selection.source_end_ms})),...parts.map(p=>({asset_id:p.candidate.asset_id,start:p.start,end:p.end}))];
 for(const u of used)if(u.asset_id===candidate.asset_id)ranges=ranges.flatMap(([a,b])=>[[a,Math.min(b,u.start)],[Math.max(a,u.end),b]].filter(([lo,hi])=>hi>lo));
 return ranges;
}
function selectRange(candidate,ranges,remaining){
 const span=ranges.find(([a,b])=>b-a>=remaining)||[...ranges].sort((a,b)=>(b[1]-b[0])-(a[1]-a[0]))[0];
 if(!span||remaining<=0)return null;
 const duration=Math.min(remaining,span[1]-span[0]);
 const action=(candidate.action_ranges||[]).find(r=>r.end_ms-r.start_ms>=duration&&r.start_ms>=span[0]&&r.end_ms<=span[1]);
 const start=action?Math.round((action.start_ms+action.end_ms-duration)/2):Math.round((span[0]+span[1]-duration)/2);
 const pace=candidate.presentation||{},slow=['arrange','fold','display_fold'].includes(pace.action)&&(pace.pace==='slow'||span[1]-span[0]>=8000);
 if(slow){const available=action||{start_ms:span[0],end_ms:span[1]},length=available.end_ms-available.start_ms;
  let screen=Math.min(remaining,Math.max(1500,Math.ceil(length/1.6)));if(remaining-screen<1000&&length>=remaining)screen=remaining;
  if(length>=screen*1.15&&length<=screen*2)return {candidate,span,start:available.start_ms,end:available.end_ms,duration:screen,rate:length/screen};
 }
 return {candidate,span,start,end:start+duration,duration,rate:1};
}
function previewAsset(original,candidate){
 if(original.fingerprint!==candidate.fingerprint)throw Error('源素材已变化，请重新选择');
 return {...original,metadata:{...original.metadata,duration_ms:Math.max(original.metadata.duration_ms,candidate.source_duration_ms||0)}};
}
function render(w){
 const shot=w.current(),root=w.node('recommendations');if(!shot)return;
 const scope=JSON.stringify([w.view,w.project.revision,w.job?.result?.draft_revision,shot.id,w.choices]);
 if(w.replacementState?.scope===scope)return;
 w.stopDecisionVideo(true);const d={scope,shot,parts:[],candidates:[],video:null,active:null,page:0};w.replacementState=d;w.decision=d;
 const alive=()=>w.replacementState===d&&w.editorDialog.open;
 root.replaceChildren();root.classList.add('sw-choice-workspace');
 w.node('dialog-library').hidden=true;
 const context=E('div',null,'sw-choice-context');context.append(E('strong','替换 '+sec(shot.start_ms)+'～'+sec(shot.end_ms)+' 秒 · 共 '+sec(shot.duration_ms)+' 秒'),E('p',w.project.segments.filter(s=>s.start_ms<shot.end_ms&&shot.start_ms<s.end_ms).map(s=>s.text.trim()).join(' '),'sw-choice-script'));w.node('dialog-script').replaceChildren(context);
 const pool=E('section',null,'sw-choice-pool'),head=E('div',null,'sw-choice-poolhead'),search=E('input'),strip=E('div',null,'sw-choice-strip'),pages=E('div',null,'sw-choice-pages');search.type='search';search.placeholder='搜索本店画面';search.setAttribute('aria-label','搜索替换画面');head.append(search);pool.append(head,strip,pages);
 const audition=E('section',null,'sw-choice-audition'),auditionHead=E('div',null,'sw-choice-audition-head'),previewTitle=E('h2','备选预览'),previewHost=E('div',null,'sw-choice-video'),controls=E('div',null,'sw-choice-controls');auditionHead.append(previewTitle);previewHost.append(E('p','点击画面试看'));audition.append(auditionHead,previewHost,controls);
 const body=E('div',null,'sw-choice-body');body.append(pool,audition);root.append(body);
 const tray=E('div',null,'sw-choice-tray sw-replacement-tray'),progress=E('strong'),rows=E('div',null,'sw-replacement-parts'),actions=E('div',null,'sw-replacement-actions'),clear=button('清空所选',()=>{d.parts=[];refresh();}),preview=button('试看替换组合',()=>previewReplacement(w,d),'sw-primary'),note=E('p',null,'sw-replacement-note');actions.append(progress,clear,preview);tray.append(rows,actions,note);root.append(tray);
 const total=()=>d.parts.reduce((n,p)=>n+p.duration,0),remaining=()=>shot.duration_ms-total();
 function refresh(){
  if(!alive())return;
  progress.textContent='已选 '+sec(total())+' 秒 / '+sec(shot.duration_ms)+' 秒 · '+(remaining()?'还差 '+sec(remaining())+' 秒':'时长已凑齐');
  clear.disabled=!d.parts.length;preview.disabled=remaining()!==0||!d.parts.length||shot.locked||w.busy;
  note.textContent=d.parts.length?'按所选顺序播放，每段可调整入点和使用时长。':'选择画面加入替换组合。';
  rows.replaceChildren();
  d.parts.forEach((p,i)=>{
   const row=E('div',null,'sw-replacement-part'),label=E('strong',(i+1)+' · '+p.candidate.asset_name),duration=E('input'),start=E('input'),range=E('input'),out=E('span');duration.type='number';duration.step='.001';duration.min='.001';duration.max=sec(Math.min(Math.floor((p.span[1]-p.span[0])/p.rate),shot.duration_ms-total()+p.duration));duration.value=sec(p.duration);duration.setAttribute('aria-label','第'+(i+1)+'段使用秒数');start.type='number';start.step='.001';start.min=sec(p.span[0]);start.max=sec(p.span[1]-(p.end-p.start));start.value=sec(p.start);start.setAttribute('aria-label','第'+(i+1)+'段入点秒数');range.type='range';range.min=p.span[0];range.max=p.span[1]-(p.end-p.start);range.step='1';range.value=p.start;range.setAttribute('aria-label','移动第'+(i+1)+'段截取区间');
   const move=value=>{const length=p.end-p.start;if(!Number.isFinite(value)||value<p.span[0]||value+length>p.span[1]){start.value=sec(p.start);return;}p.start=Math.round(value);p.end=p.start+length;start.value=sec(p.start);range.value=p.start;out.textContent=sec(p.start)+'～'+sec(p.end)+'秒';};move(p.start);start.onchange=()=>move(Number(start.value)*1000);range.oninput=()=>move(Number(range.value));
   duration.onchange=()=>{const screen=Math.round(Number(duration.value)*1000),max=Math.min(Math.floor((p.span[1]-p.span[0])/p.rate),shot.duration_ms-total()+p.duration);if(screen>0&&screen<=max){const length=Math.round(screen*p.rate);p.start=Math.min(p.start,p.span[1]-length);p.end=p.start+length;p.duration=screen;p.rate=length/screen;}refresh();};
   const speed=E('input'),speedLabel=E('label','播放倍速');speed.type='number';speed.min='1';speed.max='2';speed.step='.05';speed.value=p.rate.toFixed(2);speed.setAttribute('aria-label','第'+(i+1)+'段播放倍速');speedLabel.append(speed);speed.onchange=()=>{const value=Number(speed.value),length=Math.round(p.duration*value);if(value>=1&&value<=2&&length<=p.span[1]-p.span[0]){p.start=Math.min(p.start,p.span[1]-length);p.end=p.start+length;p.rate=length/p.duration;}refresh();};
   const lengthLabel=E('label','使用秒数'),startLabel=E('label','入点秒数');lengthLabel.append(duration);startLabel.append(start);row.append(label,lengthLabel,speedLabel,startLabel,range,out,button('移除',()=>{d.parts.splice(i,1);refresh();}));rows.append(row);
  });
  drawCards();
 }
 function add(c){
  const p=selectRange(c,freeRanges(c,w.shots,shot,d.parts),remaining());
  if(!p||shot.locked)return;d.parts.push(p);refresh();
 }
 async function auditionClip(c){
  w.stopDecisionVideo(true);const token=++w.decisionSerial;d.active=c.clip_id;previewTitle.textContent=c.asset_name;previewHost.replaceChildren(E('p','加载画面…'));controls.replaceChildren();drawCards();
  try{
   const asset=await w.getAsset(c.asset_id);if(!alive()||token!==w.decisionSerial)return;
   const v=E('video');v.muted=true;v.playsInline=true;v.controls=true;v.preload='auto';d.video=v;let ready=false;const play=button('加入替换',()=>{if(ready){add(c);play.disabled=remaining()<=0||!freeRanges(c,w.shots,shot,d.parts).length;}},'sw-primary');play.disabled=true;
   const info=E('span',sec(c.source_end_ms-c.source_start_ms)+'秒 · 加入后按剩余时长截取');controls.append(info,play);previewHost.replaceChildren(v);
   v.onloadedmetadata=()=>{ready=Number.isFinite(v.duration)&&c.source_end_ms<=v.duration*1000+120;play.disabled=!ready||remaining()<=0||!freeRanges(c,w.shots,shot,d.parts).length||shot.locked;if(ready)v.currentTime=c.source_start_ms/1000;};
   v.ontimeupdate=()=>{if(v.currentTime>=c.source_end_ms/1000){v.pause();v.currentTime=c.source_start_ms/1000;}};v.onerror=()=>{play.disabled=true;info.textContent='素材无法播放，请选择其他画面';};v.src=media(asset.metadata.preview||asset.path);
  }catch(e){if(alive())previewHost.replaceChildren(E('p',e.message));}
 }
 function drawCards(){
  const matching=d.candidates.filter(c=>(c.asset_name+' '+(c.reason||'')).includes(search.value.trim()));d.page=Math.max(0,Math.min(d.page,Math.ceil(matching.length/6)-1));strip.replaceChildren();
  for(const c of matching.slice(d.page*6,(d.page+1)*6)){
   const spans=freeRanges(c,w.shots,shot,d.parts),available=Math.max(0,...spans.map(([a,b])=>b-a)),card=E('article',null,'sw-choice-card'),visual=button('',()=>auditionClip(c),'sw-choice-picture'),img=E('img'),foot=E('div',null,'sw-choice-cardfoot');card.dataset.replacementClip=c.clip_id;img.alt='截取画面';img.loading='lazy';visual.setAttribute('aria-label','预览 '+c.asset_name);visual.append(img);foot.append(E('strong',c.asset_name),E('span',sec(c.source_end_ms-c.source_start_ms)+'s'));const status=E('span',available?'可用 '+sec(available)+'秒':'已选画面占用','sw-choice-fit-label'),choose=button('加入组合',()=>add(c),'sw-choice-pick');choose.disabled=available<=0||remaining()<=0||shot.locked;card.classList.toggle('is-auditioning',d.active===c.clip_id);card.append(visual,foot,status,choose);strip.append(card);w.getAsset(c.asset_id).then(a=>{if(img.isConnected)w.frameImage(img,a,c.source_start_ms,c.source_end_ms);}).catch(()=>{img.alt='素材不可用';});
  }
  if(!matching.length)strip.append(E('p','暂无符合条件的画面'));
  const prev=button('上一页',()=>{d.page--;drawCards();}),next=button('下一页',()=>{d.page++;drawCards();});prev.disabled=d.page===0;next.disabled=(d.page+1)*6>=matching.length;pages.replaceChildren(prev,E('span',(d.page+1)+' / '+Math.max(1,Math.ceil(matching.length/6))),next);
 }
 search.oninput=()=>{d.page=0;drawCards();};
 UI.request('/api/video-projects/'+encodeURIComponent(w.id)+'/replacement-candidates?'+UI.qs({shot_id:shot.id,plan_id:w.view==='draft'?w.job.id:undefined})).then(data=>{if(alive()){d.candidates=data.candidates;refresh();}}).catch(e=>{if(alive())strip.replaceChildren(E('p',e.message,'sw-error'));});
 refresh();
}
async function previewReplacement(w,d){
 if(w.replacementState!==d||w.current().id!==d.shot.id)return;
 w.stopDecisionVideo();w.originalPanel.querySelector('video')?.pause();
 const request={op:'shot_replace',revision:w.project.revision,shot_id:d.shot.id,parts:d.parts.map(p=>({clip_id:p.candidate.clip_id,source_start_ms:p.start,source_end_ms:p.end,duration_ms:p.duration,playback_rate:p.rate}))},draft=w.view==='draft',jobId=w.job?.id;
 const draftRevision=w.job?.result?.draft_revision,choices={...w.choices},dialog=E('dialog',null,'sw-replacement-preview'),host=E('div',null,'sw-replacement-preview-video'),error=E('p',null,'sw-error'),clock=E('strong'),footer=E('footer');
 let cursor=0;const shots=[];
 try{for(const [i,p] of d.parts.entries()){const asset=previewAsset(await w.getAsset(p.candidate.asset_id),p.candidate),duration=p.duration;shots.push({id:'replacement:'+i,start_ms:cursor,end_ms:cursor+duration,duration_ms:duration,selection:{asset_id:asset.id,asset,status:asset.status,source_start_ms:p.start,source_end_ms:p.end,playback_rate:p.rate}});cursor+=duration;}}catch(e){w.node('dialog-notice').textContent=e.message;return;}
 if(cursor!==d.shot.duration_ms||w.replacementState!==d)return;
 const player=new VideoComposition.Player({plan:VideoComposition.build({shots,segments:[],duration_ms:cursor}),host,mediaUrl:media,onUpdate:v=>{clock.textContent=sec(v.position)+' / '+sec(cursor)+' 秒';if(v.state==='error'||v.state==='gap'){error.textContent=v.error||'所选素材状态异常，请返回调整';save.disabled=true;}else if(v.state==='ready'||v.state==='playing'){error.textContent='';save.disabled=saving;}}});
 let saving=false;const close=()=>{if(!saving)dialog.close();},save=button('确认替换',async()=>{
  if(saving||w.replacementState!==d)return;saving=true;save.disabled=true;cancel.disabled=true;player.pause();w.busy=true;
  try{
   if(draft){w.job=await UI.request('/api/video-projects/'+encodeURIComponent(w.id)+'/visual-plans/'+jobId+'/replace',{method:'POST',body:{...request,draft_revision:draftRevision,choices}});w.choices={};}
   else{w.project=await UI.request('/api/video-projects/'+encodeURIComponent(w.id)+'/edit',{method:'POST',body:request});w.shots=w.project.shots;w.job=null;}
   w.closeEditor(true);w.position=d.shot.start_ms;w.selected=d.shot.id;w.busy=false;if(draft)await w.show('draft');else w.render();w.say(draft?'当前镜头已替换到草案，可继续预览并采用。':'当前镜头替换已保存');saving=false;dialog.close();
  }catch(e){error.textContent=e.message;saving=false;save.disabled=false;cancel.disabled=false;}finally{w.busy=false;w.drawTask();}
 },'sw-primary'),cancel=button('返回调整',close),play=button('播放组合',()=>{if(player.playing)player.pause();else player.play();});footer.append(play,button('从头试看',()=>player.seek(0,{resume:true})),clock,cancel,save);dialog.append(E('h2','替换预览 · '+sec(d.shot.duration_ms)+'秒 · '+shots.length+'段画面'),host,error,footer);w.root.append(dialog);dialog.oncancel=e=>{if(saving)e.preventDefault();};dialog.onclose=()=>{player.dispose();dialog.remove();};dialog.showModal();player.seek(0,{resume:false});
}
global.VideoShotReplacement={render,freeRanges,selectRange,conflicts,previewAsset};
})(window);
