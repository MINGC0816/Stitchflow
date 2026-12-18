(() => {
'use strict';
const $=id=>document.getElementById(id), E=UI.el, api='/api/video-projects', query=new URLSearchParams(location.search);
if(query.has('id')&&window.VideoShotWorkbench){window.VideoShotWorkbench.open(query.get('id'));return;}
// 废案：下方原槽位编辑器及旧配画弹窗保留查阅；正式项目编辑由VideoShotWorkbench承接。
const orientationLabel=a=>({portrait:"竖屏",landscape:"横屏",square:"方形"})[a.metadata.orientation]||"视频";
const sec=ms=>(ms/1000).toFixed(3).replace(/0+$/,'').replace(/\.$/,'')+'s';
let page=1, project=null, segmentId=null, slotId=null, busy=false, requestId=0;
UI.setNav('/video-projects','剧情模式');
const listHelp=document.querySelector('#vp-list .desktop-page-help');if(listHelp)listHelp.textContent='从文案到成片';
const button=(label,fn,cls='')=>{const b=E('button',label,cls);b.type='button';b.onclick=fn;return b;};
const status=(text,err=false)=>{$('vp-status').textContent=text;$('vp-status').className=err?'vp-error':'vp-status-good';};
const route=id=>location.href='/video-projects?id='+encodeURIComponent(id);
function pages(root,d,go){root.replaceChildren(button('上一页',()=>go(d.page-1)),E('span',`${d.page} / ${d.total_pages}`,'muted'),button('下一页',()=>go(d.page+1)));root.firstChild.disabled=d.page<=1;root.lastChild.disabled=d.page>=d.total_pages;}
let visibleProjects=[];
async function list(){
 const token=++requestId;
 try{
  const d=await UI.request(api+'?'+UI.qs({page,q:$('vp-search').value.trim(),scope:$('vp-scope').value,store_id:$('vp-store').value}));if(token!==requestId)return;
  const last=Math.max(1,d.total_pages||1);if(page>last){page=last;return list();}
  visibleProjects=d.items;const selectedStore=$('vp-store').value;$('vp-store').replaceChildren(new Option('全部店铺',''),...(d.stores||[]).map(s=>new Option(s.name,s.id)));$('vp-store').value=selectedStore;const root=$('vp-projects');root.replaceChildren();$('vp-count').textContent=`共 ${d.total} 个项目`;
  const complete=p=>p.slot_count>0&&p.filled_count===p.slot_count;
  if(!d.items.length){const row=E('tr'),td=UI.td(row,'没有符合条件的项目。可重置筛选或新建项目。');td.colSpan=5;td.className='empty';root.append(row);}
  for(const p of d.items){
   const row=E('tr'),nameCell=E('div',null,'vp-list-lead'),thumbWrap=E('button',null,'vp-list-cover');thumbWrap.type='button';thumbWrap.title='点击查看或编辑视频封面';thumbWrap.onclick=()=>{if(window.VideoCover)window.VideoCover.open(p.id);};const thumbImg=E('img');thumbImg.loading='lazy';thumbImg.alt='封面';thumbImg.dataset.coverPid=p.id;thumbImg.src=window.VideoCover?window.VideoCover.thumbUrl(p.id,p.revision):(api+'/'+encodeURIComponent(p.id)+'/cover?thumb=1');thumbWrap.append(thumbImg);const title=E('div',null,'vp-list-name');title.append(E('strong',p.name),E('p',(p.store_name?p.store_name+' · ':'')+(p.source_title?'来源：'+p.source_title:'手动输入文案'),'subtle'));nameCell.append(thumbWrap,title);UI.td(row,nameCell);
   const meta=E('div',null,'vp-list-progress'),bar=E('progress');bar.max=Math.max(1,p.slot_count);bar.value=p.filled_count;bar.setAttribute('aria-label','镜头完成度');meta.append(UI.pill(complete(p)?'镜头已选齐':'待补齐镜头',complete(p)?'good':'warn'),E('span',`${p.filled_count}/${p.slot_count} 镜头 · ${p.segment_count} 段文案`,'subtle'),bar);UI.td(row,meta);
   UI.td(row,sec(p.duration_ms));UI.td(row,UI.formatDate(p.updated_at));
   const actions=E('div',null,'workbench-row-actions');
   let dlControl;
   if(p.latest_export&&p.latest_export.download_url){
    dlControl=E('a','下载成片','vp-download-btn');
    dlControl.href=p.latest_export.download_url;
    const safeName=String(p.name||'成片').replace(/[\\/:*?"<>|]/g,'_');
    dlControl.download=`${safeName}-V${p.latest_export.revision||1}.mp4`;
    const mb=p.latest_export.output_size?` · ${(p.latest_export.output_size/1048576).toFixed(1)} MB`:'';
    dlControl.title=`下载最新成片（V${p.latest_export.revision||1}${mb} · ${UI.formatDate(p.latest_export.created_at)}）`;
   }else{
    dlControl=button('下载成片',null,'vp-download-btn');
    dlControl.disabled=true;
    dlControl.title='暂无已完成导出的成片';
   }
   actions.append(button('继续剪辑',()=>route(p.id),'primary'),button('封面',()=>{if(window.VideoCover)window.VideoCover.open(p.id);}),button('任务进度',()=>openProjectTaskRecords(p.id)),dlControl,button('删除',async()=>{if(!confirm('删除此视频项目？不会删除原文案、生产素材或已导出的MP4文件。删除后不再显示本项目的导出历史。'))return;try{await UI.request(api+'/'+p.id+'/edit',{method:'POST',body:{op:'delete',revision:p.revision}});await list();}catch(e){status(e.message,true);}},'danger'));UI.td(row,actions);root.append(row);
  }
  pages($('vp-pages'),{...d,total_pages:last},n=>{page=n;list();});
 }catch(e){status(e.message,true);}
}
function chooseProjectTasks(){
 const root=E('div',null,'vp-form'),hint=E('p','选择当前列表中的项目，查看匹配、导出任务及实时进度。','muted');root.append(hint);
 if(!visibleProjects.length)root.append(E('p','当前列表没有项目，请先查询或重置筛选。','muted'));
 for(const p of visibleProjects)root.append(button(p.name+' · 任务进度',()=>{UI.closeDrawer();openProjectTaskRecords(p.id);}));
 UI.openDrawer('查询项目任务',root,[{label:'关闭',onclick:UI.closeDrawer}]);
}
$('vp-list-tasks').onclick=chooseProjectTasks;
function createDialog(source){
 const body=E('div',null,'vp-form vp-create-wizard');
 const steps=E('ol',null,'vp-create-steps');
 const stepLabels=['选择文案','项目设置'].map((label,i)=>{const li=E('li');li.append(E('span',i+1,'vp-step-number'),E('span',label));steps.append(li);return li;});
 const sourcePanel=E('section',null,'vp-create-panel'),settings=E('section',null,'vp-create-panel');
 body.append(steps,sourcePanel,settings);
 const sourceModes=E('div',null,'vp-create-options');sourceModes.setAttribute('role','group');sourceModes.setAttribute('aria-label','文案来源');
 const finalMode=button('选择定稿文案',()=>setSourceMode('final')),manualMode=button('手动输入文案',()=>setSourceMode('manual'));sourceModes.append(finalMode,manualMode);
 const search=E('input');search.type='search';search.placeholder='搜索定稿标题或正文';search.setAttribute('aria-label','搜索定稿文案');
 const searchRow=E('div',null,'vp-create-search');searchRow.append(search,button('查询',()=>loadSources(1)));
 const picker=E('div',null,'vp-create-panel'),results=E('div',null,'vp-create-sources'),nav=E('div',null,'vp-pages vp-create-pages');
 const picked=E('div',null,'vp-create-picked');picked.setAttribute('role','status');
 const pickedText=E('span'),previewToggle=button('预览全文',()=>{preview.hidden=!preview.hidden;previewToggle.textContent=preview.hidden?'收起全文':'预览全文';previewToggle.setAttribute('aria-expanded',String(!preview.hidden));},'link-button');previewToggle.setAttribute('aria-expanded','false');picked.append(pickedText,previewToggle);
 const preview=E('pre');preview.hidden=true;preview.setAttribute('aria-label','已选文案预览');
 picker.append(searchRow,results,nav,picked,preview);
 const manualWrap=E('div',null,'vp-create-panel'),manual=E('textarea');manual.placeholder='粘贴或输入完整口播文案';manual.maxLength=12000;manual.rows=8;manual.setAttribute('aria-label','完整口播文案');const manualCount=E('div',null,'muted');manualWrap.append(manual,manualCount);
 const sourceMsg=E('div',null,'vp-error');sourceMsg.setAttribute('role','alert');sourcePanel.append(sourceModes,picker,manualWrap,sourceMsg);
 const name=E('input');name.maxLength=200;name.placeholder='输入项目名称';const nameLabel=E('label','项目名称');nameLabel.append(name);
 const aspect=E('select');aspect.add(new Option('9:16 竖屏','9:16'));aspect.add(new Option('16:9 横屏','16:9'));const aspectLabel=E('label','视频比例');aspectLabel.append(aspect);
 const store=E('select');store.setAttribute('aria-label','项目店铺');store.add(new Option('请选择店铺',''));const storeLabel=E('label','店铺');storeLabel.append(store);
 const template=E('select');template.setAttribute('aria-label','视频模板');const templateLabel=E('label','视频模板');templateLabel.append(template);
 const timing=E('div',null,'vp-create-options');timing.setAttribute('role','group');timing.setAttribute('aria-label','时长计算方式');const autoButton=button('按口播语速估算',()=>setTiming('auto')),manualButton=button('手动指定总时长',()=>setTiming('manual'));timing.append(autoButton,manualButton);
 const rate=E('input');rate.type='number';rate.value='4';rate.min='.5';rate.max='12';rate.step='.1';const duration=E('input');duration.type='number';duration.min='.001';duration.max='3600';duration.step='.001';duration.placeholder='请输入总时长';
 const rateLabel=E('label','口播语速（字 / 秒）'),durationLabel=E('label','视频总时长（秒）');rateLabel.append(rate);durationLabel.append(duration);
 const sourceSummary=E('div',null,'vp-create-summary'),timingSummary=E('div',null,'vp-create-summary'),msg=E('div',null,'vp-error');msg.setAttribute('role','alert');
 const templateInfo=E('p',null,'vp-create-summary');const formGrid=E('div',null,'vp-create-grid');formGrid.append(nameLabel,aspectLabel,storeLabel,templateLabel);settings.append(sourceSummary,formGrid,templateInfo,E('div','时长计算方式','vp-create-label'),timing,rateLabel,durationLabel,timingSummary,msg);
 let selected=source||null,serial=0,saving=false,step=1,sourceMode='final',timingMode='auto',customName=false,sourceItems=[];
 const effectiveChars=text=>(String(text||'').match(/[\u4e00-\u9fffA-Za-z0-9]/g)||[]).length;
 const script=()=>sourceMode==='final'?(selected?.content||''):manual.value;
 const validSource=()=>Boolean((sourceMode==='manual'||(selected?.session_id&&selected?.version_id))&&effectiveChars(script())&&Array.from(script()).length<=12000);
 const validRate=()=>rate.value!==''&&Number.isFinite(Number(rate.value))&&Number(rate.value)>=.5&&Number(rate.value)<=12;
 const totalMs=()=>timingMode==='manual'?(duration.value===''?NaN:Math.round(Number(duration.value)*1000)):(validRate()?Math.round(effectiveChars(script())*1000/Number(rate.value)):NaN);
 const validSettings=()=>validSource()&&Boolean(store.value&&template.value)&&Number.isFinite(totalMs())&&totalMs()>=1&&totalMs()<=3600000;
 const drawer=UI.openDrawer('新建视频项目',body,[{label:'取消',onclick:()=>{if(!saving)UI.closeDrawer();}},{label:'下一步',primary:true,onclick:()=>{if(step===1){if(validSource())showStep(2);}else return submit();}}]);
 const footer=drawer.querySelector('.drawer-footer'),cancel=footer.firstChild,primary=footer.lastChild,back=button('上一步',()=>showStep(1));footer.insertBefore(back,primary);const close=drawer.querySelector('.modal-close'),shade=drawer.parentNode;
 const originalShadeClick=shade.onclick;shade.onclick=e=>{if(!saving)originalShadeClick(e);};drawer.addEventListener('keydown',e=>{if(saving&&e.key==='Escape')e.preventDefault();});
 function refresh(){
  finalMode.setAttribute('aria-pressed',String(sourceMode==='final'));manualMode.setAttribute('aria-pressed',String(sourceMode==='manual'));
  picker.hidden=sourceMode!=='final';manualWrap.hidden=sourceMode!=='manual';manualCount.textContent=`有效字数：${effectiveChars(manual.value)} · ${Array.from(manual.value).length} / 12000 字符`;
  pickedText.textContent=selected?`已选：${selected.title||'定稿文案'}${selected.number?' · V'+selected.number:''} · ${effectiveChars(selected.content)} 字`:'请选择一篇定稿文案';previewToggle.hidden=!selected;preview.textContent=selected?.content||'';
  if(!customName)name.value=sourceMode==='final'?(selected?.title||'').slice(0,200):'新视频项目';
  sourceSummary.textContent=`文案来源：${sourceMode==='final'?(selected?.title||'未选择'):'手动输入文案'} · ${effectiveChars(script())} 有效字`;
  rateLabel.hidden=timingMode!=='auto';durationLabel.hidden=timingMode!=='manual';autoButton.setAttribute('aria-pressed',String(timingMode==='auto'));manualButton.setAttribute('aria-pressed',String(timingMode==='manual'));
  const ms=totalMs();timingSummary.textContent=Number.isFinite(ms)&&ms>0&&ms<=3600000?`${timingMode==='auto'?'预计':'指定'}总时长：${sec(ms)}${timingMode==='auto'?'（实际口播时长可能不同）':''}`:'请输入有效时长（不超过60分钟）';
  primary.disabled=saving||(step===1?!validSource():!validSettings());
 }
 function showStep(n){if(saving)return;step=n;sourcePanel.hidden=n!==1;settings.hidden=n!==2;back.hidden=n===1;primary.textContent=n===1?'下一步':'创建并进入剪辑';stepLabels.forEach((li,i)=>{li.classList.toggle('active',i===n-1);li.classList.toggle('complete',i<n-1);if(i===n-1)li.setAttribute('aria-current','step');else li.removeAttribute('aria-current');});msg.textContent='';refresh();drawer.querySelector('.drawer-body').scrollTop=0;if(n===2)name.focus();else (sourceMode==='final'?search:manual).focus();}
 function setSourceMode(value){sourceMode=value;sourceMsg.textContent='';refresh();(value==='final'?search:manual).focus();}
 function setTiming(value){timingMode=value;msg.textContent='';refresh();}
 function drawSources(){results.replaceChildren();if(!sourceItems.length){results.append(E('p','没有符合条件的定稿文案','vp-empty'));return;}
  for(const s of sourceItems){const active=selected?.version_id===s.version_id&&selected?.session_id===s.session_id;const b=button('',()=>{selected=s;preview.hidden=true;previewToggle.textContent='预览全文';previewToggle.setAttribute('aria-expanded','false');sourceMsg.textContent='';drawSources();refresh();results.querySelector('.active')?.focus();},'vp-create-source'+(active?' active':''));b.setAttribute('aria-pressed',String(active));const marker=E('span',active?'●':'○','vp-create-radio');marker.setAttribute('aria-hidden','true');const title=E('span',s.title||'未命名定稿','vp-create-source-title');b.append(marker,title,E('span',s.number?'V'+s.number:'定稿','muted'),E('span',`${effectiveChars(s.content)} 字`,'muted'));results.append(b);}
 }
 async function loadSources(n){const id=++serial;sourceMsg.textContent='';results.replaceChildren(E('p','正在加载定稿…','muted'));nav.hidden=true;try{const data=await UI.request(api+'/sources?'+UI.qs({page:n,q:search.value.trim()}));if(id!==serial||!body.isConnected)return;sourceItems=data.items||[];drawSources();nav.hidden=Number(data.total_pages)<=1;if(!nav.hidden)pages(nav,data,loadSources);}catch(e){if(id===serial&&body.isConnected){results.replaceChildren();sourceMsg.textContent=e.message;}}}
 async function submit(){if(saving||!validSettings())return;saving=true;primary.disabled=back.disabled=cancel.disabled=close.disabled=true;primary.textContent='正在创建…';msg.textContent='';try{const payload={name:name.value.trim(),aspect_ratio:aspect.value,store_id:store.value,template_id:template.value,speech_rate:validRate()?Number(rate.value):4};if(timingMode==='manual')payload.duration_ms=totalMs();if(sourceMode==='final')Object.assign(payload,{source_session_id:selected.session_id,source_version_id:selected.version_id});else payload.script=manual.value;const p=await UI.request(api,{method:'POST',body:payload});if(!p?.id)throw new Error('创建接口未返回项目编号，请先检查项目列表');route(p.id);}catch(e){saving=false;back.disabled=cancel.disabled=close.disabled=false;primary.textContent='创建并进入剪辑';msg.textContent=e.message;refresh();}}
 name.oninput=()=>{customName=true;};manual.oninput=()=>{sourceMsg.textContent='';refresh();};rate.oninput=duration.oninput=()=>{msg.textContent='';refresh();};search.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();loadSources(1);}};
 showStep(1);loadSources(1);
 store.onchange=template.onchange=refresh;UI.request(api+'/options').then(options=>{for(const item of options.stores)store.add(new Option(item.name,item.id));for(const item of options.templates)template.add(new Option(item.name,item.id));const describe=()=>{templateInfo.textContent=options.templates.find(t=>t.id===template.value)?.description||'';refresh();};template.onchange=describe;describe();}).catch(error=>{msg.textContent=error.message;});
}
// The project is the persisted edit state. Drafts are temporary preview/trim state only.
let mode='all', candidatePage=1, candidateSerial=0, candidateData=null;
let materialView='library', materialItem=null, materialEpoch=0;
const materialAssets=new Map();
let draft=null, player=null, clipFrame=0, clipEpoch=0, candidateSlot=null;
let composition=null, previewOpening=false, previewIndex=-1, scrubbing=false, scrubResume=false, timelineMarker=null, timelineScale=0;
const media=p=>p?'/production-media/'+p.split('/').map(encodeURIComponent).join('/'):'';
const argsFor=(s,t)=>({segment_id:s.id,slot_id:t.id});
const current=()=>project.segments.find(s=>s.id===segmentId)||project.segments[0];
const selectedSlot=(s=current())=>s.slots.find(t=>t.id===slotId)||s.slots[0];
const shotLabel=t=>!t.selection?'未选画面':t.selection.status==='ready'?'已选画面':'素材有问题';
const dirty=()=>Boolean(draft?.changed);
function discardOK(){return !dirty()||confirm('当前截取区间尚未确认使用，放弃本次调整？');}
function stopClip(){clipEpoch++;cancelAnimationFrame(clipFrame);clipFrame=0;}
function disposePlayer(){stopClip();if(player){player.pause();player.removeAttribute('src');player.load();player=null;}}
function cover(asset,cls=''){const img=E('img',null,cls);img.alt='';img.loading='lazy';if(asset?.metadata?.cover)img.src=media(asset.metadata.cover);img.onerror=()=>img.removeAttribute('src');return img;}
function resetDraft(t){const saved=t.selection;draft=saved?{asset:saved.asset,start:saved.source_start_ms,source:saved.candidate_source,changed:false}:null;}
function select(s,t){if(busy||previewOpening)return;const target=t||(s.id===segmentId?selectedSlot(s):s.slots[0]);if(composition){composition.seek(t?target.start_ms:s.start_ms);return;}if(s.id===segmentId&&target.id===slotId&&!dirty())return;if(!discardOK())return;segmentId=s.id;slotId=target.id;candidatePage=1;materialView='library';render();}
async function edit(op,extra={},skipDiscard=false){if(composition||previewOpening||busy||(!skipDiscard&&!discardOK()))return false;busy=true;status('保存中…');const activeButton=$('vp-use');if(activeButton)activeButton.disabled=true;try{project=await UI.request(api+'/'+project.id+'/edit',{method:'POST',body:{op,revision:project.revision,...extra}});busy=false;status('已保存');render();return true;}catch(e){status('保存失败：'+e.message,true);busy=false;if(activeButton&&activeButton.isConnected)activeButton.disabled=!draft?.playable||!draft?.eligible;return false;}finally{busy=false;}}
function askNumber(title,label,value,action){const body=E('div',null,'vp-form'),l=E('label',label),input=E('input');input.type='number';input.min='.001';input.step='.001';input.value=String(value/1000);l.append(input);body.append(l);UI.openDrawer(title,body,[{label:'取消',onclick:UI.closeDrawer},{label:'确认',primary:true,onclick:async()=>{if(!input.value||!Number.isFinite(Number(input.value)))return UI.toast('请输入有效秒数',true);if(await action(Math.round(Number(input.value)*1000)))UI.closeDrawer();}}]);}
function splitSegment(s){const body=E('div',null,'vp-form'),copy=E('textarea');copy.value=s.text;copy.readOnly=true;body.append(E('p','将光标放在需要拆分的位置，再确认。文案正文不会改变。'),copy);UI.openDrawer('拆分文案段落',body,[{label:'取消',onclick:UI.closeDrawer},{label:'在光标处拆分',primary:true,onclick:async()=>{const normalizedIndex=Array.from(copy.value.slice(0,copy.selectionStart)).length;let at=0,n=0;const raw=Array.from(s.text);while(at<raw.length&&n<normalizedIndex){if(raw[at]==='\r'&&raw[at+1]==='\n')at++;at++;n++;}if(await edit('split_segment',{segment_id:s.id,at}))UI.closeDrawer();}}]);requestAnimationFrame(()=>{copy.focus();copy.setSelectionRange(Math.floor(copy.value.length/2),Math.floor(copy.value.length/2));});}
function renderPlanIssues(){
 let root=$('vp-plan-issues');if(!root){root=E('div',null,'vp-plan-issues');root.id='vp-plan-issues';$('vp-summary').after(root);}root.replaceChildren();
 if(!project.unresolved_issues?.length)return;
 for(const issue of project.unresolved_issues)root.append(E('p',issue.reason,'vp-warning'));
 root.append(button('记录预览/处理结果',()=>{const body=E('div',null,'vp-form'),note=E('textarea');note.placeholder='说明已预览的质量情况或如何处理了表达问题';body.append(E('p','处理记录保留在项目事件中。尚未选片的空位仍需补齐。'),note);UI.openDrawer('处理方案事项',body,[{label:'取消',onclick:UI.closeDrawer},{label:'记录处理结果',primary:true,onclick:async()=>{if(!note.value.trim())return UI.toast('请填写实际处理说明',true);if(composition)closeComposition();if(await edit('acknowledge_issues',{issue_ids:project.unresolved_issues.map(x=>x.id),note:note.value.trim()}))UI.closeDrawer();}}]);}));
}
const projectSettings=button('视频比例 / 时长',()=>{
 if(!project)return;const body=E('div',null,'vp-form'),ratio=E('select'),seconds=E('input'),rate=E('input');ratio.add(new Option('9:16 竖屏','9:16'));ratio.add(new Option('16:9 横屏','16:9'));ratio.value=project.aspect_ratio||'9:16';seconds.type=rate.type='number';seconds.value=String(project.duration_ms/1000);seconds.step='.001';rate.value=String(project.speech_rate||4);rate.step='.1';
 for(const [label,input] of [['视频比例',ratio],['总秒数',seconds],['每秒有效字符',rate]]){const l=E('label',label);l.append(input);body.append(l);}
 if(project.filled_count)body.append(E('p','已有选片时不会移动已确认镜头；要改总时长或比例请另建项目。','muted'));
 UI.openDrawer('视频设置',body,[{label:'取消',onclick:UI.closeDrawer},{label:'保存',primary:true,onclick:async()=>{if(await edit('project_settings',{aspect_ratio:ratio.value,duration_ms:Math.round(Number(seconds.value)*1000),speech_rate:Number(rate.value)}))UI.closeDrawer();}}]);
});$('vp-rename').parentNode.append(projectSettings);
function renderWorkflowState(){}
function render(){
 if(!project)return;
 const s=current(),t=selectedSlot(s);segmentId=s.id;slotId=t.id;disposePlayer();resetDraft(t);
 $('vp-title').textContent=project.name;
 $('vp-summary').textContent=`${project.source_title?'来源：'+project.source_title:'手动文案'} · ${project.segment_count}段 · 预计 ${sec(project.duration_ms)} · ${project.aspect_ratio==='16:9'?'16:9 横屏':'9:16 竖屏'}`;document.body.dataset.aspect=project.aspect_ratio||'9:16';renderPlanIssues();
  $('vp-progress-text').textContent=`已选画面 ${project.ready_count}/${project.slot_count}`;
 $('vp-progress-note').textContent=project.filled_count>project.ready_count?` · ${project.filled_count-project.ready_count} 个素材有问题`:project.ready_count===project.slot_count?' · 所有画面已选':' · 还差 '+(project.slot_count-project.ready_count)+' 个画面';
 $('vp-progress-fill').style.width=(project.slot_count?Math.min(100,100*project.ready_count/project.slot_count):0)+'%';
 renderWorkflowState();
 $('vp-segcount').textContent=`${project.segment_count} 段`;
 $('vp-segtime').textContent=`镜头 ${s.position+1}.${t.position+1}`;
 const context=$('vp-slot-context');context.replaceChildren(E('strong',`第 ${s.position+1} 段 · 镜头 ${t.position+1} · 需要 ${sec(t.duration_ms)}`),E('p',s.text));
  renderSegments(s,t);renderInspector(s,t);renderPreview(s,t);renderTimeline(s,t);materialView='library';materialItem=null;loadCandidates();
}
function renderSegments(s,t){
 const list=$('vp-segments'),scroll=list.scrollTop;list.replaceChildren();
 for(const seg of project.segments){
  const group=E('div',null,'vp-segment-group'+(seg.id===s.id?' active':''));
  const b=button('',()=>select(seg),'vp-segment'+(seg.id===s.id?' active':''));
  const head=E('strong');head.append(E('span',`第 ${seg.position+1} 段`),E('span',sec(seg.duration_ms)));
  b.append(head,E('p',seg.text));
   const summary=E('span',seg.ready_count===seg.slots.length?'':seg.filled_count>seg.ready_count?'素材有问题':`还差 ${seg.slots.length-seg.ready_count}`,'vp-shot-state '+(seg.ready_count===seg.slots.length?'ready':seg.filled_count>seg.ready_count?'bad':''));b.append(summary);group.append(b);
   if(seg.id===s.id){const grid=E('div',null,'vp-slot-list');for(const slot of seg.slots){const cell=button('',()=>select(seg,slot),'vp-slot-row'+(slot.id===t.id?' active':''));cell.setAttribute('aria-pressed',String(slot.id===t.id));const thumb=E('span',null,'vp-slot-thumb');if(slot.selection)thumb.append(cover(slot.selection.asset));else thumb.append(E('span','+'));const copy=E('span',null,'vp-slot-copy');copy.append(E('strong',`镜头 ${slot.position+1} · ${sec(slot.duration_ms)}`),E('span',slot.selection?slot.selection.asset.name:'未选画面','vp-ellipsis'),E('span',slot.selection?`${sec(slot.selection.source_start_ms)} – ${sec(slot.selection.source_end_ms)}${slot.selection.status!=='ready'?' · 有问题':''}`:'','subtle'));cell.append(thumb,copy);grid.append(cell);}group.append(grid);}
  list.append(group);
 }
 list.scrollTop=scroll;
 const active=list.querySelector('.vp-slot-row.active');if(active){const r=active.getBoundingClientRect(),l=list.getBoundingClientRect();if(r.bottom>l.bottom)list.scrollTop+=r.bottom-l.bottom;else if(r.top<l.top)list.scrollTop-=l.top-r.top;}
}
function renderInspector(s,t){
 const pane=$('vp-inspector');pane.replaceChildren();const detail=E('details',null,'vp-structure');detail.append(E('summary','调整文案与镜头结构'));const body=E('div',null,'vp-structure-body');const segTools=E('div',null,'vp-compact-tools');const merge=button('合并下一段',()=>{if(confirm('合并当前段落及下一段？已有镜头会保留。'))edit('merge_segment',{segment_id:s.id});});merge.disabled=s.position===project.segments.length-1;
 const splitSeg=button('拆分段落',()=>splitSegment(s));splitSeg.disabled=s.filled_count>0;splitSeg.title=splitSeg.disabled?'本段已有选片，请先清空素材':'按光标拆分';
 const duration=button('段落时长',()=>askNumber('调整段落时长','目标时长（秒）',s.duration_ms,d=>edit('segment_duration',{segment_id:s.id,duration_ms:d})));duration.disabled=s.filled_count>0;duration.title=duration.disabled?'本段已有选片，请先清空素材':'';segTools.append(splitSeg,merge,duration);body.append(segTools);
 const tools=E('div',null,'vp-compact-tools'),args=argsFor(s,t),next=s.slots[t.position+1];
 const split=button('拆分镜头',()=>askNumber('拆分镜头','前一镜头时长（秒）',Math.floor(t.duration_ms/2),d=>edit('split_slot',{...args,duration_ms:d})));split.disabled=t.duration_ms<2;
 const join=button('合并下一槽',()=>edit('merge_slot',args));join.disabled=!next||Boolean((t.selection||next.selection)&&!(t.selection&&next.selection&&t.selection.asset_id===next.selection.asset_id&&t.selection.source_end_ms===next.selection.source_start_ms));
 const resize=button('调整边界',()=>askNumber('调整相邻镜头','当前镜头新时长（秒）',t.duration_ms,d=>edit('resize_slots',{...args,duration_ms:d})));resize.disabled=!next||Boolean(t.selection||next.selection);
 const up=button('前移',()=>edit('move_slot',{...args,direction:-1}));up.disabled=t.position===0;const down=button('后移',()=>edit('move_slot',{...args,direction:1}));down.disabled=!next;tools.append(split,join,resize,up,down);body.append(tools,E('p','结构调整不会静默丢弃已确认素材。已选片的镜头可拆分；时长调整需先清空相关镜头。','subtle'));detail.append(body);pane.append(detail);
}
function setOptions(id,items,label){const root=$(id),old=root.value;root.replaceChildren(new Option(label,''),...items.map(x=>new Option(x,x)));root.value=items.includes(old)?old:'';}
function candidateFilters(){return {q:$('vp-asset-search').value.trim().toLowerCase(),category:$('vp-category').value,tag:$('vp-tag').value,orientation:$('vp-orientation').value};}
function assetMatchesFilters(asset,filters){const text=[asset.name,asset.description,asset.category,...(asset.tags||[])].join(' ').toLowerCase();return (!filters.q||text.includes(filters.q))&&(!filters.category||asset.category===filters.category)&&(!filters.tag||((asset.tags||[]).includes(filters.tag)))&&(!filters.orientation||asset.metadata?.orientation===filters.orientation);}
async function loadMatchedCandidates(t,item,id){
 const options=[...(item?.candidates||[])];
 if(item?.kind==='fixed'&&t.selection)options.push({asset_id:t.selection.asset_id,source_start_ms:t.selection.source_start_ms,source_end_ms:t.selection.source_end_ms,reason:'当前素材'});
 const loaded=(await Promise.all(options.filter(c=>c?.asset_id).map(async candidate=>{try{const asset=await UI.request('/api/production/assets/'+encodeURIComponent(candidate.asset_id));return {...asset,eligible:asset.status==='ready'&&Number(asset.metadata?.duration_ms||0)>=t.duration_ms,suggested_start_ms:Number(candidate.source_start_ms||0),_match:candidate};}catch(e){return null;}}))).filter(Boolean);
 if(id!==candidateSerial||t.id!==slotId||materialView!=='library')return;
 const filters=candidateFilters(),items=loaded.filter(a=>(mode!=='recommended'||a.eligible)&&assetMatchesFilters(a,filters));
 const facets={categories:[...new Set(loaded.map(a=>a.category).filter(Boolean))].sort(),tags:[...new Set(loaded.flatMap(a=>a.tags||[]).filter(Boolean))].sort()};
 const drawPage=n=>{candidateData={...UI.localPage(items,n,12),library_total:items.length,facets,provider:'matched'};candidatePage=candidateData.page;drawCandidates();pages($('vp-candidate-pages'),candidateData,drawPage)};setOptions('vp-category',facets.categories,'全部分类');setOptions('vp-tag',facets.tags,'全部标签');$('vp-candidate-count').textContent=`${items.length} 个`;drawPage(candidatePage);
}
async function loadCandidates(){
 if(!project||!project.segments?.length||materialView!=='library')return;
 syncMaterialControls();syncMatchAction();const t=selectedSlot(),id=++candidateSerial;candidateSlot=t.id;candidateData=null;
 $('vp-candidate-count').textContent='读取中';$('vp-candidates').replaceChildren(E('div','正在读取素材…','vp-grid-empty'));$('vp-candidate-pages').replaceChildren();
 try{
  if(visualMatchReady()){await loadMatchedCandidates(t,relatedItem(t),id);return;}
  const data=await UI.request(`${api}/${encodeURIComponent(project.id)}/candidates/${encodeURIComponent(t.id)}?`+UI.qs({mode,page:candidatePage,page_size:12,q:$('vp-asset-search').value.trim(),category:$('vp-category').value,tag:$('vp-tag').value,orientation:$('vp-orientation').value}));if(id!==candidateSerial||t.id!==slotId||materialView!=='library')return;
  candidateData=data;setOptions('vp-category',data.facets.categories,'全部分类');setOptions('vp-tag',data.facets.tags,'全部标签');if(data.page>data.total_pages){candidatePage=data.total_pages;loadCandidates();return;}
  $('vp-candidate-count').textContent=`${data.total} 个`;drawCandidates();pages($('vp-candidate-pages'),data,n=>{candidatePage=n;loadCandidates();});
 }catch(e){if(id!==candidateSerial)return;$('vp-candidate-count').textContent='加载失败';$('vp-candidates').replaceChildren(E('div',e.message,'vp-grid-empty'),button('重试',loadCandidates));}
}
function drawCandidates(){if(!candidateData||candidateSlot!==slotId)return;const root=$('vp-candidates'),t=selectedSlot(),matched=candidateData.provider==='matched';root.replaceChildren();
 if(!candidateData.items.length){const message=matched?'没有匹配到可用素材。':candidateData.library_total===0?'剧情素材库还没有视频。请先导入素材。':mode==='recommended'?'没有符合时长的素材。可取消时长筛选。':'没有符合条件的素材。';root.append(E('div',message,'vp-grid-empty'));return;}
 for(const a of candidateData.items){const saved=t.selection?.asset_id===a.id,viewed=draft?.asset.id===a.id;const b=button('',()=>browse(a),'vp-candidate'+(viewed?' active':'')+(saved?' confirmed':''));b.setAttribute('aria-pressed',String(viewed));b.disabled=a.status!=='ready';b.title=a.name;const frame=E('div',null,'vp-candidate-frame');frame.append(cover(a),E('span',sec(a.metadata.duration_ms||0),'vp-card-duration'),E('span',orientationLabel(a),'vp-card-orientation'));if(saved)frame.append(E('span','当前使用','vp-card-current'));const info=E('div',null,'vp-candidate-info');info.append(E('strong',a.name,'vp-ellipsis'));const match=a._match, label=a.category||a.tags.slice(0,2).join(' · ');if(match)info.append(E('span',`${sec(match.source_start_ms)} – ${sec(match.source_end_ms)}`,'subtle vp-ellipsis'));else if(label)info.append(E('span',label,'subtle vp-ellipsis'));if(a.status!=='ready')info.append(E('span','素材缺失','vp-shot-state bad'));else if(!a.eligible)info.append(E('span','时长不足，可预览','vp-shot-state bad'));else if(a.used_in_project)info.append(E('span','本项目已使用','subtle'));b.append(frame,info);root.append(b);}
}
function planItems(){return visualJob?.status==='done'?(visualJob.result?.items||[]):[];}
function visualMatchReady(){if(!project||visualJob?.status!=='done')return false;const revisionOk=visualJob.revision===project.revision||visualJob.adopted_revision===project.revision;return revisionOk&&!visualJob.source_stale&&!visualJob.dependency_stale;}
function syncMatchAction(){
 const action=$('vp-match-start');if(!action||!project)return;
 const complete=Number(project.slot_count||0)>0&&Number(project.filled_count||0)===Number(project.slot_count||0),pending=['queued','running'].includes(visualJob?.status);
 if(complete){action.hidden=true;return;}
 action.hidden=false;action.disabled=pending||visualStarting||preprocessing;
 action.textContent=preprocessing?'准备素材…':preprocessPending?'检查素材':visualStarting?'准备中…':pending?'匹配中…':visualMatchReady()?'重新匹配整篇文案':visualJob?.status==='failed'?'重新匹配':'一键匹配整篇文案';
 action.onclick=preprocessPending?checkPreparedAssets:pending?()=>readVisual(visualJob.id):()=>startFullLibraryMatch();
}
function relatedItem(t){
 const items=planItems(),mapped=visualJob?.slot_mapping?.find(m=>m.slot_id===t.id);if(!visualMatchReady())return null;
 if(mapped)return items.find(i=>i.id===mapped.item_id)||null;
 return items.filter(i=>i.start_ms<t.end_ms&&t.start_ms<i.end_ms).sort((a,b)=>(Math.min(b.end_ms,t.end_ms)-Math.max(b.start_ms,t.start_ms))-(Math.min(a.end_ms,t.end_ms)-Math.max(a.start_ms,t.start_ms)))[0]||null;
}
function syncMaterialControls(){}
function switchLibrary(){
 if(!project||busy||visualApplying||previewOpening||!discardOK())return;
 if(composition)closeComposition();
 const item=planItems().find(i=>i.id===visualFocus);
 if(item&&(!visualStale()||visualJob.adopted_revision)){const mapped=visualJob.slot_mapping?.find(m=>m.item_id===item.id), slots=project.segments.flatMap(s=>s.slots.map(t=>({s,t})));const target=slots.find(x=>x.t.id===mapped?.slot_id)||slots.find(x=>x.t.start_ms<=item.start_ms&&item.start_ms<x.t.end_ms);if(target){segmentId=target.s.id;slotId=target.t.id;}}
 materialView='library';materialItem=null;++materialEpoch;candidatePage=1;render();
}
function openMatchMaterials(){
 if(!project||busy||visualApplying||previewOpening||!discardOK())return;
 const item=relatedItem(selectedSlot())||planItems().find(i=>i.candidates?.length)||planItems()[0];if(item)focusVisual(item);
}
function matchThumbnail(asset,c,img,caption,epoch){
 if(!asset.metadata?.preview&&!asset.path)return;
 const video=E('video');let finished=false,timer;
 const finish=()=>{if(finished)return;finished=true;clearTimeout(timer);video.onloadedmetadata=video.onseeked=video.onerror=null;video.pause();video.removeAttribute('src');video.load();};
 video.muted=true;video.preload='auto';video.playsInline=true;
 video.onloadedmetadata=()=>{if(finished||epoch!==materialEpoch||!img.isConnected){finish();return;}const time=(c.source_start_ms+c.source_end_ms)/2000;if(!Number.isFinite(time)||time<0||time>=video.duration){finish();return;}video.currentTime=time;};
 video.onseeked=()=>{try{if(!finished&&epoch===materialEpoch&&img.isConnected&&video.videoWidth>0){const canvas=E('canvas');canvas.width=Math.min(320,video.videoWidth);canvas.height=Math.round(canvas.width*video.videoHeight/video.videoWidth);canvas.getContext('2d').drawImage(video,0,0,canvas.width,canvas.height);img.src=canvas.toDataURL('image/jpeg',.8);caption.textContent='片段预览帧';}}catch(e){}finally{finish();}};
 video.onerror=finish;timer=setTimeout(finish,8000);video.src=media(asset.metadata.preview||asset.path);
}
function drawMatchMaterials(){
 if(materialView!=='matches')return;
 const item=planItems().find(i=>i.id===materialItem),root=$('vp-candidates'),epoch=++materialEpoch;
 syncMaterialControls();++candidateSerial;$('vp-candidate-pages').replaceChildren();root.replaceChildren();
 if(!item){$('vp-candidate-count').textContent='';root.append(E('div','请选择一段画面查看推荐。','vp-grid-empty'));return;}
 const items=planItems(),at=items.findIndex(i=>i.id===item.id),options=item.candidates||[],history=visualStale();
 const nav=$('vp-candidate-pages'),prev=button('上一镜头',()=>focusVisual(items[at-1])),next=button('下一镜头',()=>focusVisual(items[at+1]));prev.disabled=at<=0;next.disabled=at>=items.length-1;nav.append(prev,E('span',`${at+1} / ${items.length}`,'muted'),next);
 const context=$('vp-slot-context'),kind=item.kind==='fixed'?'已有画面':options.length?'推荐画面':'需要选择';
 context.replaceChildren(E('strong',`${kind} · ${sec(item.start_ms)} – ${sec(item.end_ms)}`),E('p',item.intent||item.reason||item.gap_reason||''));
 $('vp-candidate-count').textContent=options.length?`1 推荐 / ${options.length-1} 备选`:kind;
 if(history)$('vp-candidate-hint').textContent=visualJob.adopted_revision?'已使用的画面；仍可手动替换。':'历史结果仅供查看。';
 if(!options.length){const box=E('div',null,'vp-grid-empty');box.append(E('p',item.gap_reason||item.reason||(item.kind==='fixed'?'这段已经有画面。':'没有找到合适的画面。')));box.append(button('从素材库选择',switchLibrary));root.append(box);return;}
 options.forEach((c,index)=>{
  const slot=selectedSlot(),active=visualFocus===item.id?(visualChoices[item.id]||0)===index:!!(draft&&draft.asset.id===c.asset_id&&slot.start_ms>=item.start_ms&&slot.end_ms<=item.end_ms&&draft.start===c.source_start_ms+slot.start_ms-item.start_ms),b=button('',()=>{if(busy||visualApplying||previewOpening)return;focusVisual(item,index);},'vp-candidate vp-match-card'+(active?' active':''));
  b.setAttribute('aria-pressed',String(active));const frame=E('div',null,'vp-candidate-frame'),img=cover(null);frame.append(img,E('span',sec(c.source_end_ms-c.source_start_ms),'vp-card-duration'),E('span',index?'备选 '+index:'推荐','vp-card-orientation'));
  const info=E('div',null,'vp-candidate-info'),name=E('strong',c.asset_name||c.name||'正在读取素材…','vp-ellipsis'),caption=E('span','片段预览','subtle vp-match-thumb-note');info.append(name,E('span',`${sec(c.source_start_ms)} – ${sec(c.source_end_ms)}`,'subtle'),caption,E('p',c.reason||item.reason||item.intent||'','vp-match-reason'));
  if(c.quality_notes)info.append(E('p',String(c.quality_notes),'vp-match-quality'));
  b.append(frame,info);root.append(b);
  let request=materialAssets.get(c.asset_id);if(!request){request=UI.request('/api/production/assets/'+encodeURIComponent(c.asset_id));materialAssets.set(c.asset_id,request);request.catch(()=>{if(materialAssets.get(c.asset_id)===request)materialAssets.delete(c.asset_id);});}
  request.then(asset=>{if(epoch!==materialEpoch||!b.isConnected)return;name.textContent=asset.name||c.asset_id;b.title=name.textContent;if(asset.metadata?.cover)img.src=media(asset.metadata.cover);if(asset.status!=='ready'||(c.fingerprint&&asset.fingerprint&&c.fingerprint!==asset.fingerprint))info.append(E('span','素材有问题或已变化','vp-error'));else if(index<6&&!visualJob.source_stale)matchThumbnail(asset,c,img,caption,epoch);}).catch(()=>{if(epoch===materialEpoch&&b.isConnected)name.textContent=c.asset_name||c.asset_id+'（读取失败）';});
 });
}
function browse(a){if(composition||previewOpening||busy||a.status!=='ready')return;if(draft?.asset.id===a.id&&!a._match)return;if(!discardOK())return;const t=selectedSlot(),saved=t.selection;draft={asset:a,start:saved?.asset_id===a.id?saved.source_start_ms:Math.max(0,a.suggested_start_ms||0),source:a._match?'semantic':'library',changed:false};renderPreview(current(),t);drawCandidates();}
function renderPreview(s,t){
 visualFocus=null;++visualPreviewEpoch;$('vp-segtime').textContent=`镜头 ${s.position+1}.${t.position+1}`;
 disposePlayer();const root=$('vp-preview'),footer=$('vp-preview-footer');root.replaceChildren();footer.replaceChildren();const saved=t.selection;
 const overview=E('div',null,'vp-current-selection');overview.append(E('div',`时长 ${sec(t.duration_ms)}`,'subtle'));
 if(saved){const line=E('div',null,'vp-current-line');line.append(E('strong',saved.asset.name,'vp-ellipsis'),E('span',shotLabel(t),'vp-shot-state '+(saved.status==='ready'?'ready':'bad')));overview.append(line);const savedRow=E('div',null,'vp-saved-row');savedRow.append(E('div',`已保存：${sec(saved.source_start_ms)} – ${sec(saved.source_end_ms)}`,'subtle'));const tools=E('div',null,'vp-compact-tools');tools.append(button('恢复已选',()=>{if(busy||!discardOK())return;resetDraft(t);renderPreview(s,t);drawCandidates();}),button('清空',()=>{if(confirm('清空当前镜头？后续镜头的时间位置不变。'))edit('clear_asset',argsFor(s,t));},'danger'));tools.lastChild.setAttribute('aria-label','清空镜头');savedRow.append(tools);overview.append(savedRow);}
 root.append(overview);
 if(!draft){root.append(E('div','选择片段','vp-video-empty'));return;}
 const d=draft,a=d.asset,total=Number(a.metadata.duration_ms)||0,target=t.duration_ms,maxStart=Math.max(0,total-target);d.eligible=a.status==='ready'&&total>=target;d.playable=false;d.start=Math.max(0,Math.min(d.start,maxStart));
 const title=E('div',null,'vp-preview-title');title.append(E('strong',a.name,'vp-ellipsis'),E('span',`${orientationLabel(a)} · ${sec(total)}`,'subtle'));root.append(title);
 if(a.status!=='ready'){root.append(E('div','原始素材或预览文件缺失，请在剧情素材库重新关联，或选择其他素材。','vp-grid-empty'));return;}
 const video=E('video',null,'vp-player');player=video;video.controls=true;video.muted=true;video.defaultMuted=true;video.playsInline=true;video.preload='metadata';video.src=media(a.metadata.preview||a.path);if(a.metadata.cover)video.poster=media(a.metadata.cover);root.append(video);
 const state=E('p','正在读取视频…','subtle vp-play-state');state.setAttribute('role','status');root.append(state);
 const actions=E('div',null,'vp-compact-tools');const raw=button('播放原素材',()=>{stopClip();video.currentTime=0;video.play().catch(e=>state.textContent='播放失败：'+e.message);});const part=button('预览截取片段',()=>{if(!d.playable||!d.eligible)return;stopClip();video.pause();video.currentTime=d.start/1000;const end=(d.start+target)/1000,epoch=clipEpoch;const tick=()=>{if(player!==video||epoch!==clipEpoch||video.paused)return;if(video.currentTime>=end||video.ended){video.pause();if(video.currentTime>end)video.currentTime=Math.min(end,video.duration);stopClip();return;}clipFrame=requestAnimationFrame(tick);};video.play().then(()=>{if(player===video&&epoch===clipEpoch&&!video.paused)clipFrame=requestAnimationFrame(tick);}).catch(e=>state.textContent='播放失败：'+e.message);});raw.disabled=part.disabled=true;actions.append(raw,part);root.append(actions);
 if(!d.eligible){const warning=E('p',`素材只有 ${sec(total)}，无法填充 ${sec(target)} 的镜头。请选择更长素材或拆分镜头。`,'vp-warning');root.append(warning);}
 const trim=E('div',null,'vp-trim');const trimTitle=E('div',null,'vp-trim-title');trimTitle.append(E('strong','截取区间'));trim.append(trimTitle);
 const strip=E('div',null,'vp-filmstrip');const image=E('img');image.alt='原视频等时间间隔缩略帧';image.src=api+'/filmstrip?'+UI.qs({asset_id:a.id});const filmStatus=E('span','正在提取缩略帧…','vp-film-status');image.onload=()=>filmStatus.hidden=true;image.onerror=()=>{filmStatus.textContent='缩略帧加载失败，仍可通过时间输入裁剪';image.hidden=true;};const band=E('div',null,'vp-trim-band');band.setAttribute('aria-hidden','true');band.append(E('span',null,'vp-trim-handle left'),E('span',null,'vp-trim-handle right'));strip.append(image,filmStatus,band);trim.append(strip);
 const ticks=E('div',null,'vp-trim-ticks');for(const n of [0,total/2,total])ticks.append(E('span',sec(Math.round(n))));trim.append(ticks);
 const range=E('input');range.type='range';range.min='0';range.max=String(maxStart);range.step='1';range.setAttribute('aria-label','截取入点（毫秒）');range.disabled=!d.eligible||maxStart===0;trim.append(range);
 const form=E('div',null,'vp-trim-form');const input=(label)=>{const l=E('label',label),x=E('input');x.type='number';x.step='.001';x.min='0';x.max=String(total/1000);x.disabled=!d.eligible;l.append(x);form.append(l);return x;};const startInput=input('入点（秒）'),endInput=input('出点（秒）');const length=E('div',null,'vp-trim-length');length.append(E('span','截取时长','subtle'),E('strong',d.eligible?sec(target):'不足'));form.append(length);trim.append(form);root.append(trim);
 const pending=E('p','','subtle');footer.append(pending);const use=button('确认使用此片段',async()=>{if(!d.playable||!d.eligible||busy)return;await edit('select_asset',{...argsFor(s,t),asset_id:a.id,source_start_ms:d.start,source_end_ms:d.start+target,candidate_source:d.source},true);},'primary vp-use');use.id='vp-use';footer.append(use);
 function unchanged(){return saved?.asset_id===a.id&&saved.source_start_ms===d.start&&saved.source_end_ms===d.start+target&&saved.status==='ready';}
 function refresh(){const left=total?100*d.start/total:0,width=total?100*Math.min(target,total)/total:0;band.style.left=left+'%';band.style.width=width+'%';band.classList.toggle('disabled',!d.eligible);range.value=String(d.start);startInput.value=(d.start/1000).toFixed(3);endInput.value=((d.eligible?d.start+target:total)/1000).toFixed(3);pending.textContent=unchanged()?'':d.changed?'待保存':'';use.textContent=unchanged()?'已确认使用':saved?'确认替换当前镜头':'确认使用此片段';use.disabled=busy||!d.eligible||!d.playable||unchanged();}
 function seek(){if(video.readyState>=1){stopClip();video.pause();video.currentTime=Math.min(d.start/1000,video.duration||d.start/1000);}}
 function change(v,doSeek=true){if(!d.eligible||busy)return;const next=Math.max(0,Math.min(maxStart,Math.round(v)));if(next!==d.start){d.start=next;d.changed=true;}refresh();if(doSeek)seek();}
 range.oninput=()=>change(Number(range.value));
 function entered(field,offset){if(!field.value||!Number.isFinite(Number(field.value))){refresh();return;}const value=Math.round(Number(field.value)*1000)-offset;if(value<0||value>maxStart){state.textContent='截取区间超出素材边界，请重新输入。';refresh();return;}state.textContent='';change(value);}
 startInput.onchange=()=>entered(startInput,0);endInput.onchange=()=>entered(endInput,target);
 let dragging=null;strip.onpointerdown=e=>{if(!d.eligible||!maxStart||busy||e.button!==0)return;const rect=strip.getBoundingClientRect();const at=(e.clientX-rect.left)/rect.width*total;dragging={id:e.pointerId,offset:at>=d.start&&at<=d.start+target?at-d.start:target/2};strip.setPointerCapture(e.pointerId);change(at-dragging.offset,false);e.preventDefault();};strip.onpointermove=e=>{if(!dragging||dragging.id!==e.pointerId)return;const rect=strip.getBoundingClientRect();change((e.clientX-rect.left)/rect.width*total-dragging.offset,false);};const finish=e=>{if(!dragging||dragging.id!==e.pointerId)return;dragging=null;seek();};strip.onpointerup=finish;strip.onpointercancel=finish;strip.onlostpointercapture=finish;
 video.addEventListener('loadedmetadata',()=>{if(player!==video)return;d.playable=true;raw.disabled=false;part.disabled=!d.eligible;state.textContent='';refresh();seek();});video.addEventListener('error',()=>{if(player!==video)return;d.playable=false;raw.disabled=part.disabled=true;state.textContent='视频无法播放，请检查素材或重新关联。';refresh();});video.addEventListener('pause',()=>{if(video.paused)stopClip();});refresh();
}
function renderTimeline(s,t){
 const root=$('vp-timeline'),scroll=root.scrollLeft;root.replaceChildren();const wrap=E('div',null,'vp-track-wrap');root.append(wrap);timelineMarker=null;const width=Math.min(1000000,Math.max(root.clientWidth-72,project.duration_ms/1000*38)),scale=width/project.duration_ms;
 const track=(label)=>{const row=E('div',null,'vp-track'),b=E('div',null,'vp-track-body');b.style.width=width+'px';row.append(E('div',label,'vp-track-label'),b);wrap.append(row);return b;};
 const ruler=track('时间'),step=Math.max(1000,Math.ceil(project.duration_ms/1000/Math.max(2,width/75))*1000);for(let ms=0;ms<=project.duration_ms;ms+=step){const tick=E('span',sec(ms),'vp-tick');tick.style.left=(ms*scale)+'px';ruler.append(tick);}const a=track('文案'),b=track('画面');wrap.style.width=(width+74)+'px';timelineScale=scale;
 if(composition){ruler.classList.add('vp-scrub-ruler');ruler.title='点击定位成片播放时间';ruler.onclick=e=>{const r=ruler.getBoundingClientRect();composition.seek(Math.round((e.clientX-r.left)/scale));};timelineMarker=E('div',null,'vp-playhead');timelineMarker.setAttribute('aria-hidden','true');wrap.append(timelineMarker);}
 for(const seg of project.segments){const block=button(`${seg.position+1} · ${sec(seg.duration_ms)}`,()=>select(seg),'vp-block'+(seg.id===s.id?' active':''));block.dataset.segmentId=seg.id;block.title=seg.text;block.style.width=seg.duration_ms*scale+'px';a.append(block);for(const slot of seg.slots){const cell=button('',()=>select(seg,slot),'vp-block slot'+(slot.selection?' filled':'')+(slot.selection&&slot.selection.status!=='ready'?' invalid':'')+(slot.id===t.id?' active':''));cell.dataset.slotId=slot.id;cell.style.width=slot.duration_ms*scale+'px';if(slot.selection)cell.append(cover(slot.selection.asset));cell.append(E('span',`${seg.position+1}.${slot.position+1} · ${sec(slot.duration_ms)}`));cell.title=slot.selection?`${slot.selection.asset.name} · ${sec(slot.selection.source_start_ms)} – ${sec(slot.selection.source_end_ms)}`:'未选画面 · '+sec(slot.duration_ms);b.append(cell);}}
 renderVisualTrack(track,scale);root.scrollLeft=scroll;if(composition){paintPlayhead(composition.position,true);return;}const target=b.querySelector('.active');if(target){const r=target.getBoundingClientRect(),l=root.getBoundingClientRect();if(r.right>l.right)root.scrollLeft+=r.right-l.right+8;else if(r.left<l.left+62)root.scrollLeft-=l.left+62-r.left;}
}
// The preview is a read-only view of the latest persisted revision, never of a trim draft.
const clock=ms=>{const n=Math.max(0,Math.floor(ms));const h=Math.floor(n/3600000),m=Math.floor(n/60000)%60,s=Math.floor(n/1000)%60;return (h?String(h).padStart(2,'0')+':':'')+String(m).padStart(2,'0')+':'+String(s).padStart(2,'0')+'.'+String(n%1000).padStart(3,'0');};
function paintPlayhead(ms,follow=false){
 if(!timelineMarker)return;const root=$('vp-timeline'),x=62+ms*timelineScale;timelineMarker.style.left=x+'px';
 if(follow){const local=x-root.scrollLeft;if(local>root.clientWidth-18)root.scrollLeft=x-root.clientWidth+30;else if(local<62)root.scrollLeft=Math.max(0,x-62);}
}
function updateComposition(v){
 if(!composition)return;
 const shot=v.shot;
 $('vp-comp-play').textContent=v.playing?'暂停':v.state==='ended'?'重新播放':v.state==='error'?'重试播放':'播放';
 $('vp-comp-prev').disabled=v.index<=0;$('vp-comp-next').disabled=v.index>=composition.plan.shots.length-1;
 if(speedSelect&&document.activeElement!==speedSelect)speedSelect.value=String(v.speed||1);
 if(!scrubbing){$('vp-comp-seek').value=String(Math.round(v.position));$('vp-comp-clock').textContent=clock(v.position)+' / '+clock(v.duration);paintPlayhead(v.position,true);}
 if(shot&&previewIndex!==v.index){
  previewIndex=v.index;segmentId=shot.segment.id;slotId=shot.slot.id;renderSegments(shot.segment,shot.slot);
  for(const cell of $('vp-timeline').querySelectorAll('[data-segment-id],[data-slot-id]'))cell.classList.toggle('active',cell.dataset.segmentId===segmentId||cell.dataset.slotId===slotId);
  $('vp-comp-shot').textContent=`第 ${shot.segment.position+1} 段 · 镜头 ${shot.slot.position+1} · ${sec(shot.slot.duration_ms)}`;
  $('vp-comp-text').textContent=shot.segment.text;
  $('vp-comp-source').textContent=shot.kind==='video'?`${shot.asset.name} · ${sec(shot.sourceStart)} – ${sec(shot.sourceEnd)}`:shot.kind==='empty'?'未选画面 · 保留空白时长':'素材有问题 · 保留空白时长';
 }
 const messages={idle:'准备预览',loading:'正在载入素材并定位截取入点…',ready:'已定位，可继续播放',playing:'正在播放',buffering:'正在缓冲，成片时间暂停推进…',gap:v.playing?'正在播放空白/异常镜头':'空白/异常镜头，已暂停',ended:'预览结束',error:v.error};
 const state=$('vp-comp-state');const text=messages[v.state]||'';if(state.textContent!==text)state.textContent=text;state.classList.toggle('vp-warning',v.state==='error'||v.state==='gap');
}
function setCompositionMode(active){
 $('vp-composition').hidden=!active;document.querySelector('.vp-candidates').hidden=active;document.querySelector('.vp-preview').hidden=active;$('vp-inspector').hidden=active;
 document.body.classList.toggle('vp-composing',active);$('vp-composition-toggle').textContent=active?'返回选片':'成片预览';$('vp-rename').disabled=active;renderWorkflowState();
 $('vp-timeline-note').textContent=active?'点击刻度、文案或画面定位 · 播放指针同步':'文案轨 / 画面轨 · 点击镜头定位';
}
async function openComposition(){
 if(busy||previewOpening||!project||!discardOK())return;previewOpening=true;$('vp-composition-toggle').disabled=true;disposePlayer();
 try{
  const latest=await UI.request(api+'/'+encodeURIComponent(project.id));const plan=VideoComposition.build(latest);project=latest;render();disposePlayer();draft=null;candidateSerial++;previewIndex=-1;setCompositionMode(true);
  $('vp-comp-revision').textContent='项目版本 '+project.revision;$('vp-comp-seek').max=String(plan.duration);
  const empty=plan.shots.filter(x=>x.kind==='empty'),invalid=plan.shots.filter(x=>x.kind==='invalid'),missing=[...empty,...invalid].reduce((n,x)=>n+x.end-x.start,0);
  const summary=$('vp-comp-summary');summary.textContent=missing?`已选 ${plan.shots.length-empty.length-invalid.length}/${plan.shots.length} · ${empty.length} 个未选、${invalid.length} 个有问题 · 缺少 ${sec(missing)} 画面`:`全部 ${plan.shots.length} 个画面已选 · 总时长 ${sec(plan.duration)}`;summary.classList.toggle('vp-comp-incomplete',missing>0);
  composition=new VideoComposition.Player({plan,host:$('vp-comp-frame'),mediaUrl:media,onUpdate:updateComposition});renderTimeline(current(),selectedSlot());composition.seek(0,{resume:false});status('');
 }catch(e){if(composition){composition.dispose();composition=null;}setCompositionMode(false);render();status('无法打开成片预览：'+e.message,true);}finally{previewOpening=false;$('vp-composition-toggle').disabled=false;}
}
function closeComposition(){if(!composition)return;composition.dispose();composition=null;previewIndex=-1;scrubbing=false;setCompositionMode(false);render();}
$('vp-composition-toggle').onclick=()=>composition?closeComposition():openComposition();
$('vp-comp-play').onclick=()=>{if(!composition)return;composition.playing?composition.pause():composition.play();};
$('vp-comp-prev').onclick=()=>{if(composition&&composition.index>0)composition.seek(composition.plan.shots[composition.index-1].start);};
$('vp-comp-next').onclick=()=>{if(composition&&composition.index<composition.plan.shots.length-1)composition.seek(composition.plan.shots[composition.index+1].start);};
const seekBar=$('vp-comp-seek');
seekBar.onpointerdown=()=>{if(!composition)return;scrubResume=composition.playing;composition.pause();scrubbing=true;};
seekBar.oninput=()=>{if(!composition)return;const pos=Number(seekBar.value);$('vp-comp-clock').textContent=clock(pos)+' / '+clock(composition.plan.duration);paintPlayhead(pos,true);};
seekBar.onchange=()=>{if(!composition)return;const pos=Number(seekBar.value),resume=scrubbing?scrubResume:composition.playing;scrubbing=false;composition.seek(pos,{resume});};
seekBar.onpointerup=()=>{setTimeout(()=>{if(scrubbing&&composition){const pos=Number(seekBar.value);scrubbing=false;composition.seek(pos,{resume:scrubResume});}},0);};
seekBar.onpointercancel=()=>{if(scrubbing){scrubbing=false;if(composition){updateComposition(composition.snapshot());if(scrubResume)composition.play();}}};
document.addEventListener('visibilitychange',()=>{if(document.hidden&&composition)composition.pause();});
$('vp-fit-only').onchange=()=>{mode=$('vp-fit-only').checked?'recommended':'all';candidatePage=1;loadCandidates();};
const queryAssets=()=>{candidatePage=1;loadCandidates();};$('vp-asset-query').onclick=queryAssets;$('vp-asset-search').onkeydown=e=>{if(e.key==='Enter')queryAssets();};$('vp-category').onchange=queryAssets;$('vp-tag').onchange=queryAssets;$('vp-orientation').onchange=queryAssets;
$('vp-new').onclick=()=>createDialog();$('vp-query').onclick=()=>{page=1;list();};$('vp-scope').onchange=$('vp-store').onchange=()=>$('vp-query').click();$('vp-reset').onclick=()=>{$('vp-search').value='';$('vp-scope').value='';$('vp-store').value='';$('vp-query').click();};$('vp-refresh').onclick=list;$('vp-search').onkeydown=e=>{if(e.key==='Enter'){page=1;list();}};
$('vp-full').onclick=()=>{const body=E('div',null,'vp-form');body.append(E('pre',project.script));UI.openDrawer('文案全文（创建时快照）',body,[{label:'关闭',onclick:UI.closeDrawer}]);};
$('vp-task-records').onclick=()=>openProjectTaskRecords();
$('vp-back').onclick=event=>{if(busy){event.preventDefault();UI.toast('正在保存，请稍后再返回',true);return;}if(!discardOK())event.preventDefault();};
$('vp-rename').onclick=()=>{const body=E('div',null,'vp-form'),input=E('input');input.value=project.name;input.maxLength=200;body.append(input);UI.openDrawer('重命名项目',body,[{label:'取消',onclick:UI.closeDrawer},{label:'保存',primary:true,onclick:async()=>{if(await edit('rename',{name:input.value}))UI.closeDrawer();}}]);};
// Stage 05: export is independent of editing and uses a saved revision snapshot.
async function openExport(){
 if(!project||busy||previewOpening)return;
 if(dirty()&&!confirm('尚未确认的裁剪不会纳入导出。本次仅导出已保存的镜头，继续？'))return;
 composition?.pause();player?.pause();
 const root=E('div',null,'vp-export-dialog'), check=E('div',null,'vp-export-check'), msg=E('p','','vp-export-message'), history=E('div',null,'vp-export-history'), pager=E('div',null,'vp-pages');
 const start=button('开始导出',()=>submit(),'primary'),refresh=button('重新检查',()=>loadCheck()), tools=E('div',null,'vp-tools');
 tools.append(refresh,button('读取导出结果',()=>loadHistory()),start);start.disabled=true;
 root.append(E('p',(project.aspect_ratio==='16:9'?'16:9 横屏':'9:16 竖屏')+' · MP4','muted'),check,tools,msg,E('h3','导出历史'),history,pager);
 let ready=null,submitting=false,loading=false,historyPage=1,checkSerial=0,historySignature='';
 const endpoint=api+'/'+encodeURIComponent(project.id), labels={queued:'排队中',running:'渲染中',done:'已完成',failed:'失败',interrupted:'已中断',missing:'成片缺失'};
 const sync=()=>{start.disabled=submitting||!ready?.ready||ready.revision!==project.revision;};
 async function loadCheck(){const n=++checkSerial;ready=null;sync();check.replaceChildren(E('p','正在检查已保存的项目…','muted'));try{const result=await UI.request(endpoint+'/export-check');if(n!==checkSerial||!root.isConnected)return;ready=result;check.replaceChildren(E('strong',`项目版本 V${result.revision} · ${sec(result.duration_ms)} · ${result.total_frames} 帧`));if(result.revision!==project.revision){check.append(E('p','项目已在其他页面修改，请刷新工作台后再导出。','vp-error'));}else if(result.ready){check.append(E('p',`全部 ${result.shot_count} 个镜头通过基础校验。渲染时还会核对实际源文件。`,'vp-export-ok'));}else{for(const issue of result.issues){const row=E('div',null,'vp-export-issue');row.append(E('span',issue.label+'：'+issue.error));if(issue.slot_id){row.append(button('定位',()=>{UI.closeDrawer();if(composition)closeComposition();const s=project.segments.find(x=>x.id===issue.segment_id),t=s?.slots.find(x=>x.id===issue.slot_id);if(s&&t)select(s,t);}));}check.append(row);}}sync();}catch(e){if(n===checkSerial){check.replaceChildren(E('p','检查失败：'+e.message,'vp-error'));}}}
 async function loadHistory(){if(loading||!root.isConnected)return;loading=true;try{const data=await UI.request(endpoint+'/exports?'+UI.qs({page:historyPage}));if(!root.isConnected)return;const signature=JSON.stringify(data);if(signature===historySignature)return;historySignature=signature;history.replaceChildren();if(!data.items.length)history.append(E('p','暂无导出记录','muted'));for(const job of data.items){const card=E('article',null,'vp-export-job'),head=E('div',null,'vp-export-job-head');head.append(E('strong',`V${job.revision} · ${labels[job.status]||job.status}`),E('span',UI.formatDate(job.created_at),'subtle'));card.append(head,E('p',`${job.project_name} · ${job.aspect_ratio||"16:9"} · ${job.width||1920}×${job.height||1080} · ${(job.total_frames/30).toFixed(3)}s · ${job.shot_count} 个镜头${job.revision!==project.revision?' · 历史版本':''}`,'muted'));if(['queued','running'].includes(job.status)){const bar=E('progress');bar.max=100;bar.value=job.progress;bar.setAttribute('aria-label','真实渲染进度');card.append(bar,E('p',`${job.progress}% · ${job.stage}`,'subtle'));}else if(job.status==='done'){const link=E('a','下载 MP4','vp-export-download');link.href=job.download_url;link.setAttribute('download','');const actions=E('div',null,'vp-tools');actions.append(link,E('span',`${(job.output_size/1048576).toFixed(1)} MB`,'muted'));card.append(actions);}else{card.append(E('p',job.error||job.stage,'vp-error'),button('重新导出当前版本',()=>{historyPage=1;submit();}));}history.append(card);}pages(pager,data,n=>{historyPage=n;loadHistory();});}catch(e){historySignature='';history.replaceChildren(E('p','读取导出记录失败：'+e.message,'vp-error'));}finally{loading=false;}}
 async function submit(){if(submitting||!ready?.ready||ready.revision!==project.revision)return;submitting=true;sync();msg.textContent='正在提交导出任务…';try{const job=await UI.request(endpoint+'/exports',{method:'POST',body:{revision:ready.revision}});msg.textContent=`任务已提交（V${job.revision}），关闭窗口或继续编辑不会取消任务。`;historyPage=1;await loadHistory();}catch(e){msg.textContent='提交失败：'+e.message;await loadCheck();}finally{submitting=false;sync();}}
 UI.openDrawer('导出视频',root,[{label:'关闭',onclick:UI.closeDrawer}]);await Promise.all([loadCheck(),loadHistory()]);
}
var speedSelect=$('vp-comp-speed');
speedSelect.onchange=()=>{if(composition)composition.setSpeed(Number(speedSelect.value));};
$('vp-export').onclick=openExport;
async function openJianying(){
 if(!project)return;
 if(dirty()&&!confirm('尚未确认的裁剪不会写入剪映。本次仅导出已保存的镜头，继续？'))return;
 composition?.pause();player?.pause();
 const root=E('div',null,'vp-export-dialog'),box=E('div',null,'vp-export-check'),msg=E('p','','vp-export-message');
 msg.textContent='正在把当前工程写入剪映草稿…';
 const go=button('导出并打开剪映',()=>submit(),'primary'),again=button('再导出一份',()=>submit(),'primary');
 go.disabled=true;again.hidden=true;
 root.append(E('p','会写入剪映草稿库并在剪映里打开：每个镜头是可拖动的视频片段，配音和背景音乐是独立音轨，字幕是可直接改的文字。','muted'),box,msg,E('div',null,'vp-tools'));
 const tools=root.querySelector('.vp-tools');tools.append(go);
 UI.openDrawer('导出到剪映',root,[{label:'关闭',onclick:UI.closeDrawer}]);
 let timer=null;
 function stop(){if(timer){clearTimeout(timer);timer=null;}}
 function render(job){
  const head=E('strong',`${job.status==='done'?'已完成':job.status==='failed'?'失败':'进行中'} · ${job.stage||''}`);
  box.replaceChildren(head);
  if(job.status==='done'){
   if(job.draft_name)box.append(E('p',`草稿「${job.draft_name}」 · ${job.shots} 个镜头 · ${(job.duration_ms/1000).toFixed(2)}s${job.narration?' · 含配音':''}${job.music?' · 含背景音乐':''}${job.subtitles?' · '+job.subtitles+' 条字幕':''}`));
   if(job.launched)box.append(E('p','剪映已启动，可在首页打开该草稿继续编辑。','vp-export-ok'));
   else if(job.reason)box.append(E('p',job.reason,'vp-error'));
   if(job.folder)box.append(E('p','草稿位置：'+job.folder,'subtle'));
   msg.textContent='';
   go.hidden=true;again.hidden=false;
  }else if(job.status==='failed'){
   box.append(E('p',job.error||'写入失败','vp-error'));
   msg.textContent='';
  }else{
   msg.textContent='正在生成配音与草稿，请稍候…';
  }
  sync();
 }
 function sync(){go.disabled=Boolean(timer)||go.hidden;again.disabled=Boolean(timer)&&!again.hidden;}
 async function poll(id){
  stop();
  try{
   const job=await UI.request(endpoint+'/jianying-drafts/'+encodeURIComponent(id),{cache:'no-store'});
   if(!root.isConnected){stop();return;}
   render(job);
   if(job.status==='queued'||job.status==='running')timer=setTimeout(()=>poll(id),1200);
  }catch(e){msg.textContent='读取进度失败：'+e.message;timer=setTimeout(()=>poll(id),3000);}
 }
 async function submit(){
  stop();go.disabled=again.disabled=true;go.hidden=false;again.hidden=true;box.replaceChildren();msg.textContent='正在提交…';
  try{const job=await UI.request(endpoint+'/jianying-drafts',{method:'POST',body:{}});render(job);poll(job.id);}
  catch(e){msg.textContent='提交失败：'+e.message;sync();}
 }
}
$('vp-jianying').onclick=openJianying;
async function openProjectTaskRecords(projectId=project?.id){
 if(!projectId)return;
 const endpoint=api+'/'+encodeURIComponent(projectId),name=project?.id===projectId?(project.name||project.title||projectId):(visibleProjects.find(p=>p.id===projectId)?.name||projectId);
 UI.openTaskDialog({scope:'video-project',title:'任务进度',search:true,endpoint,extraStatuses:[['missing','成片缺失']],async loadData(url,params){
   const [plans,first]=await Promise.all([UI.request(url+'/visual-plans',{cache:'no-store'}),UI.request(url+'/exports?page=1',{cache:'no-store'})]);
   const exports=[...first.items];for(let p=2;p<=first.total_pages;p++){const more=await UI.request(url+'/exports?page='+p,{cache:'no-store'});exports.push(...more.items)}
   const rows=[];for(const [items,type] of [[plans.items||[],'匹配整篇文案'],[exports,'导出视频']])for(const item of items){const detail=[`V${item.revision}`];if(item.matched_count!=null)detail.push(`找到 ${item.matched_count} 个素材`);if(item.gap_count)detail.push(`${item.gap_count} 个空位`);if(item.shot_count!=null)detail.push(`${item.shot_count} 个镜头`);if(['queued','running'].includes(item.status)&&item.progress!=null)detail.push(`${item.progress}%`);rows.push({...item,object_name:name,object_id:projectId,task_type:type,detail:detail.join(' · '),completed_at:item.completed_at||item.finished_at||(!['queued','running'].includes(item.status)?item.updated_at:null)})}
   const term=String(params.q||'').toLowerCase();const filtered=rows.filter(i=>(!params.status||i.status===params.status)&&(!term||[i.object_name,i.object_id,i.task_type,i.detail,i.stage,i.error,i.id].some(v=>String(v??'').toLowerCase().includes(term)))).sort((a,b)=>String(b.created_at||'').localeCompare(String(a.created_at||'')));
   return UI.localPage(filtered,Number(params.page),Number(params.page_size));
 },renderStage(stage,item){if(item.detail)stage.append(E('div',item.detail,'entity-sub'));if(item.download_url&&item.status==='done'){const link=E('a','下载 MP4');link.href=item.download_url;link.setAttribute('download','');stage.append(link)}}});
}
let resizeFrame=0;window.addEventListener('resize',()=>{cancelAnimationFrame(resizeFrame);resizeFrame=requestAnimationFrame(()=>{if(project)renderTimeline(current(),selectedSlot());});});
window.addEventListener('pagehide',()=>{composition?.pause();});
window.addEventListener('beforeunload',e=>{if(dirty()||busy){e.preventDefault();e.returnValue='';}});
// Visual planning shares the saved project and existing editing/preview pipeline.
let visualFocus=null;
let visualJob=null, visualChoices={}, visualRequest=null, visualRequestSignature='', visualAdoptRequest=null, visualAdoptSignature='', visualApplying=false, visualAutoApply=false, visualPreviewEpoch=0, visualStarting=false, preprocessing=false, preprocessPending=false;
const visualEndpoint=()=>api+'/'+project.id+'/visual-plans';
const visualPanel=E('div',null,'vp-inline-plan');visualPanel.id='vp-visual-panel';
const visualHead=E('div',null,'vp-visual-head'),visualState=E('span','','muted'),visualVersions=E('select');visualVersions.setAttribute('aria-label','画面查找历史');
visualState.setAttribute('role','status');visualState.setAttribute('aria-live','polite');
const visualGenerate=button('自动找画面',()=>visualJob&&['queued','running'].includes(visualJob.status)?readVisual(visualJob.id):startFullLibraryMatch(),'primary'),visualApply=button('使用这些画面',()=>adoptVisual(),'primary');visualApply.hidden=true;
const contentFind=button('按文案找片段',()=>{
 const revision=project.revision;
 ContentSearch.open({script:project.script,projectId:project.id,projectSnapshot:{script:project.script,duration_ms:project.duration_ms,segments:project.segments.map(s=>({id:s.id,text:s.text,duration_ms:s.duration_ms}))},onChoose:async(c,unit,asset)=>{
  if(project.revision!==revision)throw new Error('项目已变化，请重新打开文案找片段');
  if(!discardOK())return false;
  if(composition)closeComposition();
  let offset=0;const segments=project.segments.filter(s=>{const start=offset;offset+=Array.from(s.text).length;return Number.isInteger(unit.start_char)?start<unit.end_char&&unit.start_char<offset:unit.original_text.includes(s.text);});
  const segment=segments.find(s=>s.slots.some(t=>!t.selection&&t.duration_ms<=c.end_ms-c.start_ms))||current();
  const slot=segment.slots.find(t=>!t.selection&&t.duration_ms<=c.end_ms-c.start_ms);
  if(!slot)throw new Error('请先在工作台拆分待选镜头，使时长不超过候选片段，再使用此片段');
  segmentId=segment.id;slotId=slot.id;render();
  draft={asset,start:c.start_ms,source:'semantic',changed:false};renderPreview(segment,slot);
  return true;
 }});
});
const visualSettings=button('设置',()=>visualDialog());
const visualMore=E('details',null,'studio-menu vp-visual-more'),visualMoreSummary=E('summary','更多'),visualMoreBody=E('div',null,'vp-visual-more-body');visualMoreBody.append(visualSettings,visualVersions);visualMore.append(visualMoreSummary,visualMoreBody);
const visualTools=E('div',null,'vp-tools');visualTools.append(visualGenerate,visualApply,visualMore);visualHead.append(E('h2','画面','vp-visual-title'),visualState,visualTools);const filterMenu=document.querySelector('.vp-filter-menu');if(filterMenu)filterMenu.open=true;
const visualBody=E('div',null,'vp-visual-body');visualPanel.append(visualHead,visualBody);visualState.textContent='未开始';visualVersions.hidden=true;
visualVersions.onchange=()=>readVisual(visualVersions.value);
visualGenerate.title='根据文案自动寻找素材';
function canStartVisual(){
 if(!project||busy||visualApplying||visualStarting||['queued','running'].includes(visualJob?.status)||!discardOK())return false;
 if(project.slot_count>0&&project.filled_count===project.slot_count){UI.toast('所有画面都已经选好了。要重新选择，请先清空需要更换的画面。',true);return false;}
 return true;
}
async function fullLibraryAssetIds(){
 const orientation=project.aspect_ratio==='9:16'?'portrait':'landscape',label=orientation==='portrait'?'竖屏':'横屏';
 const ids=new Set(),assets=[];let expectedTotal=null;
 const endpoint='/api/production/assets?page_size=100&for_video=1&orientation='+orientation+'&store_id='+encodeURIComponent(project.store_id||'');
 const first=await UI.request(endpoint);
 const add=data=>{if(!Array.isArray(data.items))throw new Error('素材库返回异常，无法确认全库范围');assets.push(...data.items);for(const a of data.items){if(typeof a.id!=='string'||!a.id)throw new Error('素材库存在无效标识');ids.add(a.id);}};
 add(first);expectedTotal=first.total;
 if(expectedTotal>10000)throw new Error('素材太多，暂时无法一次处理。');
 for(let n=2;n<=first.total_pages;n++){const data=await UI.request(endpoint+'&page='+n);if(expectedTotal!=null&&data.total!==expectedTotal)throw new Error('素材库发生变化，请重新开始。');add(data);}
 if(expectedTotal!=null&&ids.size!==expectedTotal)throw new Error('素材库发生变化，请重新开始。');
 if(!ids.size)throw new Error('请先导入'+label+'素材，再开始匹配。');
 if(ids.size>10000)throw new Error('素材太多，暂时无法一次处理。');
 return {ids:[...ids].sort(),assets};
}
async function preprocessAssets(assets){
 if(preprocessing)return false;
 const pending=assets.filter(a=>a.status==='ready'&&a.visual_status!=='done');if(!pending.length)return true;
 if(!confirm(`先分析 ${pending.length} 个素材？`))return false;
 preprocessing=true;preprocessPending=true;syncMatchAction();visualGenerate.disabled=true;visualSettings.disabled=true;visualState.textContent=`正在准备素材 · ${pending.length}`;visualBody.replaceChildren();
 try{
  let failed=0;for(let i=0;i<pending.length;i+=20){const data=await UI.request('/api/production/visual-runs',{method:'POST',body:{asset_ids:pending.slice(i,i+20).map(a=>a.id),use_references:true}});failed+=(data.items||[]).filter(item=>item.error).length;}
  visualState.textContent=failed?`已开始 · ${failed} 个失败`:'已开始准备素材';visualBody.replaceChildren(button('刷新状态',checkPreparedAssets,'primary'));syncMatchAction();
  return true;
 }catch(e){preprocessPending=false;visualGenerate.disabled=false;visualSettings.disabled=false;visualState.textContent='准备失败';const retry=button('重试',async()=>{const library=await fullLibraryAssetIds();preprocessAssets(library.assets);},'primary');visualBody.replaceChildren(E('span',e.message,'vp-error'),retry);syncMatchAction();return false;}
 finally{preprocessing=false;if(!preprocessPending){visualGenerate.disabled=false;visualSettings.disabled=false;}syncMatchAction();}
}
async function checkPreparedAssets(){
 if(preprocessing)return false;
 try{const library=await fullLibraryAssetIds(),left=library.assets.filter(a=>a.status==='ready'&&a.visual_status!=='done').length;if(left){preprocessPending=true;syncMatchAction();return false;}preprocessPending=false;syncMatchAction();return startFullLibraryMatch();}
 catch(e){const action=$('vp-match-start');if(action){action.disabled=false;action.hidden=false;action.textContent='重试准备';action.onclick=checkPreparedAssets;}return false;}
}
async function startFullLibraryMatch(settings={},fromSettings=false){
 if(!canStartVisual())return false;
 const pid=project.id,revision=project.revision;visualStarting=true;let waitingForPreprocess=false;syncMatchAction();visualGenerate.disabled=true;visualSettings.disabled=true;visualGenerate.textContent='准备素材…';
 try{
  const library=await fullLibraryAssetIds(),ids=library.ids,readyAssets=library.assets.filter(a=>a.status==='ready'&&a.visual_status==='done');
  if(!readyAssets.length&&!preprocessPending){const pending=library.assets.filter(a=>a.status==='ready'&&a.visual_status!=='done').length;waitingForPreprocess=true;const action=$('vp-match-start');if(action){action.disabled=false;action.hidden=false;action.textContent=pending?'准备素材':'匹配整篇文案';action.onclick=pending?()=>preprocessAssets(library.assets):()=>startFullLibraryMatch();}visualState.textContent=`需要先准备 ${pending} 个素材`;visualBody.replaceChildren(button('准备素材',()=>preprocessAssets(library.assets),'primary'));return false;}
  if(project.id!==pid||project.revision!==revision)throw new Error('项目发生变化，请重新开始。');
  const action=$('vp-match-start');if(action){action.textContent='匹配中…';action.disabled=true;}visualGenerate.textContent='开始找画面…';
  const payload={expected_revision:revision,brief:settings.brief||'',asset_ids:ids,retrieval_mode:settings.retrieval_mode||'dual',matching_profile:'fast'};
  const signature=JSON.stringify(payload);if(signature!==visualRequestSignature){visualRequestSignature=signature;visualRequest=UI.uuid();}payload.request_id=visualRequest;visualAutoApply=false;
  const created=await UI.request(visualEndpoint(),{method:'POST',body:payload});visualRequest=null;visualRequestSignature='';if(fromSettings)UI.closeDrawer();await loadVisualHistory(created.plan_id);return true;
 }catch(e){visualAutoApply=false;UI.toast(e.message,true);return false;}
 finally{visualStarting=false;visualSettings.disabled=false;if(!waitingForPreprocess)syncMatchAction();if(visualJob)drawVisualPlan();else{visualGenerate.disabled=false;visualGenerate.textContent='自动找画面';}}
}
async function visualDialog(){
 if(!project||visualStarting||['queued','running'].includes(visualJob?.status))return;
 const form=E('div',null,'vp-visual-form'),brief=UI.field('补充画面要求（可选）',visualJob?.input?.brief||'','textarea','例如：多用人物近景');
 const retrievalMode=E('select');retrievalMode.add(new Option('按文案和画面','dual'));retrievalMode.add(new Option('只按素材用途','usage_only'));const retrievalLabel=E('label','素材查找方式');retrievalLabel.append(retrievalMode);
 form.append(E('p','素材范围：'+(project.aspect_ratio==='9:16'?'竖屏素材':'横屏素材'),'muted'),brief.wrap,retrievalLabel);
 UI.openDrawer('画面设置',form,[{label:'取消',onclick:UI.closeDrawer},{label:'重新找画面',primary:true,onclick:()=>startFullLibraryMatch({brief:brief.input.value.trim(),retrieval_mode:retrievalMode.value},true)}]);
}
async function loadVisualHistory(preferred){
 if(!project||!project.segments?.length)return;
 try{const history=await UI.request(visualEndpoint()),rows=history.items||[];visualVersions.replaceChildren();for(const row of rows){const count=row.status==='done'&&row.matched_count!=null?` · ${row.matched_count} 个`:'';visualVersions.add(new Option(UI.localAnalysisDate(row.created_at)+' · '+UI.statusLabel(row.status)+count,row.id));}visualVersions.hidden=!rows.length;const id=preferred||rows.find(r=>r.status==='done'&&r.revision===project.revision)?.id||rows.find(r=>['running','queued'].includes(r.status))?.id||rows.find(r=>r.status==='done')?.id;if(id)await readVisual(id);else{visualJob=null;loadCandidates();}}catch(e){visualJob=null;loadCandidates();}
 }
let visualReadToken=0,visualPoll=null;
async function readVisual(id){
 if(!id)return;const token=++visualReadToken;
 try{const result=await UI.request(visualEndpoint()+'/'+id);if(token!==visualReadToken)return;const changed=visualJob?.id!==id||visualJob?.status!==result.status;if(changed){materialAssets.clear();candidatePage=1;}visualJob=result;visualVersions.value=id;drawVisualPlan();if(['queued','running'].includes(result.status)){clearTimeout(visualPoll);visualPoll=setTimeout(()=>{if(visualJob?.id===id)readVisual(id)},3000)}else clearTimeout(visualPoll);}catch(e){if(token!==visualReadToken)return;clearTimeout(visualPoll);loadCandidates();}
}
function visualStale(){return Boolean(visualJob&&(visualJob.stale||visualJob.revision!==project.revision));}
function drawVisualPlan(){if(!project||!visualJob)return;loadCandidates();}
function renderVisualTrack(){}
function focusVisual(item,index=visualChoices[item.id]||0){
 if(busy||visualApplying||previewOpening||(!visualFocus&&!discardOK()))return;
 if(!item)return;if(composition)closeComposition();++visualPreviewEpoch;disposePlayer();visualFocus=item.id;draft=null;materialView='matches';materialItem=item.id;if(item.candidates?.length)visualChoices[item.id]=index;
 const mapped=visualJob.slot_mapping?.find(m=>m.item_id===item.id),target=project.segments.flatMap(s=>s.slots.map(t=>({s,t}))).find(x=>x.t.id===mapped?.slot_id)||project.segments.flatMap(s=>s.slots.map(t=>({s,t}))).find(x=>x.t.start_ms<=item.start_ms&&item.start_ms<x.t.end_ms);if(target&&!visualStale()){segmentId=target.s.id;slotId=target.t.id;renderSegments(target.s,target.t);renderInspector(target.s,target.t);}
 const root=$('vp-preview'),footer=$('vp-preview-footer');root.replaceChildren();footer.replaceChildren();$('vp-segtime').textContent='画面 · '+sec(item.start_ms)+'–'+sec(item.end_ms);
 const summary=E('div',null,'vp-ai-detail');summary.append(E('strong',item.kind==='fixed'?'已有画面':item.candidates?.length?'推荐画面':'需要选择'),E('p',item.reason||item.gap_reason||item.intent||''));root.append(summary);
 if(item.intent)summary.append(E('p',item.intent,'subtle'));
 const text=(visualJob.input?.project?.segments||project.segments).filter(s=>s.start_ms<item.end_ms&&item.start_ms<s.end_ms).map(s=>s.text).join('');if(text)summary.append(E('p',text,'vp-visual-copy'));
 footer.append(button('从素材库选择',switchLibrary));
 if(item.candidates?.length){const preview=E('div',null,'vp-visual-preview');root.append(preview);showVisualClip(item,index,preview);}
 else{const seg=project.segments.find(s=>s.start_ms<=item.start_ms&&item.start_ms<s.end_ms),slot=seg?.slots.find(t=>t.start_ms<=item.start_ms&&item.start_ms<t.end_ms);if(slot)footer.append(button('去选择画面',()=>{visualFocus=null;segmentId=seg.id;slotId=slot.id;render();},'primary'));}
 drawCandidates();renderTimeline(current(),selectedSlot());
}
function renderVisualProgress(){
 const result=visualJob.result||{},raw=result.raw_progress||[],total=Math.max(raw.length,visualJob.input?.asset_ids?.length||0),done=raw.filter(x=>x.status==='done').length,failed=raw.filter(x=>x.status==='failed').length;
 const wrap=E('div',null,'vp-visual-progress'),summary=E('div',null,'vp-visual-progress-summary');
 summary.append(E('strong',visualJob.status==='queued'?'准备中':'正在找画面'),E('span',total?`已处理 ${done}/${total} 个素材`:'正在准备素材'));if(failed)summary.append(E('span',`${failed} 个失败`,'vp-error'));wrap.append(summary);
 if(raw.length){const details=E('details',null,'vp-visual-raw-details'),detailsSummary=E('summary',`查看素材状态（${raw.length}）`),list=E('div',null,'vp-visual-raw-list');for(const row of raw){const card=E('div',null,'vp-visual-raw-row'),left=E('div'),name=E('strong',row.asset_name||row.asset_id||'素材');left.append(name);const right=E('span',row.status==='done'?'完成':row.status==='failed'?'失败':row.status==='running'?'处理中':'等待中','vp-visual-raw-status');card.append(left,right);if(row.error)card.append(E('p',row.error,'vp-error'));list.append(card)}details.append(detailsSummary,list);wrap.append(details)}
 visualBody.append(wrap);
 }
function renderVisualItems(){
 const items=planItems();if(!items.length){visualBody.append(E('div','没有可用建议','vp-grid-empty'));return;}
 const list=E('div',null,'vp-visual-items');
 items.forEach((item,index)=>{
  const card=E('article',null,'vp-visual-item'),head=E('div',null,'vp-visual-item-head'),open=button('',()=>focusVisual(item),'vp-visual-item-open');
   const label=item.kind==='fixed'?'已有画面':item.kind==='gap'?'需要选择':`画面 ${index+1}`;
  open.append(E('strong',label),E('span',`${sec(item.start_ms)}–${sec(item.end_ms)}`,'subtle'));head.append(open);card.append(head);
  const reason=String(item.reason||item.gap_reason||item.intent||'').trim();if(reason)card.append(E('p',reason,'vp-visual-copy'));
  const options=item.candidates||[];
   if(options.length){const choices=E('div',null,'vp-visual-options');options.slice(0,3).forEach((choice,choiceIndex)=>{const option=button(choiceIndex?'备选 '+choiceIndex:'首选',()=>focusVisual(item,choiceIndex));if(visualFocus===item.id&&(visualChoices[item.id]||0)===choiceIndex)option.classList.add('active');choices.append(option);});card.append(choices);}
   else if(item.kind==='gap')card.append(button('去选择',()=>focusVisual(item)));
  list.append(card);
 });
 visualBody.append(list);
}
async function showVisualClip(item,index,root){
 const token=++visualPreviewEpoch,c=item.candidates[index];if(!c)return;root.querySelectorAll('video').forEach(v=>v.pause());root.replaceChildren(E('p','载入片段…','muted'));
 try{if(visualJob.source_stale)throw new Error('源文件已变化，历史文字可读，请重新生成后预览');const asset=await UI.request('/api/production/assets/'+encodeURIComponent(c.asset_id));if(token!==visualPreviewEpoch||!root.isConnected||visualFocus!==item.id)return;if(asset.status!=='ready')throw new Error('源素材不可用');if(c.fingerprint&&asset.fingerprint&&c.fingerprint!==asset.fingerprint)throw new Error('素材已重新关联');const video=E('video');player=video;video.controls=true;video.muted=true;video.playsInline=true;video.preload='metadata';video.src=media(asset.metadata.preview||asset.path);video.onloadedmetadata=()=>{video.currentTime=c.source_start_ms/1000;};video.ontimeupdate=()=>{if(video.currentTime>=c.source_end_ms/1000){video.pause();video.currentTime=c.source_start_ms/1000;}};video.onplay=()=>{if(video.currentTime<c.source_start_ms/1000||video.currentTime>=c.source_end_ms/1000)video.currentTime=c.source_start_ms/1000;};root.replaceChildren(video,E('strong',asset.name),E('p',sec(c.source_start_ms)+'–'+sec(c.source_end_ms),'muted'),E('p',c.reason),E('p',c.quality_notes||'','muted'));
  const input=E('input');input.type='range';input.min=String(c.source_start_ms);input.max=String(c.source_end_ms);input.step='33';input.value=String(c.source_start_ms);input.setAttribute('aria-label','片段预览位置');input.oninput=()=>{video.currentTime=Number(input.value)/1000;};
  root.append(input);
  const action=button(visualJob.adopted_revision?'查看已使用':'使用这段',async()=>{
  if(visualJob.adopted_revision){const link=visualJob.slot_mapping?.find(m=>m.item_id===item.id);const seg=project.segments.find(s=>s.slots.some(t=>t.id===link?.slot_id));if(seg){segmentId=seg.id;slotId=link.slot_id;render();}else UI.toast('该历史镜头不在当前正式时间轴中',true);}
  else await adoptVisual([item.id]);
 },'primary');action.disabled=!visualJob.adopted_revision&&visualStale();$('vp-preview-footer').append(action);
 if(visualJob.adopted_revision){
  const links=visualJob.slot_mapping?.filter(m=>m.item_id===item.id)||[],target=project.segments.flatMap(s=>s.slots.map(t=>({s,t}))).find(x=>x.t.id===slotId&&links.some(m=>m.slot_id===x.t.id))||project.segments.flatMap(s=>s.slots.map(t=>({s,t}))).find(x=>links.some(m=>m.slot_id===x.t.id));
  if(target&&item.start_ms<=target.t.start_ms&&target.t.end_ms<=item.end_ms&&c.source_end_ms-c.source_start_ms===item.end_ms-item.start_ms){
   const start=c.source_start_ms+target.t.start_ms-item.start_ms;
    const replace=button('打开这段裁剪',()=>{if(busy||visualApplying||!discardOK())return;segmentId=target.s.id;slotId=target.t.id;draft={asset,start,source:'semantic',changed:false};renderSegments(target.s,target.t);renderInspector(target.s,target.t);renderPreview(target.s,target.t);materialView='matches';materialItem=item.id;drawMatchMaterials();renderTimeline(target.s,target.t);},'primary');
   $('vp-preview-footer').append(replace);if(links.length>1)root.append(E('p','此建议跨多个正式镜头；载入仅调整当前对应正式镜头，其他镜头不变。','subtle'));
  }
 }
 }catch(e){if(token===visualPreviewEpoch&&root.isConnected)root.replaceChildren(E('p',e.message,'vp-error'));}
}
async function adoptVisual(itemIds){
 if(visualApplying||busy||!visualJob||visualJob.status!=='done'||visualStale()||visualJob.adopted_revision||!discardOK())return false;visualApplying=true;visualApply.disabled=true;
 try{const body={expected_revision:project.revision,choices:visualChoices};if(itemIds)body.item_ids=itemIds;const signature=JSON.stringify({plan_id:visualJob.id,...body});if(signature!==visualAdoptSignature){visualAdoptSignature=signature;visualAdoptRequest=UI.uuid();}body.request_id=visualAdoptRequest;const result=await UI.request(visualEndpoint()+'/'+visualJob.id+'/apply',{method:'POST',body});visualAdoptRequest=null;visualAdoptSignature='';project=result.project;visualJob.stale=true;visualJob.adopted_revision=project.revision;visualJob.slot_mapping=result.slot_mapping;const focus=result.slot_mapping?.[0];if(focus){slotId=focus.slot_id;segmentId=project.segments.find(s=>s.slots.some(t=>t.id===slotId))?.id;}if(composition)closeComposition();render();const adoptedItem=relatedItem(selectedSlot());if(adoptedItem){materialView='matches';materialItem=adoptedItem.id;drawMatchMaterials();}UI.toast(`已写入当前工作台 ${result.applied_count} 个画面`);return true;}catch(e){UI.toast(e.message,true);return false;}finally{visualApplying=false;drawVisualPlan();}
}
window.addEventListener('pagehide',()=>{disposePlayer();});
(async()=>{try{if(query.has('id')){project=await UI.request(api+'/'+encodeURIComponent(query.get('id')));$('vp-list').hidden=true;$('vp-editor').hidden=false;document.body.classList.add('vp-editing');render();await loadVisualHistory(query.get('plan_id'));}else{await list();if(query.get('new')==='1'){let source=null;if(query.has('session')&&query.has('version'))source=await UI.request(api+'/source?'+UI.qs({session:query.get('session'),version:query.get('version')}));createDialog(source);}}}catch(e){status(e.message,true);}})();
})();
