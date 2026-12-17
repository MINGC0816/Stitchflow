/* Independent learning management, opened inside 文案分析. No model polling. */
(() => {
  const trigger = document.getElementById('creation-knowledge');
  if (!trigger) return;
  const api='/api/manage/creation-knowledge';
  const date=v=>v?new Date(v).toLocaleString('zh-CN'):'—';
  const type=v=>({full:'全量学习',incremental:'增量学习',migration:'旧缓存迁移'}[v]||v);
  const status=v=>({queued:'等待执行',running:'学习中',done:'已完成',failed:'失败',interrupted:'已中断'}[v]||v);
  const el=(tag,text=null,cls='')=>UI.el(tag,text,cls);
  const button=(text,fn,cls='')=>{const b=el('button',text,cls);b.type='button';b.onclick=fn;return b;};
  trigger.onclick=()=>{
    let data=null,tab='notes',selectedVersion=null,requestSeq=0,busy=false,eventSource=null,refreshTimer=null;
    let openNotes=new Set();const pages=new Map();const pager=(root,items,key,render)=>{if(!pages.has(key))pages.set(key,{page:1,size:10});UI.pagedList(root,items,render,pages.get(key))};
    const root=el('div',null,'ck-root'),head=el('div',null,'ck-overview'),controls=el('div',null,'ck-controls'),tabs=el('div',null,'ck-tabs'),body=el('div',null,'ck-body'),error=el('p','','ck-error');
    error.setAttribute('role','alert');error.hidden=true;
    root.append(head,controls,error,tabs,body);
    const drawer=UI.openDrawer('创作知识',root,[{label:'关闭',onclick:UI.closeDrawer}]);
    drawer.classList.add('ck-drawer');
    // Close the EventSource when the existing shared drawer is removed.
    const observer=new MutationObserver(()=>{if(!root.isConnected){eventSource?.close();clearTimeout(refreshTimer);observer.disconnect();}});
    observer.observe(document.body,{childList:true,subtree:true});
    const showError=e=>{error.hidden=false;error.textContent=e.message||String(e);};
    const load=async()=>{
      if(!root.isConnected)return;
      const ticket=++requestSeq;
      try{
        const next=await UI.request(api);
        if(ticket!==requestSeq||!root.isConnected)return;
        data=next;error.hidden=true;render();
      }catch(e){if(ticket===requestSeq)showError(e);}
    };
    const action=async(path,payload,method='POST')=>{
      if(busy)return;
      busy=true;renderControls();error.hidden=true;
      try{
        const result=await UI.request(api+path,{method,body:payload});
        if(result.message)UI.toast(result.message);
        else if(result.already_running)UI.toast('已有学习任务，继续等待该任务');
        else if(result.task)UI.toast('学习任务已提交，不影响文案创作');
        else UI.toast('设置已保存');
        await load();
      }catch(e){showError(e);}
      finally{busy=false;if(root.isConnected)renderControls();}
    };
    const active=()=>data?.tasks.find(t=>t.status==='queued'||t.status==='running');
    const metric=(name,value)=>{const card=el('div',null,'ck-metric');card.append(el('span',name),el('strong',value));return card;};
    function renderHead(){
      head.replaceChildren();
      if(!data){head.append(el('p','正在读取创作知识…'));return;}
      const p=data.pending,c=data.current,a=active(),metrics=el('div',null,'ck-metrics');
      metrics.append(metric('有效真实原文',data.source_count+' 篇'),metric('当前已覆盖',p.unchanged+' 篇'),metric('待更新',`${p.added+p.modified} 篇 · 移除 ${p.removed}`),metric('有效知识',c?`${c.valid_note_count} 条`:'尚未学习'));
      const line=el('div',null,'ck-current');
      line.append(el('strong',c?`生效版本 ${c.version_id.slice(0,8)}`:'暂无生效知识'),el('span',c?`${type(c.mode)} · ${date(c.created_at)} · ${c.model||'未知模型'}`:'无知识时，创作直接参考原文，不等待学习。'));
      if(c&&!c.summary_count)line.append(el('span','当前知识依据已失效，创作将仅使用原文。','ck-warning'));
      if(p.prompt_changed)line.append(el('span','学习提示词已变化，下次更新将全量学习。','ck-warning'));
      if(!data.model_configured)line.append(el('span','尚未配置模型 API Key。请在大模型设置中配置。','ck-warning'));
      if(data.auto_failed)line.append(el('span','最近学习失败，已停止重复自动提交；可查看任务并手动重试。','ck-warning'));
      if(data.scan_error)line.append(el('span',data.scan_error,'ck-warning'));
      if(a)line.append(el('span',`${status(a.status)}：${a.stage}（创作仍可使用当前生效知识）`,'ck-running'));
      head.append(metrics,line);
    }
    function renderControls(){
      controls.replaceChildren();if(!data)return;
      const a=active(),p=data.pending,change=!!(p.added||p.modified||p.removed||p.prompt_changed||!data.current);
      const label=el('label',null,'ck-auto');const check=el('input');check.type='checkbox';check.checked=data.auto_update;check.disabled=busy;
      check.onchange=()=>action('/settings',{auto_update:check.checked},'PUT');label.append(check,el('strong','自动更新'));
      const hint=el('span',`素材变化后合并学习（约 ${Math.round(data.debounce_seconds/60)} 分钟，批量分析完成后执行）。关闭后可手动更新。`,'ck-muted');
      const btns=el('div',null,'ck-button-row');
      const inc=button('增量更新',()=>action('/tasks',{mode:'incremental'}),'primary');
      const full=button('全量重新学习',()=>{if(window.confirm('重新学习全部有效原文，产生模型调用费用。旧知识会保留到新版本成功。是否继续？'))action('/tasks',{mode:'full'});});
      inc.disabled=busy||!!a||!change||(!data.model_configured&&data.source_count>0)||(!data.source_count&&!data.current);
      full.disabled=busy||!!a||(!data.model_configured&&data.source_count>0)||(!data.source_count&&!data.current);
      btns.append(inc,full,button('刷新状态',load));controls.append(label,hint,btns);
    }
    function renderTabs(){
      tabs.replaceChildren();for(const [key,label] of [['notes','完整学习成果'],['summary','创作知识摘要'],['tasks','学习任务'],['versions','版本记录']]){
        const b=button(label,()=>{tab=key;selectedVersion=null;renderTabs();renderBody();},tab===key?'active':'');b.setAttribute('aria-pressed',String(tab===key));tabs.append(b);
      }
    }
    function noteList(notes,version,validity,section=tab){
      const list=el('div',null,'ck-note-list');
      if(!notes?.length){list.append(el('p','暂无可展示的知识。','ck-empty'));return list;}
      pager(list,notes,version+section,(target,n,i)=>{
        const key=version+'-'+section+'-'+i,card=el('article',null,'ck-note');
        card.append(el('span',`知识 ${i+1}${validity?.[i]===false?' · 依据失效，不参与创作':''}`,validity?.[i]===false?'ck-warning':'ck-muted'),el('p',n.insight));
        const details=el('details',null,'ck-evidence');details.open=openNotes.has(key);details.ontoggle=()=>{if(details.open)openNotes.add(key);else openNotes.delete(key);};
        details.append(el('summary',`查看 ${n.evidence?.length||0} 条原文依据`));
        for(const e of n.evidence||[]){
          const row=el('div',null,'ck-quote');row.append(el('blockquote',e.quote));
          const source=el('div',null,'ck-source');source.hidden=true;
          const b=button('查看完整原文 · '+e.source_id.slice(0,10),async()=>{
            if(!source.hidden){source.hidden=true;return;}
            source.hidden=false;source.replaceChildren(el('p','读取原文…'));b.disabled=true;
            try{const raw=await UI.request(api+'/sources/'+encodeURIComponent(e.source_id)+'?version='+encodeURIComponent(version));source.replaceChildren(el('strong',raw.title||'原始素材'),el('span',raw.historical_snapshot?'学习时的原文快照':'当前原文','ck-muted'),el('pre',raw.content));}
            catch(err){source.replaceChildren(el('p',err.message,'ck-warning'));}finally{b.disabled=false;}
          },'link-button');row.append(b,source);details.append(row);
        }
        card.append(details);target.append(card);
      });return list;
    }
    function versionDetail(v){
      const view=el('div',null,'ck-version-detail');
      view.append(el('h3','版本 '+v.version_id.slice(0,8)),el('p',`${date(v.created_at)} · ${type(v.mode)} · ${v.source_count} 篇 · ${v.note_count} 条知识`,'ck-muted'));
      if(v.invalid_note_count)view.append(el('p',`有 ${v.invalid_note_count} 条历史知识的原文已变化或移除，不参与当前创作。`,'ck-warning'));
      if(v.changes){const c=v.changes;view.append(el('p',`较上一版：新增原文 ${c.added_sources} 篇、修改 ${c.modified_sources} 篇、移除 ${c.removed_sources} 篇；新增/改写知识 ${c.added_notes} 条、移除/改写 ${c.removed_notes} 条。`,'ck-muted'));}
      view.append(el('h4','完整学习成果'),noteList(v.insights,v.version_id,v.insight_validity,'historical-notes'),el('h4','原版创作知识摘要'),noteList(v.summary,v.version_id,v.summary_validity,'historical-summary'));
      return view;
    }
    function renderBody(){
      body.replaceChildren();if(!data)return;
      const c=data.current;
      if(tab==='notes'||tab==='summary'){
        const hint=tab==='notes'?'完整学习成果保留语料中的共性、差异和原文依据；不会作为固定模板。':'以下为新创作实际可读取的知识摘要。已失效依据已排除。';
        body.append(el('p',hint,'ck-muted'));
        if(!c){body.append(el('p','尚未学习。可开启自动更新或手动全量学习。','ck-empty'));return;}
        if(tab==='notes'&&c.invalid_note_count)body.append(el('p',`其中 ${c.invalid_note_count} 条知识的原文已变化或失效；摘要中不再使用。`,'ck-warning'));
        body.append(noteList(tab==='notes'?c.insights:c.usable_summary,c.version_id,tab==='notes'?c.insight_validity:undefined));return;
      }
      if(tab==='tasks'){
        if(!data.tasks.length)body.append(el('p','暂无学习任务。','ck-empty'));
        pager(body,data.tasks,'tasks',(target,t)=>{
          const card=el('article',null,'ck-task'),h=el('div',null,'ck-task-head');h.append(el('strong',type(t.mode)),UI.pill(status(t.status),t.status==='failed'?'warn':t.status==='done'?'good':''));
          card.append(h,el('p',`${t.trigger==='auto'?'自动':'手动'} · ${date(t.created_at)} · ${t.model||'等待配置'}`,'ck-muted'),el('p',t.stage));
          if(t.source_count!=null)card.append(el('p',`素材 ${t.source_count} 篇 · 本次学习 ${t.changed_count} 篇 · 批次 ${t.progress}/${t.total_batches}`,'ck-muted'));
          if(t.total_batches>0){const progress=el('progress');progress.max=t.total_batches;progress.value=t.progress;card.append(progress);}
          if(t.error)card.append(el('p',t.error,'ck-error'));
          if(t.status==='failed'){const b=button('重试失败任务',()=>action('/tasks/'+t.task_id+'/retry',{}));b.disabled=busy||!!active();card.append(b);}
          target.append(card);
        });return;
      }
      if(!data.versions.length)body.append(el('p','暂无知识版本。','ck-empty'));
      pager(body,data.versions,'versions',(target,v)=>{
        const card=el('article',null,'ck-task'),h=el('div',null,'ck-task-head');h.append(el('strong','版本 '+v.version_id.slice(0,8)));if(v.version_id===data.active_version)h.append(UI.pill('当前生效','good'));
        card.append(h,el('p',`${type(v.mode)} · ${date(v.created_at)} · ${v.model||'未知模型'}`,'ck-muted'),el('p',`${v.source_count} 篇原文 · ${v.note_count} 条知识 · 当前可用摘要 ${v.summary_count} 条`));
        const row=el('div',null,'ck-button-row');
        row.append(button('查看版本',async()=>{try{selectedVersion=await UI.request(api+'/versions/'+v.version_id);renderBody();}catch(e){showError(e);}}));
        if(v.version_id!==data.active_version){const restore=button('恢复此版本',()=>{if(window.confirm('恢复此版本将同时关闭自动更新，防止自动覆盖；可随后重新开启。失效原文不会恢复。是否继续？'))action('/restore',{version_id:v.version_id});});restore.disabled=busy||!!active()||!v.summary_count;row.append(restore);}
        card.append(row);if(selectedVersion?.version_id===v.version_id)card.append(versionDetail(selectedVersion));target.append(card);
      });
    }
    function render(){renderHead();renderControls();renderTabs();renderBody();}
    render();load();
    if(typeof EventSource!=='undefined'){
      eventSource=new EventSource(api+'/stream');
      eventSource.addEventListener('changed',()=>{clearTimeout(refreshTimer);refreshTimer=setTimeout(load,120);});
      // Browser reconnects automatically. Manual refresh is available if SSE is unavailable.
    }
  };
})();
