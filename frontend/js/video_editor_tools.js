/* Faster manual editing for the shot workbench: undo/redo, delete, reorder, speed,
   direct cut dragging and keyboard shortcuts. Extends VideoShotWorkbenchClass. */
(function(global){
'use strict';
const W=global.VideoShotWorkbenchClass;if(!W)return;
const E=(...a)=>UI.el(...a);
const button=(text,fn,cls='')=>{const b=E('button',text,cls);b.type='button';b.onclick=fn;return b;};
const OPS={shot_split:'拆分',shot_roll:'移动切点',shot_resize:'拉动时长',shot_slip:'滑选原片内容',shot_delete:'删除镜头',shot_move:'移动镜头',shot_speed:'调整速度',shot_select:'更换画面',shot_option:'更换画面',shot_replace:'更换画面',shot_recommendation:'更换画面',shot_clear:'清空画面',shot_lock:'锁定/解锁',shot_undo:'撤销拆分'};
const SPEEDS=[1,1.25,1.5,2];
const KEYS=[['空格 / K','播放 / 暂停'],['J / L 或 ← / →','上一 / 下一镜头'],['S','在播放位置拆分镜头'],['Delete','删除当前镜头（相邻镜头补位）'],['[ / ] 或 ◀ 前移 / 后移 ▶','调整镜头先后顺序'],['Ctrl+Z','撤销'],['Ctrl+Shift+Z / Ctrl+Y','重做'],['拖动镜头中间（左右）','在原片内平移截取区间，改变该镜画面内容（实时预览，可撤销）'],['拖动镜头左右边缘','联动相邻镜头拉长/拉短时长，保持总时长与配音同步（实时预览，可撤销）']];
const mediaUrl=p=>'/production-media/'+String(p||'').split('/').map(encodeURIComponent).join('/');

const open=W.prototype.open;
W.prototype.open=async function(){
 await open.call(this);
 const tools=this.root.querySelector('.sw-timeline-tools');if(!tools)return;
 const group=E('div',null,'sw-quick-tools');
 const undo=button('↶ 撤销',()=>this.stepHistory('undo')),redo=button('↷ 重做',()=>this.stepHistory('redo'));
 const del=button('删除',()=>this.deleteShot(),'sw-danger-lite'),left=button('◀ 前移',()=>this.moveShot(-1)),right=button('后移 ▶',()=>this.moveShot(1));
 const speed=E('select');speed.setAttribute('aria-label','当前镜头播放速度');for(const r of SPEEDS)speed.append(new Option(r+'×',String(r)));speed.onchange=()=>this.setSpeed(Number(speed.value));
 const speedLabel=E('label',null,'sw-speed');speedLabel.append(E('span','速度'),speed);
 const help=button('快捷键',()=>this.shortcutHelp());
 for(const [b,name] of [[undo,'undo-any'],[redo,'redo-any'],[del,'delete'],[left,'move-left'],[right,'move-right'],[speed,'speed'],[help,'keys']])b.dataset.sw=name;
 group.append(undo,redo,E('i',null,'sw-tool-sep'),del,left,right,speedLabel,E('i',null,'sw-tool-sep'),help);
 tools.prepend(group);
 document.addEventListener('keydown',e=>this.shortcut(e),true);
 // Open zoomed to about 25 s across so short shots are readable; Ctrl+scroll zooms around the pointer.
 const scroller=this.node('timeline-scroll');
 this.zoom=Math.max(1,Math.min(12,Math.round(this.project.duration_ms/25000)));this.drawTimeline();this.highlight(this.activeSentence());this.updatePlayhead(true);
 scroller.addEventListener('wheel',e=>{if(!e.ctrlKey&&!e.metaKey)return;e.preventDefault();const r=scroller.getBoundingClientRect(),inner=this.node('timeline-inner'),at=(scroller.scrollLeft+e.clientX-r.left)/inner.offsetWidth,next=Math.max(1,Math.min(12,this.zoom+(e.deltaY<0?1:-1)));if(next===this.zoom)return;this.zoom=next;this.drawTimeline();this.highlight(this.activeSentence());scroller.scrollLeft=at*inner.offsetWidth-(e.clientX-r.left);},{passive:false});
 this.drawDetails();
};

W.prototype.canEdit=function(){return this.view==='saved'&&!this.busy&&!this.starting&&!['queued','running'].includes(this.job?.status);};

const details=W.prototype.drawDetails;
W.prototype.drawDetails=function(){
 details.call(this);const s=this.current(),undo=this.node('undo-any');if(!s||!undo)return;
 const h=this.project.history||{},ok=this.canEdit(),i=this.shots.indexOf(s),locked=!!s.locked;
 undo.disabled=!ok||!h.undo;undo.title=h.undo?'撤销：'+(OPS[h.undo]||'编辑')+'（Ctrl+Z）':'没有可撤销的编辑';
 const redo=this.node('redo-any');redo.disabled=!ok||!h.redo;redo.title=h.redo?'重做：'+(OPS[h.redo]||'编辑')+'（Ctrl+Shift+Z）':'没有可重做的编辑';
 this.node('delete').disabled=!ok||locked||this.shots.length<2;
 this.node('move-left').disabled=!ok||locked||i<=0||this.shots[i-1]?.locked;
 this.node('move-right').disabled=!ok||locked||i>=this.shots.length-1||this.shots[i+1]?.locked;
 const sp=this.node('speed'),rate=s.selection?(s.selection.source_end_ms-s.selection.source_start_ms)/s.duration_ms:1;
 sp.value=String(SPEEDS.reduce((a,b)=>Math.abs(b-rate)<Math.abs(a-rate)?b:a));sp.disabled=!ok||locked||!s.selection;
};

W.prototype.stepHistory=async function(direction){const h=this.project.history||{};if(!h[direction]||!this.canEdit())return;const label=OPS[h[direction]]||'编辑';if(await this.edit('shot_history',{direction}))this.say((direction==='undo'?'已撤销：':'已重做：')+label);};
W.prototype.deleteShot=async function(){const s=this.current();if(!s||s.locked||!this.canEdit())return;const i=this.shots.indexOf(s);if(await this.edit('shot_delete',{shot_id:s.id})){const n=this.shots[Math.max(0,i-1)];if(n){this.selected=n.id;this.drawDetails();}this.say('已删除镜头 '+String(i+1).padStart(2,'0')+'，相邻镜头已补位（Ctrl+Z 可撤销）');}};
W.prototype.moveShot=async function(direction,toIndex){const s=this.current();if(!s||s.locked||!this.canEdit())return;const extra=toIndex===undefined?{direction}:{to_index:toIndex};if(await this.edit('shot_move',{shot_id:s.id,...extra})){this.selected=s.id;const moved=this.shots.find(x=>x.id===s.id);if(moved){this.position=moved.start_ms;this.player?.seek(moved.start_ms,{resume:false});}this.drawDetails();this.highlight(this.activeSentence());}};
W.prototype.setSpeed=async function(rate){const s=this.current();if(!s?.selection||!this.canEdit())return;if(await this.edit('shot_speed',{shot_id:s.id,rate}))this.say('镜头速度已改为 '+rate+'×');};
W.prototype.splitAtPlayhead=async function(){const s=this.current();if(!s||s.locked||!this.canEdit())return;const at=Math.round(this.position);if(at<=s.start_ms||at>=s.end_ms){this.say('播放位置不在当前镜头内部，无法拆分',true);return;}await this.edit('shot_split',{shot_id:s.id,at_ms:at});};

// Dragging a cut point saves at once; undo replaces the old before/after confirmation.
W.prototype.previewCut=async function(left,right,at){if(!this.canEdit())return;this.selected=left.id;if(await this.edit('shot_roll',{shot_id:left.id,right_shot_id:right.id,at_ms:at}))this.say('切点已移动（Ctrl+Z 可撤销）');};

W.prototype.shortcut=function(e){
 if(!this.root?.isConnected||e.altKey||document.querySelector('.drawer,dialog[open]'))return;
 if(e.target.closest?.('input,textarea,select,[contenteditable]'))return;
 const k=e.key,mod=e.ctrlKey||e.metaKey;let act=null;
 if(mod&&(k==='z'||k==='Z'))act=()=>this.stepHistory(e.shiftKey?'redo':'undo');
 else if(mod&&(k==='y'||k==='Y'))act=()=>this.stepHistory('redo');
 else if(mod)return;
 else if(k==='Delete'||k==='Backspace')act=()=>this.deleteShot();
 else if(k==='s'||k==='S')act=()=>this.splitAtPlayhead();
 else if(k==='[')act=()=>this.moveShot(-1);
 else if(k===']')act=()=>this.moveShot(1);
 else if(k==='k'||k==='K')act=()=>this.node('play').click();
 else if(k==='j'||k==='J')act=()=>this.step(-1);
 else if(k==='l'||k==='L')act=()=>this.step(1);
 if(!act)return;e.preventDefault();e.stopImmediatePropagation();act();
};

W.prototype.shortcutHelp=function(){const list=E('dl',null,'sw-keys');for(const [k,v] of KEYS)list.append(E('dt',k),E('dd',v));UI.openDrawer('剪辑快捷键',list,[{label:'关闭',primary:true,onclick:UI.closeDrawer}]);};

// Timeline: click seeks to clicked moment; drag shot body left/right to slip source content;
// drag left/right edges to roll-resize duration with live original-frame preview in the monitor.
W.prototype.openScrubPreview=function(asset){
 this.closeScrubPreview();
 const host=this.node('video');
 if(!host||!asset)return null;
 const srcPath=asset.metadata?.preview||asset.path;
 if(!srcPath)return null;
 const overlay=E('div',null,'sw-scrub-overlay');
 const video=document.createElement('video');
 video.className='sw-scrub-video';
 video.muted=true;video.playsInline=true;video.preload='auto';
 video.src=mediaUrl(srcPath);
 const badge=E('div','原片预览','sw-scrub-badge');
 overlay.append(video,badge);
 host.append(overlay);
 const st={overlay,video,badge,pending:null,durSec:Math.max(0.1,(asset.metadata?.duration_ms||0)/1000)};
 const flush=()=>{
  if(st.pending===null||video.readyState<1||video.seeking)return;
  const target=st.pending;st.pending=null;
  if(Math.abs((video.currentTime||0)-target)>0.015){
   try{video.currentTime=target;}catch(_){}
  }
 };
 video.addEventListener('loadedmetadata',()=>{if(Number.isFinite(video.duration)&&video.duration>0)st.durSec=video.duration;flush();});
 video.addEventListener('seeked',flush);
 this._scrub=st;
 return st;
};
W.prototype.seekScrubPreview=function(ms,label){
 const st=this._scrub;if(!st)return;
 if(label)st.badge.textContent=label;
 const t=Math.max(0,Math.min(Math.max(0,st.durSec-0.03),ms/1000));
 st.pending=t;
 if(st.video.readyState>=1&&!st.video.seeking){
  st.pending=null;
  if(Math.abs((st.video.currentTime||0)-t)>0.015){
   try{st.video.currentTime=t;}catch(_){}
  }
 }
};
W.prototype.closeScrubPreview=function(){
 const st=this._scrub;if(!st)return;
 this._scrub=null;
 try{st.video.pause();st.video.removeAttribute('src');st.video.load();}catch(_){}
 st.overlay.remove();
};

W.prototype.resizeBounds=function(s,excludeAdj){
 const minDur=Math.min(500,s.duration_ms);
 if(!s.selection||s.selection.status!=='ready'||!s.selection.asset?.metadata?.duration_ms){
  return {hasSel:false,minDur,maxDur:Math.max(s.duration_ms,30000),rate:1,minSrc:0,maxSrc:30000,totalSrc:30000};
 }
 const sel=s.selection,r=VideoComposition.selectionRate(sel,s.duration_ms);
 const totalSrc=Math.max(sel.asset.metadata.duration_ms||0,s.source_duration_ms||0,sel.source_end_ms);
 let minSrc=0,maxSrc=totalSrc;
 for(const o of this.shots){
  if(o.id===s.id||(excludeAdj&&o.id===excludeAdj.id)||!o.selection||o.selection.asset_id!==sel.asset_id)continue;
  const x=o.selection;
  if(x.source_end_ms<=sel.source_start_ms)minSrc=Math.max(minSrc,x.source_end_ms);
  else if(x.source_start_ms>=sel.source_end_ms)maxSrc=Math.min(maxSrc,x.source_start_ms);
 }
 const availSrc=Math.max(sel.source_end_ms-sel.source_start_ms,maxSrc-minSrc);
 const maxDur=Math.max(s.duration_ms,Math.floor(availSrc/r));
 return {hasSel:true,minDur,maxDur,rate:r,minSrc,maxSrc,totalSrc};
};
W.prototype.previewResizeSource=function(s,edge,targetDur,bounds){
 if(!bounds.hasSel)return null;
 const sel=s.selection,srcLen=Math.max(1,Math.round(targetDur*bounds.rate));
 if(edge==='right'){
  let ns=sel.source_start_ms,ne=ns+srcLen;
  if(ne>bounds.maxSrc){ne=bounds.maxSrc;ns=Math.max(bounds.minSrc,ne-srcLen);}
  return {ns,ne};
 }
 let ne=sel.source_end_ms,ns=ne-srcLen;
 if(ns<bounds.minSrc){ns=bounds.minSrc;ne=Math.min(bounds.maxSrc,ns+srcLen);}
 return {ns,ne};
};
W.prototype.refreshCardFilm=function(b,asset,ns,ne){
 const imgs=[...b.querySelectorAll('.sw-track-film img')];
 if(!imgs.length||!asset)return;
 const n=imgs.length,span=Math.max(1,ne-ns);
 for(let j=0;j<n;j++){
  this.frameImage(imgs[j],asset,ns+span*j/n,ns+span*(j+1)/n);
 }
};
W.prototype.resizeShot=async function(s,edge,durationMs){
 if(!this.canEdit()||s.locked)return;
 const prevTotal=this.project.duration_ms;
 this.selected=s.id;
 if(await this.edit('shot_resize',{shot_id:s.id,edge,duration_ms:durationMs})){
  const updated=this.shots.find(x=>x.id===s.id);
  if(updated){
   this.selected=updated.id;
   this.position=Math.min(Math.max(updated.start_ms,this.position),Math.max(updated.start_ms,updated.end_ms-1));
   this.player?.seek(this.position,{resume:false});
   const idx=this.shots.indexOf(updated)+1;
   const syncTxt=this.project.duration_ms===prevTotal?'总时长保持不变':'总时长变为 '+(this.project.duration_ms/1000).toFixed(2)+'s';
   const srcTxt=updated.selection?`（原片 ${(updated.selection.source_start_ms/1000).toFixed(2)}s–${(updated.selection.source_end_ms/1000).toFixed(2)}s，${syncTxt}，Ctrl+Z 可撤销）`:`（${syncTxt}，Ctrl+Z 可撤销）`;
   this.say(`镜头 ${String(idx).padStart(2,'0')} 时长已调整为 ${(updated.duration_ms/1000).toFixed(2)}s ${srcTxt}`);
  }
  this.drawDetails();this.highlight(this.activeSentence());
 }
};
W.prototype.slipShot=async function(s,sourceStartMs){
 if(!this.canEdit()||s.locked||!s.selection)return;
 this.selected=s.id;
 if(await this.edit('shot_slip',{shot_id:s.id,source_start_ms:sourceStartMs})){
  const updated=this.shots.find(x=>x.id===s.id);
  if(updated){
   this.selected=updated.id;
   this.position=updated.start_ms;
   this.player?.seek(this.position,{resume:false});
   const idx=this.shots.indexOf(updated)+1;
   this.say(`镜头 ${String(idx).padStart(2,'0')} 原片内容已滑动至 ${(updated.selection.source_start_ms/1000).toFixed(2)}s–${(updated.selection.source_end_ms/1000).toFixed(2)}s（时长不变，Ctrl+Z 可撤销）`);
  }
  this.drawDetails();this.highlight(this.activeSentence());
 }
};
W.prototype.startResizeShot=function(e,b,s,edge,baseBounds){
 if(e.button!==0||s.locked||!this.canEdit())return;
 e.stopPropagation();e.preventDefault();
 this.player?.pause();
 const track=this.node('shot-track'),x0=e.clientX,oldTotal=Math.max(1,this.project.duration_ms);
 const trackW=Math.max(1,track.getBoundingClientRect().width),msPerPx=oldTotal/trackW;
 const idx=this.shots.indexOf(s);
 const adjIdx=edge==='right'?idx+1:idx-1;
 const adj=(adjIdx>=0&&adjIdx<this.shots.length&&!this.shots[adjIdx].locked)?this.shots[adjIdx]:null;
 const adjOldDur=adj?adj.duration_ms:0;
 const adjMinDur=adj?Math.min(500,adjOldDur):0;
 const adjMaxShrink=adj?Math.max(0,adjOldDur-adjMinDur):0;
 const adjRate=(adj&&adj.selection)?VideoComposition.selectionRate(adj.selection,adjOldDur):1;
 const sameAssetAdj=!!(adj&&s.selection&&adj.selection&&adj.selection.asset_id===s.selection.asset_id);
 // Compute bounds accounting for same-asset shrinkable neighbor (matching backend resize_shot).
 let bounds=baseBounds;
 if(sameAssetAdj&&baseBounds.hasSel){
  const bEx=this.resizeBounds(s,adj);
  let minSrc=bEx.minSrc,maxSrc=bEx.maxSrc;
  const asel=adj.selection,sel=s.selection;
  const shrinkSrc=Math.round(adjMaxShrink*adjRate);
  if(asel.source_end_ms<=sel.source_start_ms)minSrc=Math.max(minSrc,asel.source_end_ms-shrinkSrc);
  else if(asel.source_start_ms>=sel.source_end_ms)maxSrc=Math.min(maxSrc,asel.source_start_ms+shrinkSrc);
  const avail=Math.max(sel.source_end_ms-sel.source_start_ms,maxSrc-minSrc);
  bounds={...baseBounds,minSrc,maxSrc,maxDur:Math.max(s.duration_ms,Math.floor(avail/baseBounds.rate))};
 }
 const adjBounds=adj?this.resizeBounds(adj,sameAssetAdj?s:null):null;
 const calcRoll=(delta,src)=>{
  if(!adj)return 0;
  if(delta>0)return Math.min(delta,adjMaxShrink);
  if(!adj.selection)return delta;
  if(!adjBounds||!adjBounds.hasSel)return 0;
  let aMin=adjBounds.minSrc,aMax=adjBounds.maxSrc;
  if(sameAssetAdj&&src){
   if(edge==='right')aMin=Math.max(aMin,src.ne);
   else aMax=Math.min(aMax,src.ns);
  }
  const availGrow=edge==='right'?Math.max(0,adj.selection.source_start_ms-aMin):Math.max(0,aMax-adj.selection.source_end_ms);
  const maxGrow=adjRate>0?Math.floor(availGrow/adjRate):0;
  return -Math.min(-delta,maxGrow);
 };

 const cardEls=[...track.querySelectorAll('[data-shot]')].map(el=>({el,shot:this.shots.find(x=>x.id===el.dataset.shot)})).filter(x=>x.shot);
 const adjItem=adj?cardEls.find(x=>x.shot.id===adj.id):null;
 const tip=E('div','','sw-resize-tip');
 track.append(tip);
 b.classList.add('is-resizing');
 if(bounds.hasSel)this.openScrubPreview(s.selection.asset);
 const handle=e.currentTarget;
 try{handle.setPointerCapture(e.pointerId);}catch(_){}
 let targetDur=s.duration_ms,moved=false,lastFilmAt=0;
 const fmt=ms=>(ms/1000).toFixed(2)+'s';
 const paint=ev=>{
  const dx=ev.clientX-x0;
  if(Math.abs(dx)>=2)moved=true;
  const rawDelta=Math.round((edge==='right'?dx:-dx)*msPerPx);
  targetDur=Math.max(bounds.minDur,Math.min(bounds.maxDur,s.duration_ms+rawDelta));
  const delta=targetDur-s.duration_ms;
  const hitMax=bounds.hasSel&&targetDur>=bounds.maxDur&&rawDelta>0;
  const hitMin=targetDur<=bounds.minDur&&rawDelta<0;
  const src=this.previewResizeSource(s,edge,targetDur,bounds);
  const rollDelta=calcRoll(delta,src);
  const rippleDelta=delta-rollDelta;

  if(edge==='right'){
   b.style.left=(100*s.start_ms/oldTotal)+'%';
   b.style.width=(100*targetDur/oldTotal)+'%';
   if(adjItem){
    adjItem.el.style.left=(100*(adj.start_ms+delta)/oldTotal)+'%';
    adjItem.el.style.width=(100*(adjOldDur-rollDelta)/oldTotal)+'%';
   }
   for(const item of cardEls){
    const k=this.shots.indexOf(item.shot);
    if(k>(adj?adjIdx:idx))item.el.style.left=(100*(item.shot.start_ms+rippleDelta)/oldTotal)+'%';
   }
  }else{
   if(adjItem){
    adjItem.el.style.left=(100*adj.start_ms/oldTotal)+'%';
    adjItem.el.style.width=(100*(adjOldDur-rollDelta)/oldTotal)+'%';
   }
   b.style.left=(100*(s.start_ms-rollDelta)/oldTotal)+'%';
   b.style.width=(100*targetDur/oldTotal)+'%';
   for(const item of cardEls){
    const k=this.shots.indexOf(item.shot);
    if(k>idx)item.el.style.left=(100*(item.shot.start_ms+rippleDelta)/oldTotal)+'%';
   }
  }

  if(src){
   const previewMs=edge==='left'?src.ns:Math.max(src.ns,src.ne-40);
   this.seekScrubPreview(previewMs,(edge==='left'?'原片入点 ':'原片出点 ')+fmt(previewMs)+' · 时长 '+fmt(targetDur));
   const nowT=performance.now();
   if(moved&&nowT-lastFilmAt>180){lastFilmAt=nowT;this.refreshCardFilm(b,s.selection.asset,src.ns,src.ne);}
  }
  const deltaStr=(delta>=0?'+':'')+fmt(delta);
  const modeStr=rippleDelta===0?'联动相邻（总时长不变）':('总时长'+(rippleDelta>0?'+':'')+fmt(rippleDelta));
  const srcInfo=src?` · 原片 ${fmt(src.ns)}–${fmt(src.ne)}`:'';
  const limStr=hitMax?' · 已达原片上限':hitMin?' · 已达最短时长':'';
  tip.textContent=`${fmt(targetDur)} (${deltaStr}) · ${modeStr}${srcInfo}${limStr}`;
  tip.classList.toggle('is-limit',hitMax||hitMin);
  const anchorMs=edge==='right'?(s.start_ms+targetDur):(s.start_ms-rollDelta);
  tip.style.left=Math.max(8,Math.min(92,100*anchorMs/oldTotal))+'%';
 };
 const finish=ev=>{
  handle.onpointermove=handle.onpointerup=handle.onpointercancel=null;
  tip.remove();b.classList.remove('is-resizing');
  this.closeScrubPreview();
  this.dragged=true;setTimeout(()=>{this.dragged=false;},80);
  if(ev&&ev.type==='pointerup'&&moved&&targetDur!==s.duration_ms){
   this.resizeShot(s,edge,targetDur);
  }else{
   this.drawTimeline();this.highlight(this.activeSentence());
  }
 };
 handle.onpointermove=paint;
 handle.onpointerup=finish;
 handle.onpointercancel=finish;
 paint(e);
};

W.prototype.startSlipShot=function(e,b,s,bounds){
 if(e.button!==0||s.locked||!this.canEdit()||!bounds.hasSel)return;
 if(e.target.closest('.sw-resize-handle'))return;
 e.preventDefault();
 const track=this.node('shot-track'),x0=e.clientX,oldTotal=Math.max(1,this.project.duration_ms);
 const trackW=Math.max(1,track.getBoundingClientRect().width),baseMsPerPx=oldTotal/trackW;
 const sel=s.selection,oldStart=sel.source_start_ms,srcLen=sel.source_end_ms-sel.source_start_ms;
 const maxStart=Math.max(bounds.minSrc,bounds.maxSrc-srcLen);
 const availRange=Math.max(0,maxStart-bounds.minSrc);
 const cardW=Math.max(120,b.getBoundingClientRect().width);
 const slipMsPerPx=Math.max(baseMsPerPx,availRange/Math.max(cardW*1.6,220));
 let active=false,newStart=oldStart,tip=null,bar=null,winEl=null,lastFilmAt=0;
 const fmt=ms=>(ms/1000).toFixed(2)+'s';

 const move=ev=>{
  const dx=ev.clientX-x0;
  if(!active&&Math.abs(dx)<5)return;
  if(!active){
   active=true;
   this.player?.pause();
   this.selected=s.id;
   b.classList.add('is-slipping');
   tip=E('div','','sw-resize-tip');
   track.append(tip);
   bar=E('div',null,'sw-slip-bar');
   winEl=E('i',null,'sw-slip-win');
   bar.append(winEl);
   b.append(bar);
   this.openScrubPreview(sel.asset);
   try{b.setPointerCapture(e.pointerId);}catch(_){}
  }
  const rawStart=oldStart+Math.round(dx*slipMsPerPx);
  newStart=Math.max(bounds.minSrc,Math.min(maxStart,rawStart));
  const newEnd=newStart+srcLen;
  const hitStart=availRange>0&&newStart<=bounds.minSrc&&rawStart<bounds.minSrc;
  const hitEnd=availRange>0&&newStart>=maxStart&&rawStart>maxStart;
  if(winEl&&bounds.totalSrc>0){
   winEl.style.left=(100*newStart/bounds.totalSrc)+'%';
   winEl.style.width=Math.max(6,100*srcLen/bounds.totalSrc)+'%';
  }
  if(availRange<=0){
   tip.textContent=`原片 ${fmt(oldStart)}–${fmt(oldStart+srcLen)} / ${fmt(bounds.totalSrc)} · 已占满原片无可滑动余量`;
   tip.classList.add('is-limit');
  }else{
   const shift=newStart-oldStart;
   const shiftStr=(shift>=0?'+':'')+fmt(shift);
   const limStr=hitStart?' · 已到原片开头':hitEnd?' · 已到原片末尾':'';
   tip.textContent=`滑选原片 ${fmt(newStart)}–${fmt(newEnd)} / ${fmt(bounds.totalSrc)} (${shiftStr})${limStr}`;
   tip.classList.toggle('is-limit',hitStart||hitEnd);
  }
  tip.style.left=Math.max(8,Math.min(92,100*(s.start_ms+s.duration_ms/2)/oldTotal))+'%';
  this.seekScrubPreview(newStart,`滑选原片 ${fmt(newStart)}–${fmt(newEnd)}`);
  const nowT=performance.now();
  if(nowT-lastFilmAt>160){lastFilmAt=nowT;this.refreshCardFilm(b,sel.asset,newStart,newEnd);}
 };
 const up=ev=>{
  document.removeEventListener('pointermove',move);
  document.removeEventListener('pointerup',up);
  document.removeEventListener('pointercancel',up);
  if(!active)return;
  tip?.remove();bar?.remove();b.classList.remove('is-slipping');
  this.closeScrubPreview();
  this.dragged=true;setTimeout(()=>{this.dragged=false;},80);
  if(ev&&ev.type==='pointerup'&&newStart!==oldStart){
   this.slipShot(s,newStart);
  }else{
   this.drawTimeline();this.highlight(this.activeSentence());
  }
 };
 document.addEventListener('pointermove',move);
 document.addEventListener('pointerup',up);
 document.addEventListener('pointercancel',up);
};

const drawTimeline=W.prototype.drawTimeline;
W.prototype.drawTimeline=function(){
 drawTimeline.call(this);const track=this.node('shot-track');if(!track)return;
 for(const oldCut of track.querySelectorAll('.sw-cut-handle'))oldCut.remove();
 for(const b of track.querySelectorAll('[data-shot]')){
  const s=this.shots.find(x=>x.id===b.dataset.shot);if(!s)continue;
  const bounds=this.resizeBounds(s);
  b.onclick=e=>{if(this.dragged||e.target.closest('.sw-resize-handle')){this.dragged=false;return;}const r=b.getBoundingClientRect(),at=Math.round(s.start_ms+Math.max(0,Math.min(1,(e.clientX-r.left)/r.width))*(s.duration_ms-1));this.selectShot(s);this.seek(at);};
  if(this.view==='saved'&&!s.locked){
   b.onpointerdown=e=>this.startSlipShot(e,b,s,bounds);
   b.title=(s.selection?.asset.name||'未选画面')+' · 左右拖动中间滑选原片内容，拖动左右边缘联动调整时长';
   for(const edge of ['left','right']){
    const h=E('span','','sw-resize-handle is-'+edge);
    h.dataset.edge=edge;
    h.title=edge==='right'?'拖动右边缘联动拉长/拉短时长（依据原片真实画面）':'拖动左边缘联动拉长/拉短时长（依据原片真实画面）';
    h.setAttribute('aria-label',edge==='right'?'拉动右侧调整镜头时长':'拉动左侧调整镜头时长');
    h.onpointerdown=ev=>this.startResizeShot(ev,b,s,edge,bounds);
    b.append(h);
   }
  }
 }
};
})(window);

