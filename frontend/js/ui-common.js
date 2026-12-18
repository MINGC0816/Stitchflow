/* Shared primitives for the v0.4.8 paginated administration pages. */
const UI={
  nav:[['/accounts','◎','对标账号'],['/videos','▣','视频素材'],['/transcriptions','≡','口播文案'],['/analyses','◇','文案分析'],['/write','✎','文案工厂'],['/reference-av','◈','音画学习'],['/creative-library','▤','剧情素材库'],['/video-projects','▷','剧情模式'],['/material-library','▩','整合素材库'],['/material-integration','▦','整合模式'],['/blogger-library','▤','讲解素材库'],['/blogger-explainer','▷','讲解模式'],['/outfit-library','▤','混剪素材库'],['/model-outfits','▷','混剪模式']],
  page:1,size:10,
  uuid(){
    const crypto=globalThis.crypto;
    if(typeof crypto?.randomUUID==='function')return crypto.randomUUID();
    // getRandomValues is also available on LAN HTTP pages, unlike randomUUID.
    const bytes=crypto.getRandomValues(new Uint8Array(16));
    bytes[6]=(bytes[6]&0x0f)|0x40;
    bytes[8]=(bytes[8]&0x3f)|0x80;
    const hex=Array.from(bytes,value=>value.toString(16).padStart(2,'0')).join('');
    return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`;
  },
  el(tag,text='',className=''){const e=document.createElement(tag);if(text!==null)e.textContent=String(text);if(className)e.className=className;return e},
  async request(path,{method='GET',body,cache}={}){const headers={'X-Analysis-Template':UI.templateId||'default'};if(body!==undefined)headers['Content-Type']='application/json';const res=await fetch(path,{method,headers,cache,body:body===undefined?undefined:JSON.stringify(body)});let value;try{value=await res.json()}catch{throw new Error('服务器未返回有效 JSON')};if(!res.ok)throw new Error(value.error||'请求失败');if(method!=='GET'&&path.startsWith('/api/manage/analysis-')&&value.template_version)window.dispatchEvent(new Event('template-config-changed'));return value},
  qs(params){const q=new URLSearchParams();for(const [k,v] of Object.entries(params)){if(v!==''&&v!=null)q.set(k,String(v))}return q.toString()},
  toast(message,error=false){const old=document.querySelector('.toast');if(old)old.remove();const n=UI.el('div',message,'toast'+(error?' error':''));document.body.append(n);setTimeout(()=>n.remove(),4800)},
  _navSvg(url){
    const s=(d)=>`<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
    const map={
      '/accounts':s('<circle cx="12" cy="8" r="4"/><path d="M5 20a7 7 0 0 1 14 0"/>'),
      '/videos':s('<rect x="3" y="5" width="18" height="14" rx="2"/><polygon points="10 9 15 12 10 15 10 9" fill="currentColor" stroke="none"/>'),
      '/transcriptions':s('<path d="M4 6h16M4 12h12M4 18h9"/><circle cx="18" cy="17" r="2.5"/>'),
      '/analyses':s('<path d="M4 19h16"/><path d="M7 15v-4M12 15V7M17 15v-6"/>'),
      '/write':s('<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 1 1 3 3L7 19l-4 1 1-4 12.5-12.5z"/>'),
      '/reference-av':s('<path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6-10-6-10-6z"/><circle cx="12" cy="12" r="2.5"/>'),
      '/production-assets':s('<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>'),
      '/creative-library':s('<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z"/><path d="M10 13l2 2 4-4"/>'),
      '/video-projects':s('<rect x="2.5" y="4" width="19" height="16" rx="2"/><path d="M7 4v16M17 4v16M2.5 9h4.5M2.5 15h4.5M17 9h4.5M17 15h4.5"/>'),
      '/material-library':s('<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="9" cy="6" r="1.5" fill="currentColor"/><circle cx="15" cy="12" r="1.5" fill="currentColor"/><circle cx="11" cy="18" r="1.5" fill="currentColor"/>'),
      '/material-integration':s('<rect x="3" y="4" width="8" height="7" rx="1.5"/><rect x="13" y="13" width="8" height="7" rx="1.5"/><path d="M11 7.5h4a2 2 0 0 1 2 2V13M13 16.5H9a2 2 0 0 1-2-2V11"/>'),
      '/blogger-library':s('<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 10a7 7 0 0 0 14 0"/><path d="M12 17v4M8 21h8"/>'),
      '/blogger-explainer':s('<circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><path d="M20 4L8.12 15.88M14.47 14.48L20 20M8.12 8.12L12 12"/>'),
      '/outfit-library':s('<path d="M12 5a2 2 0 1 0-2-2"/><path d="M12 5v2l7.5 4.6a1.5 1.5 0 0 1-.8 2.8H5.3a1.5 1.5 0 0 1-.8-2.8L12 7"/><path d="M6 19h12"/>'),
      '/model-outfits':s('<rect x="4" y="3" width="16" height="18" rx="2.5"/><path d="M9.5 8.5l6 3.5-6 3.5v-7z" fill="currentColor" stroke="none"/>'),
      '_settings':s('<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09c-.66 0-1.25.4-1.51 1z"/>'),
    };
    return map[url]||s('<circle cx="12" cy="12" r="4"/>');
  },
  goBack(fallbackUrl='/'){
    try{
      if(document.referrer){
        const ref=new URL(document.referrer,location.origin);
        if(ref.origin===location.origin && (ref.pathname!==location.pathname || ref.search!==location.search) && history.length>1){
          history.back();
          return;
        }
      }
    }catch{}
    location.href=fallbackUrl||'/';
  },
  _injectContextBack(active){
    try{
      if(!document.referrer || history.length<=1)return;
      const ref=new URL(document.referrer,location.origin);
      if(ref.origin!==location.origin)return;
      if(ref.pathname===location.pathname && ref.search===location.search)return;
      if(document.querySelector('.ui-back-btn, #vp-back, #av-back, #backToListBtn, #btn-back-list'))return;
      const host=document.querySelector('.page-actions')||document.querySelector('#production-actions');
      if(!host)return;
      const btn=UI.el('button','← 返回上一步','ui-back-btn');
      btn.type='button';
      btn.title='返回上一页';
      btn.onclick=()=>UI.goBack(ref.pathname+ref.search);
      host.prepend(btn);
    }catch{}
  },
  setNav(active,title){
    // Only module landing pages repeat the active navigation label.
    document.body.classList.toggle('module-home', UI.nav.some(([url,,label])=>url===active && label===title));
    const sidebar=document.getElementById('app-sidebar');sidebar.innerHTML='<div class="brand"><span class="brand-mark" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none"><path d="M5 7.5C5 6.12 6.12 5 7.5 5h4.5c2.49 0 4.5 2.01 4.5 4.5S14.49 14 12 14H9.5" stroke="currentColor" stroke-width="2.1" stroke-linecap="round"/><path d="M19 16.5c0 1.38-1.12 2.5-2.5 2.5H12c-2.49 0-4.5-2.01-4.5-4.5S9.51 10 12 10h2.5" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" opacity=".55"/></svg></span><div class="brand-copy"><div class="brand-title">Stitchflow</div><div class="brand-sub">AI Content Studio</div></div></div><nav class="nav"></nav>';const nav=sidebar.querySelector('.nav');for(const [url,icon,label] of UI.nav){const a=UI.el('a',null,url===active?'active':'');a.href=url;const i=UI.el('span',null,'nav-icon');i.innerHTML=UI._navSvg(url);const l=UI.el('span',label,'nav-label');a.append(i,l);nav.append(a)}const foot=UI.el('div',null,'sidebar-foot'),settings=UI.el('button',null,'llm-settings-button');settings.type='button';const si=UI.el('span',null,'nav-icon');si.innerHTML=UI._navSvg('_settings');settings.append(si,UI.el('span','大模型设置','nav-label'));settings.onclick=UI.openLlmSettings;foot.append(settings);sidebar.append(foot);document.getElementById('breadcrumbs').textContent=title;UI._injectContextBack(active)},
  setText(id,text){const node=document.getElementById(id);if(node)node.textContent=text},
  formatNum(v){return v==null?'—':Number(v).toLocaleString('zh-CN')},
  // Timestamps are stored in UTC ('...+00:00'); slice() would show UTC wall-clock and
  // look 8h behind on a +08 device. Render in the viewer's own zone instead, and
  // keep naive strings (no offset) as-is rather than guessing an offset for them.
  formatDate(v){
    if(!v)return '—';
    const text=String(v);
    if(!/[zZ]$|[+-]\d{2}:\d{2}$/.test(text))return text.replace('T',' ').slice(0,16);
    const date=new Date(text);
    if(Number.isNaN(date.getTime()))return text.replace('T',' ').slice(0,16);
    const pad=n=>String(n).padStart(2,'0');
    return date.getFullYear()+'-'+pad(date.getMonth()+1)+'-'+pad(date.getDate())+' '+pad(date.getHours())+':'+pad(date.getMinutes());
  },
  pill(t,tone=''){return UI.el('span',t,'pill '+tone)},
  td(row,content){const td=UI.el('td');if(content instanceof Node)td.append(content);else td.textContent=content==null?'—':String(content);row.append(td);return td},
  action(label,handler,danger=false){const b=UI.el('button',label,'link-button'+(danger?' red':''));b.type='button';b.addEventListener('click',handler);return b},
  pagination(root,data,onPage,onSize){root.replaceChildren();const left=UI.el('div');left.append(document.createTextNode(`共 ${UI.formatNum(data.total)} 条 · 第 ${data.page} / ${data.total_pages} 页 · 每页`));const sel=UI.el('select',null,'size-select');for(const n of [...new Set([10,20,50,Number(data.page_size)])].filter(n=>n>0).sort((a,b)=>a-b)){const opt=new Option(n+' 条',n);opt.selected=Number(data.page_size)===n;sel.add(opt)}sel.onchange=()=>onSize(Number(sel.value));left.append(sel);const right=UI.el('div',null,'page-controls');const add=(label,p,active=false,disabled=false)=>{const b=UI.el('button',label,active?'selected':'');b.disabled=disabled;b.onclick=()=>onPage(p);right.append(b)};add('上一页',data.page-1,false,data.page<=1);const start=Math.max(1,Math.min(data.page-2,Math.max(1,data.total_pages-4)));for(let p=start;p<=Math.min(data.total_pages,start+4);p++)add(p,p,p===data.page);add('下一页',data.page+1,false,data.page>=data.total_pages);root.append(left,right)},
  localPage(items,page=1,size=10){const total=items.length,total_pages=Math.max(1,Math.ceil(total/size));page=Math.max(1,Math.min(page,total_pages));return {items:items.slice((page-1)*size,page*size),total,total_pages,page,page_size:size}},
  pagedList(root,items,render,state={page:1,size:10},className=''){
    const list=UI.el('div',null,className),pager=UI.el('div',null,'pagination');root.append(list,pager);
    const draw=()=>{const data=UI.localPage(items,state.page,state.size);state.page=data.page;list.replaceChildren();data.items.forEach((item,i)=>render(list,item,(data.page-1)*data.page_size+i));pager.hidden=data.total<=10;UI.pagination(pager,data,p=>{state.page=p;draw()},n=>{state.size=n;state.page=1;draw()});};draw();return list;
  },
  async compatibleTaskPage(url,params,normalize){
    const data=await UI.request(url+'?'+UI.qs(params),{cache:'no-store'});const raw=Array.isArray(data)?data:data?.items;
    if(!Array.isArray(raw))throw new Error('任务接口未返回有效列表');
    const size=Number(params.page_size),total=Number(data?.total),page=Number(data?.page);
    if(data?.total!=null&&Number.isInteger(total)&&total>=raw.length&&Number.isInteger(page)&&page>=1&&Number(data.page_size)===size)return {...data,items:raw.map(normalize),total,page,page_size:size,total_pages:Math.max(1,Math.ceil(total/size))};
    const q=String(params.q||'').trim().toLowerCase();const items=raw.map(normalize).filter(i=>(!params.status||i.status===params.status)&&(!q||[i.object_name,i.object_id,i.asset_id,i.task_type,i.stage,i.detail,i.error,i.id].some(v=>String(v??'').toLowerCase().includes(q))));items.sort((a,b)=>String(b.created_at||'').localeCompare(String(a.created_at||'')));return {...UI.localPage(items,Number(params.page),size),notice:raw.length>=100?'旧接口只返回有限历史记录；当前分页基于已返回记录。':''};
  },
  openDrawer(title, body, buttons = []) {
    const opener = UI._drawerOpener || document.activeElement;
    UI.closeDrawer(false);
    UI._drawerOpener = opener;
    const shade = UI.el('div', null, 'drawer-backdrop');
    const drawer = UI.el('section', null, 'drawer');
    drawer.setAttribute('aria-label', title);
    drawer.setAttribute('role', 'dialog');
    drawer.setAttribute('aria-modal', 'true');
    drawer.tabIndex = -1;
    const heading = UI.el('div', null, 'drawer-head');
    const close = UI.el('button', '✕', 'modal-close');
    close.type = 'button';
    close.setAttribute('aria-label', '关闭');
    close.onclick = UI.closeDrawer;
    heading.append(UI.el('h2', title), close);
    const main = UI.el('div', null, 'drawer-body');
    const footer = UI.el('div', null, 'drawer-footer');
    main.append(body);
    for (const entry of buttons) {
      const button = UI.el('button', entry.label, entry.primary ? 'primary' : entry.danger ? 'danger' : '');
      button.type = 'button';
      button.onclick = entry.onclick;
      footer.append(button);
    }
    drawer.append(heading, main, footer);
    shade.onclick = event => { if (event.target === shade) UI.closeDrawer(); };
    shade.append(drawer);
    document.body.append(shade);
    document.body.classList.add('modal-open');
    UI._escape = event => { if (event.key === 'Escape' && !event.defaultPrevented) UI.closeDrawer(); };
    UI._focusTrap = event => {
      if (event.key !== 'Tab' || event.defaultPrevented) return;
      const controls = [...drawer.querySelectorAll('button, input, select, textarea, a[href], summary, [tabindex]')]
        .filter(control => control.tabIndex >= 0 && !control.disabled && control.getClientRects().length);
      if (!controls.length) { event.preventDefault(); drawer.focus(); return; }
      const first = controls[0], last = controls.at(-1);
      if (!drawer.contains(document.activeElement) || (event.shiftKey ? document.activeElement === first : document.activeElement === last)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      }
    };
    document.addEventListener('keydown', UI._escape);
    document.addEventListener('keydown', UI._focusTrap);
    requestAnimationFrame(() => {
      if (!drawer.isConnected) return;
      (main.querySelector('[autofocus],input:not([readonly]):not([type=hidden]),textarea,select') || close).focus();
    });
    return drawer;
  },
  closeDrawer(restoreFocus = true) {
    const shade = document.querySelector('.drawer-backdrop');
    const opener = UI._drawerOpener;
    shade?.remove();
    document.body.classList.remove('modal-open');
    if (UI._escape) document.removeEventListener('keydown', UI._escape);
    if (UI._focusTrap) document.removeEventListener('keydown', UI._focusTrap);
    UI._escape = null;
    UI._focusTrap = null;
    UI._drawerOpener = null;
    if (UI._modalTimer) clearInterval(UI._modalTimer);
    UI._modalTimer = null;
    if (shade && restoreFocus !== false && opener?.isConnected) opener.focus({ preventScroll: true });
  },
  field(label,value='',type='text',placeholder=''){const wrap=UI.el('label',null,'field');wrap.append(UI.el('span',label));const x=UI.el(type==='textarea'?'textarea':'input');if(type!=='textarea')x.type=type;x.value=value??'';x.placeholder=placeholder;if(type==='textarea')x.rows=4;wrap.append(x);return {wrap,input:x}},
  select(label,options,value){const wrap=UI.el('label',null,'field');wrap.append(UI.el('span',label));const select=UI.el('select');for(const [v,l] of options){const o=new Option(l,v);select.add(o)}select.value=value??'';wrap.append(select);return {wrap,input:select}},
  checkbox(label,value){const wrap=UI.el('label',null,'field-inline'),input=UI.el('input');input.type='checkbox';input.checked=!!value;wrap.append(input,document.createTextNode(label));return {wrap,input}},
  validateTags(s){return s.split(/[,，、\n]/).map(x=>x.trim()).filter(Boolean).slice(0,12)},
  safeMedia(path){return '/media/'+String(path).split('/').map(encodeURIComponent).join('/')},
  // Covers: signed CDN links (wechat video channels) expire and 400 later, so fall
  // back to the poster cached from the local MP4, then to a placeholder glyph.
  coverThumb(item,box){
    const wrap=UI.el('div',null,'video-thumb-wrap'),img=UI.el('img',null,'video-thumb');
    img.loading='lazy';img.alt='封面';
    const placeholder=()=>{const box2=UI.el('div','▣','video-thumb');box2.style.cssText='display:grid;place-items:center;color:#9aa9c5;font-size:22px';wrap.replaceChildren(box2)};
    img.onerror=()=>{if(!img.dataset.localCover){img.dataset.localCover='1';img.src='/api/media/cover/'+encodeURIComponent(item.video_id)}else placeholder()};
    // WeChat Channels links are already dead by the time a poster exists: ask the
    // local cache first so a page load does not fire doomed CDN requests.
    const local='/api/media/cover/'+encodeURIComponent(item.video_id);
    img.src=(item.cover_url&&/^https:\/\//.test(item.cover_url)&&item.platform!=='wechat_channels')?item.cover_url:local;
    wrap.append(img);box.append(wrap);
  },

  formatClock(value){const seconds=Math.max(0,Number(value)||0),whole=Math.floor(seconds),minutes=Math.floor(whole/60),secs=whole%60,centis=Math.floor((seconds-whole)*100);return String(minutes).padStart(2,'0')+':'+String(secs).padStart(2,'0')+'.'+String(centis).padStart(2,'0')},
  statusLabel(value){return {pending:'待处理',queued:'排队中',running:'处理中',done:'已完成',failed:'失败',interrupted:'已中断',cancelled:'已取消',scanning:'扫描中',index_pending:'索引中',index_failed:'索引失败',missing:'源文件缺失',stale:'已过期',no_speech:'无有效口播'}[value]||value||'未知'},
  statusTone(value){return value==='done'?'good':['failed','index_failed'].includes(value)?'bad':value==='queued'||value==='running'||value==='interrupted'||value==='stale'||value==='scanning'||value==='index_pending'?'warn':''},
  async refreshTaskBadge(buttonId,scope){const button=document.getElementById(buttonId);if(!button)return;try{const data=await UI.request('/api/manage/tasks?'+UI.qs({page:1,page_size:10,scope}));const count=Number(data.active_count)||0;button.textContent=button.dataset.label+(count?'（'+count+'）':'');button.classList.toggle('has-active',count>0)}catch{}},
  workspaceTaskFilters(toolbar){
    const query=UI.el('input'),status=UI.el('select');query.type='search';query.placeholder='搜索任务或对象';query.setAttribute('aria-label','搜索任务');status.setAttribute('aria-label','任务状态');
    for(const [value,label] of [['','全部状态'],['active','处理中'],['done','已完成'],['failed','失败 / 中断']])status.add(new Option(label,value));
    const filter={onchange:null,matches(item){const group=status.value,s=item.status;const pass=!group||(group==='active'?['queued','running','scanning','index_pending'].includes(s):group==='failed'?['failed','interrupted','index_failed','partial'].includes(s):s===group);return pass&&(!query.value.trim()||[item.label,item.kind,item.object_name,item.object_id,item.detail,item.stage,item.error].join(' ').toLowerCase().includes(query.value.trim().toLowerCase()));}};
    status.onchange=()=>filter.onchange?.();query.onkeydown=e=>{if(e.key==='Enter')filter.onchange?.();};query.oninput=()=>filter.onchange?.();toolbar.append(query,status);return filter;
  },
  openTaskDialog({scope,title,objectId='',endpoint='',search=false,extraStatuses=[],renderStage=null,normalizeItem=null,loadData=null,autoRefresh=true}){
    let page=1,size=10,epoch=0,loading=false,query='';
    const root=UI.el('div',null,'task-dialog'),filters=UI.el('div',null,'filters'),status=UI.el('select');
    status.setAttribute('aria-label','任务状态');
    for(const [value,label] of [['','全部状态'],['queued','排队中'],['running','处理中'],['done','已完成'],['failed','失败'],['interrupted','已中断'],...extraStatuses])status.add(new Option(label,value));
    const refresh=UI.el('button','刷新');
    if(search){const input=UI.el('input');input.type='search';input.placeholder='搜索任务或对象';input.setAttribute('aria-label','搜索任务');const submit=UI.el('button','查询','primary');const run=()=>{query=input.value.trim();page=1;load(true)};input.onkeydown=e=>{if(e.key==='Enter')run()};input.onsearch=run;submit.onclick=run;filters.append(input,submit)}
    filters.append(status,refresh);
    const wrap=UI.el('div',null,'table-wrap'),table=UI.el('table');table.className='task-table';const head=UI.el('thead'),headRow=UI.el('tr');
    for(const label of ['任务对象','类型','状态','当前阶段','创建时间','完成时间'])headRow.append(UI.el('th',label));
    head.append(headRow);const body=UI.el('tbody');table.append(head,body);wrap.append(table);const pages=UI.el('div',null,'pagination');const notice=UI.el('div',null,'entity-sub');notice.hidden=true;root.append(filters,wrap,notice,pages);
    const message=text=>{body.replaceChildren();const row=UI.el('tr'),cell=UI.td(row,text);cell.colSpan=6;cell.className='empty';body.append(row)};
    const load=async(force=false)=>{
      if(!root.isConnected||(!force&&loading))return;
      const token=++epoch;loading=true;if(!body.childNodes.length)message('正在读取任务…');
      try{
        const url=endpoint||(scope==='analysis'?'/api/manage/analysis-tasks':'/api/manage/tasks');
        const params={page,page_size:size,scope,status:status.value,object_id:objectId,q:query};
        const data=loadData?await loadData(url,params):await UI.request(url+'?'+UI.qs(params),{cache:'no-store'});
        if(token!==epoch||!root.isConnected)return;
        if(!Array.isArray(data?.items))throw new Error('任务接口未返回任务列表（items）');
        notice.textContent=data.notice||'';notice.hidden=!data.notice;
        if(page>data.total_pages){page=data.total_pages;return load(true)}
        page=Number(data.page)||page;
        const expanded=new Set([...body.querySelectorAll('details[open][data-task-key]')].map(n=>n.dataset.taskKey));
        const rows=document.createDocumentFragment();
        for(const raw of data.items){const item=normalizeItem?normalizeItem(raw):raw;const row=UI.el('tr'),object=UI.el('div');object.append(UI.el('div',item.object_name||'未知对象','entity-title'));const objectId=item.asset_id||item.video_id||item.object_id;if(objectId&&objectId!==item.object_name)object.append(UI.el('div',(item.asset_id?'素材 ID：':item.video_id?'视频 ID：':'对象 ID：')+objectId,'entity-sub'));UI.td(row,object);UI.td(row,item.task_type);UI.td(row,UI.pill(item.status==='partial'?'部分完成':UI.statusLabel(item.status),item.status==='partial'?'warn':UI.statusTone(item.status)));const stage=UI.el('div',item.error||item.stage||'—',item.error?'danger-text':'task-stage');stage.title=item.error||item.stage||'';if(renderStage)renderStage(stage,item,()=>load(true),expanded);UI.td(row,stage);UI.td(row,UI.formatDate(item.created_at));UI.td(row,UI.formatDate(item.completed_at||item.finished_at));rows.append(row)}
        body.replaceChildren(rows);if(!data.items.length)message('暂无任务记录');
        UI.pagination(pages,data,p=>{page=p;load(true)},n=>{size=n;page=1;load(true)});
      }catch(error){if(token===epoch&&root.isConnected){message('任务读取失败：'+error.message);pages.replaceChildren();notice.hidden=true}}finally{if(token===epoch)loading=false}
    };
    status.onchange=()=>{page=1;load(true)};refresh.onclick=()=>load(true);UI.openDrawer(title,root,[{label:'关闭',onclick:UI.closeDrawer}]);load();if(autoRefresh)UI._modalTimer=setInterval(()=>{if(!body.querySelector('button:disabled'))load()},3000);
  },
  async openLlmSettings(){
    try{
      const current=await UI.request('/api/llm-settings'),form=UI.el('div',null,'llm-settings-form');
      const base=UI.field('API Base URL',current.base_url,'url'),key=UI.field('API Key','','password',current.has_api_key?'已配置，留空则不修改':'请输入 API Key'),model=UI.field('模型',current.model);
      const balCard=UI.el('div',null,'llm-balance-card'),balLeft=UI.el('div',null,'llm-balance-main'),balHead=UI.el('div',null,'llm-balance-head'),balDot=UI.el('span',null,'llm-balance-dot'),balTitle=UI.el('span','中转站余额','llm-balance-label'),balBadge=UI.el('span',null,'llm-balance-badge'),balVal=UI.el('strong','—','llm-balance-amount'),balMeta=UI.el('div',current.has_api_key?'正在查询账户余额…':'配置 API Key 后可查询账户余额','llm-balance-meta'),balRefresh=UI.el('button','刷新余额','llm-balance-refresh');
      balRefresh.type='button';balBadge.hidden=true;
      balHead.append(balDot,balTitle,balVal,balBadge);balLeft.append(balHead,balMeta);balCard.append(balLeft,balRefresh);
      const fmtMoney=(sym,n)=>Number.isFinite(Number(n))?sym+Number(n).toFixed(2):'—';
      let balBusy=false;
      const loadBalance=async(silent=false)=>{
        if(balBusy)return;
        const v=values();
        if(!current.has_api_key&&!v.api_key){
          balDot.dataset.tone='';balVal.textContent='未配置';balBadge.hidden=true;balMeta.textContent='请输入 API Key 后点击刷新余额';
          return;
        }
        balBusy=true;balRefresh.disabled=true;balRefresh.textContent='查询中…';
        if(!silent){balDot.dataset.tone='';balMeta.textContent='正在向中转站查询实时余额…';}
        try{
          const res=await UI.request('/api/llm-settings/balance',{method:'POST',body:v});
          const sym=res.symbol||'$';
          if(res.available!==null&&res.available!==undefined){
            balVal.textContent=fmtMoney(sym,res.available);
            if(res.critical_balance){balDot.dataset.tone='err';balBadge.textContent='即将耗尽';balBadge.dataset.tone='err';balBadge.hidden=false;}
            else if(res.low_balance){balDot.dataset.tone='warn';balBadge.textContent='余额偏低';balBadge.dataset.tone='warn';balBadge.hidden=false;}
            else{balDot.dataset.tone='ok';balBadge.hidden=true;}
          }else{
            balVal.textContent='已用 '+fmtMoney(sym,res.used);
            balDot.dataset.tone='ok';balBadge.hidden=true;
          }
          const parts=[];
          if(res.used!==null&&res.used!==undefined)parts.push('已用 '+fmtMoney(sym,res.used));
          if(res.granted!==null&&res.granted!==undefined)parts.push('总额 '+fmtMoney(sym,res.granted));
          if(res.token_name)parts.push('令牌：'+res.token_name);
          else if(res.provider)parts.push(res.provider);
          balMeta.textContent=parts.join(' · ')||'查询成功';
        }catch(error){
          balDot.dataset.tone='err';balVal.textContent='查询失败';balBadge.hidden=true;
          balMeta.textContent=error.message||'当前中转站暂不支持余额查询';
        }finally{
          balBusy=false;balRefresh.disabled=false;balRefresh.textContent='刷新余额';
        }
      };
      balRefresh.onclick=()=>loadBalance(false);
      const modelPicker=UI.el('div',null,'model-picker'),inputShell=UI.el('div',null,'model-input-shell'),toggle=UI.el('button','⌄','model-toggle'),refreshModels=UI.el('button','刷新模型'),modelMenu=UI.el('div',null,'model-menu');
      let modelNames=current.model?[current.model]:[],activeIndex=-1;
      toggle.type='button';toggle.setAttribute('aria-label','展开模型列表');refreshModels.type='button';model.input.remove();inputShell.append(model.input,toggle);modelPicker.append(inputShell,refreshModels);model.wrap.append(modelPicker,modelMenu);modelMenu.hidden=true;
      const visibleNames=filter=>{const keyword=model.input.value.trim().toLowerCase();return filter&&keyword?modelNames.filter(name=>name.toLowerCase().includes(keyword)):modelNames};
      const renderModels=(open=true,filter=false)=>{const names=visibleNames(filter);modelMenu.replaceChildren();activeIndex=-1;if(!names.length){modelMenu.append(UI.el('div','没有匹配项，可直接使用当前输入','model-empty'))}else names.forEach(name=>{const option=UI.el('button',name,'model-option'+(name===model.input.value?' selected':''));option.type='button';option.onmousedown=event=>event.preventDefault();option.onclick=()=>{model.input.value=name;modelMenu.hidden=true;toggle.textContent='⌄'};modelMenu.append(option)});modelMenu.hidden=!open;toggle.textContent=open?'⌃':'⌄'};
      const closeModels=()=>{modelMenu.hidden=true;toggle.textContent='⌄';activeIndex=-1};
      toggle.onclick=()=>modelMenu.hidden?renderModels(true):closeModels();model.input.onfocus=()=>{if(modelNames.length>1)renderModels(true)};model.input.oninput=()=>renderModels(true,true);model.input.onblur=()=>setTimeout(closeModels,120);
      model.input.onkeydown=event=>{if(event.key==='Escape'){closeModels();return}if(!['ArrowDown','ArrowUp','Enter'].includes(event.key))return;const options=[...modelMenu.querySelectorAll('.model-option')];if(!options.length)return;if(modelMenu.hidden){renderModels(true);return}event.preventDefault();if(event.key==='Enter'&&activeIndex>=0){options[activeIndex].click();return}activeIndex=event.key==='ArrowUp'?Math.max(0,activeIndex-1):Math.min(options.length-1,activeIndex+1);options.forEach((option,index)=>option.classList.toggle('active',index===activeIndex));options[activeIndex].scrollIntoView({block:'nearest'})};
      key.input.autocomplete='new-password';
      const parameters=UI.el('div',null,'settings-parameters'),temperature=UI.field('Temperature',current.temperature,'number'),tokens=UI.field('最大输出 Token',current.max_tokens,'number'),timeout=UI.field('请求超时（秒）',current.timeout_seconds,'number');
      temperature.input.min='0';temperature.input.max='2';temperature.input.step='0.1';tokens.input.min='1';tokens.input.max='100000';timeout.input.min='5';timeout.input.max='600';parameters.append(temperature.wrap,tokens.wrap,timeout.wrap);
      const state=UI.el('div','修改后先测试或直接保存。','settings-status');form.append(balCard,base.wrap,key.wrap,model.wrap,parameters,state);
      const values=()=>({base_url:base.input.value.trim(),api_key:key.input.value.trim(),model:model.input.value.trim(),temperature:Number(temperature.input.value),max_tokens:Number(tokens.input.value),timeout_seconds:Number(timeout.input.value)});
      let busy=false;const setBusy=value=>{busy=value;refreshModels.disabled=value;toggle.disabled=value;for(const button of document.querySelectorAll('.drawer-footer button'))button.disabled=value};
      refreshModels.onclick=async()=>{if(busy)return;setBusy(true);closeModels();state.className='settings-status';state.textContent='正在获取模型列表…';try{const result=await UI.request('/api/llm-settings/models',{method:'POST',body:values()});modelNames=result.models;renderModels(true);state.className='settings-status good';state.textContent='已获取 '+result.count+' 个模型'}catch(error){state.className='settings-status error';state.textContent=error.message}finally{setBusy(false)}};
      const test=async()=>{if(busy)return;setBusy(true);closeModels();state.className='settings-status';state.textContent='正在测试连接…';try{const result=await UI.request('/api/llm-settings/test',{method:'POST',body:values()});state.className='settings-status good';state.textContent=result.message;UI.toast('大模型连接成功');loadBalance(true)}catch(error){state.className='settings-status error';state.textContent=error.message}finally{setBusy(false)}};
      const save=async()=>{if(busy)return;setBusy(true);closeModels();state.className='settings-status';state.textContent='正在保存…';try{await UI.request('/api/llm-settings',{method:'PUT',body:values()});UI.closeDrawer();UI.toast('大模型配置已保存')}catch(error){state.className='settings-status error';state.textContent=error.message;setBusy(false)}};
      UI.openDrawer('大模型设置',form,[{label:'Embedding设置',onclick:UI.openEmbeddingSettings},{label:'测试连接',onclick:test},{label:'取消',onclick:UI.closeDrawer},{label:'保存',primary:true,onclick:save}]);
      if(current.has_api_key)loadBalance(true);
    }catch(error){UI.toast(error.message,true)}
  },
  async openTranscript(videoId,meta={}){try{const data=await UI.request('/api/transcriptions/'+encodeURIComponent(videoId));const layout=UI.el('div',null,'transcript-layout'),left=UI.el('section',null,'transcript-media'),right=UI.el('section',null,'transcript-copy');let video=null;if(data.media_path){video=UI.el('video');video.controls=true;video.preload='metadata';video.src=UI.safeMedia(data.media_path);left.append(video)}else left.append(UI.el('div','本地视频文件不可用','transcript-no-media'));const mediaInfo=UI.el('div',null,'transcript-media-info');mediaInfo.append(UI.el('strong',meta.title||data.title||videoId),UI.el('span','视频 ID：'+videoId));left.append(mediaInfo);const list=UI.el('div',null,'transcript-segments'),segments=Array.isArray(data.segments)?data.segments:[],buttons=[];const activate=index=>{buttons.forEach((button,i)=>button.classList.toggle('active',i===index))};if(segments.length){segments.forEach((segment,index)=>{const button=UI.el('button',null,'transcript-segment');button.type='button';const time=UI.el('span',UI.formatClock(segment.start)+' → '+UI.formatClock(segment.end),'segment-time'),text=UI.el('span',segment.corrected_text||segment.raw_text||'','segment-text');button.append(time,text);button.onclick=()=>{activate(index);if(!video)return;const seek=()=>{video.currentTime=Math.max(0,Number(segment.start)||0);video.pause()};if(video.readyState)seek();else video.addEventListener('loadedmetadata',seek,{once:true})};buttons.push(button);list.append(button)});if(video)video.addEventListener('timeupdate',()=>{const current=video.currentTime,index=segments.findIndex(segment=>current>=Number(segment.start)&&current<Number(segment.end));if(index>=0&&!buttons[index].classList.contains('active')){activate(index);buttons[index].scrollIntoView({block:'nearest'})}})}else list.append(UI.el('div',data.corrected_text||data.raw_text||'没有识别到有效口播','transcript-empty'));right.append(list);const tools=UI.el('div',null,'transcript-tools'),copy=UI.el('button','复制全文');copy.onclick=()=>navigator.clipboard.writeText(data.corrected_text||data.raw_text||'').then(()=>UI.toast('已复制全文')).catch(()=>UI.toast('复制失败',true));tools.append(copy);for(const type of ['txt','srt','json']){const link=UI.el('a','导出 '+type.toUpperCase());link.href='/api/transcriptions/'+encodeURIComponent(videoId)+'/export?format='+type;tools.append(link)}right.append(tools);layout.append(left,right);UI.openDrawer('查看口播',layout,[{label:'关闭',onclick:UI.closeDrawer},{label:'用于 文案工厂',primary:true,onclick:()=>location.href='/write?template='+encodeURIComponent(data.analysis_template_id||'default')+'&video='+encodeURIComponent(videoId)}])}catch(error){UI.toast(error.message,true)}}
};


UI.openEmbeddingSettings = async function () {
  try {
    const endpoint='/api/reference-av/v2/embedding-settings',current=await UI.request(endpoint);
    const form=UI.el('div',null,'llm-settings-form');
    const base=UI.field('Embedding Base URL',current.base_url,'url'),model=UI.field('Embedding模型',current.model);
    const key=UI.field('Embedding API Key','','password',current.has_api_key?'已配置，留空保留':'本地服务可留空');
    const timeout=UI.field('请求超时（秒）',current.timeout_seconds,'number'),instruction=UI.field('Query检索指令（可空）',current.query_instruction||'');
    const status=UI.el('div','Embedding独立保存；本地Qwen使用 http://127.0.0.1:8791/v1。','settings-status');
    form.append(base.wrap,model.wrap,key.wrap,timeout.wrap,instruction.wrap,status);
    const values=()=>({base_url:base.input.value.trim(),model:model.input.value.trim(),api_key:key.input.value,timeout_seconds:Number(timeout.input.value),query_instruction:instruction.input.value,expected_revision:current.revision});
    let busy=false;
    const run=async(action)=>{if(busy)return;busy=true;try{const result=await UI.request(action==='save'?endpoint:'/api/reference-av/v2/embedding-test',{method:'POST',body:values()});if(action==='save'){UI.closeDrawer();UI.toast('Embedding配置已保存，变更模型后请更新索引')}else status.textContent=result.message+' · '+result.dimension+'维'}catch(error){status.textContent=error.message;status.className='settings-status error'}finally{busy=false}};
    UI.openDrawer('Embedding设置',form,[{label:'测试单条与批量',onclick:()=>run('test')},{label:'取消',onclick:UI.closeDrawer},{label:'保存',primary:true,onclick:()=>run('save')}]);
  } catch(error) { UI.toast(error.message,true); }
};

UI.localAnalysisDate = function (value) {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return UI.formatDate(value);
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
  }).format(date);
};

