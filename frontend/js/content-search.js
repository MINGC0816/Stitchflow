/* Shared copy / candidate / preview workspace. Existing API and editor contracts. */
window.ContentSearch = (() => {
  const E=(tag,value,cls)=>UI.el(tag,value,cls);
  const api='/api/production/clip-search-runs';
  const media=path=>'/production-media/'+path.split('/').map(encodeURIComponent).join('/');
  const clock=ms=>UI.formatClock(ms/1000);
  const button=(name,handler,cls='')=>{const b=E('button',name,cls);b.type='button';b.onclick=handler;return b;};

  async function open(options={}) {
    const body=E('div',null,'content-search');
    const copy=E('section',null,'cs-copy'),candidates=E('section',null,'cs-candidates'),preview=E('section',null,'cs-preview');
    copy.setAttribute('aria-label','文案');candidates.setAttribute('aria-label','候选片段');preview.setAttribute('aria-label','片段预览');
    const copyHead=E('div',null,'cs-column-head'),edit=button('编辑',()=>{editor.hidden=!editor.hidden;edit.textContent=editor.hidden?'编辑':'收起';if(!editor.hidden)script.focus();},'cs-quiet');edit.hidden=true;
    copyHead.append(E('h3','文案'),edit);
    const editor=E('div',null,'cs-editor'),script=E('textarea'),brief=E('textarea');
    script.value=options.script||'';script.readOnly=Boolean(options.projectId);script.placeholder='写下或粘贴文案…';script.maxLength=12000;script.rows=9;script.setAttribute('aria-label','完整文案');
    brief.value=options.brief||'';brief.placeholder='例如：少用正面讲解';brief.maxLength=2000;brief.rows=3;brief.setAttribute('aria-label','画面要求');
    const mode=E('select');mode.setAttribute('aria-label','召回方向');mode.add(new Option('用途与画面','dual'));mode.add(new Option('仅用途','usage_only'));mode.value=options.retrievalMode||'dual';
    const extra=E('details',null,'cs-options');extra.append(E('summary','画面要求与召回方向'),brief,mode);editor.append(script,extra);
    const submitRow=E('div',null,'cs-submit-row'),scope=E('span',null,'cs-scope'),submit=button('查找片段',submitSearch,'primary');
    const renderScope=()=>{scope.textContent=options.assetIds?.length?`已选 ${options.assetIds.length} 条`:'全部素材';};renderScope();
    const read=button('读取结果',()=>readResult(activeId));read.hidden=true;submitRow.append(scope,submit,read);
    const status=E('p','','cs-status'),unitList=E('div',null,'cs-units');status.setAttribute('role','status');status.setAttribute('aria-live','polite');
    copy.append(copyHead,editor,submitRow,status,unitList);
    const candidateHead=E('div',null,'cs-column-head'),candidateCount=E('span','','cs-scope'),candidateList=E('div',null,'cs-candidate-list');
    candidateHead.append(E('h3','候选'),candidateCount);candidates.append(candidateHead,candidateList);
    candidateList.append(E('p','查找后显示片段','cs-placeholder'));preview.append(E('p','片段预览','cs-placeholder'));
    body.append(copy,candidates,preview);

    let epoch=0,key=null,signature='',activeId=null,lastInput=null,jobResult=null,selectedUnit=null,previewFrame=null;
    const assets=new Map(),live=()=>body.isConnected;
    function stopPreview(){if(previewFrame!==null)cancelAnimationFrame(previewFrame);previewFrame=null;preview.querySelectorAll('video').forEach(v=>v.pause());}
    function stop(){stopPreview();++epoch;}
    const observer=new MutationObserver(()=>{if(!live()){stop();observer.disconnect();}});
    function getAsset(id){
      if(!assets.has(id))assets.set(id,UI.request('/api/production/assets/'+id).catch(error=>{assets.delete(id);throw error;}));
      return assets.get(id);
    }
    function busy(active){submit.disabled=active;submit.textContent=active?'查找中…':jobResult?'重新查找':'查找片段';script.disabled=active;brief.disabled=active;mode.disabled=active;}
    function failure(message){status.className='cs-status error';status.textContent=message;busy(false);}
    function changed(){
      if(!lastInput)return;
      const dirty=script.value!==lastInput.script||brief.value!==lastInput.brief||(lastInput.retrieval_mode&&mode.value!==lastInput.retrieval_mode);
      const use=preview.querySelector('.cs-use');if(use)use.disabled=dirty;
      if(dirty)status.textContent='文案已修改';else status.textContent='';
    }
    script.oninput=brief.oninput=mode.onchange=changed;

    async function showCandidate(candidate,unit){
      stopPreview();const token=++epoch;
      for(const b of candidateList.querySelectorAll('button[data-clip-id]'))b.setAttribute('aria-pressed',String(b.dataset.clipId===candidate.clip_id));
      preview.replaceChildren(E('p','加载片段…','cs-placeholder'));
      try{
        if(candidate.source_state&&candidate.source_state!=='current')throw new Error('该历史候选的源素材已变化或缺失，请重新查找。');
        const asset=await getAsset(candidate.asset_id);if(!live()||token!==epoch)return;
        if(candidate.fingerprint&&asset.fingerprint&&candidate.fingerprint!==asset.fingerprint)throw new Error('素材已重新关联，请重新查找。');
        const heading=E('div',null,'cs-preview-head');heading.append(E('strong',candidate.asset_name),E('span',`${clock(candidate.start_ms)} – ${clock(candidate.end_ms)}`));
        const stage=E('div',null,'cs-video-stage'),video=E('video');video.controls=true;video.muted=true;video.playsInline=true;video.preload='metadata';video.setAttribute('aria-label','候选片段预览');
        video.src=media(asset.metadata.preview||asset.path);if(asset.metadata.cover)video.poster=media(asset.metadata.cover);
        video.onloadedmetadata=()=>{video.currentTime=candidate.start_ms/1000;};
        const tick=()=>{if(token!==epoch||video.paused)return;if(video.currentTime>=candidate.end_ms/1000){video.pause();video.currentTime=candidate.end_ms/1000;return;}previewFrame=requestAnimationFrame(tick);};
        video.onplay=()=>{if(video.currentTime<candidate.start_ms/1000||video.currentTime>=candidate.end_ms/1000)video.currentTime=candidate.start_ms/1000;previewFrame=requestAnimationFrame(tick);};
        video.onpause=()=>{if(previewFrame!==null)cancelAnimationFrame(previewFrame);previewFrame=null;};
        video.onerror=()=>{stage.replaceChildren(E('p','无法播放此片段','cs-placeholder'));};stage.append(video);
        const evidence=E('details',null,'cs-evidence');evidence.append(E('summary',jobResult?.version==='v2.0.retrieval'?'召回与初筛依据':'匹配依据'),E('p',candidate.visual_content||''),E('p',candidate.reason));
        if(candidate.recall_sources)evidence.append(E('p','召回来源：'+candidate.recall_sources.map(s=>s==='usage'?'用途':'画面').join('、')));
        if(jobResult?.version==='v2.0.retrieval')evidence.append(E('p','初始候选，尚待视觉核验和裁剪。'));
        const used=new Set((candidate.suitable_contents||[]).flatMap(u=>u.experience_ids));
        for(const ref of (candidate.experiences||[]).filter(e=>used.has(e.id))){
          const source=E('div',null,'cs-reference'),link=E('a','查看参考视频');link.target='_blank';link.rel='noopener';link.href='/reference-av?'+UI.qs({video_id:ref.video_id,run_id:ref.preprocess_id});
          source.append(E('blockquote',ref.original_text),E('p',ref.visual_method),link);evidence.append(source);
        }
        preview.replaceChildren(heading,stage);
        if(options.onChoose&&jobResult?.version!=='v2.0.retrieval'){
          const use=button('使用片段',async()=>{use.disabled=true;try{if(await options.onChoose(candidate,unit,asset)!==false){stop();UI.closeDrawer();}}catch(e){UI.toast(e.message,true);}finally{if(live())use.disabled=false;}},'primary cs-use');preview.append(use);
        }
        preview.append(evidence);changed();
      }catch(error){if(live()&&token===epoch)preview.replaceChildren(E('p',error.message,'cs-placeholder'));}
    }

    function selectUnit(unit){
      selectedUnit=unit.id;stopPreview();++epoch;
      for(const b of unitList.querySelectorAll('button'))b.setAttribute('aria-current',String(b.dataset.unitId===unit.id));
      candidateList.replaceChildren();candidateCount.textContent=unit.candidates.length?String(unit.candidates.length):'';
      if(!unit.candidates.length){candidateList.append(E('p','未找到片段','cs-placeholder'));preview.replaceChildren(E('p','片段预览','cs-placeholder'));return;}
      const renderCandidate=(target,candidate)=>{
        const row=button('',()=>showCandidate(candidate,unit),'cs-candidate'),image=E('img'),text=E('span',null,'cs-candidate-copy');image.alt='';image.loading='lazy';
        row.dataset.clipId=candidate.clip_id;row.setAttribute('aria-label',`${candidate.asset_name}，${clock(candidate.start_ms)}至${clock(candidate.end_ms)}`);
        const source=candidate.recall_sources?.map(s=>s==='usage'?'用途':'画面').join(' + ');
        text.append(E('span',candidate.asset_name,'cs-candidate-name'),E('span',candidate.suitable_contents?.[0]?.content||candidate.visual_content||candidate.reason,'cs-candidate-use'),E('span',`${clock(candidate.start_ms)} – ${clock(candidate.end_ms)}${source?' · '+source:''}`,'cs-candidate-time'));
        row.append(image,text);target.append(row);
        if(jobResult?.version==='v2.0.retrieval'){
          if(!candidate.source_state||candidate.source_state==='current')image.src='/api/production/visual-runs/'+encodeURIComponent(candidate.analysis_id)+'/frames/'+encodeURIComponent(candidate.start_frame_id);
        }else getAsset(candidate.asset_id).then(asset=>{if(row.isConnected&&asset.metadata.cover)image.src=media(asset.metadata.cover);}).catch(()=>{});
      };
      if(unit.candidates.length>10)UI.pagedList(candidateList,unit.candidates,renderCandidate,undefined,'cs-candidate-list');else unit.candidates.forEach(c=>renderCandidate(candidateList,c));
      showCandidate(unit.candidates[0],unit);
    }

    function draw(job){
      if(job.status!=='done')return;
      jobResult=job.result;lastInput=job.input;read.hidden=true;status.textContent=jobResult.version==='v2.0.retrieval'?'初始候选，待视觉核验'+(jobResult.asset_failures?.length?`；${jobResult.asset_failures.length} 条素材不可参与`:'')+(jobResult.source_stale_count?'；部分历史候选源已失效':'')+(jobResult.index_current===false?'；召回使用的是历史索引':''):'';editor.hidden=true;edit.hidden=false;edit.textContent='编辑';
      unitList.replaceChildren();
      const renderUnit=(target,unit)=>{
        const row=button('',()=>selectUnit(unit),'cs-unit');row.dataset.unitId=unit.id;row.append(E('span',unit.original_text),E('span',unit.candidates.length?`${unit.candidates.length} 个片段`:'未找到片段','cs-unit-meta'));row.setAttribute('aria-current',String(unit.id===selectedUnit));target.append(row);
      };
      if(jobResult.units.length>10){const pos=Math.max(0,jobResult.units.findIndex(u=>u.id===selectedUnit));UI.pagedList(unitList,jobResult.units,renderUnit,{page:Math.floor(pos/10)+1,size:10},'cs-units');}else jobResult.units.forEach(u=>renderUnit(unitList,u));
      const unit=jobResult.units.find(u=>u.id===selectedUnit)||jobResult.units[0];if(unit)selectUnit(unit);
    }
    async function retry(id){
      busy(true);try{await UI.request(api+'/'+id+'/retry',{method:'POST',body:{}});read.hidden=false;status.textContent='已提交重试，完成后点击读取结果';}catch(error){failure(error.message);}
    }
    async function readResult(id){
      if(!live())return;
      try{
        const job=await UI.request(api+'/'+id);if(!live()||activeId!==id)return;
        const active=['queued','running'].includes(job.status);busy(active);
        if(active){status.className='cs-status';status.textContent='正在查找片段，稍后点击读取结果';read.hidden=false;return;}
        if(job.status==='done'){draw(job);busy(false);return;}
        failure(job.error||'任务已中断');candidateList.replaceChildren(button('重试',()=>retry(id)));
      }catch(error){failure(error.message);}
    }
    async function submitSearch(){
      if(!script.value.trim()){script.focus();return;}
      stop();jobResult=null;lastInput=null;unitList.replaceChildren();candidateList.replaceChildren();preview.replaceChildren(E('p','片段预览','cs-placeholder'));status.className='cs-status';status.textContent='';busy(true);
      try{
        const payload={script:script.value,brief:brief.value,retrieval_mode:mode.value};if(options.assetIds?.length)payload.asset_ids=options.assetIds;
        if(options.projectSnapshot)payload.project_snapshot=options.projectSnapshot;
        if(options.explicitConstraints)payload.explicit_constraints=options.explicitConstraints;
        const next=JSON.stringify(payload);if(next!==signature){signature=next;key=UI.uuid();}payload.request_id=key;
        const job=await UI.request(api,{method:'POST',body:payload});if(!live())return;activeId=job.search_id;
        try{localStorage.setItem('content-search:'+String(options.projectId||'library'),activeId);}catch{}
        read.hidden=false;status.textContent='已提交查找，完成后点击读取结果';
      }catch(error){failure(error.message);}
    }
    UI.openDrawer('文案选片',body);observer.observe(document.body,{childList:true,subtree:true});
    let old=options.searchId;try{old=old||localStorage.getItem('content-search:'+String(options.projectId||'library'));}catch{}
    if(old){try{
      const job=await UI.request(api+'/'+old);if(!live())return;
      const sameScript=!options.script||job.input.script===options.script;
      const sameScope=!options.assetIds?.length||JSON.stringify(options.assetIds)===JSON.stringify(job.input.asset_ids);
      if(sameScript&&sameScope){options.assetIds=job.input.asset_ids;renderScope();script.value=job.input.script;brief.value=job.input.brief;mode.value=job.input.retrieval_mode||'dual';activeId=old;if(job.status==='done'){draw(job);busy(false);}else{busy(['queued','running'].includes(job.status));read.hidden=false;status.textContent=job.error||'点击读取结果查看任务';}}
    }catch{}}
  }
  return {open};
})();
