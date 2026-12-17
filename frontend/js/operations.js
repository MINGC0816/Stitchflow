const O={page:1,size:10,accountTimer:0,rows:[],selected:new Set(),bulkBusy:false};
const $=id=>document.getElementById(id);

UI.setNav('/transcriptions','口播文案');

async function searchAccounts(){
  try{
    const name=$('op-account-keyword').value.trim();
    const data=await UI.request('/api/manage/accounts?'+UI.qs({page:1,page_size:50,name}));
    const select=$('op-account'),keep=select.value;
    select.replaceChildren(new Option('全部账号',''));
    for(const item of data.items)select.add(new Option(item.display_name,item.account_id));
    if(keep&&!data.items.some(item=>item.account_id===keep))select.add(new Option('已选择的账号',keep));
    select.value=keep;
  }catch(error){UI.toast(error.message,true)}
}

function queryArgs(){
  return {page:O.page,page_size:O.size,title:$('op-title').value.trim(),
    video_id:$('op-video-id').value.trim(),account:$('op-account').value,
    status:$('op-status').value,analysis_status:$('op-analysis-status').value};
}

function videoCell(item){
  const box=UI.el('div',null,'table-title');
  UI.coverThumb(item,box);
  const text=UI.el('div');text.append(UI.el('div',item.title||item.video_id,'entity-title'),UI.el('div','ID: '+item.video_id,'entity-sub'));box.append(text);
  return box;
}

async function openAnalysis(videoId){
  try{UI.openAnalysisResult(await UI.request('/api/analyses/video/'+encodeURIComponent(videoId)))}
  catch(error){UI.toast(error.message,true)}
}

function updateSelection(){
  const eligible=O.rows.filter(item=>item.status==='done'&&!['queued','running'].includes(item.analysis_status));
  $('selected-count').textContent='已选 '+O.selected.size+' 条';
  $('bulk-analyze').disabled=!O.selected.size||O.bulkBusy;
  const all=$('check-all');
  all.disabled=!eligible.length;
  all.checked=eligible.length>0&&eligible.every(item=>O.selected.has(item.video_id));
  all.indeterminate=!all.checked&&eligible.some(item=>O.selected.has(item.video_id));
}