UI.analysisFieldItems = function (dimensions, colorRoles = {}) {
  const body = UI.el('div', null, 'analysis-managed-items');
  for (const [dimension, value] of Object.entries(dimensions || {})) {
    const entries = Array.isArray(value) ? [['', value]] : Object.entries(value || {});
    const matched = entries.filter(([, values]) => Array.isArray(values) && values.length);
    if (!matched.length) continue;
    const row = UI.el('div', null, 'analysis-managed-item');
    const values = UI.el('div', null, 'analysis-managed-values');
    row.append(UI.el('strong', dimension, 'analysis-managed-dimension'), values);
    for (const [category, terms] of matched) {
      const line = UI.el('div', null, 'analysis-managed-value-line');
      if (category) line.append(UI.el('span', category, 'analysis-managed-category'));
      const tags = UI.el('div', null, 'analysis-managed-tags');
      for (const term of terms) {
        const role = category === '色彩' && Object.hasOwn(colorRoles, term) ? colorRoles[term] : '';
        tags.append(UI.el('span', role ? term + ' · ' + role : String(term), 'tag managed-value canonical'));
      }
      line.append(tags);
      values.append(line);
    }
    body.append(row);
  }
  if (!body.childElementCount) body.append(UI.el('div', '暂无匹配标签', 'analysis-managed-empty'));
  return body;
};

