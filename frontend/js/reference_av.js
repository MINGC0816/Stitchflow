'use strict';
UI.setNav('/reference-av','音画学习');
const A=id=>document.getElementById('av-'+id), P='/api/reference-av/';
const state={page:1,size:20,total:0,q:'',filter:'',rows:[],selected:new Set(),videoId:null,runId:null,run:null,shotId:null,epoch:0,loading:false,cutDraft:[],dirty:false,polling:false,listEpoch:0,learning:null,learningLoadedFor:null,learningEpoch:0,learningPolling:false,visual:null,visualLoadedFor:null,visualEpoch:0,visualPolling:false,submitting:false};
const statuses={queued:'排队中',running:'处理中',done:'完成',failed:'失败',interrupted:'已中断',no_speech:'无有效口播',missing:'缺少口播',stale:'转写过期',partial:'部分有效'};
const label=s=>statuses[s]||s||'未处理';
const sec=ms=>(ms/1000).toFixed(3)+'s';
const elem=(tag,text,cls)=>UI.el(tag,text,cls);
const api=(path,body)=>UI.request(P+path,body===undefined?{}:{method:'POST',body});
// The server task table is the only source of task history. Old browser IDs
// are no longer used (including when the server database has been reset).
try{localStorage.removeItem('reference-av-batch');localStorage.removeItem('reference-v2-index-job')}catch(_){}
let threshold=0.30;
try{const value=Number(localStorage.getItem('reference-av-threshold'));if(value>=0.05&&value<=0.9)threshold=value}catch(_){}
const referenceTaskTypes={preprocess:'参考视频预处理',learning:'音画学习',visual:'画面知识',batch:'批量准备参考库',index:'参考视觉索引'};
const referenceTaskObjects={batch:'批量参考视频',index:'参考视觉索引'};
const referenceTaskTitles=new Map();
const taskText=value=>typeof value==='string'?value.trim():'';
function referenceTaskKind(item){return taskText(item.kind)|| (item.batch_id?'batch':item.learning_id?'learning':item.visual_run_id?'visual':item.run_id?'preprocess':item.task==='build'||item.task==='search'?'index':'');}
function normalizeReferenceTask(item){
  const kind=referenceTaskKind(item),videoId=String(item.video_id||item.object_id||'').trim();
  const catalogTitle=taskText(state.rows.find(r=>String(r.video_id)===videoId)?.title)||referenceTaskTitles.get(videoId)?.title;
  const provided=taskText(item.object_name),type=taskText(item.task_type);
  const name=provided&&provided!=='未知对象'&&provided!==videoId?provided:catalogTitle||videoId||referenceTaskObjects[kind]||'参考视频（源记录缺失）';
  return {...item,kind,video_id:videoId,object_name:name,task_type:type&&type!=='-'&&type!=='—'?type:taskText(item.label)||referenceTaskTypes[kind]||'参考库任务',completed_at:item.completed_at||item.finished_at||(!['queued','running'].includes(item.status)?item.updated_at:null)};
}
async function resolveReferenceTaskTitles(items){
  const ids=[...new Set(items.map(normalizeReferenceTask).filter(item=>item.video_id&&item.object_name===item.video_id).map(item=>item.video_id))].filter(id=>(referenceTaskTitles.get(id)?.expires||0)<Date.now());
  // Legacy responses omit titles. Look up exact IDs through the existing video
  // catalog; never infer titles from unrelated rows or the current list page.
  let offset=0;
  await Promise.all(Array.from({length:Math.min(6,ids.length)},async()=>{
    while(offset<ids.length){const id=ids[offset++];let title='';try{const row=await UI.request('/api/manage/videos/'+encodeURIComponent(id),{cache:'no-store'});if(String(row.video_id)===id)title=taskText(row.source_title)||taskText(row.title)||taskText(row.manual_title)}catch(_){}referenceTaskTitles.set(id,{title,expires:Date.now()+(title?300000:15000)});}
  }));
}
async function loadReferenceTaskPage(url,params){
  const data=await UI.request(url+'?'+UI.qs(params),{cache:'no-store'});
  const raw=Array.isArray(data)?data:data?.items;
  if(!Array.isArray(raw)||raw.some(item=>!item||typeof item!=='object'||Array.isArray(item)))throw new Error('任务接口返回的数据格式无效');
  const size=Number(params.page_size),requested=Number(params.page);
  const total=Number(data?.total),serverPage=Number(data?.page),serverSize=Number(data?.page_size);
  const paginated=data?.total!=null&&Number.isInteger(total)&&total>=raw.length&&Number.isInteger(serverPage)&&serverPage>=1&&serverSize===size;
  if(paginated){
    await resolveReferenceTaskTitles(raw);
    return {...data,items:raw.map(normalizeReferenceTask),total,page:serverPage,page_size:size,total_pages:Math.max(1,Math.ceil(total/size))};
  }
  // The original server returns {items: [...]} (up to its latest 100 tasks).
  // Filter and paginate that actual list locally rather than refusing to render it.
  let items=raw.filter(item=>!params.status||item.status===params.status);
  const q=String(params.q||'').trim().toLowerCase();
  if(q)await resolveReferenceTaskTitles(items);
  items=items.map(normalizeReferenceTask).filter(item=>!q||[item.object_name,item.video_id,item.task_type,item.stage,item.detail,item.error,item.batch_id,item.run_id,item.learning_id,item.visual_run_id,item.id].some(value=>String(value??'').toLowerCase().includes(q)));
  items.sort((a,b)=>String(b.created_at||'').localeCompare(String(a.created_at||'')));
  const totalPages=Math.max(1,Math.ceil(items.length/size)),page=Math.min(requested,totalPages),visible=items.slice((page-1)*size,page*size);
  if(!q){await resolveReferenceTaskTitles(visible);for(let i=0;i<visible.length;i++)visible[i]=normalizeReferenceTask(visible[i]);}
  // Old batch summaries omit the failed array; read the existing detail endpoint
  // only for terminal abnormal batches visible on this page.
  await Promise.all(visible.map(async item=>{if(item.kind!=='batch'||!item.batch_id||Array.isArray(item.failed)||!['failed','partial'].includes(item.status))return;try{const detail=await api('batches/'+encodeURIComponent(item.batch_id));if(detail.batch_id===item.batch_id&&Array.isArray(detail.failed))item.failed=detail.failed}catch(_){} }));
  return {items:visible,total:items.length,page,page_size:size,total_pages:totalPages,notice:raw.length>=100?'当前接口仅返回最近 100 条任务，筛选范围为已返回的记录。':''};
}
function openTaskRecords(){
  UI.openTaskDialog({scope:'reference-av',autoRefresh:false,title:'任务进度',endpoint:P+'tasks',search:true,loadData:loadReferenceTaskPage,extraStatuses:[['partial','部分完成']],renderStage(stage,item,refresh,expanded){
    if(item.detail)stage.append(elem('div',item.detail,'entity-sub'));
    if(item.kind!=='batch')return;
    const failed=item.failed||[];
    if(failed.length){const details=elem('details');details.dataset.taskKey=item.batch_id;details.open=expanded.has(item.batch_id);details.append(elem('summary',`异常项（${failed.length}）`));for(const row of failed)details.append(elem('div',`${row.video_id}：${row.error}`,'danger-text'));stage.append(details)}
    if(['failed','partial','interrupted'].includes(item.status)&&(failed.length||item.status==='interrupted')){
      const retry=UI.action(item.status==='interrupted'?'恢复处理':'仅重试异常项',async()=>{if(!confirm('重新提交未完成项，已完成项会自动复用，可能产生模型费用。继续？'))return;retry.disabled=true;try{await api('batches/'+item.batch_id+'/retry',{});UI.toast('任务已提交');refresh();loadList()}catch(e){error(e)}finally{retry.disabled=false}});stage.append(retry);
    }
  }});
}
A('task-records').onclick=openTaskRecords;
A('preprocess-settings').onclick=()=>{
  const form=elem('div',null,'llm-settings-form');const field=UI.field('镜头检测阈值',threshold,'number');field.input.min='0.05';field.input.max='0.9';field.input.step='0.05';
  form.append(elem('p','V2 固定使用 FFmpeg 检测和每秒 1 帧基础采样，完整保留关键帧。','av-muted'),field.wrap);
  UI.openDrawer('预处理设置',form,[{label:'恢复默认',onclick:()=>{field.input.value='0.30'}},{label:'取消',onclick:UI.closeDrawer},{label:'保存',primary:true,onclick:()=>{const value=Number(field.input.value);if(!field.input.value||!Number.isFinite(value)||value<0.05||value>0.9){UI.toast('阈值须在 0.05～0.9 之间',true);return}threshold=value;try{localStorage.setItem('reference-av-threshold',String(value))}catch(_){}UI.closeDrawer();UI.toast('预处理设置已保存')}}]);
};
A('index-settings').onclick=async()=>{
  const root=elem('div',null,'llm-settings-form'),status=elem('p','正在读取索引状态…','av-muted'),embedding=button('Embedding设置',UI.openEmbeddingSettings),build=button('更新参考索引',async()=>{if(!confirm('更新参考索引可能产生 Embedding 费用，继续？'))return;build.disabled=true;try{const result=await api('v2/index/build',{});UI.toast(result.reused?'已复用索引任务':'已提交索引任务');openTaskRecords()}catch(e){error(e)}finally{build.disabled=false}});build.className='primary';root.append(status,embedding,build);UI.openDrawer('V2参考视觉索引',root,[{label:'关闭',onclick:UI.closeDrawer}]);
  try{const result=await api('v2/index');status.textContent=`${result.status==='ready'?'索引已就绪':'索引待更新'} · ${result.document_count} 条参考经验`;}catch(e){status.textContent='索引状态读取失败：'+e.message;}
};
const runPath=(id,action='')=>'runs/'+id+(action?'/'+action:'');
const visualPath=(id,action='')=>'visual-runs/'+id+(action?'/'+action:'');
function error(e){UI.toast(e.message||String(e),true)}
function config(){return {version:'v2.0.preprocess',detector:'ffmpeg',interval_ms:1000,threshold}}
function updateSelection(){A('selection').textContent=`已选 ${state.selected.size} 条`;const selectable=state.rows.filter(r=>r.available),checked=selectable.filter(r=>state.selected.has(r.video_id)).length;A('check-all').checked=selectable.length>0&&checked===selectable.length;A('check-all').indeterminate=checked>0&&checked<selectable.length;A('check-all').disabled=!selectable.length;A('batch').disabled=state.submitting||!state.selected.size||state.selected.size>10;}
function button(text,fn,disabled=false){const b=elem('button',text);b.type='button';b.disabled=disabled;b.onclick=fn;return b;}
async function loadList(){const epoch=++state.listEpoch;try{const data=await api('videos?'+new URLSearchParams({q:state.q,page:state.page,page_size:state.size,status:state.filter}));if(epoch!==state.listEpoch)return;if(state.page>Math.max(1,Math.ceil(data.total/data.page_size))){state.page=Math.max(1,Math.ceil(data.total/data.page_size));return loadList()}state.rows=data.items;state.total=data.total;const summary=data.statistics||{};A('metric-total').textContent=summary.total??'—';A('metric-done').textContent=summary.done??'—';A('metric-active').textContent=summary.active??'—';A('metric-pending').textContent=summary.pending==null||summary.failed==null?'—':summary.pending+summary.failed;const body=A('rows');body.replaceChildren();for(const r of data.items){const tr=elem('tr');tr.dataset.videoId=r.video_id;const check=elem('input');check.type='checkbox';check.disabled=!r.available;check.checked=state.selected.has(r.video_id);check.onchange=()=>{if(check.checked){if(state.selected.size>=10){check.checked=false;return UI.toast('最多选择10条',true)}state.selected.add(r.video_id)}else state.selected.delete(r.video_id);updateSelection()};UI.td(tr,check);const title=elem('div');title.append(elem('b',r.title||r.video_id),elem('div',r.author||'','av-muted'));UI.td(tr,title);UI.td(tr,UI.pill(label(r.transcript_status),UI.statusTone(r.transcript_status)));const latest=r.latest,done=latest?.status==='done'&&!latest?.stale,processing=['queued','running'].includes(latest?.status);UI.td(tr,UI.pill(r.available?(done?'已完成':latest?.stale?'源已变化，需重做':latest?label(latest.status):'待预处理'):'本地文件缺失',UI.statusTone(!r.available?'failed':done?'done':latest?.stale?'pending':latest?.status||'pending')));const learningLabels={pending:'待学习',active:'学习中',done:'学习完成',failed:'学习失败'};const learningState=r.learning_status||'pending';UI.td(tr,UI.pill(learningLabels[learningState]+(learningState==='done'?` · ${r.learning?.case_count||0} 条经验`:''),UI.statusTone(learningState==='active'?'running':learningState)));const actions=elem('div',null,'workbench-row-actions');actions.append(button('查看详情',()=>openVideo(r.video_id),!r.available&&!latest),button(done?'已预处理':latest?.stale?'重新预处理':'预处理',()=>submit([r.video_id]),!r.available||processing||done));UI.td(tr,actions);body.append(tr)}if(!data.items.length){const tr=elem('tr'),td=UI.td(tr,'没有符合当前搜索与筛选条件的视频');td.colSpan=6;td.className='empty';body.append(tr)}UI.pagination(A('pagination'),{...data,page:state.page,total_pages:Math.max(1,Math.ceil(data.total/data.page_size))},p=>{state.page=p;loadList()},n=>{state.size=n;state.page=1;loadList()});updateSelection()}catch(e){error(e)}}
function clearDetail(){detailPages.clear();state.run=null;state.shotId=null;state.cutDraft=[];state.dirty=false;A('result').hidden=true;A('frame-list').replaceChildren();A('shot-info').textContent='预处理完成后可查看镜头。';A('warnings').textContent='';A('warnings').hidden=true;A('retry').disabled=true;A('add-cut').disabled=true;A('status').textContent='读取中…';A('learn').disabled=true;A('learn-status').textContent='尚未学习';A('learn-results').replaceChildren();A('learn-versions').replaceChildren();state.learning=null;state.learningLoadedFor=null;++state.learningEpoch;A('visual-panel').hidden=true;A('visual-status').textContent='尚未执行';A('visual-results').replaceChildren();A('visual-versions').replaceChildren();A('visual-start').disabled=true;state.visual=null;state.visualLoadedFor=null;++state.visualEpoch;}
function allowLeave(){return !state.dirty||confirm('尚有未保存的边界修改，确定离开？')}
async function openVideo(vid,preferred=null,force=false){if(!force&&!allowLeave())return;const epoch=++state.epoch;state.videoId=vid;state.runId=null;clearDetail();A('detail').hidden=false;document.querySelector('.av-library').hidden=true;A('metrics').hidden=true;A('detail').scrollIntoView({block:'start'});A('title').textContent=state.rows.find(r=>r.video_id===vid)?.title||vid;A('player').src=P+'video?'+new URLSearchParams({video_id:vid});A('detail').scrollIntoView({block:'nearest'});try{const data=await api('runs?'+new URLSearchParams({video_id:vid}));if(epoch!==state.epoch)return;renderVersions(data.items);const id=preferred||data.items[0]?.run_id;if(id)await openRun(id,true);else A('status').textContent='暂无分析版本。请在列表中点击预处理。'}catch(e){if(epoch===state.epoch)error(e)}}
function renderVersions(items){const el=A('versions');el.replaceChildren();if(!items.length)el.add(new Option('暂无版本',''));for(const r of items)el.add(new Option(new Date(r.created_at).toLocaleString()+' · '+label(r.status)+' · '+(r.parent_id?'修订':'原始'),r.run_id));if(state.runId)el.value=state.runId;}
async function openRun(id,force=false){if(!force&&!allowLeave()){A('versions').value=state.runId;return}const epoch=++state.epoch;state.runId=id;clearDetail();A('versions').value=id;try{const run=await api(runPath(id));if(epoch!==state.epoch)return;renderRun(run)}catch(e){if(epoch===state.epoch)error(e)}}
function renderRun(run){state.run=run;A('retry').disabled=['queued','running'].includes(run.status);A('status').textContent=label(run.status)+' · '+run.stage+(run.error?'：'+run.error:'');A('status').classList.toggle('av-error',run.status==='failed');if(run.status!=='done')return;const r=run.result;A('title').textContent=run.snapshot.source.title||run.video_id;A('status').textContent='';const warnings=[...(r.warnings||[]).filter(item=>!String(item).includes('未安装 PySceneDetect')),...(run.stale?['此分析版本已过期，保留历史证据。请重新预处理。']:[])];A('warnings').textContent=warnings.join('\n');A('warnings').hidden=!warnings.length;const player=A('player');if(run.stale_media){player.removeAttribute('src');player.load()}else{const src=P+runPath(run.run_id,'video');if(player.getAttribute('src')!==src)player.src=src}A('result').hidden=false;A('add-cut').disabled=!!run.stale;A('add-empty').disabled=!!run.stale;A('reset-cuts').disabled=!!run.stale;A('save-cuts').disabled=!!run.stale;state.cutDraft=run.shots.slice(1).map(s=>(s.start_ms/1000).toFixed(3));state.dirty=false;renderCuts();renderTimeline();renderSheets();renderTranscript();selectShot(run.shots[0]?.shot_id,false);A('learn').disabled=!!run.stale;A('visual-panel').hidden=true;A('visual-start').disabled=!!run.stale;if(state.learningLoadedFor!==run.run_id){state.learningLoadedFor=run.run_id;loadLearning();}if(state.visualLoadedFor!==run.run_id){state.visualLoadedFor=run.run_id;loadVisual();}}
function seek(ms){const player=A('player');if(player.getAttribute('src'))player.currentTime=ms/1000;}
function selectShot(id,move=true){const r=state.run;if(!r||r.status!=='done')return;const shot=r.shots.find(s=>s.shot_id===id);if(!shot)return;state.shotId=id;if(move)seek(shot.start_ms);for(const b of A('timeline').querySelectorAll('[data-shot]'))b.classList.toggle('active',b.dataset.shot===id);const info=A('shot-info');info.replaceChildren(elem('b',`${shot.shot_id} · ${sec(shot.start_ms)} – ${sec(shot.end_ms)}（${sec(shot.duration_ms)}）`));const matches=r.alignments.filter(a=>a.shot_id===id);if(!matches.length)info.append(elem('p',r.result.transcript_status==='no_speech'?'转写确认为无有效口播':r.result.transcript_status==='done'?'该镜头没有与已知口播区间重叠':'未获取可靠口播对齐数据'));for(const a of matches){const s=r.result.segments.find(s=>s.segment_id===a.segment_id);const line=button(`${sec(a.start_ms)}–${sec(a.end_ms)} · ${s.text}`,()=>seek(a.start_ms));line.style.whiteSpace='normal';const row=elem('div');row.append(line);info.append(row)}const frames=A('frame-list');frames.replaceChildren();for(const f of r.frames.filter(f=>f.shot_id===id)){const b=button('',()=>seek(f.timestamp_ms));b.className='av-frame';const im=elem('img');im.src=P+runPath(r.run_id,'frames/'+f.frame_id);im.alt=f.frame_id+' '+sec(f.timestamp_ms);im.loading='lazy';b.append(im,elem('span',f.frame_id+' · '+sec(f.timestamp_ms)));frames.append(b)}}
function renderTimeline(){const r=state.run,d=r.result.metadata.duration_ms;const timeline=A('timeline');timeline.replaceChildren();timeline.style.width=Math.max(650,Math.min(16000,d/1000*55))+'px';const tickStep=Math.max(1000,Math.ceil(d/1000/12)*1000);for(let t=0;t<=d;t+=tickStep){const x=elem('span',sec(t),'av-tick');x.style.left=(t/d*100)+'%';if(t===0)x.style.transform='none';timeline.append(x)}function track(items,isText){const tr=elem('div',null,'av-track'+(isText?' transcript':''));for(const item of items){const text=isText?item.text:item.shot_id+' · '+sec(item.duration_ms);const b=button(text,()=>isText?seek(item.start_ms):selectShot(item.shot_id));b.className='av-block'+(isText?' av-text':'');b.style.left=(item.start_ms/d*100)+'%';b.style.width=((item.end_ms-item.start_ms)/d*100)+'%';b.title=text+' '+sec(item.start_ms)+'–'+sec(item.end_ms);if(!isText)b.dataset.shot=item.shot_id;tr.append(b)}timeline.append(tr)}track(r.shots,false);track(r.result.segments,true);const cursor=elem('div',null,'av-cursor');cursor.id='av-cursor';timeline.append(cursor)}
function renderSheets(){const wrap=A('sheets');wrap.replaceChildren();detailPager(wrap,state.run.result.contact_sheets,state.run.run_id+":sheets",(list,s)=>{const img=elem('img');img.loading='lazy';img.src=P+runPath(state.run.run_id,'contact/'+s.name);img.alt=s.shot_ids.join(' ');list.append(elem('p',s.shot_ids.join(' · '),'av-muted'),img)})}
function renderTranscript(){const wrap=A('transcript');wrap.replaceChildren();detailPager(wrap,state.run.result.segments,state.run.run_id+":transcript",(list,s)=>{list.append(button(`${sec(s.start_ms)}–${sec(s.end_ms)} · ${s.text}`,()=>seek(s.start_ms)),elem('br'))});if(!state.run.result.segments.length)wrap.textContent='没有可对齐的口播片段。'}
function renderCuts(){const root=A('cuts');root.replaceChildren();for(const [i,value] of state.cutDraft.entries()){const wrap=elem('div',null,'av-cut');const input=elem('input');input.type='number';input.step='0.001';input.min='0.001';input.max=((state.run.result.metadata.duration_ms-1)/1000).toFixed(3);input.value=value;input.disabled=!!state.run.stale;input.oninput=()=>{state.cutDraft[i]=input.value;state.dirty=true};wrap.append(input,button('删除',()=>{state.cutDraft.splice(i,1);state.dirty=true;renderCuts()},!!state.run.stale));root.append(wrap)}if(!state.cutDraft.length)root.textContent='整条视频只有一个镜头。'}
async function submit(ids){if(state.submitting||!ids.length||!allowLeave())return;state.submitting=true;A('batch').disabled=true;try{const result=await api('runs',{video_ids:ids,...config()});const accepted=result.items.filter(x=>x.run_id),reused=accepted.filter(x=>x.reused),created=accepted.filter(x=>!x.reused),failed=result.items.filter(x=>x.error);UI.toast(`新提交 ${created.length} 条，已复用 ${reused.length} 条`+(failed.length?`；失败 ${failed.length} 条：${failed[0].error}`:''),!!failed.length);state.selected.clear();await loadList()}catch(e){error(e)}finally{state.submitting=false;updateSelection()}}
A('check-all').onchange=()=>{const checked=A('check-all').checked;for(const r of state.rows){if(!r.available)continue;if(!checked)state.selected.delete(r.video_id);else if(state.selected.size<10)state.selected.add(r.video_id);}for(const tr of A('rows').querySelectorAll('tr[data-video-id]'))tr.querySelector('input').checked=state.selected.has(tr.dataset.videoId);updateSelection();if(checked&&A('check-all').indeterminate)UI.toast('每次最多选择10条；全部范围可使用一键提交');};
A('search').onclick=()=>{state.page=1;state.q=A('query').value.trim();state.filter=A('filter').value;state.selected.clear();updateSelection();loadList()};A('filter').onchange=()=>A('search').click();A('reset').onclick=()=>{A('query').value='';A('filter').value='';A('search').click()};A('query').onkeydown=e=>{if(e.key==='Enter')A('search').click()};A('refresh').onclick=async()=>{await loadList();if(state.runId){renderRun(await api(runPath(state.runId)));await loadLearning()}};A('batch').onclick=()=>submit([...state.selected]);A('versions').onchange=()=>openRun(A('versions').value);A('retry').onclick=async()=>{if(!allowLeave())return;try{const x=await api(runPath(state.runId,'retry'),{});await openVideo(x.video_id,x.run_id,true);await loadList()}catch(e){error(e)}};
A('batch-all').onclick=async()=>{const b=A('batch-all');if(b.disabled||!confirm('将对当前搜索及筛选范围内的可用参考视频提交预处理与学习，可能产生模型费用。继续？'))return;b.disabled=true;try{const job=await api('batches',{all:true,q:state.q,status:state.filter,learn:true,...config()});UI.toast(job.reused?'已复用正在执行的批量任务':`已提交 ${job.total} 条，请在任务进度中查看`);openTaskRecords();await loadList()}catch(e){error(e)}finally{b.disabled=false}};
A('player').ontimeupdate=()=>{const ms=Math.round(A('player').currentTime*1000);A('time').textContent=sec(ms);const r=state.run;if(r?.status!=='done')return;const c=A('cursor');if(c)c.style.left=Math.min(100,ms/r.result.metadata.duration_ms*100)+'%';const s=r.shots.find(s=>s.start_ms<=ms&&ms<s.end_ms);if(s&&s.shot_id!==state.shotId)selectShot(s.shot_id,false)};
function addCut(value){state.cutDraft.push(value);state.dirty=true;renderCuts()}
A('add-cut').onclick=()=>addCut(A('player').currentTime.toFixed(3));A('add-empty').onclick=()=>addCut('');A('reset-cuts').onclick=()=>{state.cutDraft=state.run.shots.slice(1).map(s=>(s.start_ms/1000).toFixed(3));state.dirty=false;renderCuts()};A('save-cuts').onclick=async()=>{try{if(state.cutDraft.some(v=>v===''||!Number.isFinite(Number(v))))throw new Error('请输入有效的边界时间');const cuts=state.cutDraft.map(v=>Math.round(Number(v)*1000)).sort((a,b)=>a-b);const x=await api(runPath(state.runId,'revise'),{cuts});state.dirty=false;await openVideo(x.video_id,x.run_id,true);await loadList()}catch(e){error(e)}};
window.addEventListener('beforeunload',e=>{if(state.dirty){e.preventDefault();e.returnValue=''}});
loadList().then(()=>{const params=new URLSearchParams(location.search);const v=params.get('video_id');const run=params.get('run_id');if(v)openVideo(v,run||null,true)});