/* Preview = final video: the export's narration + music, and its face stickers. */
(function(global){
'use strict';
const W=global.VideoShotWorkbenchClass;if(!W)return;
const E=(...a)=>UI.el(...a),endpoint=id=>'/api/video-projects/'+encodeURIComponent(id);
const button=(text,fn,cls='')=>{const b=E('button',text,cls);b.type='button';b.onclick=fn;return b;};
const COVER=.8,FACE=1.75,STICKER='/video-face-sticker.png',MANUAL=.22;
const open=W.prototype.open;
W.prototype.open=async function(){
 await open.call(this);
 const wrap=this.root.querySelector('.sw-video-wrap'),tools=this.root.querySelector('.sw-preview-tools');if(!wrap||!tools)return;
 this.stickerLayer=E('div',null,'sw-sticker-layer');wrap.append(this.stickerLayer);
 this.stickerLayer.onclick=e=>this.placeSticker(e);
 this.faceData=new Map();this.audioOn=true;this.stickerMode=false;
 this.audio=new Audio();this.audio.preload='auto';
 const voice=button('配音',()=>{this.audioOn=!this.audioOn;voice.setAttribute('aria-pressed',String(this.audioOn));if(!this.audioOn)this.audio.pause();});voice.setAttribute('aria-pressed','true');voice.title='预览时播放配音和背景音乐（与导出一致）';
 const auto=button('自动遮脸',()=>this.toggleAutoFaces()),manual=button('手动贴纸',()=>{this.stickerMode=!this.stickerMode;manual.setAttribute('aria-pressed',String(this.stickerMode));wrap.classList.toggle('is-placing',this.stickerMode);if(this.stickerMode)this.coverActive=false;this.updateCoverOverlay?.();this.say(this.stickerMode?'点击画面放置遮脸贴纸（覆盖整个镜头）；点击手动贴纸可删除，点击误检的自动贴纸可隐藏':'');});
 auto.dataset.sw='auto-faces';manual.dataset.sw='manual-sticker';manual.setAttribute('aria-pressed','false');voice.dataset.sw='voice';
 tools.prepend(voice,auto,manual);
 this.loadAudio();this.drawStickers();this.drawPrivacyControls();
};
W.prototype.audioKey=function(){return JSON.stringify([this.project.duration_ms,this.project.segments.map(s=>[s.start_ms,s.end_ms,s.text])]);};
W.prototype.applySyncedCaptions=function(){
 if(this.alignedCaptionKey===this.audioKey()&&Array.isArray(this.alignedCaptionCues)&&this.alignedCaptionCues.length){
  this.captionCues=this.alignedCaptionCues;
  const cap=this.node('caption');
  if(cap)cap.textContent=(VideoComposition.captionAt(this.captionCues,this.position)?.text||'').replace(/\p{P}/gu,'').trim();
 }
};
const createPlayerOrig=W.prototype.createPlayer;
W.prototype.createPlayer=function(){
 createPlayerOrig.call(this);
 this.applySyncedCaptions();
};
W.prototype.loadAudio=function(){
 const key=this.audioKey();if(key===this.audioLoaded)return;this.audioLoaded=key;
 const note=this.node('play-state');if(note)note.textContent='正在生成配音和精准对齐字幕（首次可能需要几十秒，之后会直接读取缓存），可以先继续剪辑…';
 const qs='?mix=bgm10&v='+encodeURIComponent(String(this.project.revision));
 this.audio.src=endpoint(this.id)+'/preview-audio'+qs;
 this.audio.oncanplaythrough=()=>{if(note&&note.textContent.startsWith('正在生成配音'))note.textContent='';};
 this.audio.onerror=()=>{if(note)note.textContent='配音预览不可用：可继续剪辑，导出时仍会生成配音';};
 UI.request(endpoint(this.id)+'/preview-captions'+qs).then(data=>{
  if(this.audioLoaded!==key)return;
  if(Array.isArray(data?.cues)&&data.cues.length){
   this.alignedCaptionKey=key;
   this.alignedCaptionCues=data.cues;
   this.applySyncedCaptions();
  }
 }).catch(()=>{});
};
const playback=W.prototype.playback;
W.prototype.playback=function(v){playback.call(this,v);this.syncAudio(v);this.drawStickers();};
W.prototype.syncAudio=function(v){
 const a=this.audio;if(!a)return;const t=v.position/1000;
 const spd=Number(v.speed)||1;
 if(Math.abs((a.playbackRate||1)-spd)>0.01){try{a.playbackRate=spd;}catch(_){}}
 if(!this.audioOn||!v.playing||v.state==='buffering'){if(!a.paused)a.pause();if(Math.abs(a.currentTime-t)>.05&&a.readyState>0)a.currentTime=t;return;}
 if(a.paused){if(a.readyState>0)a.currentTime=t;a.play().catch(()=>{});}else if(Math.abs(a.currentTime-t)>.15)a.currentTime=t;
};
const render=W.prototype.render;
W.prototype.render=function(){render.call(this);if(this.audio){this.loadAudio();this.drawStickers();this.drawPrivacyControls();}};
const details=W.prototype.drawDetails;
W.prototype.drawDetails=function(){details.call(this);this.drawPrivacyControls?.();};
W.prototype.drawPrivacyControls=function(){
 const s=this.current(),auto=this.node('auto-faces'),manual=this.node('manual-sticker');if(!s||!auto)return;const p=s.privacy||{},on=p.auto===true,ok=this.canEdit()&&!s.locked&&!!s.selection;
 auto.textContent='自动遮脸 '+(on?'开':'关');auto.setAttribute('aria-pressed',String(on));auto.disabled=!ok;auto.title='当前镜头：自动检测人脸并贴上贴纸';manual.disabled=!ok;
 if(!ok&&this.stickerMode){this.stickerMode=false;manual.setAttribute('aria-pressed','false');this.root.querySelector('.sw-video-wrap')?.classList.remove('is-placing');}
};
W.prototype.faces=function(shot){
 const sel=shot.selection,key=[sel.asset_id,sel.source_start_ms,sel.source_end_ms].join(':');
 if(!this.faceData.has(key)){this.faceData.set(key,null);UI.request(endpoint(this.id)+'/faces/'+encodeURIComponent(sel.asset_id)+'?'+UI.qs({start:sel.source_start_ms,end:sel.source_end_ms})).then(d=>{d.byT=new Map(d.samples);this.faceData.set(key,d);this.drawStickers();}).catch(()=>{this.faceData.set(key,{step_ms:200,byT:new Map(),failed:true});});return null;}
 return this.faceData.get(key);
};
W.prototype.frameBox=function(asset){
 const layer=this.stickerLayer,w=layer.clientWidth,h=layer.clientHeight,m=asset.metadata||{},dw=m.display_width||m.width||1080,dh=m.display_height||m.height||1920,scale=Math.min(w/dw,h/dh);
 return {x:(w-dw*scale)/2,y:(h-dh*scale)/2,w:dw*scale,h:dh*scale};
};
W.prototype.drawStickers=function(){
 const layer=this.stickerLayer;if(!layer)return;const s=this.current();layer.replaceChildren();
 if(!s?.selection||this.clipPreview||!(s.start_ms<=this.position&&this.position<s.end_ms))return;
 const sel=s.selection,asset=sel.asset,p=s.privacy||{},box=this.frameBox(asset);
 const src=sel.source_start_ms+(this.position-s.start_ms)*(sel.source_end_ms-sel.source_start_ms)/s.duration_ms;
 const list=[];
 if(p.auto===true){const d=this.faces(s);if(d){const t0=Math.round(src/d.step_ms)*d.step_ms,hidden=p.hidden||[];for(const t of [t0-d.step_ms,t0,t0+d.step_ms])for(const f of (d.byT.get(t)||[]))if(hidden.every(h=>(f[0]-h.x)**2+(f[1]-h.y)**2>.0064)&&list.every(g=>(f[0]-g.x)**2+(f[1]-g.y)**2>(0.5*Math.max(f[2]*FACE/COVER,g.size)*COVER/FACE)**2))list.push({x:f[0],y:f[1],size:f[2]*FACE/COVER});}}
 (p.manual||[]).forEach((m,k)=>list.push({...m,manual:k}));
 for(const st of list){const img=E('img',null,'sw-face-sticker'+(st.manual!==undefined?' is-manual':''));img.src=STICKER;img.alt='遮脸贴纸';const px=st.size*box.w;Object.assign(img.style,{left:(box.x+st.x*box.w-px/2)+'px',top:(box.y+st.y*box.h-px/2)+'px',width:px+'px',height:px+'px'});if(st.manual!==undefined){img.dataset.manual=String(st.manual);img.title='点击删除这个手动贴纸';}else{img.dataset.autoX=String(st.x);img.dataset.autoY=String(st.y);img.title='点击隐藏这个自动贴纸（误检时使用）';}layer.append(img);}
};
W.prototype.savePrivacy=async function(change){const s=this.current();if(!s?.selection||s.locked||!this.canEdit())return;const p={auto:s.privacy?.auto===true,manual:[...(s.privacy?.manual||[])],hidden:[...(s.privacy?.hidden||[])]};change(p);const at=this.position;if(await this.edit('shot_privacy',{shot_id:s.id,...p})){this.selected=s.id;this.player?.seek(at,{resume:false});this.drawStickers();}};
W.prototype.toggleAutoFaces=function(){return this.savePrivacy(p=>{p.auto=!p.auto;p.hidden=[];});};
W.prototype.placeSticker=function(e){
 if(!this.stickerMode)return;const s=this.current();if(!s?.selection)return;e.preventDefault();
 const hit=e.target.closest('[data-manual]');if(hit){const k=Number(hit.dataset.manual);return this.savePrivacy(p=>{p.manual.splice(k,1);});}
 const auto=e.target.closest('[data-auto-x]');if(auto)return this.savePrivacy(p=>{p.hidden.push({x:+Number(auto.dataset.autoX).toFixed(4),y:+Number(auto.dataset.autoY).toFixed(4)});});
 const r=this.stickerLayer.getBoundingClientRect(),box=this.frameBox(s.selection.asset),x=(e.clientX-r.left-box.x)/box.w,y=(e.clientY-r.top-box.y)/box.h;
 if(x<0||x>1||y<0||y>1)return;return this.savePrivacy(p=>{p.manual.push({x:+x.toFixed(4),y:+y.toFixed(4),size:MANUAL});});
};
})(window);