UI.openAnalysisResult = function (data, optionalTitle, { back } = {}) {
  const result = data?.result || {};
  const root = UI.el('div', null, 'analysis-result knowledge-card');
  const products = result.fashion_domain?.products || [];
  const managed = result.managed_fields || {};
  const relations = result.knowledge_relations || [];
  const sequence = result.content_sequence || [];
  const copy = result.copywriting || {};
  const sectionTabs = UI.el('div', null, 'knowledge-card-tabs');
  const sections = UI.el('div', null, 'knowledge-card-panels');
  const tabs = [];
  const segmentCards = new Map();

  function copyButton(label, value) {
    const button = UI.el('button', label, 'knowledge-copy');
    button.type = 'button';
    button.onclick = async () => {
      try {
        await navigator.clipboard.writeText(value);
        UI.toast('已复制');
      } catch {
        UI.toast('复制失败，可选中文本手动复制。', true);
      }
    };
    return button;
  }

  function activateTab(index, focus = false) {
    for (const [position, tab] of tabs.entries()) {
      const selected = position === index;
      tab.button.setAttribute('aria-selected', String(selected));
      tab.button.tabIndex = selected ? 0 : -1;
      tab.panel.hidden = !selected;
    }
    if (focus) tabs[index].button.focus();
  }

  function openSegment(order) {
    const segment = segmentCards.get(order);
    if (!segment) return;
    activateTab(2);
    segment.focus({ preventScroll: true });
    segment.scrollIntoView({ block: 'center', behavior: 'auto' });
  }

  function focusChip(item, style) {
    const chip = UI.el('span', null, 'knowledge-intent-chip ' + style);
    chip.append(UI.el('strong', item.value), UI.el('span', item.dimension));
    return chip;
  }

  function renderHero() {
    const hero = UI.el('section', null, 'knowledge-card-hero');
    const meta = UI.el('div', null, 'knowledge-card-meta');
    if (data?.source_type) meta.append(UI.pill(data.source_type === 'transcript' ? '视频口播' : '测试样本', 'blue'));
    if (data?.created_at) meta.append(UI.el('span', UI.localAnalysisDate(data.created_at)));
    if (products[0]?.product_name) meta.append(UI.el('span', products[0].product_name, 'knowledge-card-product'));
    if (data?.needs_rebuild) meta.append(UI.pill('旧版 · 待重建', 'warn'));
    if (data?.stale) meta.append(UI.pill('原文已更新', 'warn'));
    if (meta.childElementCount) hero.append(meta);

    if (result.focus_tags?.length) {
      const lead = UI.el('div', null, 'knowledge-intent-main');
      lead.append(UI.el('h3', '创作重点'));
      for (const [index, tag] of result.focus_tags.entries()) {
        lead.append(focusChip({...tag,value:(index+1)+' · '+tag.value}, index===0?'is-primary':''));
        const quote = result.extraction_meta?.evidence_records?.find(record=>
          record.field_path===`focus_tags[${index}]` && record.value===tag.tag_id);
        const segment = quote && result.content_sequence?.find(part=>part.original_text.includes(quote.evidence));
        if (segment) {
          const button=UI.el('button','第 '+segment.order+' 段依据','knowledge-evidence-link');
          button.type='button';
          button.onclick=()=>openSegment(segment.order);
          lead.append(button);
        }
      }
      hero.append(lead);
    }
    return hero;
  }

  function renderTags() {
    const content = UI.el('div', null, 'knowledge-tag-grid');
    const fashion = UI.el('section', null, 'knowledge-tag-area');
    fashion.append(UI.el('h3', '服装知识'));
    if (products.some(product => product.fashion_fields)) {
      for (const [index, product] of products.entries()) {
        const item = UI.el('div', null, 'knowledge-tag-product');
        const heading = UI.el('h4', product.product_name || '商品');
        if (index === 0) heading.append(UI.el('span', '主商品', 'knowledge-label'));
        item.append(heading, UI.analysisFieldItems(product.fashion_fields, product.color_roles));
        fashion.append(item);
      }
    } else {
      fashion.append(UI.analysisFieldItems(managed.fashion));
    }
    const shooting = UI.el('section', null, 'knowledge-tag-area');
    shooting.append(UI.el('h3', '拍摄'), UI.analysisFieldItems(managed.shooting));
    content.append(fashion, shooting);
    return content;
  }

  function empty(text) {
    return UI.el('div', text, 'knowledge-detail-empty');
  }

  function relationEnd(point) {
    const end = UI.el('div', null, 'knowledge-relation-end');
    end.append(UI.el('span', [point.dimension, point.subcategory].filter(Boolean).join(' / ')),
      UI.el('strong', point.value));
    return end;
  }

  function renderRelations() {
    if (!relations.length) return empty('这篇文案暂无带证据的标签关联。');
    const list = UI.el('div', null, 'knowledge-relation-list');
    for (const relation of relations) {
      const card = UI.el('article', null, 'knowledge-relation');
      const heading = UI.el('div', null, 'knowledge-relation-heading');
      const title = UI.el('h3', relation.type_name || '标签关联');
      heading.append(title);
      if (relation.level === 'extended') heading.append(UI.pill('扩展关联'));
      card.append(heading);
      const direction = UI.el('div', null, 'knowledge-relation-direction');
      direction.append(relationEnd(relation.source || {}),
        UI.el('span', '→', 'knowledge-relation-arrow'), relationEnd(relation.target || {}));
      card.append(direction);
      const product = products[relation.product_index];
      const category = relation.product_category;
      const context = [product?.product_name, category?.value].filter(Boolean);
      if (context.length) card.append(UI.el('div', Array.from(new Set(context)).join(' · '), 'knowledge-relation-context'));
      if (relation.evidence) {
        card.append(UI.el('div', '原文证据', 'knowledge-quote-label'),
          UI.el('blockquote', relation.evidence, 'knowledge-relation-quote'));
      }
      list.append(card);
    }
    return list;
  }

  function renderSequence() {
    if (!sequence.length) return empty('这篇文案暂无逐段拆解。');
    const journey = UI.el('ol', null, 'knowledge-sequence');
    for (const part of sequence) {
      const chapter = UI.el('li', null, 'knowledge-chapter');
      chapter.tabIndex = -1;
      chapter.dataset.order = part.order;
      segmentCards.set(part.order, chapter);
      const order = UI.el('span', String(part.order), 'knowledge-chapter-order');
      const body = UI.el('article', null, 'knowledge-chapter-body');
      const heading = UI.el('div', null, 'knowledge-chapter-heading');
      heading.append(UI.el('h3', part.function));
      if (part.original_text) heading.append(copyButton('复制原文', part.original_text));
      body.append(heading, UI.el('p', part.original_text || '', 'knowledge-chapter-source'));
      if (part.technique) {
        const tactic = UI.el('div', null, 'knowledge-chapter-technique');
        tactic.append(UI.el('span', '创作手法'), UI.el('p', part.technique));
        body.append(tactic);
      }
      chapter.append(order, body);
      journey.append(chapter);
    }
    return journey;
  }

  function addTab(key, label, content, total) {
    const button = UI.el('button', null, 'knowledge-card-tab');
    button.type = 'button';
    button.id = 'knowledge-tab-' + key;
    button.setAttribute('role', 'tab');
    button.setAttribute('aria-controls', 'knowledge-panel-' + key);
    button.append(document.createTextNode(label));
    if (total != null) button.append(UI.el('span', String(total), 'knowledge-tab-count'));
    const panel = UI.el('section', null, 'knowledge-card-panel');
    panel.id = 'knowledge-panel-' + key;
    panel.setAttribute('role', 'tabpanel');
    panel.setAttribute('aria-labelledby', button.id);
    panel.tabIndex = 0;
    panel.append(content);
    const index = tabs.length;
    button.onclick = () => activateTab(index);
    button.onkeydown = event => {
      const keys = { ArrowLeft: (index + tabs.length - 1) % tabs.length,
        ArrowRight: (index + 1) % tabs.length, Home: 0, End: tabs.length - 1 };
      if (!Object.hasOwn(keys, event.key)) return;
      event.preventDefault();
      activateTab(keys[event.key], true);
    };
    tabs.push({ button, panel });
    sectionTabs.append(button);
    sections.append(panel);
  }

  const hero = renderHero();
  if (hero.childElementCount) root.append(hero);
  sectionTabs.setAttribute('role', 'tablist');
  sectionTabs.setAttribute('aria-label', '知识卡内容');
  addTab('tags', '文案标签', renderTags());
  addTab('relations', '标签关联', renderRelations(), relations.length);
  addTab('sequence', '文案逐段拆解', renderSequence(), sequence.length);
  activateTab(0);
  root.append(sectionTabs, sections);

  const extras = UI.el('details', null, 'knowledge-card-extras');
  extras.append(UI.el('summary', '补充分析'));
  const content = UI.el('div', null, 'knowledge-card-extra-body');
  for (const [label, value] of [
    ['主要策略', copy.primary_strategy], ['切入角度', copy.creative_angle],
    ['核心信息', copy.core_message], ['可复用技法', copy.reusable_technique],
    ['消费痛点', result.fashion_domain?.pain_points?.join('、')],
    ['说服方式', copy.persuasion_methods?.join('、')], ['模型', data?.model]
  ]) {
    if (!value) continue;
    const item = UI.el('div', null, 'knowledge-extra-item');
    item.append(UI.el('strong', label), UI.el('p', value));
    content.append(item);
  }
  const payload = JSON.stringify(result, null, 2);
  const raw = UI.el('details', null, 'knowledge-card-json');
  raw.append(UI.el('summary', '查看完整 JSON'), copyButton('复制 JSON', payload), UI.el('pre', payload));
  content.append(raw);
  extras.append(content);
  root.append(extras);

  const footer = back ? [{ label: '返回分析任务', onclick: back }, { label: '关闭', onclick: UI.closeDrawer }]
    : [{ label: '关闭', onclick: UI.closeDrawer }];
  return UI.openDrawer(optionalTitle || data?.title || '知识卡', root, footer);
};

