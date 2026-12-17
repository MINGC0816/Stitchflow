/* Read-only composition playback. Source and project times are separate (ms).
 * No rendered file is produced here; export will use the same persisted slots. */
(function(root){
'use strict';
function captionWeight(text){return Math.max(1,(text.match(/[\p{L}\p{N}]/gu)||[]).length);}
function captionClauses(text,maxLength=14){
 const chars=Array.from(String(text||'').trim()),parts=[];let buffer='';
 const marks=new Set(Array.from('，,。！？!?；;：:\n\r')),closers=new Set(Array.from('”’」』）》】'));
 for(let i=0;i<chars.length;i++){
  const c=chars[i];buffer+=c;
  if(!marks.has(c)||/[0-9]/.test(chars[i-1]||'')&&/[0-9]/.test(chars[i+1]||'')&&/[,：:]/.test(c))continue;
  while(i+1<chars.length&&(marks.has(chars[i+1])||closers.has(chars[i+1])))buffer+=chars[++i];
  if(buffer.trim())parts.push(buffer.trim());buffer='';
 }
 if(buffer.trim())parts.push(buffer.trim());
 // Keep short introductory phrases with the clause that follows.
 for(let i=0;i<parts.length-1;i++)if(captionWeight(parts[i])<4&&/[，,:：]$/.test(parts[i])){parts.splice(i,2,parts[i]+parts[i+1]);i--;}
 const result=[];
 for(const part of parts){
  let rest=Array.from(part);
  while(rest.length>maxLength){
   const text=rest.join(''),boundaries=[];
   for(const match of text.matchAll(/但是|不过|而且|所以|然后|因为|之前|现在|后来|同时|并且|接着|\s+/gu)){
    const at=Array.from(text.slice(0,match.index)).length;if(at>=Math.ceil(maxLength/2)&&at<=maxLength)boundaries.push(at);
   }
   let cut=boundaries.at(-1)||maxLength;
   if(/[A-Za-z0-9]/.test(rest[cut-1])&&/[A-Za-z0-9]/.test(rest[cut])){
    let left=cut;while(left>0&&/[A-Za-z0-9.]/.test(rest[left-1]))left--;
    if(left>=Math.ceil(maxLength/2))cut=left;else while(cut<rest.length&&/[A-Za-z0-9.]/.test(rest[cut]))cut++;
   }
   while(cut<rest.length&&(marks.has(rest[cut])||closers.has(rest[cut])))cut++;
   const value=rest.slice(0,cut).join('').trim();if(value)result.push(value);rest=rest.slice(cut);
  }
  if(rest.join('').trim())result.push(rest.join('').trim());
 }
 return result;
}
function buildCaptions(segments){
 const cues=[];let cursor=0;
 for(const segment of segments||[]){
  const start=Number.isInteger(segment.start_ms)?segment.start_ms:cursor;
  const end=Number.isInteger(segment.end_ms)?segment.end_ms:start+(segment.duration_ms??(segment.slots||[]).reduce((n,s)=>n+s.duration_ms,0));cursor=end;
  let parts=captionClauses(segment.text);if(end<=start||!parts.length)continue;
  // Dense or very short segments use fewer cues to keep the display readable.
  while(parts.length>1){
   const weights=parts.map(captionWeight),sum=weights.reduce((a,b)=>a+b,0),smallest=Math.min(...weights);
   if((end-start)*smallest/sum>=700)break;
   const i=weights.indexOf(smallest),left=i>0?parts[i-1].length:Infinity,right=i+1<parts.length?parts[i+1].length:Infinity;
   const at=left<=right?i-1:i;parts.splice(at,2,parts[at]+parts[at+1]);
  }
  const weights=parts.map(captionWeight),sum=weights.reduce((a,b)=>a+b,0);let previous=start,total=0;
  parts.forEach((text,i)=>{total+=weights[i];const next=i===parts.length-1?end:start+Math.round((end-start)*total/sum);cues.push({segment_id:segment.id,text,start_ms:previous,end_ms:next});previous=next;});
 }
 return cues;
}
function captionAt(cues,ms){
 let lo=0,hi=(cues||[]).length;
 while(lo<hi){const mid=(lo+hi)>>1;if(cues[mid].end_ms<=ms)lo=mid+1;else hi=mid;}
 const cue=cues?.[lo];return cue&&cue.start_ms<=ms&&ms<cue.end_ms?cue:null;
}
function selectionRate(s,duration){
 const value=s?.playback_rate??1,length=(s?.source_end_ms??0)-(s?.source_start_ms??0);
 return typeof value==='number'&&Number.isFinite(value)&&value>=1&&value<=2&&duration>0&&length>0&&Math.abs(length-duration*value)<=2?length/duration:NaN;
}
function sourceAt(shot,ms){const s=shot.selection;return s.source_start_ms+Math.round((s.source_end_ms-s.source_start_ms)*(ms-shot.start_ms)/(shot.end_ms-shot.start_ms));}
function build(project){
 const shots=[];let cursor=0;
 if(Array.isArray(project.shots)){
  for(const slot of project.shots){
   if(!Number.isInteger(slot.duration_ms)||slot.duration_ms<=0||slot.start_ms!==cursor||slot.end_ms!==cursor+slot.duration_ms)throw new Error('镜头时间轴不连续，请重新加载项目。');
   const s=slot.selection,a=s?.asset;
   const ready=Boolean(s?.status==='ready'&&a?.status==='ready'&&a?.path&&Number.isInteger(s.source_start_ms)&&Number.isInteger(s.source_end_ms)&&s.source_start_ms>=0&&Number.isFinite(selectionRate(s,slot.duration_ms))&&s.source_end_ms<=a.metadata?.duration_ms);
   const segments=project.segments.filter(x=>x.start_ms<slot.end_ms&&slot.start_ms<x.end_ms);
   shots.push({segment:segments[0],segments,slot,start:cursor,end:slot.end_ms,kind:ready?'video':s?'invalid':'empty',asset:ready?a:null,sourceStart:ready?s.source_start_ms:0,sourceEnd:ready?s.source_end_ms:0,rate:ready?selectionRate(s,slot.duration_ms):1});cursor=slot.end_ms;
  }
  if(!shots.length||cursor!==project.duration_ms)throw new Error('项目时长与镜头时间轴不一致。');
  return {shots,duration:cursor,captions:buildCaptions(project.segments)};
 }
 for(const segment of project.segments){
  for(const slot of segment.slots){
   if(!Number.isInteger(slot.duration_ms)||slot.duration_ms<=0||slot.start_ms!==cursor||slot.end_ms!==cursor+slot.duration_ms)throw new Error('时间轴不连续，请重新加载项目。');
   const s=slot.selection,a=s?.asset;
   const ready=Boolean(s?.status==='ready'&&a?.status==='ready'&&a?.path&&Number.isInteger(s.source_start_ms)&&Number.isInteger(s.source_end_ms)&&s.source_start_ms>=0&&Number.isFinite(selectionRate(s,slot.duration_ms))&&s.source_end_ms<=a.metadata?.duration_ms);
   shots.push({segment,slot,start:cursor,end:slot.end_ms,kind:ready?'video':s?'invalid':'empty',asset:ready?a:null,sourceStart:ready?s.source_start_ms:0,sourceEnd:ready?s.source_end_ms:0,rate:ready?selectionRate(s,slot.duration_ms):1});cursor=slot.end_ms;
  }
 }
 if(!shots.length||cursor!==project.duration_ms)throw new Error('项目时长与时间轴不一致。');
 return {shots,duration:cursor,captions:buildCaptions(project.segments)};
}
function indexAt(plan,ms){
 if(ms>=plan.duration)return plan.shots.length-1;
 let lo=0,hi=plan.shots.length-1;
 while(lo<hi){const mid=(lo+hi)>>1;if(ms<plan.shots[mid].end)hi=mid;else lo=mid+1;}
 return lo;
}
const clamp=(n,a,b)=>Math.min(b,Math.max(a,n));
class Player{
 constructor({plan,host,mediaUrl,onUpdate,createVideo=()=>document.createElement('video'),createPlaceholder=()=>document.createElement('div'),now=()=>performance.now(),requestFrame=fn=>requestAnimationFrame(fn),cancelFrame=id=>cancelAnimationFrame(id)}){
  Object.assign(this,{plan,host,mediaUrl,onUpdate,createVideo,createPlaceholder,now,requestFrame,cancelFrame});
  this.position=0;this.index=-1;this.playing=false;this.state='idle';this.video=null;this.upcoming=null;this.heldVideo=null;this.frame=null;this.generation=0;this.playAttempt=0;this.closed=false;this.error='';this.gapStart=0;this.gapPosition=0;this.speed=1;
 }
 snapshot(){return {position:this.position,index:this.index,shot:this.plan.shots[this.index]||null,playing:this.playing,state:this.state,error:this.error,duration:this.plan.duration,speed:this.speed};}
 rateFor(index){return (this.plan.shots[index]?.rate||1)*this.speed;}
 /** Preview speed on top of each shot's own timeline rate. The playhead is derived from
  *  video.currentTime, so changing it keeps the current position automatically. */
 setSpeed(value){const next=Number(value);if(!Number.isFinite(next)||next<0.25||next>4||next===this.speed)return;
  this.speed=next;
  if(this.video&&Number.isInteger(this.index))this.video.playbackRate=this.rateFor(this.index);
  if(this.upcoming?.video)this.upcoming.video.playbackRate=this.rateFor(this.upcoming.index);
  this.emit();}
 emit(){if(!this.closed)this.onUpdate(this.snapshot());}
 cancelTick(){if(this.frame!==null){this.cancelFrame(this.frame);this.frame=null;}}
 clearVideo(v){if(v){v.pause();v.removeAttribute('src');v.load();}}
 clearUpcoming(){const next=this.upcoming;this.upcoming=null;if(next)this.clearVideo(next.video);}
 release(hold=false){this.generation++;this.cancelTick();this.clearUpcoming();this.clearVideo(this.heldVideo);this.heldVideo=null;const v=this.video;this.video=null;if(v){v.pause();if(hold)this.heldVideo=v;else this.clearVideo(v);}if(!hold)this.host.replaceChildren();}
 preloadNext(){
  let idx=this.index+1;
  while(idx<this.plan.shots.length){const previous=this.plan.shots[idx-1],next=this.plan.shots[idx];if(next.kind==='video'&&previous.kind==='video'&&next.asset.id===previous.asset.id&&Math.abs(next.sourceStart-previous.sourceEnd)<=40)idx++;else break;}
  const shot=this.plan.shots[idx];if(!shot||shot.kind!=='video'){this.clearUpcoming();return;}
  if(this.upcoming?.index===idx)return;this.clearUpcoming();
  const v=this.createVideo(),next={index:idx,video:v,ready:false,metadata:false,seeked:false};this.upcoming=next;
  v.className='vp-composition-video';v.defaultPlaybackRate=shot.rate||1;v.playbackRate=(shot.rate||1)*this.speed;v.muted=true;v.defaultMuted=true;v.playsInline=true;v.preload='auto';v.controls=false;
  const alive=()=>!this.closed&&this.upcoming===next;
  const ready=()=>{if(alive()&&next.metadata&&next.seeked&&!v.seeking&&v.readyState>=2)next.ready=true;};
  v.addEventListener('loadedmetadata',()=>{if(!alive())return;if(!Number.isFinite(v.duration)||shot.sourceEnd/1000>v.duration+.12||shot.sourceStart/1000>=v.duration){this.clearUpcoming();return;}
   next.metadata=true;const target=shot.sourceStart/1000;next.seeked=Math.abs(v.currentTime-target)<.001&&!v.seeking;try{if(!next.seeked)v.currentTime=target;ready();}catch(e){this.clearUpcoming();}});
  v.addEventListener('seeked',()=>{if(alive()){next.seeked=true;ready();}});v.addEventListener('loadeddata',ready);v.addEventListener('canplay',ready);
  v.addEventListener('error',()=>{if(alive())this.clearUpcoming();});
  try{v.src=this.mediaUrl(shot.asset.metadata.preview||shot.asset.path);v.load();}catch(e){this.clearUpcoming();}
 }
 showPlaceholder(text,kind){const p=this.createPlaceholder();p.className='vp-composition-placeholder '+kind;p.textContent=text;this.host.replaceChildren(p);}
 seek(ms,{resume=this.playing,transition=false}={}){
  if(this.closed)return;
  if(!Number.isFinite(ms))return;
  const pos=clamp(Math.round(ms),0,this.plan.duration),idx=indexAt(this.plan,pos);
  const prepared=this.upcoming?.index===idx&&pos===this.plan.shots[idx].start?this.upcoming:null;
  if(prepared)this.upcoming=null;
  this.release(transition);this.position=pos;this.index=idx;this.error='';this.playing=Boolean(resume&&pos<this.plan.duration);
  const shot=this.plan.shots[idx];
  if(pos===this.plan.duration){this.clearVideo(this.heldVideo);this.heldVideo=null;this.state='ended';this.showPlaceholder('预览结束','ended');this.emit();return;}
  if(shot.kind!=='video'){
   this.clearVideo(this.heldVideo);this.heldVideo=null;
   this.state='gap';this.showPlaceholder(shot.kind==='empty'?'此槽位尚未选片':'此槽位素材异常，需重新关联或替换',shot.kind);
   this.gapPosition=pos;this.gapStart=this.now();this.emit();if(this.playing)this.schedule();return;
  }
  const v=prepared?.video||this.createVideo(),gen=this.generation;this.video=v;this.state=transition?'transitioning':'loading';
  v.className='vp-composition-video';v.defaultPlaybackRate=shot.rate||1;v.playbackRate=(shot.rate||1)*this.speed;v.muted=true;v.defaultMuted=true;v.playsInline=true;v.preload='auto';v.controls=false;
  const alive=()=>!this.closed&&this.generation===gen&&this.video===v&&this.state!=='error';
  const target=(shot.sourceStart+(pos-shot.start)*(shot.rate||1))/1000;
  let initialized=false,metadataHandled=false,seeked=false;
  const ready=()=>{if(!alive()||!metadataHandled||!seeked||initialized||v.seeking||v.readyState<2)return;initialized=true;this.host.replaceChildren(v);this.clearVideo(this.heldVideo);this.heldVideo=null;this.state='ready';this.emit();this.preloadNext();if(this.playing)this.startVideo();};
  const metadata=()=>{if(!alive())return;
   if(!Number.isFinite(v.duration)||shot.sourceEnd/1000>v.duration+.12||target>=v.duration){this.fail('视频实际时长与已保存截取区间不一致，请重新检查素材。');return;}
   try{metadataHandled=true;seeked=Math.abs(v.currentTime-target)<.001&&!v.seeking;if(!seeked)v.currentTime=target;ready();}catch(e){this.fail('无法定位原素材截取入点：'+e.message);}
  };
  v.addEventListener('loadedmetadata',metadata);
  v.addEventListener('seeked',()=>{seeked=true;ready();});v.addEventListener('loadeddata',ready);v.addEventListener('canplay',ready);
  v.addEventListener('playing',()=>{if(!alive())return;if(!this.playing){v.pause();return;}this.state='playing';this.emit();this.schedule();});
  v.addEventListener('waiting',()=>{if(alive()&&this.playing&&initialized){const current=this.plan.shots[this.index];if(current.sourceEnd/1000>=v.duration-.12&&v.currentTime*1000>=current.sourceEnd-34){this.advance();return;}this.state='buffering';this.emit();}});
  v.addEventListener('timeupdate',()=>{if(alive()&&this.playing&&initialized)this.sample();});
  v.addEventListener('ended',()=>{if(!alive()||!initialized||!this.playing)return;const current=this.plan.shots[this.index];if(v.currentTime*1000>=current.sourceEnd-120)this.advance();else this.fail('素材提前结束，无法完整播放此槽位。');});
  v.addEventListener('error',()=>{if(alive())this.fail('素材无法播放，请检查文件或更换素材。');});
  if(!transition)this.host.replaceChildren(v);this.emit();
  if(prepared){if(v.readyState>=1)metadata();}
  else try{v.src=this.mediaUrl(shot.asset.metadata.preview||shot.asset.path);v.load();}catch(e){if(alive())this.fail('无法读取素材：'+e.message);}
 }
 startVideo(){const v=this.video,gen=this.generation;if(!v||!this.playing||['loading','transitioning'].includes(this.state))return;
  this.state='buffering';this.emit();const attempt=++this.playAttempt;
  try{Promise.resolve(v.play()).then(()=>{if(this.closed||this.generation!==gen||this.video!==v||attempt!==this.playAttempt)return;if(!this.playing){v.pause();return;}this.schedule();}).catch(e=>{if(!this.closed&&this.generation===gen&&this.video===v&&attempt===this.playAttempt&&this.playing)this.fail('播放失败：'+e.message);});}catch(e){this.fail('播放失败：'+e.message);}
 }
 play(){if(this.closed||this.playing)return;if(this.state==='ended'||this.state==='idle'){this.seek(0,{resume:true});return;}if(this.state==='error'){this.seek(this.position,{resume:true});return;}
  this.playing=true;if(this.state==='gap'){this.gapPosition=this.position;this.gapStart=this.now();this.emit();this.schedule();}else if(['loading','transitioning'].includes(this.state)){this.emit();}else this.startVideo();
 }
 pause(){if(this.closed||!this.playing)return;
  if(this.state==='gap')this.position=clamp(this.gapPosition+this.now()-this.gapStart,this.plan.shots[this.index].start,this.plan.shots[this.index].end-1);
  else if(this.video&&!['loading','transitioning'].includes(this.state))this.position=clamp(this.plan.shots[this.index].start+(this.video.currentTime*1000-this.plan.shots[this.index].sourceStart)/this.rateFor(this.index),this.plan.shots[this.index].start,this.plan.shots[this.index].end-1);
  this.playing=false;this.playAttempt++;this.cancelTick();if(this.video)this.video.pause();if(this.state==='playing'||this.state==='buffering')this.state='ready';this.emit();
 }
 schedule(){if(this.frame!==null||!this.playing||this.closed)return;this.frame=this.requestFrame(()=>{this.frame=null;this.sample();if(this.playing)this.schedule();});}
 sample(){if(this.closed||!this.playing)return;const shot=this.plan.shots[this.index];if(!shot)return;
  if(this.state==='gap')this.position=this.gapPosition+this.now()-this.gapStart;
  else if(this.video&&['ready','playing','buffering'].includes(this.state)&&!this.video.seeking)this.position=clamp(shot.start+(this.video.currentTime*1000-shot.sourceStart)/this.rateFor(this.index),shot.start,shot.end);
  else return;
  if(this.position>=shot.end){this.advance();return;}this.emit();
 }
 advance(){const previous=this.plan.shots[this.index],next=this.plan.shots[this.index+1];
  if(this.video&&this.playing&&next?.kind==='video'&&previous.kind==='video'&&next.asset.id===previous.asset.id&&Math.abs(next.sourceStart-previous.sourceEnd)<=40){this.index++;this.video.defaultPlaybackRate=next.rate||1;this.video.playbackRate=(next.rate||1)*this.speed;this.position=clamp(next.start+(this.video.currentTime*1000-next.sourceStart)/this.rateFor(this.index),next.start,next.end);this.emit();return;}
  this.seek(previous.end,{resume:this.playing,transition:true});}
 fail(message){this.playing=false;this.playAttempt++;this.cancelTick();if(this.video)this.video.pause();this.state='error';this.error=message;this.emit();}
 dispose(){this.closed=true;this.playing=false;this.release();}
}
const exported={build,indexAt,Player,captionClauses,buildCaptions,captionAt,selectionRate,sourceAt};if(typeof module!=='undefined'&&module.exports)module.exports=exported;else root.VideoComposition=exported;
})(typeof window!=='undefined'?window:globalThis);
