/* Production library and its persistent visual clip results. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const api = '/api/production/';
  const storeFilter=UI.el('select');storeFilter.id='production-store';storeFilter.setAttribute('aria-label','店铺筛选及上传归属');storeFilter.append(new Option('全部店铺',''));$('category').before(storeFilter);let storeOptions=[];
  const fileStore=file=>storeOptions.find(s=>(file.webkitRelativePath||'').split('/').includes(s.name))?.id||storeFilter.value;
  const params=new URLSearchParams(location.search);
  let analyzedOnly=params.get('visual_status')==='done',detailEpoch=0; $('visual-filter').value=params.get('visual_status')||'';
  const media = path => path ? '/production-media/' + path.split('/').map(encodeURIComponent).join('/') : '';
  const orientationLabel = a => ({portrait:'竖屏',landscape:'横屏',square:'方形'})[a.metadata.orientation] || '视频';
  const seconds = ms => (ms / 1000).toFixed(2) + ' 秒';
  let page = 1, size = 20, serial = 0, analyzing=false, uploading = false, folderBusy = false;
  UI.setNav('/production-assets', '剧情素材库');
  function normalizeProductionTask(item){
    const kind=item.kind||(item.asset_id?'visual':'import'),assetId=item.asset_id||(kind==='visual'?item.object_id:'');
    return {...item,kind,asset_id:assetId,object_name:item.object_name&&item.object_name!=='未知对象'?item.object_name:item.asset_name||item.directory||item.object_id||assetId||(kind==='import'?'文件夹导入':'生产素材'),task_type:!item.task_type||['-','—'].includes(item.task_type)?item.label||(kind==='visual'?'理解生产素材':'文件夹导入'):item.task_type,completed_at:item.completed_at||item.finished_at||(!['queued','running','scanning','index_pending'].includes(item.status)?item.updated_at:null)};
  }
  function openTaskRecords(){
    UI.openTaskDialog({scope:'production',autoRefresh:false,title:'任务进度',endpoint:api+'tasks',search:true,extraStatuses:[['scanning','扫描中'],['index_pending','索引中'],['index_failed','索引失败']],loadData:(url,params)=>UI.compatibleTaskPage(url,params,normalizeProductionTask),renderStage(stage,item,refresh,expanded){
      if(item.detail)stage.append(UI.el('div',item.detail,'entity-sub'));
      const failures=[...(item.failures||[]).map(x=>x.file+'：'+x.error),...(item.scan_warnings||[])];if(failures.length){const details=UI.el('details');details.dataset.taskKey=item.id;details.open=expanded.has(item.id);details.append(UI.el('summary',`异常记录（${failures.length}）`));UI.pagedList(details,failures,(list,error)=>list.append(UI.el('div',error,'danger-text')));stage.append(details)}
      if(item.kind==='clip_search'&&item.id&&item.status==='done'){const b=UI.el('button','查看结果','link-button');b.onclick=()=>ContentSearch.open({searchId:item.id});stage.append(b)}
      if(item.kind==='visual'&&item.id&&item.status==='index_failed'){const b=UI.el('button','重试索引','link-button');b.onclick=async()=>{b.disabled=true;try{await UI.request(api+'visual-runs/'+encodeURIComponent(item.id)+'/retry-index?wait=1',{method:'POST',body:{}});UI.toast('已提交索引重试');refresh()}catch(e){UI.toast(e.message,true);b.disabled=false}};stage.append(b)}
    }});
  }
  $('production-task-records').onclick=openTaskRecords;
  function intentFields(use){return [['content','可承接的文案意思'],['visual_basis','画面依据'],['matching_reason','为什么合适'],['editing_method','怎样剪辑']].filter(([key])=>use[key]);}
  function renderIntentUse(use){const root=UI.el('div',null,'production-clip-uses production-intent');for(const [key,title] of intentFields(use)){const line=UI.el('div',null,'production-intent-field');line.append(UI.el('b',title),UI.el('p',use[key]));root.append(line)}return root;}
  const visualSelected=new Set();
  const useReferences=UI.el('input');useReferences.type='checkbox';useReferences.checked=true;const refLabel=UI.el('label','借鉴参考经验 ');refLabel.prepend(useReferences);$('production-actions').prepend(refLabel);
  const analyze=UI.el('button','提交所选分析');analyze.disabled=true;
  const analyzedFilter=UI.el('button','已分析','production-analyzed-filter'),allFilter=UI.el('button','全部');
  for(const button of [allFilter,analyzedFilter])button.type='button';
  function setAnalyzed(value){analyzedOnly=value;$('visual-filter').value=value?'done':'';page=1;const url=new URL(location.href);if(value)url.searchParams.set('visual_status','done');else url.searchParams.delete('visual_status');history.replaceState(null,'',url);load();}
  analyzedFilter.onclick=()=>setAnalyzed(true);allFilter.onclick=()=>setAnalyzed(false);
  document.querySelector('.production-overview').append(allFilter,analyzedFilter);
  const visualCount=UI.el('span','','muted'),clearSelection=UI.el('button','取消选择'),selectionBar=$('production-selection');
  clearSelection.onclick=()=>{visualSelected.clear();updateVisual();load();};selectionBar.append(visualCount,analyze,clearSelection);
  const rawSearch=UI.el('button','搜索画面 / 用途');rawSearch.type='button';$('production-actions').prepend(rawSearch);
  rawSearch.onclick=()=>{
    const root=UI.el('div',null,'production-raw-search'),form=UI.el('form',null,'raw-search-form');
    const query=UI.el('textarea'),kind=UI.el('select'),go=UI.el('button','搜索','primary'),results=UI.el('section',null,'raw-search-results');
    const scope=[...visualSelected];
    query.placeholder='例如：顾客试穿大衣，展示上身效果';query.rows=3;query.required=true;
    kind.add(new Option('按用途','raw_usage'));kind.add(new Option('按画面','raw_visual'));
    const queryLabel=UI.el('label','检索描述');queryLabel.append(query);
    const kindLabel=UI.el('label','检索方式');kindLabel.append(kind);
    const tools=UI.el('div',null,'raw-search-tools');go.type='submit';tools.append(kindLabel,UI.el('span',scope.length?`范围：已选 ${scope.length} 条素材`:'范围：全部素材','muted'),go);
    form.append(queryLabel,tools);root.append(form,results);
    results.append(UI.el('div','输入描述后搜索已建立索引的素材片段。','raw-search-empty'));
    form.onsubmit=async e=>{
      e.preventDefault();if(go.disabled)return;
      const text=query.value.trim();if(!text){query.focus();return;}
      go.disabled=true;go.textContent='检索中…';kind.disabled=true;query.disabled=true;
      results.replaceChildren(UI.el('div','正在检索…','raw-search-empty'));
      try{
        const result=await UI.request(api+'raw-search',{method:'POST',body:{queries:[text],kind:kind.value,store_id:storeFilter.value,asset_ids:scope.length?scope:null,limit:30}});
        const hits=result.results?.[0];if(!Array.isArray(hits))throw new Error('检索接口未返回有效结果');
        results.replaceChildren();const heading=UI.el('div',null,'raw-search-heading');heading.append(UI.el('strong','匹配片段'),UI.el('span',`本次返回 ${hits.length} 条 · 最多 30 条`,'muted'));results.append(heading);
        if(!hits.length){results.append(UI.el('div','没有匹配片段，请尝试其他描述。','raw-search-empty'));return;}
        UI.pagedList(results,hits,(list,hit)=>{
          const c=hit.metadata||{},row=UI.el('article',null,'raw-search-hit'),head=UI.el('div',null,'raw-search-hit-head');
          head.append(UI.el('strong',c.asset_name||'素材片段'));
          if(Number.isFinite(c.start_ms)&&Number.isFinite(c.end_ms))head.append(UI.el('span',`${UI.formatClock(c.start_ms/1000)} – ${UI.formatClock(c.end_ms/1000)}`,'muted'));
          row.append(head);
          const visual=c.visual_content||'',usage=c.matching_use?.content||'';
          if(visual){const block=UI.el('div',null,'raw-search-description');block.append(UI.el('span','画面内容','muted'),UI.el('p',visual));row.append(block);}
          if(usage&&usage!==visual)row.append(renderIntentUse(c.matching_use));
          const open=UI.el('button','查看素材');open.type='button';open.disabled=!c.asset_id;open.onclick=()=>detail(c.asset_id);row.append(open);list.append(row);
        },{page:1,size:10},'raw-search-list');
      }catch(e){results.replaceChildren(UI.el('div',e.message,'raw-search-empty danger-text'));}
      finally{go.disabled=false;go.textContent='搜索';kind.disabled=false;query.disabled=false;}
    };
    UI.openDrawer('搜索素材片段',root,[{label:'关闭',onclick:UI.closeDrawer}]);
  };
  const analyzeRange=UI.el('button','一键提交待理解','primary');analyzeRange.title='已完成项自动跳过，失败项再次点击即可重试';$('production-actions').prepend(analyzeRange);
  const updateVisual=()=>{analyze.disabled=analyzing||!visualSelected.size;selectionBar.hidden=!visualSelected.size;visualCount.textContent=`已选 ${visualSelected.size} 条`;};
  async function analyzeIds(ids){
    const summary={created:0,reused:0,failed:[]};const refs=useReferences.checked;
    for(let i=0;i<ids.length;i+=20){
      $('asset-status').textContent=`正在反写文案意图 · ${Math.min(i+20,ids.length)} / ${ids.length}`;const data=await UI.request(api+'visual-runs?wait=1',{method:'POST',body:{asset_ids:ids.slice(i,i+20),use_references:refs}});
      for(const item of data.items){if(item.analysis_id&&item.status==='done'){item.reused?summary.reused++:summary.created++;}else summary.failed.push(item);}
    }
    return summary;
  }
  analyzeRange.onclick=async()=>{
    if(analyzing)return;analyzing=true;analyzeRange.disabled=true;updateVisual();
    try{
      const ids=[],query={page_size:100,store_id:storeFilter.value,q:$('search').value.trim(),category:$('category').value.trim(),tag:$('tag').value.trim(),orientation:$('orientation').value,visual_status:$('visual-filter').value};
      const first=await UI.request(api+'assets?'+UI.qs({...query,page:1}));ids.push(...first.items.filter(a=>a.status==='ready'&&!['done','queued','running','index_pending'].includes(a.visual_status)).map(a=>a.id));
      for(let p=2;p<=first.total_pages;p++){const next=await UI.request(api+'assets?'+UI.qs({...query,page:p}));ids.push(...next.items.filter(a=>a.status==='ready'&&!['done','queued','running','index_pending'].includes(a.visual_status)).map(a=>a.id));}
      if(!ids.length){UI.toast('当前范围没有待理解素材');return;}
      if(!confirm(`将提交当前搜索及分类筛选范围内 ${ids.length} 条待理解素材，可能产生模型调用费用。确认继续？`))return;
      const summary=await analyzeIds(ids);UI.toast(`已完成 ${summary.created} 条，复用 ${summary.reused} 条`+(summary.failed.length?`，异常 ${summary.failed.length} 条`:''),!!summary.failed.length);openTaskRecords();await load();
    }catch(e){UI.toast(e.message,true);}finally{analyzing=false;analyzeRange.disabled=false;updateVisual();}
  };
  analyze.onclick=async()=>{if(analyzing)return;analyzing=true;analyze.disabled=true;analyzeRange.disabled=true;try{const summary=await analyzeIds([...visualSelected]);UI.toast(`已完成 ${summary.created} 条，复用 ${summary.reused} 条`+(summary.failed.length?`，异常 ${summary.failed.length} 条`:''),!!summary.failed.length);visualSelected.clear();updateVisual();openTaskRecords();await load();}catch(e){UI.toast(e.message,true);}finally{analyzing=false;analyzeRange.disabled=false;updateVisual();}};
  

  const refreshLibrary=UI.el('button','刷新');refreshLibrary.onclick=async()=>{await load();await readFolder()};$('production-actions').prepend(refreshLibrary);
  function fillOptions(id, values, label) {
    const select=$(id), selected=select.value;
    select.replaceChildren(new Option(label,''));
    for (const v of [...new Set([...(values||[]), ...(selected?[selected]:[])])]) select.add(new Option(v,v));
    select.value=selected;
  }
  async function load() {
    const current = ++serial;
    $('asset-status').className = '';
    $('asset-status').textContent = '正在加载生产素材…';
    $('assets').replaceChildren();
    try {
      const data = await UI.request(api + 'assets?' + UI.qs({page, page_size:size, store_id:storeFilter.value,q:$('search').value.trim(), category:$('category').value.trim(), tag:$('tag').value.trim(), orientation:$('orientation').value, sort:$('sort').value,visual_status:$('visual-filter').value}));
      if (current !== serial) return;
      if(page>data.total_pages){page=data.total_pages;return load();}
      fillOptions('category',data.facets?.categories,'全部分类');fillOptions('tag',data.facets?.tags,'全部标签');
      storeOptions=data.facets?.stores||[];const selectedStore=storeFilter.value;storeFilter.replaceChildren(new Option('全部店铺',''),...storeOptions.map(s=>new Option(s.name,s.id)));storeFilter.value=selectedStore;
      $('library-count').textContent=String(data.library_total??data.total);$('result-count').textContent=`${data.total} 个素材`;
      allFilter.setAttribute('aria-pressed',String(!$('visual-filter').value));analyzedFilter.setAttribute('aria-pressed',String($('visual-filter').value==='done'));
      $('asset-status').textContent = data.items.length ? '' : (data.library_total?'没有找到素材':'还没有素材');
      for (const a of data.items) {
        const card = UI.el('article', null, 'production-asset');
        const open = UI.el('button');open.type='button';open.title = '查看 ' + a.name;
        const img = UI.el('img');img.src = media(a.metadata.cover);img.alt = a.name;img.loading='lazy';img.onerror=()=>{img.style.visibility='hidden';};open.append(img,UI.el('span',seconds(a.metadata.duration_ms),'production-duration'),UI.el('span','▶','production-play'));open.onclick=()=>detail(a.id);
        const body = UI.el('div', null, 'production-asset-body');const viewLabel=({first_person:'第一视角',third_person:'第三视角',pending:'待确认视角'})[a.metadata.perspective];
        const origin=[a.store_name,viewLabel,a.metadata.shoot_batch].filter(Boolean).join(' · ');
        if(origin)body.append(UI.el('small',origin));
        const title=UI.el('h3',a.name);title.title=a.name;body.append(title);
        const selectRow=UI.el('label',null,'production-visual-select'),check=UI.el('input');check.type='checkbox';check.checked=visualSelected.has(a.id);check.disabled=a.status!=='ready'||['done','queued','running','index_pending'].includes(a.visual_status);if(check.disabled){visualSelected.delete(a.id);check.checked=false;}check.setAttribute('aria-label','选择分析 '+a.name);check.onchange=()=>{check.checked?visualSelected.add(a.id):visualSelected.delete(a.id);updateVisual();};const visualState=UI.el('span',({done:`文案意图就绪 · ${a.visual_clip_count||0} 个片段`,queued:'排队中',running:'分析中',index_pending:'索引处理中',index_failed:'索引失败',failed:'分析失败',interrupted:'已中断'})[a.visual_status]||'待理解');visualState.dataset.visualAsset=a.id;selectRow.append(check);body.append(selectRow);
        if(a.metadata.auto_processing_error&&!a.visual_analysis_id){visualState.textContent='自动处理未启动';visualState.title=a.metadata.auto_processing_error;}
        const meta=UI.el('div',null,'production-meta');meta.append(visualState);if(a.status!=='ready')meta.append(UI.el('span','文件缺失','asset-missing'));body.append(meta);

        const edit=UI.el('button',a.status!=='ready'?'重新关联':a.visual_status==='done'?'查看片段':'预览 / 编辑');edit.onclick=()=>detail(a.id);body.append(edit);
        if(a.visual_status==='done'||(a.category==='第一视角'&&a.metadata.shoot_batch))body.append(UI.action('审核片段',()=>reviewClips(a.id)));
        card.append(open,body);$('assets').append(card);
      }
      updateVisual();UI.pagination($('pagination'), data, p=>{page=p;load();}, n=>{size=n;page=1;load();});
    } catch (e) { if(current===serial){$('asset-status').className='error';$('asset-status').textContent='加载失败：'+e.message;} }
  }

  async function reviewClips(id) {
    const endpoint=api+'materials/clips/'+id;
    try {
      const data=await UI.request(endpoint,{cache:'no-store'}), root=UI.el('div',null,'production-review');
      const player=UI.el('video');player.controls=true;player.playsInline=true;player.preload='metadata';
      player.src=media(data.asset.metadata.preview||data.asset.path);
      const list=UI.el('div',null,'production-review-list'), note=UI.el('p');
      root.append(player,note,list);
      if(!data.clips.length)note.textContent='画面分析完成后，这里会显示可审核的片段。';
      let limit=null;
      player.ontimeupdate=()=>{if(limit!==null&&player.currentTime>=limit)player.pause();};
      const number=(value,min,max)=>{const input=UI.el('input');input.type='number';input.step='0.001';input.min=min/1000;input.max=max/1000;input.value=value/1000;return input;};
      const field=(label,input)=>{const node=UI.el('label',label);node.append(input);return node;};
      const firstPerson=data.asset.category==='第一视角';
      const sourceReview=firstPerson?Boolean(data.asset.metadata.shoot_batch):
        data.asset.status==='ready'&&data.asset.store_id&&data.asset.metadata.perspective!=='pending';
      if(sourceReview){
        const manual=UI.el('section',null,'production-review-clip');
        const fields=UI.el('div',null,'production-review-fields');
        const start=number(0,0,data.asset.metadata.duration_ms);
        const end=number(Math.min(5000,data.asset.metadata.duration_ms),0,data.asset.metadata.duration_ms);
        const stage=UI.el('select');
        if(firstPerson)stage.append(new Option('配货','pick'),new Option('整理叠衣','fold'),new Option('装袋或封口','pack'));
        else stage.append(new Option('拖动展示','pull'),new Option('叠衣服','fold'),new Option('熨烫','iron'));
        const outfit=UI.el('input'), action=UI.el('textarea'), styles=UI.el('input');
        outfit.maxLength=80;action.maxLength=500;
        styles.placeholder='体制内办公、利落、低饱和';
        fields.append(field('入点（秒）',start),field('出点（秒）',end),field(firstPerson?'环节':'同套剪辑动作',stage),field('同款编号',outfit));
        if(!firstPerson)fields.append(field('适合职业或场景',styles));
        manual.append(UI.el('strong','从原片确认动作'),fields,field('可见动作',action));
        const saved=UI.el('div');
        function showSaved(rows){
          saved.replaceChildren(...rows.map(r=>UI.el('p',r.outfit_id+' · '+(({pull:'拖动展示',fold:'叠衣服',iron:'熨烫'})[r.sequence_role]||r.stage)+' · '+seconds(r.start_ms)+'–'+seconds(r.end_ms))));
        }
        showSaved(data.manual||[]);
        manual.append(UI.action('使用当前播放位置作为入点',()=>{start.value=player.currentTime.toFixed(3);}),
          UI.action('使用当前播放位置作为出点',()=>{end.value=player.currentTime.toFixed(3);}),
          UI.action('保存核对片段',async()=>{
            try{
              const result=await UI.request(api+'materials/confirmed/'+id,{method:'POST',body:{
                stage:firstPerson?stage.value:'',sequence_role:firstPerson?'':stage.value,
                outfit_styles:styles.value.split(/[、,，]/).map(s=>s.trim()).filter(Boolean),
                outfit_id:outfit.value,action:action.value,
                start_ms:Math.round(start.valueAsNumber*1000),end_ms:Math.round(end.valueAsNumber*1000)}});
              const updated=await UI.request(endpoint,{cache:'no-store'});showSaved(updated.manual||[result]);
              note.textContent='已保存核对片段。';
            }catch(e){note.textContent=e.message;}
          }),saved);
        list.append(manual);
      }
      for(const clip of data.clips){
        const review=clip.review||{}, card=UI.el('section',null,'production-review-clip');
        const head=UI.el('div',null,'production-review-fields'), status=UI.el('strong',
          ({approved:'已确认',excluded:'已排除'})[review.status]||'待审核');
        const from=number(review.start_ms??clip.start_ms,clip.start_ms,clip.end_ms);
        const to=number(review.end_ms??clip.end_ms,clip.start_ms,clip.end_ms);
        const action=UI.el('textarea'); action.value=review.action||clip.action;action.maxLength=500;
        const outfit=UI.el('input');outfit.value=review.outfit_id||'';outfit.maxLength=80;
        const stage=UI.el('select');
        stage.append(new Option('沿用画面分析',''),new Option('配货','pick'),new Option('整理叠衣','fold'),new Option('打包发货','pack'));
        stage.value=review.stage||'';
        const role=UI.el('select');
        role.append(new Option('未标记',''),new Option('拖动展示','pull'),new Option('叠衣服','fold'),new Option('熨烫','iron'));
        role.value=review.sequence_role||'';
        const styles=UI.el('input');
        styles.value=(review.outfit_styles||[]).join('、');
        styles.placeholder='教师、通勤、得体休闲';

        const actions=UI.el('div',null,'actions');
        actions.append(UI.action('试看',()=>{
          limit=Number(to.value);player.currentTime=Number(from.value);
          player.play().catch(e=>{note.textContent=e.message;});
        }));
        for(const [value,label] of [['approved','确认片段'],['excluded','排除片段'],['pending','清除审核']]){
          actions.append(UI.action(label,async()=>{
            try{
              await UI.request(endpoint,{method:'POST',body:{analysis_id:data.analysis_id,clip_id:clip.clip_id,status:value,
                start_ms:Math.round(from.valueAsNumber*1000),end_ms:Math.round(to.valueAsNumber*1000),
                stage:stage.value,outfit_id:outfit.value,action:action.value,sequence_role:role.value,
                outfit_styles:styles.value.split(/[、,，]/).map(s=>s.trim()).filter(Boolean)}});
              status.textContent=({approved:'已确认',excluded:'已排除',pending:'待审核'})[value];
              note.textContent='已保存，下次匹配时生效。';
            }catch(e){note.textContent=e.message;}
          }));
        }
        head.append(field('入点（秒）',from),field('出点（秒）',to),field('阶段',stage),field('同款编号',outfit),field('同套剪辑动作',role),field('适合职业或场景',styles));
        card.append(status,head,field('画面动作',action),actions);list.append(card);
      }
      UI.openDrawer('片段审核 · '+data.asset.name,root,[{label:'关闭',onclick:()=>{player.pause();UI.closeDrawer();}}]);
    } catch(e){ UI.toast(e.message); }
  }

  function upload(file, relink, progress, selectedStore) {
    return new Promise((resolve,reject)=>{
      const xhr=new XMLHttpRequest();
      xhr.open('POST',api+'assets/import'+(relink?'?relink='+encodeURIComponent(relink):''));
      xhr.setRequestHeader('Content-Type','application/octet-stream');xhr.setRequestHeader('X-Filename',encodeURIComponent(file.name));
      const sid=selectedStore||fileStore(file);if(sid)xhr.setRequestHeader('X-Store-Id',sid);
      if(!relink){
        xhr.setRequestHeader('X-Perspective',$('import-perspective').value);
        const batch=$('import-batch').value.trim();
        if(batch)xhr.setRequestHeader('X-Shoot-Batch',encodeURIComponent(batch));
      }
      if(file.webkitRelativePath)xhr.setRequestHeader('X-Source-Path',encodeURIComponent(file.webkitRelativePath));
      xhr.upload.onprogress=e=>{if(e.lengthComputable)progress(Math.round(e.loaded/e.total*100));};
      xhr.onload=()=>{let data;try{data=JSON.parse(xhr.responseText);}catch{return reject(new Error('服务器返回格式异常'));}xhr.status<300?resolve(data):reject(new Error(data.error||'导入失败'));};
      xhr.onerror=()=>reject(new Error('网络连接失败'));xhr.send(file);
    });
  }

  async function importFiles(files) {
    if(uploading || folderBusy || !files.length)return;
    const supported = files.filter(f=>/\.(mp4|mov|m4v|mkv|webm)$/i.test(f.name));
    const skipped = files.length-supported.length; files=supported;
    $('folder-status').hidden=true;
    if(!files.length){$('upload-status').textContent='所选文件夹没有支持的视频格式';$('folder-files').value='';$('files').value='';return;}
    if(files.some(file=>!fileStore(file))){UI.toast('请先选择素材所属店铺；包含店铺名称的文件夹会自动识别归属',true);return;}
    uploading=true;setImportButtons();$('upload-progress').hidden=false;$('import-progress').value=0;
    const messages=skipped?['已忽略 '+skipped+' 个非视频文件']:[];
    try {
      for(let i=0;i<files.length;i++){
        const file=files[i];
        const show=n=>{$('import-progress').value=(i+n/100)/files.length*100;$('upload-status').textContent=messages.join('\n')+'\n'+`[${i+1}/${files.length}] ${file.webkitRelativePath||file.name} · ${n<100?'上传 '+n+'%':'校验视频并生成封面…'}`;};
        show(0);
        try{const result=await upload(file,null,show);const processing=result.processing;const message=processing?.status==='failed'?'已保存，自动处理未启动：'+processing.error:processing?.status==='done'?'已入库，已有可用的理解和索引结果':processing?'已入库，自动理解和索引处理中':result.duplicate?'已存在，已跳过重复文件':'导入成功';messages.push((file.webkitRelativePath||file.name)+'：'+message);}
        catch(e){messages.push((file.webkitRelativePath||file.name)+'：失败 · '+e.message);}
      }
    } finally {$('upload-progress').hidden=true;uploading=false;setImportButtons();$('files').value='';$('folder-files').value='';$('upload-status').textContent=messages.join('\n');page=1;await load();}
  }

  function setImportButtons() {
    for(const id of ['import','pick-folder','start-folder','folder-path','recursive']) $(id).disabled=uploading||folderBusy;
  }
  function showFolderJob(job) {
    if(!job)return;
    const wasBusy=folderBusy;
    if(!$('folder-path').value)$('folder-path').value=job.directory;
    try{localStorage.setItem('production-last-folder',job.directory);}catch{}
    folderBusy=['scanning','running'].includes(job.status);setImportButtons();
    const panel=$('folder-status');panel.hidden=!folderBusy;panel.replaceChildren();if(!folderBusy){if(wasBusy){UI.toast(job.status==='done'?'导入结束，详情见任务进度':'导入任务未完成，详情见任务进度',job.status!=='done');page=1;load();}return;}
    const title=UI.el('strong',job.status==='scanning'?'正在扫描文件夹…':job.status==='running'?'正在批量导入':job.status==='failed'?'导入任务失败':'文件夹导入完成');
    const heading=UI.el('div',null,'folder-job-heading');heading.append(title,UI.el('span',`${job.processed} / ${job.total} 个视频`,'muted'));panel.append(heading);
    const progress=UI.el('progress');progress.max=Math.max(1,job.total);progress.value=job.processed;if(job.status==='scanning')progress.removeAttribute('value');panel.append(progress);
    const stats=UI.el('div',null,'folder-job-stats');for(const [label,value] of [['新增',job.imported],['重复跳过',job.duplicate],['失败',job.failed]])stats.append(UI.el('span',`${label} ${value}`));panel.append(stats);
    panel.append(UI.el('div',job.directory,'folder-job-path muted'));
    if(job.current)panel.append(UI.el('div','正在处理：'+job.current,'folder-job-path'));
    if(job.message)panel.append(UI.el('div',job.message,job.status==='failed'?'error':'muted'));
    const failures=[...(job.errors||[]).map(x=>x.file+'：'+x.error),...(job.scan_warnings||[])];
    if(failures.length){const details=UI.el('details');details.append(UI.el('summary','查看失败或扫描异常（最多显示100条各类记录）'),UI.el('pre',failures.join('\n')));panel.append(details);}
    if(!folderBusy&&(wasBusy||job.status==='done')){page=1;load();}
    
  }
  async function readFolder() {
    try{const result=await UI.request(api+'folder-import?wait=1');if(result.job)showFolderJob(result.job);else{folderBusy=false;setImportButtons();}}
    catch(e){if(folderBusy){$('folder-status').textContent='导入结果读取失败，请点击刷新：'+e.message;}}
  }
  $('toggle-folder').onclick=()=>{$('folder-panel').hidden=!$('folder-panel').hidden;if(!$('folder-panel').hidden&&!folderBusy)$('folder-path').focus();};
  $('close-folder').onclick=()=>{$('folder-panel').hidden=true;};
  $('folder-form').onsubmit=async e=>{
    e.preventDefault();if(uploading||folderBusy)return;
    folderBusy=true;setImportButtons();$('upload-status').textContent='';
    try{const result=await UI.request(api+'folder-import?wait=1',{method:'POST',body:{directory:$('folder-path').value.trim(),recursive:$('recursive').checked,store_id:storeFilter.value||null}});showFolderJob(result.job);openTaskRecords();}
    catch(e){folderBusy=false;setImportButtons();$('folder-status').hidden=false;$('folder-status').textContent='无法开始导入：'+e.message;}
  };
  $('pick-folder').onclick=()=>{document.querySelector('#production-actions details').open=false;$('folder-files').click();};$('folder-files').onchange=()=>importFiles([...$('folder-files').files]);
  async function detail(id) {
    const epoch=++detailEpoch;
    try {
      const a=await UI.request(api+'assets/'+id);
      if(epoch!==detailEpoch)return;
      const body=UI.el('div',null,'production-detail');
      const back=UI.el('button','← 返回素材库','production-detail-back');back.type='button';back.onclick=()=>UI.closeDrawer();body.append(back);
      const player=UI.el('video',null,'production-player');player.controls=true;player.muted=true;player.preload='metadata';player.src=media(a.metadata.preview || a.path);player.poster=media(a.metadata.cover);player.style.aspectRatio=`${a.metadata.display_width||a.metadata.width} / ${a.metadata.display_height||a.metadata.height}`;player.classList.toggle('portrait',a.metadata.orientation==='portrait');
      const state=UI.el('div',a.status==='ready'?'':'原始文件缺失，请重新关联',a.status==='ready'?'':'error');player.onerror=()=>{state.className='error';state.textContent='无法播放此素材';};player.addEventListener('loadedmetadata',()=>{if(state.textContent==='无法播放此素材'){state.textContent='';state.className='';}});
      const visual=UI.el('section',null,'production-visual'),results=UI.el('section',null,'production-results');
      const playback=UI.el('div',null,'production-playback'),range=UI.el('span','完整视频','muted'),full=UI.el('button','完整视频');full.type='button';full.autofocus=true;playback.append(range,full);
      visual.append(player,playback,state);body.append(visual,results);
      let selected=null,selectedId=null;
      const seek=()=>{if(selected)player.currentTime=selected.start_ms/1000;};
      player.onloadedmetadata=seek;
      player.ontimeupdate=()=>{if(selected&&player.currentTime>=selected.end_ms/1000){player.pause();if(player.currentTime>selected.end_ms/1000+.03)player.currentTime=selected.end_ms/1000;}};
      player.onplay=()=>{if(selected&&(player.currentTime<selected.start_ms/1000||player.currentTime>=selected.end_ms/1000-.03))seek();};
      function selectClip(clip,play=false){
        selected=clip;selectedId=clip?.id||null;
        range.textContent=clip?`${UI.formatClock(clip.start_ms/1000)} – ${UI.formatClock(clip.end_ms/1000)}`:'完整视频';
        for(const button of results.querySelectorAll('.production-clip'))button.setAttribute('aria-pressed',String(button.dataset.clipId===selectedId));
        if(clip&&player.readyState)seek();
        if(play)player.play().catch(()=>{state.textContent='请在视频播放器中点击播放';});
      }
      full.onclick=()=>{selectClip(null);player.play().catch(()=>{});};
      const info=UI.el('details',null,'production-info'),form=UI.el('div',null,'production-form');info.append(UI.el('summary','素材信息'),form);visual.append(info);
      const fields={};
      const sceneTag = t => /^(职业|场景)[：:]/.test(t);
      const sceneRow=UI.el('label','适合职业或场景');
      const sceneInput=UI.el('input');
      sceneInput.value=a.tags.filter(sceneTag).join('，');
      sceneInput.placeholder='例如 职业：教师，场景：通勤';
      sceneRow.append(sceneInput);
      form.append(sceneRow);
      const readTags=value=>value.split(/[,，]/).map(t=>t.trim()).filter(Boolean);
      const storeRow=UI.el('label','所属店铺'),storeSelect=UI.el('select');storeSelect.append(new Option('请选择店铺',''),...storeOptions.map(s=>new Option(s.name,s.id)));storeSelect.value=a.store_id||'';storeRow.append(storeSelect);form.append(storeRow);
      const viewRow=UI.el('label','拍摄视角'),view=UI.el('select');
      view.append(new Option('沿用当前分类',''),new Option('第一视角','first_person'),new Option('第三视角','third_person'),new Option('待确认','pending'));
      view.value=a.metadata.perspective||'';viewRow.append(view);form.append(viewRow);
      const batchRow=UI.el('label','拍摄批次'),batch=UI.el('input');batch.value=a.metadata.shoot_batch||'';batch.maxLength=100;
      batchRow.append(batch);form.append(batchRow);
      form.append(UI.action('审核已分析片段',()=>{player.pause();reviewClips(id);}));

      for(const [key,label,value] of [['name','素材名称',a.name],['category','分类',a.category],['tags','标签（用逗号分隔）',a.tags.filter(t=>!sceneTag(t)).join(', ')],['description','描述',a.description]]){
        const row=UI.el('label',label);const input=UI.el(key==='description'?'textarea':'input');input.value=value;row.append(input);form.append(row);fields[key]=input;
      }
      form.append(UI.el('pre',`${seconds(a.metadata.duration_ms)} · ${orientationLabel(a)} · ${a.metadata.display_width||a.metadata.width} × ${a.metadata.display_height||a.metadata.height} · ${a.metadata.fps.toFixed(2)} FPS · ${a.metadata.codec}\n${(a.metadata.size/1024/1024).toFixed(2)} MB · ${a.metadata.has_audio?'包含音轨':'无音轨'}\n导入时间：${UI.formatDate(a.created_at)}`));
      const relink=UI.el('input');relink.type='file';relink.accept='.mp4,.mov,.m4v,.mkv,.webm';relink.hidden=true;form.append(relink);
      const button=UI.el('button','重新关联相同原文件');button.onclick=()=>relink.click();form.append(button);
      relink.onchange=async()=>{if(!relink.files.length)return;button.disabled=true;try{await upload(relink.files[0],id,n=>{state.textContent=n<100?'正在上传 '+n+'%':'正在校验…';},a.store_id);player.src=media((await UI.request(api+'assets/'+id)).metadata.preview || a.path);player.load();state.className='';state.textContent='重新关联成功';await load();}catch(e){state.textContent=e.message;}finally{button.disabled=false;relink.value='';}};
      let saving=false;
      const save=UI.el('button','保存信息');save.type='button';form.append(save);save.onclick=async()=>{
        if(saving)return;saving=true;state.className='';state.textContent='保存中…';
        try{await UI.request(api+'assets/'+id,{method:'PUT',body:{...(storeSelect.value?{store_id:storeSelect.value}:{}),perspective:view.value,shoot_batch:batch.value,name:fields.name.value,category:fields.category.value,description:fields.description.value,tags:[...new Set([...readTags(fields.tags.value),...readTags(sceneInput.value).map(t=>sceneTag(t)?t:'场景：'+t)])]}});state.textContent='已保存';UI.toast('素材信息已保存');await load();}
        catch(e){state.className='error';state.textContent='保存失败：'+e.message;}finally{saving=false;}
      };
      const heading=UI.el('div',null,'production-results-heading'),title=UI.el('h3','片段'),run=UI.el('button','分析素材');run.type='button';const refMode=UI.el('input');refMode.type='checkbox';refMode.checked=useReferences.checked;const modeLabel=UI.el('label','借鉴参考 ');modeLabel.prepend(refMode);const refreshResult=UI.el('button','读取结果'),retryIndex=UI.el('button','仅重试索引'),history=UI.el('select');retryIndex.hidden=true;heading.append(title,modeLabel,run,refreshResult,retryIndex,history);
      const status=UI.el('div','正在读取分析结果…','production-result-status muted'),clips=UI.el('div',null,'production-clips');status.setAttribute('role','status');results.append(heading,status,clips);
      let fetching=false,signature='',latestId=null,historyChoice='',forceAnalysis=false;const clipPage={page:1,size:10},qualityPage={page:1,size:10};refreshResult.onclick=()=>readResult(historyChoice);history.onchange=()=>{historyChoice=history.value;clipPage.page=qualityPage.page=1;readResult(historyChoice)};
      const live=()=>body.isConnected&&epoch===detailEpoch;
      async function readResult(selectedHistory=''){
        if(fetching||!live())return;fetching=true;history.disabled=true;
        try{
          const data=await UI.request(api+'assets/'+id+'/clips'+(selectedHistory?'?analysis_id='+encodeURIComponent(selectedHistory):''));if(!live())return;
          const latest=data.latest_analysis,job=data.analysis,active=['queued','running','index_pending'].includes(latest?.status);latestId=latest?.id;retryIndex.hidden=!['index_failed'].includes(latest?.status);retryIndex.onclick=async()=>{try{await UI.request(api+'visual-runs/'+latestId+'/retry-index?wait=1',{method:'POST',body:{}});status.textContent='已提交索引重试；完成后读取结果';retryIndex.hidden=true;await readResult(historyChoice)}catch(e){UI.toast(e.message,true)}};if(data.history){history.replaceChildren(new Option('当前有效结果',''));for(const h of data.history)history.add(new Option((h.knowledge_version||h.version)+' · '+h.status+' · '+UI.localAnalysisDate(h.updated_at),h.id));history.value=selectedHistory;}
          run.onclick=startAnalysis;
          const currentDone=latest?.status==='done'&&!data.stale&&!data.needs_update;forceAnalysis=currentDone;
          run.disabled=active||a.status!=='ready';run.hidden=false;run.textContent=currentDone?'重新反写':data.needs_update?'反写文案意图':latest?.status==='done'?'重新分析':latest?'重试分析':'分析用途';
          status.className='production-result-status muted';
          if(data.stale&&!data.historical){status.textContent='源文件已变化，请重新分析';clips.replaceChildren();selectClip(null);signature='';}
          else{
            status.textContent=active?latest.stage:latest?.error?'分析失败：'+latest.error:data.needs_update?'等待分析文案意图':job?.status==='done'?`${data.items.length} 个片段 · ${{direct:'自主反写',references:'经验辅助反写',references_no_matches:'经验检索后自主反写'}[data.actual_mode]||'历史结果'} · ${UI.localAnalysisDate(job.updated_at)}`:'尚未分析';
            if(!(data.historical&&data.stale)&&a.status==='ready'&&!player.getAttribute('src')){player.src=media(a.metadata.preview||a.path);}if(data.historical&&data.stale){status.textContent='历史来源已变化，仅显示原分析文字与证据图片';player.removeAttribute('src');player.load();}if(latest?.error)status.className='production-result-status error';
            const next=JSON.stringify([selectedHistory,data.items,data.quality_observations,data.stale]);
            if(next!==signature){
              signature=next;clips.replaceChildren();if(data.quality_observations?.length){const technical=UI.el('details');technical.append(UI.el('summary','技术观察'));UI.pagedList(technical,data.quality_observations,(list,observation)=>list.append(UI.el('p',`${UI.formatClock(observation.start_ms/1000)}–${UI.formatClock(observation.end_ms/1000)} · ${observation.description}`,'muted')),qualityPage);clips.append(technical);}
              UI.pagedList(clips,data.items,(list,clip)=>{
                const row=UI.el('article',null,'production-clip');row.tabIndex=0;row.dataset.clipId=clip.id;row.setAttribute('aria-pressed',String(clip.id===selectedId));
                const meta=UI.el('span',null,'production-clip-meta');meta.append(UI.el('span',`${UI.formatClock(clip.start_ms/1000)} – ${UI.formatClock(clip.end_ms/1000)}`),UI.el('span',''));
                row.append(meta);if(clip.visual_content)row.append(UI.el('p',clip.visual_content));else if(data.historical)row.append(UI.el('p','画面描述：未记录（旧版）','muted'));
                for(const use of clip.suitable_contents||[]){const line=renderIntentUse(use);const frames=UI.el('details');frames.append(UI.el('summary','查看画面依据'));for(const fid of use.evidence_frame_ids||[]){const frame=UI.el('a',fid);frame.href=api+'visual-runs/'+clip.analysis_id+'/frames/'+fid;frame.target='_blank';frame.rel='noopener';frames.append(frame)}line.append(frames);row.append(line);}
                const refs=UI.el('details');refs.append(UI.el('summary','参考经验'));
                const used=new Set((clip.suitable_contents||[]).flatMap(u=>u.experience_ids||[]));
                for(const ref of (data.experiences||[]).filter(e=>used.has(e.id))){const link=UI.el('a','查看来源');link.href='/reference-av?'+UI.qs({video_id:ref.video_id,run_id:ref.preprocess_id});link.target='_blank';link.rel='noopener';refs.append(UI.el('strong',ref.experience_name||ref.expression_intent||'配画方法'),UI.el('p',ref.original_text),UI.el('p',ref.reusable_experience||ref.visual_method||''),link);}
                refs.onclick=e=>e.stopPropagation();if(used.size)row.append(refs);
                row.onclick=e=>{if(!e.target.closest('button,a,details')&&!data.stale)selectClip(clip)};row.onkeydown=e=>{if(e.target===row&&['Enter',' '].includes(e.key)&&!data.stale){e.preventDefault();selectClip(clip)}};const play=UI.el('button','播放片段');play.disabled=!!data.stale;play.onclick=()=>selectClip(clip,true);row.append(play);list.append(row);
              },clipPage,'production-clip-page');
              if(data.items.length&&!data.items.some(c=>c.id===selectedId))selectClip(data.items[0]);
              if(!data.items.length){selectClip(null);if(job?.status==='done')clips.append(UI.el('p','本次未提取到可用片段','muted'));}
            }
          }
        }catch(e){if(live()){status.className='production-result-status error';status.textContent='结果读取失败：'+e.message;run.hidden=false;run.disabled=false;run.textContent='刷新结果';run.onclick=()=>readResult(historyChoice);}}
        finally{fetching=false;history.disabled=false;}
      }
      async function startAnalysis(){
        run.disabled=true;status.textContent='正在反写文案意图与配画方法…';
        try{
          const data=await UI.request(api+'visual-runs?wait=1',{method:'POST',body:{asset_ids:[id],force:forceAnalysis,use_references:refMode.checked}}),item=data.items[0];
          if(item.error)throw new Error(item.error);
          historyChoice='';await readResult();await load();
        }catch(e){status.className='production-result-status error';status.textContent=e.message;UI.toast(e.message,true);run.disabled=false;}
      }
      run.onclick=startAnalysis;
      UI.openDrawer(a.name,body);
      await readResult();
    } catch(e){UI.toast(e.message,true);}
  }
  $('import').onclick=()=>{document.querySelector('#production-actions details').open=false;$('files').click();};$('files').onchange=()=>importFiles([...$('files').files]);
  $('filter').onclick=()=>{page=1;load();};$('visual-filter').onchange=()=>{const url=new URL(location.href),value=$('visual-filter').value;if(value)url.searchParams.set('visual_status',value);else url.searchParams.delete('visual_status');history.replaceState(null,'',url);page=1;load();};
  let searchTimer;const searchNow=()=>{clearTimeout(searchTimer);page=1;load();};$('search').oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(searchNow,250);};$('search').onkeydown=e=>{if(e.key==='Enter')searchNow();};
  for(const id of ['category','tag','orientation','sort'])$(id).onchange=()=>{page=1;load();};
  storeFilter.onchange=()=>{page=1;visualSelected.clear();load();};
  $('clear-filters').onclick=()=>{for(const id of ['search','category','tag','orientation','visual-filter','production-store'])$(id).value='';$('sort').value='newest';analyzedOnly=false;analyzedFilter.setAttribute('aria-pressed','false');const url=new URL(location.href);url.searchParams.delete('visual_status');history.replaceState(null,'',url);page=1;load();};
  window.addEventListener('beforeunload',e=>{if(uploading){e.preventDefault();e.returnValue='';}});
  try{$('folder-path').value=localStorage.getItem('production-last-folder')||'';}catch{}
  load().then(()=>{if(params.get('search_id'))ContentSearch.open({searchId:params.get('search_id')});else if(params.get('asset_id'))detail(params.get('asset_id'));});readFolder();
})();