// Stage 08: keep the learning results separate from the preprocessor's cut draft.
function sectionTitle(text){return elem('h4',text)}
function addParagraph(root,title,value){if(value){const p=elem('p');const b=elem('b',title+'：');p.append(b,document.createTextNode(String(value)));root.append(p)}}
function seekSegment(v){seek(v.start_ms);const target=state.run?.shots.find(s=>s.shot_id===v.shot_id);if(target)selectShot(target.shot_id,false)}
function frameEvidence(root,visual,run){const wrap=elem('div',null,'av-visual-frames');for(const fid of visual.frame_ids){const f=run.frames.find(x=>x.frame_id===fid);if(!f)continue;const b=button('',()=>seek(f.timestamp_ms));const im=elem('img');im.src=P+runPath(run.run_id,'frames/'+fid);im.alt=fid+' · '+sec(f.timestamp_ms);im.loading='lazy';b.append(im,elem('span',fid));wrap.append(b)}root.append(wrap)}
async function saveLearningEdit(kind,id,patch){try{if(!state.learning?.learning_id)return;await api(runPath(state.runId,'learning/'+state.learning.learning_id+'/'+kind+'/'+id),state.learning.prompt_version==='v2.0.reference'?{...patch,expected_revision:state.learning.revision}:patch);await loadLearning(state.learning.learning_id)}catch(e){error(e)}}
function editLearningText(root,kind,id,field,value,label){root.append(button('修改'+label,()=>{const next=prompt('修改'+label,value||'');if(next===null||next===value)return;const clean=field==='matching_intents'?next.split(/[，,]/).map(x=>x.trim()).filter(Boolean):next;saveLearningEdit(kind,id,{[field]:clean})}))}
function reviewButtons(root,kind,id,status){const bar=elem('div',null,'av-review');bar.append(elem('span',status==='verified'?'已人工确认':status==='rejected'?'已排除':'AI候选','av-muted'));if(status!=='verified')bar.append(button('确认',()=>saveLearningEdit(kind,id,{review_status:'verified'})));if(status!=='rejected')bar.append(button('排除',()=>{if(confirm('排除此记录？原始AI记录仍会保留。'))saveLearningEdit(kind,id,{review_status:'rejected'})}));if(status!=='candidate')bar.append(button('恢复候选',()=>saveLearningEdit(kind,id,{review_status:'candidate'})));root.append(bar)}
function learningActions(kind,id,item,fields){const more=elem('details',null,'studio-menu'),actions=elem('div');more.append(elem('summary','更多'),actions);reviewButtons(actions,kind,id,item.review_status);for(const [field,name] of fields)editLearningText(actions,kind,id,field,Array.isArray(item[field])?item[field].join('、'):(item[field]||''),name);return more}
async function loadLearning(preferredId=null){const rid=state.runId;if(!rid||state.run?.status!=='done')return;const epoch=++state.learningEpoch;try{const data=await api(runPath(rid,'learning'));if(epoch!==state.learningEpoch||state.runId!==rid)return;const select=A('learn-versions');select.replaceChildren();for(const item of data.items)select.add(new Option(new Date(item.created_at).toLocaleString()+' · '+label(item.status),item.learning_id));const jobId=preferredId||data.latest?.learning_id;if(jobId){select.value=jobId;let job=jobId===data.latest?.learning_id?data.latest:await api(runPath(rid,'learning/'+jobId));if(['queued','running'].includes(job.status)){renderLearningKnowledge(job);job=await api(runPath(rid,'learning/'+jobId)+'?wait=1')}if(epoch!==state.learningEpoch||state.runId!==rid)return;renderLearningKnowledge(job)}else{renderLearningKnowledge(null);select.add(new Option('暂无学习版本',''))}}catch(e){if(epoch===state.learningEpoch){A('learn-status').textContent='无法读取学习结果：'+(e.message||String(e));console.warn(e)}}}
A('learn').onclick=async()=>{if(A('learn').disabled||!state.runId||!allowLeave())return;const id=state.runId;A('learn').disabled=true;try{A('learn-status').textContent='正在学习文案与画面的表达关系…';const r=await api(runPath(id,'learning')+'?wait=1',{});if(state.runId===id)await loadLearning(r.learning_id);await loadList()}catch(e){if(state.runId===id){A('learn').disabled=false;error(e)}}};
A('learn-versions').onchange=()=>loadLearning(A('learn-versions').value);