async function queueAnalysis(videoId, button){
  button.disabled = true;
  try {
    const path = '/api/manage/transcriptions/' + encodeURIComponent(videoId) + '/analyze';
    const task = await UI.request(path, { method: 'POST', body: {} });
    const message = task.reason === 'current' ? '已有当前版本的知识卡'
      : task.reason === 'ongoing' ? '这条口播正在分析' : '已加入分析队列';
    UI.toast(message);
    await loadRecords();
  } catch (error) {
    UI.toast(error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function bulkAnalyze(){
  const ids=[...O.selected];
  if(!ids.length||O.bulkBusy)return;
  O.bulkBusy=true;updateSelection();
  try{
    const result=await UI.request('/api/manage/transcriptions/analyze-batch',{method:'POST',body:{ids}});
    const queued=result.items.filter(item=>item.queued).length;
    const current=result.items.filter(item=>item.reason==='current').length;
    const ongoing=result.items.filter(item=>item.reason==='ongoing').length;
    const unavailable=result.items.filter(item=>item.reason==='no_speech').length;
    const errors=result.items.filter(item=>item.error);
    const summary=[];
    if(queued)summary.push('已提交 '+queued+' 条');
    if(ongoing)summary.push(ongoing+' 条正在分析');
    if(current)summary.push(current+' 条已有最新结果');
    if(unavailable)summary.push(unavailable+' 条没有可分析口播');
    if(errors.length)summary.push(errors.length+' 条提交失败：'+errors[0].error);
    UI.toast(summary.join(' · ')||'没有新分析任务',errors.length>0);
    await loadRecords();
    if(queued)UI.openAnalysisTasks({title:'分析任务'});
  }catch(error){UI.toast(error.message,true)}
  finally{O.bulkBusy=false;updateSelection()}
}

async function loadRecords(){
  O.rows=[];O.selected.clear();updateSelection();
  const body=$('records-body');body.replaceChildren();
  const waiting=UI.el('tr'),cell=UI.td(waiting,'正在读取口播文案…');cell.colSpan=10;cell.className='empty';body.append(waiting);
  try{
    const data=await UI.request('/api/manage/transcriptions?'+UI.qs(queryArgs()));
    O.rows=data.items;body.replaceChildren();
    if(!data.items.length){const row=UI.el('tr'),empty=UI.td(row,'暂无符合条件的口播文案');empty.colSpan=10;empty.className='empty';body.append(row)}
    for(const item of data.items){
      const row=UI.el('tr'),checkbox=UI.el('input');
      checkbox.type='checkbox';checkbox.className='check-row';
      checkbox.disabled=item.status!=='done'||['queued','running'].includes(item.analysis_status);
      checkbox.checked=O.selected.has(item.video_id);
      checkbox.onchange=()=>{if(checkbox.checked)O.selected.add(item.video_id);else O.selected.delete(item.video_id);updateSelection()};
      UI.td(row,checkbox);UI.td(row,videoCell(item));UI.td(row,item.account_name||item.author||'未知账号');
      UI.td(row,Math.round(item.duration||0)+' 秒');UI.td(row,UI.formatNum(item.char_count));UI.td(row,UI.formatNum(item.segment_count));
      UI.td(row,UI.pill(UI.statusLabel(item.status),item.status==='done'?'good':'warn'));UI.td(row,UI.pill(UI.statusLabel(item.analysis_status),UI.statusTone(item.analysis_status)));UI.td(row,UI.formatDate(item.updated_at));
      const actions=UI.el('div',null,'actions');
      actions.append(UI.action('查看口播',()=>UI.openTranscript(item.video_id,{title:item.title})));
      if(item.analysis_id)actions.append(UI.action('查看知识卡',()=>openAnalysis(item.video_id)));
      if(item.status==='done'&&!['queued','running'].includes(item.analysis_status)){
        const analysis=UI.action(item.analysis_id?'更新分析':'开始分析',()=>queueAnalysis(item.video_id,analysis));
        actions.append(analysis);
      }
      actions.append(UI.action('用于 文案工厂',()=>location.href='/write?template='+encodeURIComponent(item.analysis_template_id||'default')+'&video='+encodeURIComponent(item.video_id)));
      UI.td(row,actions);body.append(row);
    }
    updateSelection();
    UI.pagination($('records-pagination'),data,page=>{O.page=page;loadRecords()},size=>{O.size=size;O.page=1;loadRecords()});
  }catch(error){body.replaceChildren();const row=UI.el('tr'),failed=UI.td(row,'加载失败：'+error.message);failed.colSpan=10;failed.className='empty';body.append(row)}
}

function init(){
  $('records-refresh').onclick=()=>{loadRecords();UI.refreshTaskBadge('transcription-tasks','transcriptions')};
  $('bulk-analyze').onclick=bulkAnalyze;
  $('check-all').onchange=event=>{
    const eligible=O.rows.filter(item=>item.status==='done'&&!['queued','running'].includes(item.analysis_status));
    for(const item of eligible){if(event.target.checked)O.selected.add(item.video_id);else O.selected.delete(item.video_id)}
    for(const checkbox of document.querySelectorAll('.check-row'))if(!checkbox.disabled)checkbox.checked=event.target.checked;
    updateSelection();
  };
  $('op-query').onclick=()=>{O.page=1;loadRecords()};
  $('op-reset').onclick=()=>{for(const id of ['op-title','op-video-id','op-account-keyword'])$(id).value='';$('op-account').value='';$('op-status').value='';$('op-analysis-status').value='';O.page=1;searchAccounts();loadRecords()};
  for(const id of ['op-title','op-video-id'])$(id).onkeydown=event=>{if(event.key==='Enter'){event.preventDefault();O.page=1;loadRecords()}};
  $('op-account-keyword').oninput=()=>{clearTimeout(O.accountTimer);O.accountTimer=setTimeout(searchAccounts,300)};
  $('op-account').onchange=$('op-status').onchange=$('op-analysis-status').onchange=()=>{O.page=1;loadRecords()};
  $('transcription-tasks').onclick=()=>UI.openTaskDialog({scope:'transcriptions',title:'转写任务'});
}

init();searchAccounts();loadRecords();UI.refreshTaskBadge('transcription-tasks','transcriptions');
