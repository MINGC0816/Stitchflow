/* Desktop shot editor. Project-owned shots are independent of script sentences. */
(function(global){
'use strict';
const E=(...args)=>UI.el(...args),endpoint=id=>'/api/video-projects/'+encodeURIComponent(id);
const seconds=ms=>(ms/1000).toFixed(2),clock=ms=>{const n=Math.max(0,Math.round(ms));return String(Math.floor(n/60000)).padStart(2,'0')+':'+(n%60000/1000).toFixed(2).padStart(5,'0');};
const mmss=ms=>{const n=Math.max(0,Math.round(ms/1000));return String(Math.floor(n/60)).padStart(2,'0')+':'+String(n%60).padStart(2,'0');};
const overlap=(a,b)=>a.start_ms<b.end_ms&&b.start_ms<a.end_ms;
const media=p=>'/production-media/'+String(p||'').split('/').map(encodeURIComponent).join('/');
const coverImage=()=>{const img=E('img');img.alt='素材封面';img.loading='lazy';img.onerror=()=>{img.removeAttribute('src');img.classList.add('sw-cover-missing');};return img;};
const button=(text,fn,cls='')=>{const b=E('button',text,cls);b.type='button';b.onclick=fn;return b;};
function selection(option,asset){
 const copy={...asset,metadata:{...asset.metadata}};
 if(option.fingerprint===asset.fingerprint)copy.metadata.duration_ms=Math.max(copy.metadata.duration_ms||0,option.source_duration_ms||0);
 return {asset_id:asset.id,asset:copy,source_start_ms:option.source_start_ms,source_end_ms:option.source_end_ms,playback_rate:option.playback_rate??1,status:copy.status==='ready'?'ready':'missing'};
}
const COVER_HOLD_MS=450,COVER_SLIDE_MS=350,COVER_TOTAL_MS=COVER_HOLD_MS+COVER_SLIDE_MS;
class Workbench{
 constructor(id){this.id=id;this.project=null;this.job=null;this.history=[];this.shots=[];this.view='saved';this.selected=null;this.position=0;this.player=null;this.busy=false;this.starting=false;this.choices={};this.assets=new Map();this.assetRequests=new Map();this.poll=null;this.loadToken=0;this.lastDetail=null;this.previewPlaying=false;this.previewState='';this.adoptRequest=null;this.matchRequest=null;this.focusedSentence=null;this.inspectorMode='paragraph';this.recOrder={};this.lastRecKey=null;this.zoom=1;this.filter='all';this.previewToken=0;this.clipPreview=null;this.captionVisible=true;this.previewClipId=null;this.decision=null;this.decisionSerial=0;this.coverActive=true;this.coverShowing=false;this.coverVersion=Date.now();this.lastCoverRev=null;}
 node(name){return this.root.querySelector('[data-sw="'+name+'"]');}
 async open(){
  UI.setNav('/video-projects','视频制作');document.body.classList.add('shot-editing');document.getElementById('vp-list').hidden=true;
  this.root=document.getElementById('vp-editor');this.root.hidden=false;this.root.className='sw-app';
  this.root.innerHTML=`<header class="sw-appbar"><a href="/video-projects" data-sw="back">← 项目列表</a><span>内容工作台 / 视频制作</span><div><button data-sw="tasks">任务记录</button><button data-sw="rename">重命名</button></div></header>
   <div class="sw-project-header"><div><h1 data-sw="title"></h1><div class="sw-project-context"><label>店铺<select data-sw="store" aria-label="项目店铺"></select></label><label>模板<select data-sw="template" aria-label="视频模板"></select></label></div></div><div class="sw-main-actions"><label class="sw-k-label" title="每个模板阶段的候选数量">推荐数量<select data-sw="top-k" aria-label="下次匹配每个模板阶段的候选数量"><option value="3">3个</option><option value="5" selected>5个</option><option value="8">8个</option></select></label><button data-sw="match">快速匹配整篇文案</button><button data-sw="adopt" class="sw-primary" hidden>采用这版画面</button><button data-sw="cover">封面设置</button><button data-sw="export" class="sw-primary">检查并导出</button><button data-sw="jianying" title="把当前剪辑工程写入剪映草稿并打开剪映，可在剪映里继续二次编辑">导出到剪映</button></div></div>
   <div class="sw-workflow"><div class="sw-progress-summary" data-sw="summary"></div><span class="sw-progress-bar"><i data-sw="progress"></i></span><button data-sw="jump-issue">定位待处理</button><div data-sw="view-switch"></div></div>
   <div class="sw-task-state" data-sw="task" role="status" hidden></div><p class="sw-message" data-sw="message" role="status" aria-live="polite"></p>
   <div class="sw-editor-main"><section class="sw-copy"><div class="sw-heading"><h2>文案导航</h2><span data-sw="copy-count"></span></div><div class="sw-filters" data-sw="filters"><button data-filter="all" aria-pressed="true">全部</button><button data-filter="issue">待处理</button><button data-filter="locked">含锁定</button></div><div class="sw-copy-list" data-sw="sentences"></div></section>
   <section class="sw-preview-panel"><div class="sw-heading"><h2 data-sw="shot-title">当前镜头</h2><div class="sw-preview-tools"><button data-sw="caption-toggle" aria-pressed="true">字幕</button></div></div><div class="sw-current-context" data-sw="current-context"></div><div class="sw-preview-stage"><button type="button" class="sw-theater-close" data-sw="theater-close" hidden aria-label="退出全屏放大">✕ 退出全屏 (Esc)</button><div class="sw-monitor-label"><span data-sw="monitor-mode">成片预览</span><button data-sw="return-preview" hidden>返回成片</button></div><div class="sw-video-wrap"><div data-sw="video" class="sw-video-host"></div><div data-sw="clip-host" class="sw-clip-host" hidden></div><div data-sw="cover-overlay" class="sw-cover-overlay" hidden><img data-sw="cover-overlay-img" alt="成片首帧封面"/><span class="sw-cover-overlay-badge">首帧封面 · 上滑揭幕</span></div><div data-sw="caption" class="sw-subtitle"></div><div data-sw="monitor-placeholder" class="sw-monitor-placeholder" hidden></div><button type="button" class="sw-zoom-btn" data-sw="zoom-toggle" title="放大全屏播放（双击画面也可切换）" aria-label="放大全屏播放"><svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M10 2h4v4M6 14H2v-4M14 2l-4.5 4.5M2 14l4.5-4.5"/></svg></button></div><div class="sw-player-controls"><button data-sw="previous">上一镜头</button><button data-sw="play" class="sw-primary">播放</button><button data-sw="next">下一镜头</button><div class="sw-playback-extra"><div class="sw-clock-slot"><span data-sw="clock"></span></div><label class="sw-speed"><span>倍速</span><select data-sw="speed" aria-label="成片预览播放倍速"><option value="0.5">0.5×</option><option value="0.75">0.75×</option><option value="1" selected>1×</option><option value="1.25">1.25×</option><option value="1.5">1.5×</option><option value="2">2×</option></select></label></div></div><p data-sw="play-state" class="sw-play-state"></p></div><div class="sw-monitor-context" data-sw="monitor-context"></div><div class="sw-preview-footer"><span data-sw="coverage"></span><button data-sw="edit-current">编辑当前镜头</button></div></section>
   <aside class="sw-inspector"><div class="sw-heading"><h2>当前镜头</h2><span data-sw="locked"></span></div><h3 data-sw="source-name"></h3><dl class="sw-shot-fields"><div><dt>成片位置</dt><dd data-sw="range"></dd></div><div><dt>镜头时长</dt><dd data-sw="duration"></dd></div><div><dt>素材截取</dt><dd data-sw="source-range"></dd></div></dl><div class="sw-covered"><span>这个镜头承接的文案</span><div data-sw="covered"></div></div><div class="sw-shot-tools"><button data-sw="lock">锁定镜头</button><button data-sw="split">拆分镜头</button><button data-sw="undo">撤销拆分</button></div><p data-sw="edit-hint" class="sw-edit-hint"></p><div class="sw-alternatives"><div class="sw-heading"><h2>替换这个镜头</h2><span>保持文案与时长</span></div><div class="sw-option-list" data-sw="options"></div><div class="sw-manual"><button data-sw="trim">调整截取</button><button data-sw="library">从素材库选择</button><button data-sw="clear">清空画面</button></div></div></aside></div>
   <section class="sw-timeline"><div class="sw-heading"><h2>全片画面 <small data-sw="counts"></small></h2><div class="sw-timeline-tools"><span>文案与画面独立</span><button data-sw="timeline-split">拆分</button><button data-sw="timeline-lock">锁定</button><button data-sw="timeline-undo">撤销拆分</button><span class="sw-zoom-label">缩放</span><button data-sw="zoom-out" aria-label="缩小时间轴">−</button><button data-sw="zoom-in" aria-label="放大时间轴">＋</button><button data-sw="zoom-fit">适应全片</button></div></div><label class="sw-seek"><span>播放位置</span><output data-sw="seek-value"></output><input data-sw="seek" type="range" min="0" step="1" aria-label="成片播放位置，毫秒"></label><div class="sw-timeline-scroll" data-sw="timeline-scroll"><div class="sw-timeline-inner" data-sw="timeline-inner"><div class="sw-ruler-row"><span class="sw-ruler-gutter"></span><span class="sw-ruler-cover">首帧</span><div data-sw="ruler" class="sw-ruler"></div></div><div class="sw-track-row sw-track-row-copy"><span>文案</span><button type="button" class="sw-cover-copy-slot" data-sw="cover-copy-slot" title="点击预览首帧封面（停留 0.45s 后丝滑上滑揭幕，无重影过渡到视频）"><span>首帧封面</span><small>0.45s+上滑</small></button><div data-sw="copy-track" class="sw-track"></div></div><div class="sw-track-row sw-track-row-shot"><span>画面</span><div class="sw-cover-slot" data-sw="cover-slot"><button type="button" class="sw-tl-cover-btn" data-sw="timeline-cover" title="点击预览首帧封面 · 双击或点「改封面」编辑封面"><div class="sw-tl-cover-media"><img data-sw="timeline-cover-img" alt="首帧封面"/><span class="sw-tl-cover-tag">首帧</span></div><div class="sw-track-info sw-tl-cover-info"><strong>封面 · 首帧</strong></div></button><button type="button" class="sw-tl-cover-edit" data-sw="timeline-cover-edit" title="打开封面设置">改封面</button></div><div data-sw="shot-track" class="sw-track sw-shot-track"></div></div><div class="sw-playhead-area"><i data-sw="playhead"></i></div></div></div><div data-sw="relation" class="sw-relation"></div></section>`;
  const workspace=this.root.querySelector('.sw-editor-main'),monitor=workspace.querySelector('.sw-preview-panel'),timeline=this.root.querySelector('.sw-timeline'),copy=workspace.querySelector('.sw-copy'),inspector=workspace.querySelector('.sw-inspector');
  workspace.prepend(monitor);workspace.append(timeline);copy.hidden=false;this.mainMonitor=monitor;this.workspace=workspace;
  const shotPanel=E('div');shotPanel.dataset.sw='shot-details';while(inspector.firstChild)shotPanel.append(inspector.firstChild);
  const tabs=E('div',null,'sw-inspector-tabs');tabs.dataset.sw='inspector-tabs';tabs.append(button('推荐画面',()=>this.openEditor('paragraph')),button('镜头工具',()=>this.openEditor('shot')),button('素材库',()=>this.openEditor('library')));tabs.hidden=true;
  const recommendations=E('section',null,'sw-recommendations');recommendations.dataset.sw='recommendations';const library=E('section',null,'sw-inline-panel'),trim=E('section',null,'sw-inline-panel');library.dataset.sw='library-panel';trim.dataset.sw='trim-panel';inspector.append(tabs,recommendations,shotPanel,library,trim);
  const dock=E('div',null,'sw-edit-dock'),dockTitle=E('strong');dockTitle.dataset.sw='dock-title';const replace=button('更换画面',()=>this.openEditor('paragraph'),'sw-primary');replace.dataset.sw='dock-replace';const trimButton=button('调整截取',()=>this.openEditor('trim'));trimButton.dataset.sw='dock-trim';const tools=button('剪辑工具',()=>this.openEditor('shot'));tools.dataset.sw='dock-tools';dock.append(dockTitle,replace,trimButton,tools);timeline.querySelector('.sw-heading').after(dock);
  const dialog=E('dialog',null,'sw-edit-dialog'),header=E('header',null,'sw-edit-header'),title=E('h2');title.dataset.sw='dialog-title';const actions=E('div',null,'sw-edit-header-actions'),lib=button('从素材库选择',()=>this.openEditor('library'));lib.dataset.sw='dialog-library';const back=button('返回推荐',()=>this.openEditor('paragraph'));back.dataset.sw='dialog-recommend';const close=button('关闭 ×',()=>this.closeEditor());actions.append(lib,back,close);header.append(title,actions);const notice=E('div',null,'sw-edit-notice');notice.dataset.sw='dialog-notice';const body=E('div',null,'sw-edit-body'),original=E('section',null,'sw-edit-original');original.dataset.sw='dialog-original';body.append(original,inspector);const script=E('div',null,'sw-edit-script');script.dataset.sw='dialog-script';dialog.append(header,script,notice,body);this.root.append(dialog);this.editorDialog=dialog;this.editorBody=body;this.originalPanel=original;
  dialog.addEventListener('cancel',e=>{e.preventDefault();this.closeEditor();});dialog.addEventListener('close',()=>{if(!dialog.open)this.resetEditor();});
  this.node('edit-current').onclick=()=>this.openEditor('paragraph');this.node('tasks').onclick=()=>this.tasks();this.node('rename').onclick=()=>this.rename();this.node('match').onclick=()=>this.match();this.node('adopt').onclick=()=>this.adopt();this.node('cover').onclick=()=>{if(window.VideoCover)window.VideoCover.open(this.id,()=>this.refreshCover());};this.node('timeline-cover').onclick=()=>this.focusCover();this.node('timeline-cover').ondblclick=()=>{if(window.VideoCover)window.VideoCover.open(this.id,()=>this.refreshCover());};this.node('timeline-cover-edit').onclick=e=>{e.stopPropagation();if(window.VideoCover)window.VideoCover.open(this.id,()=>this.refreshCover());};this.node('cover-copy-slot').onclick=()=>this.focusCover();this.node('export').onclick=()=>this.exportDialog();this.node('jianying').onclick=()=>this.jianyingDialog();
  this.node('lock').onclick=()=>this.edit('shot_lock',{locked:!this.current().locked});this.node('split').onclick=()=>{this.closeEditor();this.split();};this.node('undo').onclick=()=>this.edit('shot_undo',{event_id:this.project.undo_split_id});this.node('clear').onclick=()=>this.clear();this.node('library').onclick=()=>this.openEditor('library');this.node('trim').onclick=()=>this.openEditor('trim');
  this.node('play').onclick=()=>{this.stopDecisionVideo();if(this.clipPreview){const v=this.clipPreview.video;if(v.paused)v.play().catch(e=>this.say(e.message,true));else v.pause();return;}if(this.player)this.player.playing?this.player.pause():this.player.play();};this.node('previous').onclick=()=>this.step(-1);this.node('next').onclick=()=>this.step(1);
  this.node('speed').onchange=e=>{const value=Number(e.target.value);this.playbackSpeed=value;if(this.player)this.player.setSpeed(value);};
  this.node('seek').oninput=e=>{this.focusedSentence=null;const ms=Number(e.target.value);this.coverActive=ms<COVER_TOTAL_MS;this.seek(ms);};
  this.node('return-preview').onclick=()=>{if(this.editorDialog?.open){this.closeEditor();return;}this.closeClip();if(this.inspectorMode==='trim'){this.inspectorMode='shot';this.drawRecommendations(true);}};this.node('caption-toggle').onclick=()=>{this.captionVisible=!this.captionVisible;this.node('caption-toggle').setAttribute('aria-pressed',String(this.captionVisible));this.node('caption').hidden=!this.captionVisible||!!this.clipPreview||this.coverShowing;};
  const stage=this.root.querySelector('.sw-preview-stage'),zoomBtn=this.node('zoom-toggle'),closeBtn=this.node('theater-close'),videoWrap=this.root.querySelector('.sw-video-wrap');
  const EXPAND_ICON='<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M10 2h4v4M6 14H2v-4M14 2l-4.5 4.5M2 14l4.5-4.5"/></svg>',SHRINK_ICON='<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M10 6h4V2M6 10H2v4M14 2l-4 4M2 14l4-4"/></svg>';
  const setExpanded=open=>{
   stage.classList.toggle('is-expanded',open);
   document.body.classList.toggle('sw-theater-open',open);
   closeBtn.hidden=!open;
   zoomBtn.innerHTML=open?SHRINK_ICON:EXPAND_ICON;
   zoomBtn.title=open?'退出放大播放 (Esc)':'放大全屏播放（双击画面也可切换）';
   zoomBtn.setAttribute('aria-label',open?'退出放大播放':'放大全屏播放');
  };
  zoomBtn.onclick=e=>{e.stopPropagation();setExpanded(!stage.classList.contains('is-expanded'));};
  closeBtn.onclick=e=>{e.stopPropagation();setExpanded(false);};
  videoWrap.ondblclick=e=>{if(videoWrap.classList.contains('is-placing')||e.target.closest('button'))return;setExpanded(!stage.classList.contains('is-expanded'));};
  stage.addEventListener('click',e=>{if(stage.classList.contains('is-expanded')&&e.target===stage)setExpanded(false);});
  window.addEventListener('keydown',e=>{if(e.key==='Escape'&&stage.classList.contains('is-expanded')){e.preventDefault();e.stopPropagation();setExpanded(false);}},true);
  const styleButton=button('字幕样式',()=>this.subtitleStyle());styleButton.dataset.sw='caption-style';this.node('caption-toggle').after(styleButton);
  this.node('filters').onclick=e=>{const b=e.target.closest('[data-filter]');if(b){this.filter=b.dataset.filter;this.drawSentences();this.highlight(this.activeSentence());}};
  this.node('jump-issue').onclick=()=>{const bad=this.shots.filter(x=>!this.shotReady(x));const s=bad.find(x=>x.start_ms>this.position)||bad[0];if(s){this.filter='all';this.drawSentences();this.selectShot(s);}else this.exportDialog();};
  for(const [name,delta] of [['zoom-in',1],['zoom-out',-1],['zoom-fit',0]])this.node(name).onclick=()=>{this.zoom=delta?Math.max(1,Math.min(12,this.zoom+delta)):1;this.drawTimeline();this.highlight(this.activeSentence());this.updatePlayhead(true);};
  for(const name of ['split','lock','undo'])this.node('timeline-'+name).onclick=()=>this.node(name).click();
  this.node('ruler').onclick=e=>{this.focusedSentence=null;const r=this.node('ruler').getBoundingClientRect();const ms=Math.max(0,Math.min(this.project.duration_ms,Math.round((e.clientX-r.left)/r.width*this.project.duration_ms)));this.coverActive=ms<COVER_TOTAL_MS;this.seek(ms);};
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&this.clipPreview&&!this.editorDialog?.open&&!document.querySelector('.drawer')){this.node('return-preview').click();return;}if(e.defaultPrevented||e.ctrlKey||e.metaKey||e.altKey||e.target.closest('input,textarea,select,button,a,[contenteditable],.drawer,dialog')||document.querySelector('.drawer,dialog[open]'))return;if(e.code==='Space'){e.preventDefault();this.node('play').click();}else if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();this.step(e.key==='ArrowLeft'?-1:1);}else if(e.key==='Escape'){this.closeClip();if(this.inspectorMode==='trim'){this.inspectorMode='shot';this.drawRecommendations(true);}}});
  this.node('back').onclick=e=>{if(this.busy||this.starting){e.preventDefault();this.say('正在保存或提交，请稍后返回。');}};
  document.addEventListener('visibilitychange',()=>{if(document.hidden){this.player?.pause();this.clipPreview?.video.pause();this.stopDecisionVideo();this.originalPanel?.querySelector('video')?.pause();}});window.addEventListener('beforeunload',()=>{this.closeClip();this.player?.dispose();});
  const options=await UI.request("/api/video-projects/options");this.subtitleFonts=options.subtitle_fonts||[];this.node("store").append(new Option("请选择店铺",""));for(const item of options.stores)this.node("store").append(new Option(item.name,item.id));for(const item of options.templates)this.node("template").append(new Option(item.name,item.id));
  for(const key of ["store","template"])this.node(key).onchange=async()=>{const store_id=this.node("store").value,template_id=this.node("template").value;if(!store_id){this.say("请选择项目店铺");return;}if(this.view!=="saved")this.show("saved");await this.edit("project_settings",{store_id,template_id});this.render();};
  await this.reload();await this.readHistory(true);
 }
 openEditor(mode){
  if(!this.project.store_id||!this.project.template_id){this.say("请先选择项目店铺和视频模板");return;}
  const shot=this.current();if(!shot||this.busy||this.starting)return;
  if((mode==='trim'||mode==='library')&&(this.view!=='saved'||shot.locked))return;
  this.player?.pause();this.closeClip();this.stopDecisionVideo(true);this.decision=null;this.lastRecKey=null;this.node('dialog-notice').textContent='';
  if(!this.editorDialog.open){this.editorPosition=this.position;this.editorDialog.showModal();}
  this.inspectorMode=mode;this.editorDialog.dataset.mode=mode;
  this.node('dialog-title').textContent=({paragraph:'更换画面',trim:'调整截取',library:'选择素材',shot:'剪辑工具'})[mode]+' · 镜头 '+String(this.shots.indexOf(shot)+1).padStart(2,'0');
  this.node('dialog-library').hidden=mode!=='paragraph'||this.view!=='saved'||shot.locked;this.node('dialog-recommend').hidden=mode!=='library';
  this.node('dialog-script').hidden=mode!=='paragraph';this.originalPanel.hidden=mode!=='paragraph';this.releaseOriginal();
  if(mode==='trim'){
   if(!shot.selection){this.closeEditor(true);return;}
   this.editorBody.prepend(this.mainMonitor);this.trim(shot.selection.asset);
  }else{
   if(this.mainMonitor.parentNode!==this.workspace)this.workspace.prepend(this.mainMonitor);
   if(mode==='paragraph'){this.drawOriginal(shot);this.drawRecommendations(true);}
   else if(mode==='library')this.library();else this.drawRecommendations(true);
  }
 }
 releaseOriginal(){const v=this.originalPanel?.querySelector('video');if(v){v.pause();v.removeAttribute('src');v.load();}this.originalPanel?.replaceChildren();}
 drawOriginal(shot){
  const title=E('h2',this.view==='draft'?'AI 拟采用画面':'当前使用画面'),host=E('div',null,'sw-edit-original-video'),label=E('strong',seconds(shot.duration_ms)+'s'),head=E('div',null,'sw-edit-original-head');head.append(title,label);this.originalPanel.append(head,host);
  if(!this.shotReady(shot)){host.append(E('strong','尚未选择画面'));return;}
  const sel=shot.selection,v=E('video');v.muted=true;v.playsInline=true;v.preload='auto';const start=sel.source_start_ms/1000,end=sel.source_end_ms/1000;v.defaultPlaybackRate=VideoComposition.selectionRate(sel,shot.duration_ms);v.playbackRate=v.defaultPlaybackRate;host.append(v);const play=button('播放当前画面',()=>{if(v.paused){this.stopDecisionVideo();if(v.currentTime<start||v.currentTime>=end)v.currentTime=start;v.play().catch(()=>{});}else v.pause();});this.originalPanel.append(play);v.onloadedmetadata=()=>{v.currentTime=start;};v.ontimeupdate=()=>{if(v.currentTime>=end){v.pause();v.currentTime=start;}};v.onplay=()=>play.textContent='暂停';v.onpause=()=>play.textContent='播放当前画面';v.onerror=()=>{host.replaceChildren(E('strong','当前素材无法播放'));play.disabled=true;};v.src=media(sel.asset.metadata.preview||sel.asset.path);
 }
 resetEditor(){this.stopDecisionVideo(true);this.decisionSerial++;this.decision=null;this.replacementState=null;this.releaseOriginal();this.closeClip();if(this.mainMonitor.parentNode!==this.workspace)this.workspace.prepend(this.mainMonitor);this.inspectorMode='paragraph';this.lastRecKey=null;this.node('recommendations').replaceChildren();}
 closeEditor(force=false){if(!this.editorDialog?.open||this.busy&&!force)return;this.resetEditor();this.editorDialog.close();}
 current(){return this.shots.find(s=>s.id===this.selected)||this.shots[0];}
 activeSentence(){return this.project.segments.find(s=>s.start_ms<=this.position&&this.position<s.end_ms)||this.project.segments.at(-1);}
 shotReady(s){const a=s.selection?.asset;return !!(s.selection?.status==='ready'&&a?.status==='ready'&&a.path&&Number.isInteger(s.selection.source_start_ms)&&Number.isInteger(s.selection.source_end_ms)&&s.selection.source_start_ms>=0&&Number.isFinite(VideoComposition.selectionRate(s.selection,s.duration_ms))&&s.selection.source_end_ms<=a.metadata?.duration_ms);}
 drawSummary(){const ready=this.shots.filter(s=>this.shotReady(s)),count=ready.length,total=this.shots.length,ms=ready.reduce((n,s)=>n+s.duration_ms,0),percent=count===total?100:Math.min(99,Math.round(ms/this.project.duration_ms*100));this.node('summary').replaceChildren(E('strong',(this.view==='draft'?'草案覆盖 ':'画面覆盖 ')+percent+'%'),E('span',count+'/'+total+' 镜头可用 · '+(total-count)+' 待处理 · '+this.shots.filter(s=>s.locked).length+' 已锁定'));this.node('progress').style.width=percent+'%';this.node('jump-issue').textContent=count===total?(this.view==='draft'?'采用草案后可导出':'导出前检查'):'定位下个待处理镜头';this.node('jump-issue').disabled=count===total&&this.view==='draft';}
 drawSentences(){const rows=this.project.segments.map((s,i)=>{const matches=this.shots.filter(x=>overlap(x,s)),ready=matches.filter(x=>this.shotReady(x)).length,locked=matches.some(x=>x.locked),issue=ready!==matches.length||!matches.length;return {s,i,matches,ready,locked,issue};});this.node('copy-count').textContent=rows.length+' 段';for(const b of this.node('filters').children){const f=b.dataset.filter;b.setAttribute('aria-pressed',String(f===this.filter));b.textContent=f==='all'?'全部 '+rows.length:f==='issue'?'待处理 '+rows.filter(x=>x.issue).length:'含锁定 '+rows.filter(x=>x.locked).length;}
  const list=this.node('sentences');list.replaceChildren(...rows.filter(x=>this.filter==='all'||(this.filter==='issue'?x.issue:x.locked)).map(({s,i,matches,ready,locked,issue})=>{const b=button('',()=>this.selectSentence(s),'sw-sentence');b.dataset.sentence=s.id;b.title=s.text.trim();const meta=E('div',null,'sw-sentence-meta');meta.append(E('strong',String(i+1).padStart(2,'0')),E('span',clock(s.start_ms)+' – '+clock(s.end_ms)),E('span',issue?'待处理':this.view==='draft'?'拟配画面':'已配画面',issue?'sw-warn':'sw-good'));b.append(meta,E('span',s.text.trim(),'sw-sentence-text'),E('small',ready+'/'+matches.length+' 镜头可用'+(locked?' · 含锁定':'') ,'sw-sentence-foot'));return b;}));if(!list.children.length)list.append(E('p','当前筛选没有文案。','sw-option-empty'));}
 updatePlayhead(scroll=false){const p=this.node('playhead');p.style.left=(100*this.position/this.project.duration_ms)+'%';if(scroll){const sc=this.node('timeline-scroll'),r=this.node('ruler'),x=r.offsetLeft+r.offsetWidth*this.position/this.project.duration_ms;if(x<sc.scrollLeft+48||x>sc.scrollLeft+sc.clientWidth-24)sc.scrollLeft=Math.max(0,x-sc.clientWidth/2);}}

 say(text,error=false){if(this.editorDialog?.open){this.node('dialog-notice').textContent=text;this.node('dialog-notice').classList.toggle('is-error',error);}this.node('message').textContent=text;this.node('message').classList.toggle('is-error',error);}
 async reload(){
  const project=await UI.request(endpoint(this.id));if(!Array.isArray(project.shots))throw new Error('服务尚未加载新版镜头编辑接口，请重启工作台服务。');
  this.project=project;this.shots=project.shots;this.view='saved';if(project.recommendations?.length)this.inspectorMode='paragraph';this.render();
 }
 render(){
  this.lastRecKey=null;
  this.applySubtitleStyle();
  this.node('title').textContent=this.project.name;this.root.dataset.aspect=this.project.aspect_ratio;this.node('store').value=this.project.store_id||'';this.node('template').value=this.project.template_id||'customer_story';for(const key of ['store','template'])this.node(key).disabled=this.busy||this.starting||['queued','running'].includes(this.job?.status);
  this.root.dataset.view=this.view;this.node('counts').textContent=(this.view==='draft'?'AI 拟采用':'已使用')+' · '+this.shots.length+' 镜头 · '+seconds(this.project.duration_ms)+'s';
  this.node('adopt').textContent='采用草案并保存';this.node('adopt').hidden=this.view!=='draft';this.node('adopt').disabled=!this.project.store_id||!this.project.template_id||this.busy||this.job?.stale||this.job?.dependency_stale||this.job?.result?.plan_complete===false;
  const active=['queued','running'].includes(this.job?.status);this.node('match').disabled=this.busy||this.starting||active||!this.project.store_id||!this.project.template_id;this.node('match').textContent=active?'匹配中…':this.project.selected_shot_count?'重新按模板匹配':'按模板匹配';
  this.node('view-switch').replaceChildren();
  if(this.job?.status==='done'&&!this.job.stale&&!this.job.adopted_revision){
   for(const [label,view] of [['正式版（已生效）','saved'],['AI 草案（拟采用）','draft']]){const b=button(label,()=>this.show(view));b.setAttribute('aria-pressed',String(this.view===view));this.node('view-switch').append(b);}
  }
  this.closeClip();if(['trim','library'].includes(this.inspectorMode))this.inspectorMode='shot';this.drawSentences();this.drawSummary();
  this.drawTimeline();this.createPlayer();this.drawTask();
  if(this.lastCoverRev!==this.project.revision){this.lastCoverRev=this.project.revision;this.refreshCover();}
 }
 coverUrl(thumb=false){return endpoint(this.id)+'/cover?canvas=1'+(thumb?'&thumb=1':'')+'&_t='+this.coverVersion;}
 refreshCover(){
  this.coverVersion=Date.now();
  const bind=(img,full)=>{
   if(!img)return;
   img.dataset.coverPid=this.id;img.dataset.coverCanvas='1';
   if(full)img.dataset.coverFull='1';
   img.dataset.retry='0';
   img.onerror=()=>{
    const n=Number(img.dataset.retry||0);
    if(n<2){img.dataset.retry=String(n+1);setTimeout(()=>{if(img.isConnected)img.src=this.coverUrl(!full)+'&r='+Date.now();},450*(n+1));}
   };
   img.src=this.coverUrl(!full);
  };
  bind(this.node('timeline-cover-img'),false);
  bind(this.node('cover-overlay-img'),true);
 }
 focusCover(){
  this.closeClip();this.player?.pause();this.focusedSentence=null;this.coverActive=true;
  if(this.shots[0])this.selected=this.shots[0].id;
  this.seek(0);this.updateCoverOverlay({position:0,playing:false});
  const sc=this.node('timeline-scroll');if(sc)sc.scrollLeft=0;
 }
 updateCoverOverlay(v){
  const pos=v?v.position:this.position,playing=v?Boolean(v.playing):this.previewPlaying;
  let visible=false,shiftPct=0;
  if(!this.clipPreview&&!this.stickerMode&&pos<COVER_TOTAL_MS&&(playing||this.coverActive)){
   visible=true;
   const u=pos<=COVER_HOLD_MS?0:Math.min(1,(pos-COVER_HOLD_MS)/COVER_SLIDE_MS);
   shiftPct=(u*u*(3-2*u))*100;
  }
  const show=visible&&shiftPct<99.5;
  this.coverShowing=show&&shiftPct<35;
  const ov=this.node('cover-overlay');
  if(ov){
   ov.hidden=!show;
   ov.style.opacity='1';
   ov.style.transform=show?`translate3d(0,${(-shiftPct).toFixed(2)}%,0)`:'translate3d(0,-100%,0)';
   ov.classList.toggle('is-playing',playing);
  }
  const btn=this.node('timeline-cover');if(btn){btn.classList.toggle('is-selected',show);btn.setAttribute('aria-pressed',String(show));}
  const cslot=this.node('cover-copy-slot');if(cslot)cslot.classList.toggle('is-selected',show);
  const cap=this.node('caption');if(cap)cap.hidden=!this.captionVisible||!!this.clipPreview||this.coverShowing;
  const title=this.node('shot-title');
  if(title&&this.shots.length){
   if(show&&!playing)title.textContent='成片 · 首帧封面';
   else{const s=this.current(),i=this.shots.indexOf(s);if(i>=0)title.textContent='成片 · 镜头 '+String(i+1).padStart(2,'0')+' / '+String(this.shots.length).padStart(2,'0');}
  }
 }
 createPlayer(){
  this.player?.dispose();this.lastDetail=null;
  const plan=VideoComposition.build({...this.project,shots:this.shots});this.captionCues=plan.captions;this.node('seek').max=String(plan.duration);
  const desired=this.shots.find(s=>s.id===this.selected);if(desired&&!(desired.start_ms<=this.position&&this.position<desired.end_ms))this.position=desired.start_ms;
  this.position=Math.min(Math.max(0,this.position),Math.max(0,plan.duration-1));
  this.player=new VideoComposition.Player({plan,host:this.node('video'),mediaUrl:media,onUpdate:v=>this.playback(v)});if(this.playbackSpeed&&this.playbackSpeed!==1)this.player.setSpeed(this.playbackSpeed);this.player.seek(this.position,{resume:false});
 }
 applySubtitleStyle(){const style=this.project.subtitle_style||{font:'yahei',size:72,color:'#FFFFFF'},font=this.subtitleFonts?.find(f=>f.id===style.font);Object.assign(this.node('caption').style,{fontFamily:font?.family||'"Microsoft YaHei",sans-serif',fontSize:(style.size/10.8)+'cqw',color:style.color});}
 subtitleStyle(){
  const current=this.project.subtitle_style||{font:'yahei',size:72,color:'#FFFFFF'},root=E('div',null,'sw-subtitle-settings'),font=E('select'),size=E('input'),color=E('input'),sample=E('div','讲公开课穿什么','sw-subtitle-sample'),notice=E('p');
  for(const f of this.subtitleFonts||[])font.append(new Option(f.name,f.id));font.value=current.font;font.setAttribute('aria-label','字幕字体');size.type='number';size.min='24';size.max='120';size.step='1';size.value=String(current.size);size.setAttribute('aria-label','字幕字号');color.type='color';color.value=current.color;color.setAttribute('aria-label','字幕颜色');
  for(const [name,input] of [['字体',font],['字号',size],['颜色',color]]){const label=E('label',name);label.append(input);root.append(label);}root.append(sample,E('p','样式按项目保存，用于预览字幕'),notice);
  const preview=()=>{const f=this.subtitleFonts.find(f=>f.id===font.value);Object.assign(sample.style,{fontFamily:f?.family,fontSize:(Number(size.value)/3)+'px',color:color.value});};font.onchange=size.oninput=color.oninput=preview;preview();let saving=false;
  UI.openDrawer('字幕样式',root,[{label:'取消',onclick:UI.closeDrawer},{label:'保存',primary:true,onclick:async()=>{if(saving)return;saving=true;try{const p=await UI.request(endpoint(this.id)+'/edit',{method:'POST',body:{op:'subtitle_style',revision:this.project.revision,style:{font:font.value,size:Number(size.value),color:color.value}}});this.project.subtitle_style=p.subtitle_style;this.applySubtitleStyle();UI.closeDrawer();this.say('字幕样式已保存');}catch(e){notice.textContent=e.message;}finally{saving=false;}}}]);
 }
 playback(v){
  this.position=v.position;this.previewPlaying=Boolean(v.playing);if(v.shot)this.selected=v.shot.slot.id;this.updatePlayhead(v.playing);if(this.clipPreview)return;
  if(v.playing)this.stopDecisionVideo();
  this.node('clock').textContent=mmss(v.position)+' / '+mmss(v.duration);this.node('clock').title=clock(v.position)+' / '+clock(v.duration);this.node('seek').value=String(Math.round(v.position));this.node('seek-value').textContent=clock(v.position);this.node('play').textContent=v.playing?'暂停':v.state==='ended'?'重新播放':'播放';
  this.drawMonitorPlaceholder(v);const states={loading:'正在读取素材并定位截取入点…',ready:'',playing:'',buffering:'素材缓冲中，播放位置暂停推进',gap:v.shot?.kind==='empty'?'此镜头尚未选择画面':'素材不可用，请替换或重新关联',ended:'预览结束',error:v.error};this.node('play-state').textContent=states[v.state]||'';
  const currentSentence=this.activeSentence();if(v.playing)this.focusedSentence=null;this.node('caption').textContent=(VideoComposition.captionAt(this.captionCues,v.position)?.text||'').replace(/\p{P}/gu,'').trim();
  if(this.lastDetail!==this.selected){if(this.inspectorMode==='library')this.inspectorMode='shot';this.lastDetail=this.selected;this.drawDetails();}
  this.updateCoverOverlay(v);
  this.highlight(currentSentence);if(this.inspectorMode==='paragraph')this.drawRecommendations();
 }
 seek(ms){this.closeClip();if(['trim','library'].includes(this.inspectorMode)){this.inspectorMode='shot';this.drawRecommendations(true);}this.position=ms;this.player?.seek(ms,{resume:false});this.updateCoverOverlay({position:ms,playing:false});this.updatePlayhead(true);}
 selectShot(s,keepSentence=false){this.coverActive=false;const focused=this.project.segments.find(x=>x.id===this.focusedSentence)||this.activeSentence();this.focusedSentence=keepSentence&&focused&&overlap(focused,s)?focused.id:null;this.inspectorMode=this.inspectorMode==='paragraph'?'paragraph':'shot';this.selected=s.id;const at=keepSentence&&focused&&overlap(focused,s)?Math.max(s.start_ms,focused.start_ms):s.start_ms;this.seek(at);this.drawRecommendations(true);}
 selectSentence(sentence){this.coverActive=false;this.focusedSentence=sentence.id;this.inspectorMode='paragraph';this.seek(sentence.start_ms);this.drawRecommendations(true);}
 step(direction){const i=this.shots.indexOf(this.current())+direction;if(this.shots[i])this.selectShot(this.shots[i]);}
 highlight(sentence){
  const shot=this.current();if(!shot)return;
  for(const b of this.node('sentences').children){const s=this.project.segments.find(s=>s.id===b.dataset.sentence),related=!!s&&overlap(s,shot),active=!!s&&s.id===sentence?.id;b.classList.toggle('is-related',related);b.classList.toggle('is-current',active);b.setAttribute('aria-pressed',String(active));}
  if(sentence?.id!==this.lastHighlightedSentence){this.lastHighlightedSentence=sentence?.id;const b=[...this.node('sentences').children].find(x=>x.dataset.sentence===sentence?.id);if(b){const r=b.getBoundingClientRect(),p=this.node('sentences').getBoundingClientRect();if(r.top<p.top||r.bottom>p.bottom)b.scrollIntoView({block:'nearest'});}}
  for(const b of this.node('copy-track').children){const s=this.project.segments.find(s=>s.id===b.dataset.sentence);b.classList.toggle('is-related',overlap(s,shot));b.classList.toggle('is-current',s.id===sentence?.id);}
  for(const b of this.node('shot-track').querySelectorAll('[data-shot]')){const s=this.shots.find(s=>s.id===b.dataset.shot);b.classList.toggle('is-selected',s.id===shot.id);b.classList.toggle('is-related',!!sentence&&overlap(s,sentence));b.setAttribute('aria-pressed',String(s.id===shot.id));}this.highlightDecision();
 }
 drawDetails(){
  const s=this.current();if(!s)return;const i=this.shots.indexOf(s),covered=this.project.segments.filter(x=>overlap(x,s)),indices=covered.map(x=>this.project.segments.indexOf(x)+1),saved=this.view==='saved'&&!this.starting&&!['queued','running'].includes(this.job?.status),locked=!!s.locked;
  this.node('shot-title').textContent='成片 · 镜头 '+String(i+1).padStart(2,'0')+' / '+String(this.shots.length).padStart(2,'0');this.node('monitor-context').replaceChildren(E('strong',clock(s.start_ms)+' – '+clock(s.end_ms)),E('span',seconds(s.duration_ms)+' 秒'+(locked?' · 已锁定':'')));this.node('current-context').replaceChildren(E('strong',clock(s.start_ms)+' – '+clock(s.end_ms)+' · '+seconds(s.duration_ms)+'s'),E('p',covered.map(x=>x.text).join(' / '),'sw-current-copy'));this.node('monitor-mode').textContent=this.view==='draft'?'AI 拟采用':'已保存成片';this.node('coverage').textContent='覆盖第 '+indices.join('、')+' 段';this.node('locked').textContent=locked?'已锁定':'';this.node('source-name').textContent=s.selection?.asset.name||'未选择画面';this.node('range').textContent=clock(s.start_ms)+' – '+clock(s.end_ms);this.node('duration').textContent=seconds(s.duration_ms)+' 秒';this.node('source-range').textContent=s.selection?clock(s.selection.source_start_ms)+' – '+clock(s.selection.source_end_ms):'—';
  this.node('covered').replaceChildren(...covered.map(x=>E('p',x.text)));this.node('lock').textContent=locked?'解锁镜头':'锁定镜头';
  this.node('lock').disabled=this.busy||!saved||!s.selection;this.node('split').disabled=this.busy||!saved||locked||s.duration_ms<2;this.node('undo').disabled=this.busy||!saved||!this.project.undo_split_id;
  for(const name of ['split','lock','undo'])this.node('timeline-'+name).disabled=this.node(name).disabled;this.node('timeline-lock').textContent=locked?'解锁':'锁定';
  this.node('trim').disabled=this.busy||!saved||locked||!s.selection;this.node('library').disabled=this.busy||!saved||locked;this.node('clear').disabled=this.busy||!saved||locked||!s.selection;
  this.node('edit-hint').textContent='';this.node('dock-title').textContent='镜头 '+String(i+1).padStart(2,'0')+' · '+seconds(s.duration_ms)+'s'+(locked?' · 已锁定':'');this.node('dock-replace').disabled=this.busy||this.starting||locked||['queued','running'].includes(this.job?.status);this.node('dock-trim').disabled=this.node('trim').disabled;this.node('dock-tools').disabled=this.busy||!saved;
  this.node('previous').disabled=i===0;this.node('next').disabled=i===this.shots.length-1;
  this.node('relation').textContent='';
  this.drawRecommendations();
 }

 highlightDecision(){const shot=this.current();if(!shot)return;for(const b of this.root.querySelectorAll('[data-focus-shot]')){const active=b.dataset.focusShot===shot.id;b.classList.toggle('is-current',active);b.setAttribute('aria-pressed',String(active));const tag=b.querySelector('.sw-decision-tag');if(tag){const label=active?'当前镜头 · '+b.dataset.status:b.dataset.status;if(tag.textContent!==label)tag.textContent=label;}}for(const c of this.root.querySelectorAll('[data-preview-clip]')){const active=this.previewClipId!==null&&c.dataset.previewClip===this.previewClipId;c.classList.toggle('is-previewing',active);const tag=c.querySelector('.sw-preview-tag');if(tag)tag.hidden=!active;}}
 drawMonitorPlaceholder(v){const box=this.node('monitor-placeholder');if(this.clipPreview)return;const key=[v.shot?.slot?.id,v.state,v.error].join('|');if(box.dataset.key===key)return;box.dataset.key=key;box.hidden=!['loading','gap','error','ended'].includes(v.state);box.replaceChildren();if(box.hidden)return;const asset=v.shot?.asset,cover=asset?.metadata?.cover;const note=E('div',null,'sw-monitor-placeholder-note');note.append(E('strong',v.state==='loading'?'正在加载实际截取画面':v.state==='ended'?'预览结束':v.state==='gap'?(v.shot?.kind==='empty'?'当前镜头尚未选片':'当前素材异常'):'视频无法播放'),E('p',v.state==='error'?v.error||'素材不可用':''));if(v.state==='error')note.append(button('重试加载',()=>this.seek(Math.min(this.position,this.project.duration_ms-1))));box.append(note);}
 recommendationGroup(){
  const groups=this.view==='draft'?this.job?.result?.recommendations||[]:this.project.recommendations||[];
  const sentence=this.project.segments.find(s=>s.id===this.focusedSentence)||this.project.segments.find(s=>s.start_ms<=this.position&&this.position<s.end_ms)||this.project.segments[0];
  return groups.find(g=>g.segment_ids.includes(sentence?.id));
 }
 stopDecisionVideo(release=false){
  const d=this.decision;if(!d?.video)return;d.video.pause();if(release){d.video.removeAttribute('src');d.video.load();d.video=null;}
 }
 drawRecommendations(force=false){
  if(!this.editorDialog?.open)return;
  const paragraph=this.inspectorMode==='paragraph';this.node('recommendations').hidden=!paragraph;this.node('shot-details').hidden=this.inspectorMode!=='shot';this.node('library-panel').hidden=this.inspectorMode!=='library';this.node('trim-panel').hidden=this.inspectorMode!=='trim';
  if(paragraph){VideoShotReplacement.render(this);return;}
  this.stopDecisionVideo(true);this.replacementState=null;
 }
 // 废案：镜头入口执行整阶段重组，保留原实现供查阅。
 drawRecommendationsArchived(force=false){
  if(!this.editorDialog?.open)return;
  const paragraph=this.inspectorMode==='paragraph',root=this.node('recommendations'),library=this.inspectorMode==='library',trim=this.inspectorMode==='trim';root.hidden=!paragraph;this.node('shot-details').hidden=this.inspectorMode!=='shot';this.node('library-panel').hidden=!library;this.node('trim-panel').hidden=!trim;
  [...this.node('inspector-tabs').children].forEach((b,i)=>{b.setAttribute('aria-pressed',String(i===(paragraph?0:library?2:1)));if(i===2)b.disabled=this.busy||this.starting||this.view!=='saved'||!!this.current()?.locked||['queued','running'].includes(this.job?.status);});
  if(!paragraph){this.stopDecisionVideo(true);this.lastRecKey=null;return;}
  const group=this.recommendationGroup(),shot=this.current(),sentence=this.project.segments.find(s=>s.id===this.focusedSentence)||this.activeSentence();if(!shot)return;
  const working=this.busy||this.starting||['queued','running'].includes(this.job?.status);
  const scope=JSON.stringify([group?.unit_id||sentence?.id,shot.id,this.view,this.project.revision,this.job?.result?.draft_revision,this.choices]);
  const key=JSON.stringify([scope,working]);if(!force&&key===this.lastRecKey)return;this.lastRecKey=key;
  const previous=this.decision,groupScope=JSON.stringify([group?.unit_id||sentence?.id,this.view,this.project.revision,this.job?.result?.draft_revision]);this.stopDecisionVideo(true);const d={scope,groupScope,group,shot,selected:previous?.scope===scope?[...previous.selected]:[],multi:previous?.scope===scope&&previous.multi||false,showUsed:previous?.scope===scope&&previous.showUsed||false,active:previous?.scope===scope?previous.active:null,video:null,serial:++this.decisionSerial};this.decision=d;
  root.replaceChildren();root.classList.add('sw-choice-workspace');
  const context=E('div',null,'sw-choice-context'),title=E('div',null,'sw-choice-title');if(group?.phase_label)title.append(E('h2',group.phase_label));title.append(E('strong',seconds(shot.duration_ms)+'s'));context.append(title);
  const range=group||sentence||shot;const covered=this.project.segments.filter(x=>overlap(x,range));context.append(E('p',covered.map(x=>x.text).join(' '),'sw-choice-script'));this.node('dialog-script').replaceChildren(context);
  const pool=E('section',null,'sw-choice-pool'),poolHeader=E('div',null,'sw-choice-poolhead');const poolTitle=E('h2','其他可选画面'),poolTabs=E('div',null,'sw-choice-pooltabs'),otherTab=button('其他画面',()=>{d.showUsed=false;page=0;refresh();}),usedTab=button('已安排画面',()=>{d.showUsed=true;page=0;refresh();}),multiToggle=button('选择多个画面',()=>{d.multi=!d.multi;if(!d.multi)d.selected=[];refresh();});poolTabs.append(otherTab,usedTab,multiToggle);poolHeader.append(poolTitle,poolTabs);const strip=E('div',null,'sw-choice-strip');pool.append(poolHeader,strip);
  const audition=E('section',null,'sw-choice-audition'),auditionHeader=E('div',null,'sw-choice-audition-head'),auditionTitle=E('h2','备选预览'),auditionTime=E('strong');auditionHeader.append(auditionTitle,auditionTime);const previewHost=E('div',null,'sw-choice-video'),previewControls=E('div',null,'sw-choice-controls');previewHost.append(E('div','点击画面试看','sw-choice-empty'));audition.append(auditionHeader,previewHost,previewControls);
  const body=E('div',null,'sw-choice-body');body.append(pool,audition);root.append(body);
  const tray=E('div',null,'sw-choice-tray'),trayItems=E('div',null,'sw-choice-tray-items'),trayLabel=E('strong','已选画面'),clear=button('清空',()=>{d.selected=[];refresh();}),submit=button(this.view==='draft'?'更新AI方案':'预览新安排',()=>{if(d.selected.length&&this.decision===d&&!working)this.composeParagraph(group,[...d.selected]);},'sw-primary');tray.append(trayLabel,trayItems,clear,submit);root.append(tray);
  const usedIn=c=>{const spans=this.shots.filter(s=>overlap(s,range)&&s.selection?.asset_id===c.asset_id).map(s=>[Math.max(c.source_start_ms,VideoComposition.sourceAt(s,Math.max(range.start_ms,s.start_ms))),Math.min(c.source_end_ms,VideoComposition.sourceAt(s,Math.min(s.end_ms,range.end_ms)))]).filter(([a,b])=>b>a).sort((a,b)=>a[0]-b[0]);let n=0,end=-Infinity;for(const [a,b] of spans){n+=Math.max(0,b-Math.max(a,end));end=Math.max(end,b);}return n;};
  const candidates=(group?.candidates||[]).map((c,i)=>({...c,key:'rec:'+c.clip_id,groupCandidate:true,label:'推荐 '+(c.rank||i+1),used:usedIn(c)}));
  // Keep verified shot alternatives accessible alongside the wider recommendation pool, without conflating their contracts.
  (shot.options||[]).forEach((o,index)=>{if(shot.selection&&o.asset_id===shot.selection.asset_id&&o.source_start_ms===shot.selection.source_start_ms&&o.source_end_ms===shot.selection.source_end_ms)return;const same=candidates.find(c=>c.asset_id===o.asset_id&&c.source_start_ms===o.source_start_ms&&c.source_end_ms===o.source_end_ms);if(same){same.optionIndex=index;return;}candidates.push({...o,key:'option:'+index,optionIndex:index,label:'备选 '+(index+1),used:0});});
  for(const c of candidates)c.fullyUsed=c.used>=c.source_end_ms-c.source_start_ms;
  let page=0;const pageSize=6,pager=E('div',null,'sw-choice-pages'),prevPage=button('上一页',()=>{page--;refresh();}),nextPage=button('下一页',()=>{page++;refresh();}),pageLabel=E('strong');pager.append(prevPage,pageLabel,nextPage);pool.append(pager);
  d.selected=d.selected.filter(id=>candidates.some(c=>c.groupCandidate&&c.clip_id===id));
  const cards=new Map();
  const refresh=()=>{otherTab.textContent='其他画面 '+candidates.filter(c=>!c.fullyUsed).length;usedTab.textContent='已完整使用 '+candidates.filter(c=>c.fullyUsed).length;otherTab.setAttribute('aria-pressed',String(!d.showUsed));usedTab.setAttribute('aria-pressed',String(d.showUsed));multiToggle.setAttribute('aria-pressed',String(d.multi));multiToggle.textContent=d.multi?'退出多选':'选择多个画面';multiToggle.disabled=working||!group;poolTitle.textContent=d.showUsed?'已用完区间':'其他可选画面';tray.hidden=!d.multi;const visible=candidates.filter(c=>c.fullyUsed===d.showUsed);page=Math.max(0,Math.min(page,Math.ceil(visible.length/pageSize)-1));pageLabel.textContent=(page+1)+' / '+Math.max(1,Math.ceil(visible.length/pageSize));prevPage.disabled=page===0;nextPage.disabled=(page+1)*pageSize>=visible.length;for(const c of candidates){const entry=cards.get(c.key);if(!entry)continue;entry.card.hidden=!visible.slice(page*pageSize,(page+1)*pageSize).includes(c);if(entry.pick)entry.pick.hidden=!d.multi;const n=c.groupCandidate?d.selected.indexOf(c.clip_id):-1;entry.card.classList.toggle('is-picked',n>=0);entry.card.classList.toggle('is-auditioning',d.active===c.key);entry.pick?.setAttribute('aria-pressed',String(n>=0));if(entry.pick)entry.pick.textContent=n>=0?'✓ 已选 '+(n+1):'加入所选';entry.visual.setAttribute('aria-pressed',String(d.active===c.key));}trayItems.replaceChildren();if(!d.selected.length)trayItems.append(E('span','未选择','sw-choice-none'));d.selected.forEach((id,i)=>{const c=candidates.find(x=>x.clip_id===id&&x.groupCandidate),chip=button((i+1)+' · '+c.label+' ×',()=>{d.selected=d.selected.filter(x=>x!==id);refresh();},'sw-choice-chip');trayItems.append(chip);});clear.disabled=working||!d.selected.length;submit.disabled=working||!group||!d.selected.length;submit.textContent=(this.view==='draft'?'更新AI方案':'预览新安排')+(d.selected.length?'（'+d.selected.length+'）':'');};
  const auditionClip=async (c,autoplay=true)=>{
   if(this.decision!==d)return;this.player?.pause();this.originalPanel.querySelector('video')?.pause();this.stopDecisionVideo(true);d.active=c.key;const token=++this.decisionSerial;refresh();previewHost.replaceChildren(E('div','加载画面…','sw-choice-empty'));previewControls.replaceChildren();auditionTitle.textContent='试看 · '+c.label;auditionTime.textContent=seconds(c.source_end_ms-c.source_start_ms)+'s';
   let asset;try{asset=await this.getAsset(c.asset_id);}catch(e){if(this.decision===d&&token===this.decisionSerial)previewHost.replaceChildren(E('div','素材无法读取','sw-choice-empty'));return;}
   if(this.decision!==d||token!==this.decisionSerial)return;
   if(asset.status!=='ready'||c.fingerprint&&asset.fingerprint!==c.fingerprint){previewHost.replaceChildren(E('div','素材已失效','sw-choice-empty'));return;}
   const lo=c.source_start_ms,hi=c.source_end_ms,total=asset.metadata.duration_ms,video=E('video');video.muted=true;video.playsInline=true;video.preload='auto';video.controls=false;d.video=video;let start=lo,end=hi,ready=false,mode='full';const spans=this.freeRanges(c.asset_id,lo,hi,shot.id).map(([a,b])=>[Math.max(0,a),Math.min(total,b)]).filter(([a,b])=>b-a>=shot.duration_ms);let cropSpan=spans[0],cropStart=cropSpan?.[0]??lo;
   const play=button('播放',()=>{if(!ready)return;if(video.paused){if(video.currentTime<start/1000||video.currentTime>=end/1000)video.currentTime=start/1000;video.play().catch(e=>this.say(e.message,true));}else video.pause();});const seek=E('input');seek.type='range';seek.step='1';seek.setAttribute('aria-label','候选播放位置');const time=E('strong');const playback=E('div',null,'sw-choice-playback');playback.append(play,seek,time);previewHost.replaceChildren(video);previewControls.append(playback);
   const setRange=(a,b)=>{start=a;end=b;seek.min=a;seek.max=b;seek.value=a;time.textContent='0.0 / '+seconds(b-a)+'s';if(ready){video.pause();video.currentTime=a/1000;}};
   setRange(lo,hi);seek.oninput=()=>{if(ready){video.pause();video.currentTime=Number(seek.value)/1000;}};video.onloadedmetadata=()=>{ready=Number.isFinite(video.duration)&&hi<=video.duration*1000+120;if(!ready){previewHost.replaceChildren(E('div','素材时长异常','sw-choice-empty'));return;}video.currentTime=start/1000;update();if(autoplay&&!this.player?.playing&&this.decision===d)video.play().catch(()=>{});};video.ontimeupdate=()=>{if(video.currentTime>=end/1000){video.pause();video.currentTime=start/1000;}seek.value=Math.max(start,Math.min(end,video.currentTime*1000));time.textContent=seconds(Math.max(0,video.currentTime*1000-start))+' / '+seconds(end-start)+'s';};video.onplay=()=>{play.textContent='暂停';};video.onpause=()=>{play.textContent='播放';};video.onerror=()=>{ready=false;previewHost.replaceChildren(E('div','素材无法播放','sw-choice-empty'));update();};video.src=media(asset.metadata.preview||asset.path);
   const actionRow=E('div',null,'sw-choice-actionrow');previewControls.append(actionRow);let apply=null,modeButton=null;
   const allowed=!working&&!shot.locked;
   if(c.optionIndex!==undefined){apply=button('换成这段',()=>{if(ready&&this.current()?.id===shot.id)this.choose(c.optionIndex);},'sw-primary');actionRow.append(apply);}
   else if(this.view==='saved'&&spans.length&&allowed){
    const crop=E('div',null,'sw-choice-crop');crop.hidden=true;const band=E('div',null,'sw-choice-cropband'),fill=E('i');for(const [a,b] of spans){const f=E('span');f.style.left=100*(a-lo)/(hi-lo)+'%';f.style.width=100*(b-a)/(hi-lo)+'%';band.append(f);}band.append(fill);const slider=E('input');slider.type='range';slider.step='1';slider.setAttribute('aria-label','移动截取区间');const output=E('strong');const ranges=E('select');ranges.setAttribute('aria-label','可用源区间');spans.forEach(([a,b],i)=>{const o=E('option',clock(a)+' – '+clock(b));o.value=i;ranges.append(o);});ranges.hidden=spans.length===1;const adjust=(a)=>{cropStart=a;fill.style.left=100*(a-lo)/(hi-lo)+'%';fill.style.width=100*shot.duration_ms/(hi-lo)+'%';output.textContent=clock(a)+' – '+clock(a+shot.duration_ms);setRange(a,a+shot.duration_ms);};const limits=()=>{slider.min=cropSpan[0];slider.max=cropSpan[1]-shot.duration_ms;slider.value=cropStart;};ranges.onchange=()=>{cropSpan=spans[Number(ranges.value)];cropStart=cropSpan[0];limits();adjust(cropStart);};slider.oninput=()=>adjust(Number(slider.value));crop.append(ranges,band,slider,output);previewControls.insertBefore(crop,actionRow);modeButton=button('选择使用区间',()=>{mode=mode==='full'?'crop':'full';crop.hidden=mode!=='crop';modeButton.textContent=mode==='crop'?'看完整片段':'选择使用区间';if(mode==='crop'){limits();adjust(cropStart);}else setRange(lo,hi);update();});apply=button('替换当前镜头',async()=>{if(!ready||mode!=='crop'||this.current()?.id!==shot.id)return;apply.disabled=true;await this.edit('shot_select',{asset_id:asset.id,source_start_ms:cropStart,source_end_ms:cropStart+shot.duration_ms});},'sw-primary');actionRow.append(modeButton,apply);mode='crop';crop.hidden=false;modeButton.textContent='看完整片段';limits();adjust(cropStart);
   }else if(shot.locked){actionRow.append(E('strong','当前镜头已锁定','sw-choice-limit'));}if(c.groupCandidate&&!working){const rearrange=button(this.view==='draft'?'用这段调整AI方案':'预览替换效果',()=>{if(!ready||this.decision!==d)return;this.composeParagraph(group,[c.clip_id]);},'sw-choice-rearrange');previewControls.append(rearrange);}
   const update=()=>{play.disabled=!ready;if(apply){apply.hidden=c.optionIndex===undefined&&mode!=='crop';apply.disabled=!ready||!allowed;}if(modeButton)modeButton.disabled=!ready;};update();
  };
  for(const c of candidates){const card=E('article',null,'sw-choice-card'),visual=button('',()=>auditionClip(c),'sw-choice-picture'),image=coverImage();visual.setAttribute('aria-label','预览 '+c.label);visual.append(image);const marker=E('span',c.used>0?'已用 '+seconds(c.used)+'s':'','sw-choice-used');if(marker.textContent)visual.append(marker);const foot=E('div',null,'sw-choice-cardfoot'),label=E('strong',c.label),length=E('strong',seconds(c.source_end_ms-c.source_start_ms)+'s');foot.append(label,length);const available=Math.max(0,...this.freeRanges(c.asset_id,c.source_start_ms,c.source_end_ms,shot.id).map(([a,b])=>b-a));const fit=E('div',null,'sw-choice-fit'),bar=E('i');fit.setAttribute('aria-label','可用 '+seconds(available)+' 秒，当前镜头 '+seconds(shot.duration_ms)+' 秒');bar.style.width=Math.min(100,100*available/shot.duration_ms)+'%';fit.append(bar);fit.classList.toggle('is-short',available<shot.duration_ms);const act=button('试看',()=>auditionClip(c),'sw-choice-open');const match=E('span',c.optionIndex!==undefined||(this.view==='saved'&&available>=shot.duration_ms)?'可替换':available<shot.duration_ms?'可重组 · '+seconds(available)+'s 可用':'可重新安排','sw-choice-fit-label');match.classList.toggle('is-short',c.optionIndex===undefined&&available<shot.duration_ms);card.append(visual,foot,fit,match,act);let pick=null;if(c.groupCandidate){pick=button('＋',()=>{if(working)return;const i=d.selected.indexOf(c.clip_id);if(i<0)d.selected.push(c.clip_id);else d.selected.splice(i,1);refresh();},'sw-choice-pick');pick.disabled=working;pick.setAttribute('aria-label','将'+c.label+'加入或移出组合');visual.after(pick);}cards.set(c.key,{card,visual,pick});strip.append(card);this.getAsset(c.asset_id).then(a=>{if(card.isConnected)this.frameImage(image,a,c.source_start_ms,c.source_end_ms);}).catch(()=>{image.alt='素材不可用';});}
  if(!candidates.length)strip.append(E('div','暂无推荐画面','sw-choice-empty'));
  if(!candidates.some(c=>!c.fullyUsed)&&candidates.some(c=>c.fullyUsed))d.showUsed=true;
  refresh();
  // Restore only the active selection on the same scope; never auto-apply anything.
  if(!working){const c=candidates.find(x=>x.key===d.active)||candidates.find(x=>x.fullyUsed===d.showUsed);if(c){d.active=null;auditionClip(c,false);}}
 }
 drawDecisionSequence(root,group){const current=this.shots.filter(s=>overlap(s,group));const head=E('div',null,'sw-decision-heading');head.append(E('h2',this.view==='draft'?'拟采用 · '+current.length+' 镜头':'已使用 · '+current.length+' 镜头'));root.append(head);const sequence=E('div',null,'sw-decision-sequence');for(const s of current){const ready=this.shotReady(s),index=this.shots.indexOf(s)+1,card=button('',()=>this.selectShot(s,true),'sw-decision-shot');card.dataset.focusShot=s.id;card.dataset.status=!ready?'待处理':s.locked?'已锁定':this.view==='draft'?'拟采用':'已使用';card.classList.toggle('is-issue',!ready);const visual=E('div',null,'sw-decision-visual'),image=coverImage();if(ready&&s.selection)visual.append(image);else visual.append(E('span','未选片 / 素材异常'));const body=E('div',null,'sw-decision-body'),tag=E('span',card.dataset.status,'sw-decision-tag');body.append(tag,E('strong','镜头 '+String(index).padStart(2,'0')),E('span',s.selection?.asset.name||'未选择画面'),E('span',seconds(s.duration_ms)+'s'));if(s.selection){const sel=s.selection;body.append(this.rangeBar(sel.source_start_ms,sel.source_end_ms,sel.asset.metadata.duration_ms));this.frameImage(image,sel.asset,sel.source_start_ms,sel.source_end_ms);}card.append(visual,body);sequence.append(card);}root.append(sequence);this.highlightDecision();return current;}
 closeClip(){this.stopDecisionVideo();for(const v of this.root.querySelectorAll('.sw-rec-card video')){v.pause();v.previousElementSibling.hidden=false;v.removeAttribute('src');v.load();v.remove();}this.previewToken++;this.previewClipId=null;this.highlightDecision();if(!this.clipPreview)return;const {video}=this.clipPreview;this.clipPreview=null;this.root.classList.remove('sw-clip-previewing');video.pause();video.removeAttribute('src');video.load();this.node('clip-host').replaceChildren();this.node('clip-host').hidden=true;this.node('video').hidden=false;this.node('caption').hidden=!this.captionVisible;this.node('return-preview').hidden=true;this.node('monitor-mode').textContent=this.view==='draft'?'AI 拟采用':'已保存成片';this.node('monitor-placeholder').dataset.key='';this.drawMonitorPlaceholder(this.player?.snapshot()||{state:'idle'});this.node('play').textContent='播放';this.node('clock').textContent=mmss(this.position)+' / '+mmss(this.project.duration_ms);this.node('play-state').textContent='';const s=this.current();if(s)this.node('monitor-context').replaceChildren(E('strong',clock(s.start_ms)+' – '+clock(s.end_ms)),E('span',seconds(s.duration_ms)+' 秒'+(s.locked?' · 已锁定':'')));}
 openClip(asset,startMs,endMs,label){this.closeClip();this.player?.pause();const video=E('video');video.muted=true;video.playsInline=true;video.preload='auto';const clip={video,start:startMs/1000,end:endMs/1000,ready:false};this.node('monitor-placeholder').hidden=true;this.node('monitor-placeholder').dataset.key='';if(asset.metadata.cover)video.poster=media(asset.metadata.cover);this.clipPreview=clip;this.node('clip-host').replaceChildren(video);this.node('clip-host').hidden=false;this.node('video').hidden=true;this.node('caption').hidden=true;this.node('return-preview').hidden=false;this.node('monitor-mode').textContent=label+' · 未修改编排';this.node('monitor-mode').title=asset.name;this.node('monitor-context').replaceChildren(E('strong',asset.name),E('span',seconds(endMs-startMs)+' 秒'));this.root.classList.add('sw-clip-previewing');this.node('play-state').textContent='读取素材中…';const refresh=()=>{if(this.clipPreview!==clip)return;this.node('clock').textContent=clock(Math.max(0,(video.currentTime-clip.start)*1000))+' / '+clock((clip.end-clip.start)*1000);this.node('play').textContent=video.paused?'播放':'暂停';};clip.refresh=refresh;video.onloadedmetadata=()=>{if(this.clipPreview!==clip)return;clip.ready=Number.isFinite(video.duration)&&clip.end<=video.duration+.12;video.currentTime=clip.start;this.node('play-state').textContent=clip.ready?'源区间 '+clock(clip.start*1000)+' – '+clock(clip.end*1000):'素材实际时长不足';refresh();};video.ontimeupdate=()=>{if(this.clipPreview!==clip)return;if(video.currentTime>=clip.end){video.pause();video.currentTime=clip.start;}refresh();};video.onplay=()=>{if(video.currentTime<clip.start||video.currentTime>=clip.end)video.currentTime=clip.start;refresh();};video.onpause=refresh;video.onerror=()=>{clip.ready=false;if(this.clipPreview===clip){this.node('play-state').textContent='素材无法播放，请检查文件';const box=this.node('monitor-placeholder'),note=E('div',null,'sw-monitor-placeholder-note');note.append(E('strong','候选素材无法播放'),E('p','请选择其他候选，或返回当前镜头。'));box.replaceChildren(note);box.hidden=false;}};video.src=media(asset.metadata.preview||asset.path);refresh();return clip;}
 async previewRecommendation(c){this.closeClip();this.player?.pause();const token=++this.previewToken;try{const asset=await this.getAsset(c.asset_id);if(token!==this.previewToken)return;this.openClip(asset,c.source_start_ms,c.source_end_ms,'候选预览');this.previewClipId=c.clip_id||null;this.highlightDecision();}catch(e){this.say('候选无法预览：'+e.message,true);}}
 async composeParagraph(group,ids){
  if(this.busy||this.starting||['queued','running'].includes(this.job?.status))return;this.closeClip();this.originalPanel?.querySelector('video')?.pause();this.player?.pause();this.busy=true;this.drawRecommendations(true);
  try{if(this.view==='draft'){
    this.job=await UI.request(endpoint(this.id)+'/visual-plans/'+this.job.id+'/compose',{method:'POST',body:{unit_id:group.unit_id,candidate_ids:ids,draft_revision:this.job.result.draft_revision}});this.choices={};this.busy=false;this.recOrder[this.view+'|'+group.unit_id]=ids;this.closeEditor(true);await this.show('draft');
   }else{
    const request={op:'shot_recommendation',revision:this.project.revision,unit_id:group.unit_id,candidate_ids:ids};
    const result=await UI.request(endpoint(this.id)+'/edit-preview',{method:'POST',body:request});
    await this.compareEdit(result,{...request,preview_token:result.preview_token},group.start_ms,'重组预览');
   }
   if(this.view==='draft')this.say('草案已更新');
  }catch(e){this.say('组合更新失败：'+e.message,true);}finally{this.busy=false;this.lastRecKey=null;this.drawRecommendations(true);this.drawTask();}
 }
 drawTimeline(){
  this.node('timeline-inner').style.width=(this.zoom*100)+'%';const total=this.project.duration_ms;this.node('ruler').replaceChildren();const step=Math.max(1000,Math.ceil(total/(12000*this.zoom))*1000);for(let t=0;t<=total;t+=step){const tick=E('span',clock(t));tick.style.left=t/total*100+'%';if(t/total>.95)tick.style.transform='translateX(-100%)';this.node('ruler').append(tick);}
  this.node('copy-track').replaceChildren(...this.project.segments.map((s,i)=>{const b=button('',()=>this.selectSentence(s));b.append(E('strong',String(i+1).padStart(2,'0')),E('span',s.text));b.dataset.sentence=s.id;b.title=s.text;b.style.left=s.start_ms/total*100+'%';b.style.width=(s.end_ms-s.start_ms)/total*100+'%';return b;}));
  this.node('shot-track').replaceChildren(...this.shots.map((s,i)=>{const b=button('',()=>this.selectShot(s));const ready=this.shotReady(s),cover=s.selection?.asset?.metadata?.cover;if(ready&&s.selection){const film=E('div',null,'sw-track-film'),sel=s.selection,n=Math.max(1,Math.min(4,Math.floor(this.node('shot-track').clientWidth*s.duration_ms/total/65)));for(let j=0;j<n;j++){const img=coverImage(),a=sel.source_start_ms+(sel.source_end_ms-sel.source_start_ms)*j/n,z=sel.source_start_ms+(sel.source_end_ms-sel.source_start_ms)*(j+1)/n;film.append(img);this.frameImage(img,sel.asset,a,z);}b.append(film);}const info=E('div',null,'sw-track-info');info.append(E('strong',String(i+1).padStart(2,'0')+' · '+seconds(s.duration_ms)+'s'+(s.locked?' · 锁定':'')+(!ready?' · 未选':'')));b.append(info);b.dataset.shot=s.id;b.title=(s.selection?.asset.name||'未选画面')+' · '+clock(s.start_ms)+' – '+clock(s.end_ms);b.style.left=s.start_ms/total*100+'%';b.style.width=s.duration_ms/total*100+'%';if(!ready)b.classList.add('is-empty');return b;}));this.drawCutHandles();this.updatePlayhead();
 }
 freeRanges(asset,start,end,exclude){let spans=[[start,end]];for(const shot of this.shots){const sel=shot.selection;if(shot.id===exclude||!sel||sel.asset_id!==asset)continue;spans=spans.flatMap(([a,b])=>[[a,Math.min(b,sel.source_start_ms)],[Math.max(a,sel.source_end_ms),b]].filter(([x,y])=>x<y));}return spans;}
 rangeBar(start,end,total){const bar=E('div',null,'sw-source-band'),fill=E('i');total=Math.max(total||0,end,1);fill.style.left=100*start/total+'%';fill.style.width=100*(end-start)/total+'%';bar.title=clock(start)+' – '+clock(end)+' / '+clock(total);bar.append(fill);return bar;}
 frameImage(img,asset,start,end){
  // Seek the real clip midpoint. Limit concurrent decoders and cache by source + time.
  this.frameCache??=new Map();this.frameQueue??=[];this.frameActive??=0;
  const time=Math.round((start+end)/2),key=JSON.stringify([asset.id,asset.fingerprint,asset.metadata.preview||asset.path,time]);img.alt='截取画面';
  let task=this.frameCache.get(key);if(!task){task=new Promise(resolve=>{this.frameQueue.push({asset,time,resolve});});this.frameCache.set(key,task);if(this.frameCache.size>350)this.frameCache.delete(this.frameCache.keys().next().value);}
  const drain=()=>{while(this.frameActive<3&&this.frameQueue.length){const {asset,time,resolve}=this.frameQueue.shift();this.frameActive++;const v=E('video');v.muted=true;v.preload='auto';let done=false;const finish=value=>{if(done)return;done=true;clearTimeout(timer);v.removeAttribute('src');v.load();this.frameActive--;resolve(value);drain();};const timer=setTimeout(()=>finish(null),7000);v.onerror=()=>finish(null);v.onloadedmetadata=()=>{if(!Number.isFinite(v.duration)||time/1000>=v.duration){finish(null);return;}v.currentTime=time/1000;};v.onseeked=()=>{try{const c=E('canvas');c.height=256;c.width=Math.max(1,Math.round(256*v.videoWidth/v.videoHeight));c.getContext('2d').drawImage(v,0,0,c.width,c.height);finish(c.toDataURL('image/jpeg',.77));}catch(e){finish(null);}};v.src=media(asset.metadata.preview||asset.path);}};drain();task.then(src=>{if(img.isConnected){if(src)img.src=src;else img.alt='截取帧不可用';}});
 }
 async previewCandidateInline(c,card,img){
  const token=++this.previewToken;const existing=card.querySelector('video');for(const v of this.root.querySelectorAll('.sw-rec-card video')){v.pause();v.previousElementSibling.hidden=false;v.remove();}for(const b of this.root.querySelectorAll('.sw-rec-card.is-previewing'))b.classList.remove('is-previewing');this.previewClipId=null;if(existing)return;
  this.player?.pause();try{const a=await this.getAsset(c.asset_id);if(!card.isConnected||token!==this.previewToken)return;const v=E('video');v.muted=true;v.playsInline=true;v.controls=true;v.preload='auto';const start=c.source_start_ms/1000,end=c.source_end_ms/1000;v.onloadedmetadata=()=>{v.currentTime=start;v.play().catch(()=>{});};v.ontimeupdate=()=>{if(v.currentTime>=end){v.pause();v.currentTime=start;}};v.onerror=()=>{v.remove();img.hidden=false;this.say('候选无法播放',true);};img.hidden=true;img.after(v);this.previewClipId=c.clip_id;card.classList.add('is-previewing');v.src=media(a.metadata.preview||a.path);}catch(e){this.say(e.message,true);}
 }
 cutBounds(left,right){
  if(!this.shotReady(left)||!this.shotReady(right)||left.locked||right.locked)return null;
  const a=left.selection,b=right.selection,cut=left.end_ms,ar=VideoComposition.selectionRate(a,left.duration_ms),br=VideoComposition.selectionRate(b,right.duration_ms);
  let lo=Math.max(left.start_ms+Math.min(34,left.duration_ms),cut-b.source_start_ms/br),hi=Math.min(right.end_ms-Math.min(34,right.duration_ms),cut+(a.asset.metadata.duration_ms-a.source_end_ms)/ar);
  for(const s of this.shots){if(s.id===left.id||s.id===right.id||!s.selection)continue;const x=s.selection;if(x.asset_id===a.asset_id){if(x.source_start_ms>=a.source_end_ms)hi=Math.min(hi,cut+(x.source_start_ms-a.source_end_ms)/ar);else if(x.source_end_ms>a.source_start_ms)return null;}if(x.asset_id===b.asset_id){if(x.source_end_ms<=b.source_start_ms)lo=Math.max(lo,cut+(x.source_end_ms-b.source_start_ms)/br);else if(x.source_start_ms<b.source_end_ms)return null;}}
  if(a.asset_id===b.asset_id&&a.source_end_ms>b.source_start_ms&&b.source_end_ms>a.source_start_ms)return null;
  lo=Math.ceil(lo);hi=Math.floor(hi);return lo<=cut&&cut<=hi&&lo<hi?{lo,hi}:null;
 }
 drawCutHandles(){
  if(this.view!=='saved')return;const track=this.node('shot-track'),total=this.project.duration_ms;
  for(let i=0;i<this.shots.length-1;i++){const left=this.shots[i],right=this.shots[i+1],bounds=this.cutBounds(left,right);if(!bounds)continue;const handle=E('button','↔','sw-cut-handle');handle.type='button';handle.style.left=100*left.end_ms/total+'%';handle.title='移动切点 '+clock(bounds.lo)+' – '+clock(bounds.hi);handle.setAttribute('aria-label','调整镜头 '+(i+1)+' 与 '+(i+2)+' 的切点');track.append(handle);
   const submit=at=>{if(at!==left.end_ms)this.previewCut(left,right,at);};
   handle.onkeydown=e=>{if(!['ArrowLeft','ArrowRight'].includes(e.key))return;e.preventDefault();e.stopPropagation();submit(Math.max(bounds.lo,Math.min(bounds.hi,left.end_ms+(e.key==='ArrowLeft'?-100:100))));};
   handle.onpointerdown=e=>{if(this.busy||this.starting||['queued','running'].includes(this.job?.status))return;e.stopPropagation();e.preventDefault();this.player?.pause();const x=e.clientX,width=track.getBoundingClientRect().width;let at=left.end_ms;const L=track.querySelector('[data-shot='+CSS.escape(left.id)+']'),R=track.querySelector('[data-shot='+CSS.escape(right.id)+']');const band=E('div',null,'sw-cut-limit');band.style.left=100*bounds.lo/total+'%';band.style.width=100*(bounds.hi-bounds.lo)/total+'%';track.append(band);handle.setPointerCapture(e.pointerId);const move=ev=>{at=Math.max(bounds.lo,Math.min(bounds.hi,left.end_ms+Math.round((ev.clientX-x)/width*total)));handle.style.left=100*at/total+'%';handle.textContent=seconds(at-left.start_ms)+' | '+seconds(right.end_ms-at);L.style.width=100*(at-left.start_ms)/total+'%';R.style.left=100*at/total+'%';R.style.width=100*(right.end_ms-at)/total+'%';};handle.onpointermove=move;handle.onpointerup=ev=>{move(ev);handle.onpointermove=handle.onpointerup=handle.onpointercancel=null;this.drawTimeline();this.highlight(this.activeSentence());submit(at);};handle.onpointercancel=()=>{this.drawTimeline();this.highlight(this.activeSentence());};};
  }
 }
 async previewCut(left,right,at){if(this.busy||this.starting||this.view!=='saved')return;this.busy=true;this.closeClip();this.player?.pause();try{const request={op:'shot_roll',revision:this.project.revision,shot_id:left.id,right_shot_id:right.id,at_ms:at};const result=await UI.request(endpoint(this.id)+'/edit-preview',{method:'POST',body:request});await this.compareEdit(result,request,Math.max(left.start_ms,at-1000),'切点预览');}catch(e){this.say(e.message,true);}finally{this.busy=false;this.drawDetails();this.drawTask();}}
 compareEdit(result,request,position,title){
  return new Promise(resolve=>{const before=this.project,after=result.project,dialog=E('dialog',null,'sw-compare-dialog');const sig=x=>JSON.stringify([x.start_ms,x.end_ms,x.selection?.asset_id,x.selection?.source_start_ms,x.selection?.source_end_ms]);const changed=after.shots.filter(x=>!before.shots.some(y=>sig(x)===sig(y)));const removed=before.shots.filter(x=>!after.shots.some(y=>sig(x)===sig(y)));const first=Math.min(...changed.concat(removed).map(x=>x.start_ms));if(Number.isFinite(first))position=first;const head=E('header');head.append(E('h2',title),E('strong',seconds(before.duration_ms)+'s'),button('取消',()=>dialog.close()));dialog.append(head);const body=E('div',null,'sw-compare-body');const players=[];const tracks=[];for(const [name,p] of [['修改前',before],['修改后',after]]){const section=E('section'),label=E('h3',name+' · '+p.shots.length+' 镜头'),video=E('div',null,'sw-compare-video'),timeline=E('div',null,'sw-compare-track');section.append(label,video,timeline);const player=new VideoComposition.Player({plan:VideoComposition.build(p),host:video,mediaUrl:media,onUpdate:v=>{cursor.style.left=100*v.position/p.duration_ms+'%';}});const cursor=E('i',null,'sw-compare-cursor');for(const [i,s] of p.shots.entries()){const b=button('',()=>{for(const x of players)x.seek(s.start_ms,{resume:false});});b.style.left=100*s.start_ms/p.duration_ms+'%';b.style.width=100*s.duration_ms/p.duration_ms+'%';b.append(E('strong',String(i+1).padStart(2,'0')),E('span',seconds(s.duration_ms)+'s'));if(s.selection){const img=coverImage();b.prepend(img);this.frameImage(img,s.selection.asset,s.selection.source_start_ms,s.selection.source_end_ms);}const unchanged=before.shots.some(x=>x.start_ms===s.start_ms&&x.end_ms===s.end_ms&&x.selection?.asset_id===s.selection?.asset_id&&x.selection?.source_start_ms===s.selection?.source_start_ms&&x.selection?.source_end_ms===s.selection?.source_end_ms);if(name==='修改后'&&!unchanged)b.classList.add('changed');timeline.append(b);}timeline.append(cursor);players.push(player);body.append(section);}
  dialog.append(body);const controls=E('footer'),play=button('播放对比',()=>{if(players.some(x=>x.playing)){players.forEach(x=>x.pause());play.textContent='播放对比';}else{const at=players[0].position;players.forEach(x=>x.seek(at,{resume:true}));play.textContent='暂停';}}),fromStart=button('从头',()=>players.forEach(x=>x.seek(0,{resume:false}))),cancel=button('取消',()=>dialog.close()),save=button('确认保存',async()=>{save.disabled=true;for(const b of dialog.querySelectorAll('button'))if(b.textContent==='取消')b.disabled=true;players.forEach(x=>x.pause());try{const p=await UI.request(endpoint(this.id)+'/edit',{method:'POST',body:request});this.project=p;this.shots=p.shots;this.job=null;this.position=Math.min(position,p.duration_ms-1);this.selected=null;this.closeEditor(true);this.render();this.say('已保存 V'+p.revision);dialog.close();}catch(e){error.textContent=e.message;save.disabled=false;for(const b of dialog.querySelectorAll('button'))if(b.textContent==='取消')b.disabled=false;}},'sw-primary'),error=E('span',null,'sw-error');const firstChange=button('看变化',()=>players.forEach(x=>x.seek(position,{resume:false})));controls.append(play,fromStart,firstChange,error,cancel,save);dialog.append(controls);this.root.append(dialog);dialog.oncancel=e=>{if(save.disabled)e.preventDefault();};dialog.onclose=()=>{players.forEach(x=>x.dispose());dialog.remove();resolve();};dialog.showModal();players.forEach(x=>x.seek(Math.max(0,Math.min(position,before.duration_ms-1)),{resume:false}));});
 }
 async getAsset(id){if(this.assets.has(id))return this.assets.get(id);if(!this.assetRequests.has(id)){const pending=UI.request('/api/production/assets/'+encodeURIComponent(id)).then(a=>{this.assets.set(id,a);return a;}).finally(()=>this.assetRequests.delete(id));this.assetRequests.set(id,pending);}return this.assetRequests.get(id);}
 async readHistory(initial=false){
  const history=await UI.request(endpoint(this.id)+'/visual-plans');this.history=history.items||[];const active=this.history.find(x=>['queued','running'].includes(x.status));const done=this.history.find(x=>x.status==='done'&&x.revision===this.project.revision);
  const item=active||done;if(item){this.job=await UI.request(endpoint(this.id)+'/visual-plans/'+encodeURIComponent(item.id));if(initial&&this.job.status==='done'&&!this.job.adopted_revision&&!this.job.stale)await this.show('draft');else this.drawTask();if(active)this.schedule();}else{this.job=null;this.drawTask();}
 }
 schedule(){clearTimeout(this.poll);if(['queued','running'].includes(this.job?.status))this.poll=setTimeout(()=>this.pollJob(),3000);}
 async pollJob(){try{const id=this.job.id;const next=await UI.request(endpoint(this.id)+'/visual-plans/'+encodeURIComponent(id));if(this.job?.id!==id)return;this.job=next;if(next.status==='done'&&!next.stale){await this.show('draft');this.say('画面草案已生成，请预览后采用。');}else{this.drawTask();this.schedule();}}catch(e){this.say('任务状态读取失败：'+e.message,true);this.schedule();}}
 drawTask(){
  const j=this.job,active=['queued','running'].includes(j?.status),node=this.node('task');node.hidden=!j||!active&&j.status!=='failed'&&j.status!=='interrupted';node.replaceChildren();
  if(!node.hidden){node.append(E('strong',j.status==='queued'?'排队等待执行':j.status==='failed'?'匹配失败':j.status==='interrupted'?'任务已中断':j.stage));const p=j.result?.candidate_progress;if(j.status==='running'&&p&&p.stage!=='waiting')node.append(E('span',p.completed+' / '+p.total+' 个候选关联已完成'+(p.stage==='review'?'区间复核':'首轮判断')));if(j.error)node.append(E('span',j.error));if(['failed','interrupted'].includes(j.status)){node.append(button('重试这个任务',()=>this.retry()));}}
  this.node('match').disabled=this.busy||this.starting||active||!this.project.store_id||!this.project.template_id;this.node('match').textContent=active?'匹配中…':this.project.selected_shot_count?'重新按模板匹配':'按模板匹配';
  this.node('rename').disabled=active||this.busy||this.starting;
  this.node('adopt').disabled=this.busy||j?.status!=='done'||j?.stale||j?.dependency_stale||j?.result?.plan_complete===false;
  this.drawDetails();
 }
 async show(view){
  if(this.busy||this.starting)return;const token=++this.loadToken;
  if(view==='saved'){if(this.view!==view)this.say('');this.view=view;this.shots=this.project.shots;this.render();return;}
  if(this.job?.status!=='done'||this.job.stale||this.job.adopted_revision)return;
  const rows=[];for(const item of this.job.result.items||[]){
   if(item.kind==='fixed'){const old=this.project.shots.find(s=>s.id===item.editor_shot_id||s.slot_ids.includes(item.slot_id));if(!old)continue;const previous=rows.at(-1);if(previous?.id===old.id){previous.end_ms=item.end_ms;previous.duration_ms=previous.end_ms-previous.start_ms;previous.selection.source_end_ms=VideoComposition.sourceAt(old,previous.end_ms);continue;}rows.push({...old,start_ms:item.start_ms,end_ms:item.end_ms,duration_ms:item.end_ms-item.start_ms,options:[],selection:{...old.selection,source_start_ms:VideoComposition.sourceAt(old,item.start_ms),source_end_ms:VideoComposition.sourceAt(old,item.end_ms)}});continue;}
   const options=item.kind==='shot'?[item,...item.alternatives]:[];const chosen=options[this.choices[item.id]||0];const asset=chosen?await this.getAsset(chosen.asset_id):null;
   rows.push({id:item.id,item_id:item.id,clip_id:chosen?.clip_id,phase:item.phase,visual_key:chosen?.visual_key,visual_group_id:chosen?.visual_group_id,visual_conflicts:chosen?.visual_conflicts||[],start_ms:item.start_ms,end_ms:item.end_ms,duration_ms:item.end_ms-item.start_ms,locked:false,selection:chosen?selection(chosen,asset):null,options});
  }
  if(token!==this.loadToken)return;if(!rows.length)throw new Error('草案没有可预览的画面');if(this.view!=='draft')this.say('');this.view='draft';this.shots=rows;if(this.job.result.recommendations?.length)this.inspectorMode='paragraph';this.render();
 }
 async choose(index){
  const s=this.current();if(s.locked||this.busy||this.starting||['queued','running'].includes(this.job?.status))return;
  try{if(this.view==='draft'){this.choices[s.item_id]=index;this.closeEditor(true);await this.show('draft');this.say('已切换整个镜头的备选，采用后保存。');}
  else await this.edit('shot_option',{option_index:index});}catch(e){this.say('切换失败：'+e.message,true);}
 }
 async edit(op,extra={}){
  if(this.busy||this.starting||this.view!=='saved'||['queued','running'].includes(this.job?.status))return false;this.closeClip();if(this.inspectorMode==='trim')this.inspectorMode='shot';this.busy=true;this.player?.pause();this.drawDetails();
  try{const current=this.current();const p=await UI.request(endpoint(this.id)+'/edit',{method:'POST',body:{op,revision:this.project.revision,shot_id:current.id,...extra}});this.project=p;this.shots=p.shots;this.job=null;this.closeEditor(true);this.render();this.say('已保存 V'+p.revision);return true;}catch(e){this.say('保存失败：'+e.message,true);return false;}finally{this.busy=false;this.drawDetails();this.drawTask();}
 }
 split(){
  const s=this.current();if(s.locked||this.view!=='saved'||this.busy||this.starting)return;this.closeClip();if(this.inspectorMode==='trim'){this.inspectorMode='shot';this.drawRecommendations(true);}this.player?.pause();const body=E('div'),input=E('input');input.type='number';input.min=seconds(s.start_ms+1);input.max=seconds(s.end_ms-1);input.step='.001';input.value=((this.position>s.start_ms&&this.position<s.end_ms?this.position:(s.start_ms+s.end_ms)/2)/1000).toFixed(3);const label=E('label','在成片第几秒拆分');label.append(input);body.append(E('p','拆分只改变镜头边界，文案和整片时长保持不变。'),label);UI.openDrawer('拆分当前镜头',body,[{label:'取消',onclick:UI.closeDrawer},{label:'确认拆分',primary:true,onclick:async()=>{if(!input.value||this.current().id!==s.id)return;const at=Math.round(Number(input.value)*1000);if(await this.edit('shot_split',{at_ms:at}))UI.closeDrawer();}}]);
 }
 async clear(){if(confirm('清空整个镜头的画面？它覆盖的文案和时长会保留。'))await this.edit('shot_clear');}
 async adopt(){
  if(this.busy||this.view!=='draft'||this.job?.status!=='done'||this.job.stale)return;this.closeClip();this.busy=true;this.node('adopt').disabled=true;this.player?.pause();
  const body={expected_revision:this.project.revision,choices:this.choices};if(this.job.result.draft_revision)body.draft_revision=this.job.result.draft_revision;const signature=JSON.stringify({id:this.job.id,...body});if(this.adoptSignature!==signature){this.adoptSignature=signature;this.adoptRequest=UI.uuid();}
  try{const r=await UI.request(endpoint(this.id)+'/visual-plans/'+this.job.id+'/apply',{method:'POST',body:{...body,request_id:this.adoptRequest}});this.project=r.project;this.shots=r.project.shots;this.recOrder={};this.view='saved';this.job=null;this.choices={};this.adoptRequest=null;this.render();this.say('已采用画面草案，现可按实际镜头继续编辑。');}catch(e){this.say('采用失败：'+e.message,true);}finally{this.busy=false;this.node('adopt').disabled=false;this.drawDetails();this.drawTask();}
 }
 async match(){
  if(this.project.template_id==='career_outfits'){location.href='/creative-library?project='+encodeURIComponent(this.id);return;}
  if(!this.project.store_id||!this.project.template_id){this.say('请先选择店铺和视频模板');return;}
  if(this.starting||this.busy||['queued','running'].includes(this.job?.status))return;
  if(this.view==='draft'&&!confirm('当前草案尚未采用，重新匹配将生成另一份草案，继续？'))return;
  if(this.project.shots.some(s=>s.locked)&&!confirm('重新匹配会保留已锁定镜头，并为其余位置重新找画面，继续？'))return;
  this.closeClip();if(['trim','library'].includes(this.inspectorMode))this.inspectorMode='shot';this.player?.pause();this.starting=true;this.drawTask();this.say('正在确认素材范围…');
  try{const assets=await this.allAssets();if(!assets.some(a=>a.visual_status==='done'&&a.status==='ready')){this.prepareDialog(assets);return;}
   this.matchRequest=this.matchRequest||UI.uuid();const r=await UI.request(endpoint(this.id)+'/visual-plans',{method:'POST',body:{request_id:this.matchRequest,expected_revision:this.project.revision,asset_ids:assets.map(a=>a.id).sort(),retrieval_mode:'dual',matching_profile:'fast',top_k:Number(this.node('top-k').value),replace_unlocked:true}});this.matchRequest=null;this.job=await UI.request(endpoint(this.id)+'/visual-plans/'+r.plan_id);this.choices={};this.recOrder={};this.view='saved';this.shots=this.project.shots;this.render();this.say('');this.drawTask();this.schedule();
  }catch(e){this.say('提交失败：'+e.message,true);}finally{this.starting=false;this.drawTask();}
 }
 async allAssets(){const rows=[];let expected=null;for(let page=1;;page++){const r=await UI.request('/api/production/assets?'+UI.qs({page,page_size:100,store_id:this.project.store_id,for_video:1,orientation:this.project.aspect_ratio==='9:16'?'portrait':'landscape'}));if(expected!==null&&r.total!==expected)throw new Error('素材库发生变化，请重新提交');expected=r.total;rows.push(...r.items);if(page>=r.total_pages)break;}if(!rows.length)throw new Error('当前店铺已屏蔽第一视角素材，请补充其它类别的对应画幅素材');if(rows.length!==new Set(rows.map(a=>a.id)).size||rows.length!==expected)throw new Error('无法确认完整素材范围，请重试');return rows;}
 prepareDialog(assets){const pending=assets.filter(a=>a.status==='ready'&&a.visual_status!=='done'),body=E('div');body.append(E('p','还没有完成画面理解的素材。请先准备 '+pending.length+' 个素材，完成后再匹配文案。'));UI.openDrawer('准备素材',body,[{label:'取消',onclick:UI.closeDrawer},{label:'开始准备',primary:true,onclick:async()=>{try{for(let i=0;i<pending.length;i+=20)await UI.request('/api/production/visual-runs',{method:'POST',body:{asset_ids:pending.slice(i,i+20).map(a=>a.id),use_references:true}});UI.closeDrawer();this.say('素材准备已提交，请在生产素材库查看完成状态。');}catch(e){this.say(e.message,true);}}}]);}
 async retry(){try{const r=await UI.request(endpoint(this.id)+'/visual-plans/'+this.job.id+'/retry',{method:'POST',body:{}});this.job=await UI.request(endpoint(this.id)+'/visual-plans/'+r.plan_id);this.drawTask();this.schedule();}catch(e){this.say(e.message,true);}}
 async library(){
  const shot=this.current();if(!shot||this.busy||this.starting||this.view!=='saved'||shot.locked||['queued','running'].includes(this.job?.status))return;this.closeClip();this.player?.pause();this.inspectorMode='library';const shotId=shot.id,target=shot.duration_ms,root=this.node('library-panel'),search=E('input'),list=E('div',null,'sw-library-list'),nav=E('div',null,'sw-drawer-actions'),message=E('p',null,'sw-rec-note'),searchRow=E('div',null,'sw-library-search');search.type='search';search.placeholder='搜索素材名称或内容';search.setAttribute('aria-label','搜索生产素材');const go=button('搜索',()=>{page=1;load();});searchRow.append(search,go);root.replaceChildren(E('h2','素材库 · 镜头 '+(this.shots.indexOf(shot)+1)),E('p','需要 '+seconds(target)+' 秒 · 选择素材后调整截取区间','sw-rec-note'),searchRow,message,list,nav);this.drawRecommendations(true);let page=1,serial=0;
  const load=async()=>{const token=++serial;message.textContent='正在读取素材…';try{const r=await UI.request('/api/production/assets?'+UI.qs({page,page_size:12,q:search.value.trim(),store_id:this.project.store_id,for_video:1,orientation:this.project.aspect_ratio==='9:16'?'portrait':'landscape'}));if(token!==serial||this.inspectorMode!=='library'||this.current().id!==shotId||!search.isConnected)return;list.replaceChildren();for(const asset of r.items){const available=asset.status==='ready'&&asset.metadata.duration_ms>=target;const b=button('',()=>{if(this.current().id===shotId)this.trim(asset);},'sw-library-item');const img=coverImage();if(asset.metadata.cover)img.src=media(asset.metadata.cover);b.append(img,E('strong',asset.name),E('small',seconds(asset.metadata.duration_ms)+' 秒 · '+(available?'可用于此镜头':asset.status!=='ready'?'素材不可用':'时长不足')));b.disabled=!available;list.append(b);}if(!r.items.length)list.append(E('p','没有符合条件的素材'));message.textContent='共 '+r.total+' 个素材 · 灰色卡片不可用于当前镜头';const prev=button('上一页',()=>{page--;load();}),next=button('下一页',()=>{page++;load();});prev.disabled=page<=1;next.disabled=page>=r.total_pages;nav.replaceChildren(prev,E('span',page+' / '+Math.max(1,r.total_pages)),next);}catch(e){message.textContent=e.message;}};
  search.onkeydown=e=>{if(e.key==='Enter'){page=1;load();}};await load();
 }
 trim(asset,recommendedRanges=null){
  const s=this.current();if(!s||s.locked||this.busy||this.starting||this.view!=='saved'||['queued','running'].includes(this.job?.status))return;
  const playbackRate=s.selection?.asset_id===asset.id?VideoComposition.selectionRate(s.selection,s.duration_ms):1;const id=s.id,duration=Math.round(s.duration_ms*playbackRate),total=asset.metadata.duration_ms||0,spans=(recommendedRanges||this.freeRanges(asset.id,0,total,id)).map(([a,b])=>[Math.max(0,a),Math.min(total,b)]).filter(([a,b])=>b-a>=duration);if(!spans.length){this.say('没有足够长的未占用区间',true);return;}
  this.originalPanel.hidden=true;this.node('dialog-script').hidden=true;this.releaseOriginal();this.editorDialog.dataset.mode='trim';this.editorBody.prepend(this.mainMonitor);this.node('dialog-title').textContent='调整截取 · 镜头 '+(this.shots.indexOf(s)+1);this.node('dialog-library').hidden=true;this.node('dialog-recommend').hidden=true;
  const fromLibrary=this.inspectorMode==='library',root=this.node('trim-panel'),input=E('input'),range=E('input'),out=E('strong'),msg=E('p',null,'sw-error'),band=E('div',null,'sw-trim-band'),fill=E('i'),ticks=E('div',null,'sw-trim-ticks'),tools=E('div',null,'sw-trim-tools'),choose=E('select');let [lo,hi]=spans[0];for(const [a,b] of spans){const o=E('option',clock(a)+' – '+clock(b)+' · '+seconds(b-a)+'s');o.value=String(a);choose.append(o);const free=E('span',null,'sw-trim-free');free.style.left=a/total*100+'%';free.style.width=(b-a)/total*100+'%';band.append(free);}band.append(fill);const film=E('div',null,'sw-trim-film');for(let i=0;i<8;i++){const img=coverImage();film.append(img);this.frameImage(img,asset,Math.round(total*i/8),Math.round(total*(i+1)/8));}band.prepend(film);ticks.append(E('span','00:00'),E('span',clock(total)));input.type='number';input.step='.001';range.type='range';range.step='1';range.setAttribute('aria-label','截取入点');let start=s.selection?.asset_id===asset.id&&s.selection.source_start_ms>=lo&&s.selection.source_start_ms+duration<=hi?s.selection.source_start_ms:lo;this.inspectorMode='trim';const clip=this.openClip(asset,start,start+duration,'截取预览');clip.video.defaultPlaybackRate=playbackRate;clip.video.playbackRate=playbackRate;
  const cancel=button('取消',()=>{this.closeClip();if(fromLibrary)this.openEditor('library');else this.closeEditor();}),apply=button(fromLibrary?'确认使用':'确认截取',async()=>{if(this.current().id!==id||this.clipPreview!==clip||!clip.ready||!refresh(Number(input.value)*1000,false)||clip.end>clip.video.duration+.12){msg.textContent='素材未加载或截取区间无效';return;}apply.disabled=true;const ok=await this.edit('shot_select',{asset_id:asset.id,source_start_ms:start,source_end_ms:start+duration,playback_rate:playbackRate});if(!ok&&this.current().id===id)this.trim(asset,recommendedRanges);},'sw-primary');tools.append(cancel,apply);const label=E('label','入点（秒）');label.append(input);root.replaceChildren(E('h2','成片 '+seconds(s.duration_ms)+'s · '+playbackRate.toFixed(2)+'倍 · 源区间 '+seconds(duration)+'s'),E('h3',asset.name),choose,band,ticks,range,label,out,tools,msg);
  const refresh=(value,seek=true)=>{if(!Number.isFinite(value)||value<lo||value+duration>hi){msg.textContent='截取超出可用区间';return false;}start=Math.round(value);fill.style.left=start/total*100+'%';fill.style.width=duration/total*100+'%';input.value=(start/1000).toFixed(3);range.value=start;out.textContent=clock(start)+' – '+clock(start+duration)+' · '+seconds(duration)+'s';msg.textContent='';clip.start=start/1000;clip.end=(start+duration)/1000;if(seek&&clip.video.readyState>=1){clip.video.pause();clip.video.currentTime=clip.start;clip.refresh();}return true;};const bounds=()=>{input.min=String(lo/1000);input.max=String((hi-duration)/1000);range.min=String(lo);range.max=String(hi-duration);};bounds();choose.hidden=spans.length===1;choose.onchange=()=>{[lo,hi]=spans.find(x=>x[0]===Number(choose.value));bounds();refresh(lo);};input.onchange=()=>refresh(Number(input.value)*1000);range.oninput=()=>refresh(Number(range.value));band.onclick=e=>{const r=band.getBoundingClientRect();refresh(Math.min(hi-duration,Math.max(lo,Math.round((e.clientX-r.left)/r.width*total-duration/2))));};refresh(start,false);this.drawRecommendations(true);

 }
 rename(){this.closeClip();if(this.inspectorMode==='trim'){this.inspectorMode='shot';this.drawRecommendations(true);}this.player?.pause();const root=E('div'),input=E('input');input.value=this.project.name;input.maxLength=200;root.append(input);UI.openDrawer('重命名项目',root,[{label:'取消',onclick:UI.closeDrawer},{label:'保存',primary:true,onclick:async()=>{try{this.project=await UI.request(endpoint(this.id)+'/edit',{method:'POST',body:{op:'rename',revision:this.project.revision,name:input.value}});this.shots=this.project.shots;this.view='saved';this.job=null;this.render();UI.closeDrawer();}catch(e){this.say(e.message,true);}}}]);}
 async tasks(){this.closeClip();if(this.inspectorMode==='trim'){this.inspectorMode='shot';this.drawRecommendations(true);}this.player?.pause();
  const root=E('div',null,'sw-task-list'),message=E('p');root.append(message);let loading=false;const load=async()=>{if(loading||!root.isConnected)return;loading=true;try{const [plans,exports]=await Promise.all([UI.request(endpoint(this.id)+'/visual-plans'),UI.request(endpoint(this.id)+'/exports?page=1')]);root.replaceChildren();const rows=[...plans.items.map(x=>({...x,label:'匹配整篇文案'})),...exports.items.map(x=>({...x,label:'视频导出'}))].sort((a,b)=>b.created_at.localeCompare(a.created_at));if(!rows.length)root.append(E('p','暂无任务记录'));for(const row of rows){const card=E('article');card.append(E('strong',row.label+' · '+UI.statusLabel(row.status)),E('p',row.stage||''),E('small',UI.formatDate(row.created_at)));if(row.error)card.append(E('p',row.error,'sw-error'));if(row.download_url){const a=E('a','下载 MP4');a.href=row.download_url;a.download='';card.append(a);}root.append(card);}}catch(e){root.replaceChildren(E('p',e.message,'sw-error'));}finally{loading=false;}};UI.openDrawer('任务记录',root,[{label:'关闭',onclick:UI.closeDrawer},{label:'刷新',onclick:load}]);await load();UI._modalTimer=setInterval(load,3500);
 }
 async exportDialog(){
  if(this.busy)return;this.closeClip();if(this.inspectorMode==='trim'){this.inspectorMode='shot';this.drawRecommendations(true);}this.player?.pause();if(this.view==='draft'){this.say('当前是尚未采用的草案，请先采用，再导出这版画面。',true);return;}
  const root=E('div',null,'sw-export'),check=E('div'),history=E('div'),msg=E('p'),start=button('开始导出',()=>submit(),'sw-primary');let ready=null,submitting=false,loading=false;root.append(E('p','导出已保存 V'+this.project.revision+' · '+this.project.aspect_ratio+' · MP4'),check,start,msg,E('h3','导出记录'),history);
  const loadCheck=async()=>{start.disabled=true;ready=await UI.request(endpoint(this.id)+'/export-check');check.replaceChildren();if(ready.ready)check.append(E('p','全部 '+ready.shot_count+' 个镜头通过检查。'));else for(const issue of ready.issues){const row=E('p',issue.label+'：'+issue.error);const s=this.project.shots.find(s=>s.id===issue.shot_id||s.slot_ids.includes(issue.slot_id));if(s)row.append(button('定位',()=>{UI.closeDrawer();this.selectShot(s);}));check.append(row);}if(this.project.unresolved_issues.length)check.append(button('记录预览与处理结果',()=>this.acknowledge()));start.disabled=!ready.ready||ready.revision!==this.project.revision||submitting;};
  const load=async()=>{if(loading||!root.isConnected)return;loading=true;try{const r=await UI.request(endpoint(this.id)+'/exports?page=1');history.replaceChildren();if(!r.items.length)history.append(E('p','暂无导出记录'));for(const job of r.items){const card=E('article');card.append(E('strong','V'+job.revision+' · '+UI.statusLabel(job.status)),E('p',job.stage));if(['running','queued'].includes(job.status)){const progress=E('progress');progress.max=100;progress.value=job.progress;card.append(progress,E('span',job.progress+'%'));}if(job.error)card.append(E('p',job.error,'sw-error'));if(job.download_url){const a=E('a','下载 MP4');a.href=job.download_url;a.download='';card.append(a);}history.append(card);}}catch(e){msg.textContent=e.message;}finally{loading=false;}};
  const submit=async()=>{if(submitting||!ready?.ready)return;submitting=true;start.disabled=true;try{await UI.request(endpoint(this.id)+'/exports',{method:'POST',body:{revision:ready.revision}});msg.textContent='导出任务已提交，关闭窗口不会取消。';await load();}catch(e){msg.textContent=e.message;}finally{submitting=false;start.disabled=false;}};
  UI.openDrawer('预览检查与导出',root,[{label:'关闭',onclick:UI.closeDrawer},{label:'重新检查',onclick:()=>loadCheck().catch(e=>msg.textContent=e.message)}]);try{await Promise.all([loadCheck(),load()]);UI._modalTimer=setInterval(load,3000);}catch(e){msg.textContent=e.message;}
 }


 async detectAgent(){
  for(const port of [8799,8798,8800]){
   try{
    const controller=new AbortController();
    const timer=setTimeout(()=>controller.abort(),1200);
    const res=await fetch('http://127.0.0.1:'+port+'/health',{signal:controller.signal,cache:'no-store'});
    clearTimeout(timer);
    if(!res.ok)continue;
    const info=await res.json();
    if(info&&info.agent==='jianying-bridge')return {port,info};
   }catch(error){}
  }
  return null;
 }
 async jianyingDialog(){
  if(this.busy)return;
  this.closeClip();if(this.inspectorMode==='trim'){this.inspectorMode='shot';this.drawRecommendations(true);}
  this.player?.pause();
  if(this.view==='draft'){this.say('当前是尚未采用的草案，请先采用，再导出到剪映。',true);return;}
  const root=E('div',null,'sw-export'),box=E('div'),msg=E('p'),go=button('导出并打开剪映',()=>submit(),'sw-primary'),again=button('再导出一份',()=>submit(),'sw-primary');
  again.hidden=true;
  const localMode=E('input'),bridgeMode=E('input'),packMode=E('input'),highQ=E('input'),fastQ=E('input');
  localMode.type=bridgeMode.type=packMode.type='radio';localMode.name=bridgeMode.name=packMode.name='jy-mode';
  highQ.type=fastQ.type='radio';highQ.name=fastQ.name='jy-quality';
  localMode.value='local';bridgeMode.value='bridge';packMode.value='package';
  highQ.value='original';fastQ.value='preview';
  localMode.checked=true;highQ.checked=false;fastQ.checked=true;highQ.disabled=fastQ.disabled=true;
  let agent=null;
  const rowStyle='display:flex;align-items:center;gap:8px;font-size:13px;line-height:1.5;margin:6px 0;width:100%';
  const modeRow=E('div'),qualityRow=E('div');
  modeRow.style.cssText='display:flex;flex-direction:column;width:100%';
  qualityRow.style.cssText='display:flex;flex-direction:column;width:100%';
  const choice=(input,text,style)=>{
    const label=document.createElement('label');
    label.style.cssText=style;
    input.style.cssText='flex:0 0 auto;margin:0;width:auto';
    const span=document.createElement('span');
    span.textContent=text;
    span.style.cssText='flex:1 1 auto;white-space:normal';
    label.append(input,span);
    return label;
  };
  const bridgeLabel=choice(bridgeMode,'通过本机助手，导入到我这台电脑的剪映',rowStyle);
  const bridgeHint=E('p','');bridgeHint.style.cssText='margin:0 0 6px 24px;font-size:12px;color:#5b6474';
  bridgeLabel.hidden=true;bridgeHint.hidden=true;
  modeRow.append(choice(localMode,'在这台电脑的剪映里打开（仅服务器本机）',rowStyle),
                 bridgeLabel,bridgeHint,
                 choice(packMode,'生成工程包，自己解压后手动安装',rowStyle));
  qualityRow.append(choice(highQ,'原始画质（体积大，约 950MB）',rowStyle),
                    choice(fastQ,'轻量画质（约 1/20 体积，540×960）',rowStyle));
  qualityRow.hidden=true;
  const syncMode=()=>{
   qualityRow.hidden=!packMode.checked;
   const label=bridgeMode.checked?'导入到我的剪映':packMode.checked?'生成工程包':'导出并打开剪映';
   go.textContent=label;again.textContent=bridgeMode.checked?'再导入一份':packMode.checked?'再生成一份':'再导出一份';
  };
  for(const input of [localMode,bridgeMode,packMode])input.onchange=syncMode;
  root.append(E('p','导出到剪映：每个镜头是可拖动的视频片段，配音和背景音乐是独立音轨，字幕是可以直接改的文字。'),modeRow,qualityRow,box,msg,E('div',null,'sw-tools'));
  root.querySelector('.sw-tools').append(go);
  UI.openDrawer('导出到剪映',root,[{label:'关闭',onclick:UI.closeDrawer}]);
  this.detectAgent().then(found=>{
   if(!root.isConnected)return;
   agent=found;
   if(found){
    bridgeLabel.hidden=false;bridgeHint.hidden=false;
    bridgeHint.textContent='已连接：'+found.info.machine+(found.info.jianying?'（已安装剪映）':'（未检测到剪映）');
   }else{
    bridgeLabel.hidden=true;bridgeHint.hidden=true;
   }
  });
  let timer=null;
  const stop=()=>{if(timer){clearTimeout(timer);timer=null;}};
  const sync=()=>{const busy=Boolean(timer)||!(go.hidden);go.disabled=busy;again.disabled=!busy;};
  const render=(job)=>{
   box.replaceChildren(E('strong',(job.status==='done'?'已完成':job.status==='failed'?'失败':'进行中')+' · '+(job.stage||'')));
   if(job.status==='done'){
    box.append(E('p','草稿「'+job.draft_name+'」 · '+job.shots+' 个镜头 · '+(job.duration_ms/1000).toFixed(2)+'s'+(job.narration?' · 含配音':'')+(job.music?' · 含背景音乐':'')+(job.subtitles?' · '+job.subtitles+' 条字幕':'')));
    if(job.launched)box.append(E('p','剪映已启动，在首页打开该草稿即可继续编辑。'));
    else if(job.reason)box.append(E('p',job.reason,'sw-error'));
    if(job.folder)box.append(E('p','草稿位置：'+job.folder));
    if(job.download){const a=E('a','下载工程包');a.href=job.download;a.download='';a.className='sw-jy-download';box.append(a);
      box.append(E('p','发给对方后：解压 → 双击 install.cmd，会在他自己电脑的剪映里安装并打开。'));}
    msg.textContent='';go.hidden=true;again.hidden=false;
   }else if(job.status==='failed'){
    box.append(E('p',job.error||'写入失败','sw-error'));msg.textContent='';
   }else{msg.textContent='正在生成配音与可编辑草稿，请稍候…';}
   sync();
  };
  const poll=async(id,bridge=false)=>{
   stop();
   try{
    const job=await UI.request(endpoint(this.id)+'/jianying-drafts/'+encodeURIComponent(id),{cache:'no-store'});
    if(!root.isConnected){stop();return;}
    render(job);
    if(job.status==='queued'||job.status==='running'){timer=setTimeout(()=>poll(id,bridge),1200);return;}
    if(bridge&&job.status==='done'&&job.download&&agent)await handoff(job);
   }catch(error){msg.textContent='读取进度失败：'+error.message;timer=setTimeout(()=>poll(id,bridge),3000);}
  };
  const handoff=async(job)=>{
   msg.textContent='正在把工程交给本机剪映助手…';
   const absolute=new URL(job.download,location.origin).href;
   try{
    const res=await fetch('http://127.0.0.1:'+agent.port+'/import',{
     method:'POST',headers:{'Content-Type':'application/json'},
     body:JSON.stringify({url:absolute,name:job.draft_name})});
    const result=await res.json();
    if(!res.ok||!result.ok)throw new Error(result.error||'本机助手导入失败');
    box.replaceChildren(E('strong','已导入到你这台电脑的剪映'));
    box.append(E('p','草稿「'+result.draft_name+'」 · '+((result.size||0)/1048576).toFixed(1)+' MB'+(result.launched?' · 剪映已启动':'')));
    box.append(E('p','在剪映首页「本地草稿」里双击该草稿即可继续编辑。'));
    msg.textContent='';
   }catch(error){
    msg.textContent='本机导入失败：'+error.message;
    if(job.download){const a=E('a','手动下载工程包');a.href=job.download;a.download='';a.className='sw-jy-download';box.append(a);
     box.append(E('p','下载后解压，双击 install.cmd 也能装进剪映。'));}
   }
  };
  const submit=async()=>{
   stop();go.disabled=true;again.disabled=true;go.hidden=false;again.hidden=true;box.replaceChildren();msg.textContent='正在提交…';
   const bridge=bridgeMode.checked;
   const payload={mode:bridge?'package':(packMode.checked?'package':'local'),
                  quality:(bridge||fastQ.checked)?'preview':'original'};
   try{
    if(bridge){
     agent=await this.detectAgent();
     if(!agent){
      msg.textContent='未检测到本机剪映助手：请先在你这台电脑上运行「剪映助手」，再点一次。';
      box.replaceChildren(E('p','本机助手是让网页能把工程装进你自己剪映的小程序，只监听本机 127.0.0.1。','subtle'));
      sync();return;
     }
     bridgeHint.textContent=
      '已连接：'+agent.info.machine+(agent.info.jianying?'（已安装剪映）':'（未检测到剪映，请先安装）');
    }
    const job=await UI.request(endpoint(this.id)+'/jianying-drafts',{method:'POST',body:payload});
    render(job);poll(job.id,bridge);
   }
   catch(error){msg.textContent='提交失败：'+error.message;sync();}
  };
 }
 acknowledge(){const root=E('div'),input=E('textarea');input.placeholder='说明已经预览并处理的事项';for(const q of this.project.unresolved_issues)root.append(E('p',q.reason));root.append(input);UI.openDrawer('记录预览结果',root,[{label:'取消',onclick:UI.closeDrawer},{label:'确认记录',primary:true,onclick:async()=>{if(!input.value.trim())return;try{this.project=await UI.request(endpoint(this.id)+'/edit',{method:'POST',body:{op:'acknowledge_issues',revision:this.project.revision,issue_ids:this.project.unresolved_issues.map(x=>x.id),note:input.value}});this.shots=this.project.shots;this.render();UI.closeDrawer();this.say('预览处理结果已保存，可重新检查导出。');}catch(e){this.say(e.message,true);}}}]);}
}
global.VideoShotWorkbenchClass=Workbench;
global.VideoShotWorkbench={open:async id=>{const app=new Workbench(id);global.videoShotWorkbench=app;try{await app.open();}catch(e){const root=app.root||document.getElementById('vp-editor');root.hidden=false;root.append(E('p','无法打开镜头工作台：'+e.message,'sw-error'),button('重新加载',()=>location.reload()));}}};
})(window);