const detailPages=new Map();
function detailPager(root,items,key,render,cls=''){if(!detailPages.has(key))detailPages.set(key,{page:1,size:10});return UI.pagedList(root,items,render,detailPages.get(key),cls)}
function renderV2Learning(wrap,status,job,run){
  const result=job.result;status.textContent=`配画方法 · ${result.cases.length} 条经验 · ${result.segment_analyses.length} 段原文`;
  const overall=elem('div',null,'av-learning-item');overall.append(elem('h4','整体音画分析'));
  for(const [key,name] of [['overall_intent','整篇意图'],['visual_strategy','配画策略'],['shot_organization','镜头组织'],['visual_rhythm','画面节奏']])addParagraph(overall,name,result.overall_analysis[key]);
  for(const experience of result.overall_analysis.reusable_experiences)addParagraph(overall,'可迁移经验',experience);wrap.append(overall);
  const segments=elem('details');segments.append(elem('summary','逐段原文与实际音画关系'));
  detailPager(segments,result.segment_analyses,job.learning_id+":segments",(list,analysis)=>{const original=run.result.segments.find(s=>s.segment_id===analysis.segment_id);const card=elem('div',null,'av-learning-item');
    card.append(button(`${analysis.segment_id} · ${original?.text||'未记录'}`,()=>{if(original)seek(original.start_ms)}));
    for(const [key,name] of [['expression_intent','表达意图'],['visual_content','可见画面'],['matching_reason','实际关系'],['visual_usage','画面用法']])addParagraph(card,name,analysis[key]);list.append(card);
  });
  detailPager(wrap,result.cases,job.learning_id+":cases",(list,c)=>{const card=elem('div',null,'av-learning-item'+(['rejected','withdrawn'].includes(c.review_status)?' av-rejected':''));card.dataset.caseId=c.case_id;
    card.append(elem('h4',c.experience_name||c.expression_intent));
    for(const [key,name] of [['target_expression','适合承接的表达'],['visual_method','选什么画面'],['reusable_experience','表达原理'],['editing_method','怎样剪辑']])addParagraph(card,name,c[key]);
    const evidence=elem('details');evidence.append(elem('summary','查看原视频案例'));
    for(const [key,name] of [['original_text','原始口播'],['expression_intent','文案表达'],['visual_content','实际画面'],['matching_reason','文案与画面的关系'],['visual_usage','原视频的使用方式']])addParagraph(evidence,name,c[key]);
    const first=run.frames.find(f=>f.frame_id===c.frame_ids[0]);if(first)evidence.append(button('播放原案例',()=>seek(first.timestamp_ms)));
    if(c.frame_groups.length){for(const [i,group] of c.frame_groups.entries()){evidence.append(elem('p',`组成 ${i+1}`));frameEvidence(evidence,{frame_ids:group},run)}}else frameEvidence(evidence,c,run);
    card.append(evidence);
    if(!run.stale)card.append(learningActions('case',c.case_id,c,[['experience_name','方法名称'],['target_expression','表达方向'],['visual_method','画面方法'],['reusable_experience','表达原理'],['editing_method','剪辑方法'],['matching_reason','音画关系'],['visual_usage','原视频用法']]));
    list.append(card);
  });
  wrap.append(segments);
  if(!result.cases.length)wrap.append(elem('p','整体分析与逐段音画关系已保存。','av-muted'));
}

function renderLearningKnowledge(job){
  state.learning=job;const wrap=A('learn-results');wrap.replaceChildren();
  const status=A('learn-status'),learnButton=A('learn');status.textContent=job?label(job.status)+(job.error?' · '+job.error:''):'尚未学习';learnButton.textContent=!job?'学习':job.status==='done'?'重新学习':(['queued','running'].includes(job.status)?'学习中…':'重新学习');learnButton.disabled=!!state.run?.stale||(!!job&&(['queued','running'].includes(job.status)));if(!job)return;
  if(job.status!=='done'){wrap.append(elem('p',job.error||'任务处理中。','av-muted'));if(job.prompt_version==='v2.0.reference'&&['failed','interrupted'].includes(job.status))wrap.append(button('重试学习',async()=>{try{await api(runPath(job.preprocess_id,'learning/'+job.learning_id+'/retry'),{});await loadLearning(job.learning_id)}catch(e){error(e)}}));return}
  const run=state.run;if(!run||run.run_id!==job.preprocess_id)return;
  if(job.prompt_version==='v2.0.reference'){renderV2Learning(wrap,status,job,run);return;}
  if(job.prompt_version==='reference.experience.2'){
    status.textContent=`${job.av_cases.length} 条经验`;
    detailPager(wrap,job.av_cases,job.learning_id+":cases",(list,c)=>{
      const card=elem('div',null,'av-learning-item'+(c.review_status==='rejected'?' av-rejected':''));
      const linked=job.visual_segments.filter(v=>c.visual_segment_ids.includes(v.segment_id));
      card.dataset.caseId=c.case_id;
      card.append(elem('h4',c.expression_intent),elem('p',c.visual_method));addParagraph(card,'适用限制',c.applicability||'未记录（旧版）');
      const original=run.result.segments.filter(t=>c.transcript_segment_ids.includes(t.segment_id)).map(t=>t.text).join('');
      const footer=elem('div',null,'av-experience-footer'),evidence=elem('details');evidence.append(elem('summary','查看来源'),elem('p',original));
      evidence.append(button('播放片段',()=>{if(linked.length)seekSegment(linked[0]);}));
      for(const v of linked)frameEvidence(evidence,v,run);footer.append(evidence);
      if(!run.stale){const more=elem('details',null,'studio-menu'),actions=elem('div');more.append(elem('summary','更多'),actions);reviewButtons(actions,'case',c.case_id,c.review_status);editLearningText(actions,'case',c.case_id,'expression_intent',c.expression_intent,'表达意图');editLearningText(actions,'case',c.case_id,'visual_method',c.visual_method,'配画方法');footer.append(more);}
      card.append(footer);
      list.append(card);
    });
    if(!job.av_cases.length)wrap.append(elem('p','本次没有提炼到配画经验。','av-muted'));
    return;
  }
  status.textContent=`${job.av_cases.length} 条经验`;
  const archive=elem('details',null,'av-legacy-visuals');archive.append(elem('summary',`画面记录 · ${job.visual_segments.length}`));
  detailPager(archive,job.visual_segments,job.learning_id+':visuals',(list,v)=>{
    const card=elem('div',null,'av-learning-item'+(v.review_status==='rejected'?' av-rejected':''));
    card.append(elem('h4',v.visual_role||'画面记录'),elem('p',v.transferable_experience));
    addParagraph(card,'适合匹配',(v.matching_intents||[]).join('、'));
    const source=elem('details');source.append(elem('summary','来源证据'));addParagraph(source,'画面依据',v.visual_facts);addParagraph(source,'动作',(v.actions||[]).join('、'));addParagraph(source,'场景',v.scene);frameEvidence(source,v,run);card.append(source);
    source.append(button('播放片段',()=>seekSegment(v)));
    if(!run.stale)card.append(learningActions('visual',v.segment_id,v,[['visual_role','表达作用'],['matching_intents','匹配意图'],['transferable_experience','可迁移经验']]));
    list.append(card);
  },'av-learning-list');
  detailPager(wrap,job.av_cases,job.learning_id+':cases',(list,c)=>{
    const card=elem('div',null,'av-learning-item'+(c.review_status==='rejected'?' av-rejected':''));card.dataset.caseId=c.case_id;card.append(elem('h4',c.expression_intent),elem('p',c.transferable_experience));
    const transcripts=c.transcript_segment_ids.map(id=>run.result.segments.find(t=>t.segment_id===id)).filter(Boolean);
    const source=elem('details');source.append(elem('summary','查看原始依据'));addParagraph(source,'原始口播',transcripts.map(t=>t.text).join(' / '));addParagraph(source,'音画依据',c.reason);const linked=elem('div',null,'av-learn-fields');for(const id of c.visual_segment_ids){const v=job.visual_segments.find(x=>x.segment_id===id);if(v)linked.append(button('定位 '+id,()=>seekSegment(v)))}source.append(linked);card.append(source);
    const footer=elem('div',null,'av-experience-footer');footer.append(source);if(!run.stale)footer.append(learningActions('case',c.case_id,c,[['expression_intent','表达意图'],['reason','音画依据'],['transferable_experience','可迁移经验']]));card.append(footer);list.append(card);
  },'av-learning-list');
  if(!job.av_cases.length)wrap.append(elem('p','暂无配画经验。','av-muted'));if(job.visual_segments.length)wrap.append(archive);
}

// Independent Stage 08 visual understanding. It intentionally has its own
// run history so visual facts can be retried and reviewed without rewriting
// the joint AV learning result.
function visualFrame(root,frameId){const f=state.run?.frames.find(x=>x.frame_id===frameId);if(!f)return;const b=button('',()=>seek(f.timestamp_ms));const im=elem('img');im.src=P+runPath(state.run.run_id,'frames/'+frameId);im.alt=frameId+' · '+sec(f.timestamp_ms);im.loading='lazy';b.append(im,elem('span',frameId));root.append(b)}
async function saveVisualReview(visualRunId,shotId,patch){try{await api(visualPath(visualRunId,'shots/'+shotId+'/review'),patch);await loadVisual(visualRunId)}catch(e){error(e)}}
function renderVisualKnowledge(job){
  state.visual=job;const status=A('visual-status');const results=A('visual-results');results.replaceChildren();
  const visualButton=A('visual-start');
  if(!job){status.textContent='尚未执行';visualButton.textContent='生成画面知识';visualButton.disabled=!!state.run?.stale;return}
  status.textContent=`${label(job.status)} · ${job.completed_windows}/${job.total_windows}`+(job.error?' · '+job.error:'');visualButton.textContent=job.status==='done'?'已生成':(['queued','running'].includes(job.status)?'生成中…':'重新生成');visualButton.disabled=!!state.run?.stale||job.status==='done'||['queued','running'].includes(job.status);
  if(job.status!=='done'){results.append(elem('p',job.error||'任务处理中。','av-muted'));return}
  detailPager(results,job.shots,job.visual_run_id+":shots",(list,shot)=>{
    const card=elem('div',null,'av-learning-item');card.append(elem('h4',`${shot.shot_id} · ${shot.review_status==='confirmed'?'已确认':shot.review_status==='corrected'?'已修正':'待审核'}`));
    for(const w of shot.windows){const wrap=elem('div',null,'av-visual-window');wrap.append(elem('p',`${w.window_id} · ${sec(w.start_ms)}–${sec(w.end_ms)}`,'av-muted'));
      for(const o of w.observations||[]){addParagraph(wrap,'表达作用',o.visual_role);addParagraph(wrap,'适合匹配',(o.matching_intents||[]).join('、'));addParagraph(wrap,'可迁移经验',o.transferable_knowledge);const source=elem('details');source.append(elem('summary','来源证据'));addParagraph(source,'画面依据',o.description);addParagraph(source,'动作',o.action);addParagraph(source,'场景',o.scene);const frames=elem('div',null,'av-visual-frames');for(const fid of o.evidence_frame_ids||[])visualFrame(frames,fid);source.append(frames);wrap.append(source)}card.append(wrap)}
    if(job.status==='done'){const actions=elem('div',null,'av-review');if(shot.review_status!=='confirmed')actions.append(button('确认',()=>saveVisualReview(job.visual_run_id,shot.shot_id,{review_status:'confirmed'})));if(shot.review_status!=='corrected')actions.append(button('标记修正',()=>{const text=prompt('填写人工核实说明');if(text)saveVisualReview(job.visual_run_id,shot.shot_id,{review_status:'corrected',correction_text:text})}));card.append(actions)}list.append(card);
  });
  if(!job.shots.length)results.append(elem('p','没有可迁移的画面知识。','av-muted'));
}
async function loadVisual(preferredId=null){const source=state.runId;if(!source||state.run?.status!=='done')return;const epoch=++state.visualEpoch;try{const data=await api('visual-runs?'+new URLSearchParams({source_run_id:source}));if(epoch!==state.visualEpoch||state.runId!==source)return;const select=A('visual-versions');select.replaceChildren();for(const item of data.items)select.add(new Option(new Date(item.created_at).toLocaleString()+' · '+label(item.status),item.visual_run_id));const id=preferredId||data.items[0]?.visual_run_id;if(id){select.value=id;const job=await api(visualPath(id));if(epoch!==state.visualEpoch||state.runId!==source)return;renderVisualKnowledge(job)}else{select.add(new Option('暂无理解记录',''));renderVisualKnowledge(null)}}catch(e){if(epoch===state.visualEpoch){A('visual-status').textContent='无法读取视觉理解结果：'+(e.message||String(e));console.warn(e)}}}
A('visual-start').onclick=async()=>{try{const r=await api('visual-runs',{source_run_id:state.runId});UI.toast(r.reused?'已复用正在运行的视觉理解任务':'已提交视觉理解任务');await loadVisual(r.visual_run_id)}catch(e){error(e)}};
A('visual-versions').onchange=()=>loadVisual(A('visual-versions').value);

A('back').textContent='← 返回参考视频列表';A('back').onclick=()=>{if(!allowLeave())return;A('player').pause();++state.epoch;++state.learningEpoch;++state.visualEpoch;A('player').removeAttribute('src');A('player').load();A('detail').hidden=true;document.querySelector('.av-library').hidden=false;A('metrics').hidden=false;state.run=null;state.runId=null;state.learning=null;state.visual=null;document.querySelector('.av-page-header').scrollIntoView({block:'start'});};
