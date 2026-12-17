const PLATFORM_LABELS={douyin:'抖音',wechat_channels:'微信视频号',xiaohongshu:'小红书'};
const platformLabel=value=>PLATFORM_LABELS[value]||'抖音';
UI.setNav('/accounts','对标账号');
const byId=id=>document.getElementById(id);
const A={page:1,size:10,rows:[],timer:null};
function initActions(){byId('new-account').onclick=()=>accountForm();byId('account-tasks').onclick=()=>UI.openTaskDialog({scope:'accounts',title:'采集任务'});byId('collect-all-accounts').onclick=collectAllActive;byId('reload').onclick=()=>{loadAccounts();loadTikHubBalance(true);UI.refreshTaskBadge('account-tasks','accounts')};const thBtn=byId('tikhub-balance-refresh');if(thBtn)thBtn.onclick=()=>loadTikHubBalance(true);byId('reset-filters').onclick=()=>{for(const id of ['account-name','account-sec-uid','account-platform','account-group','account-status'])byId(id).value='';byId('account-sort').value='updated';A.page=1;loadAccounts()};for(const id of ['account-platform','account-group','account-status','account-sort'])byId(id).onchange=()=>{A.page=1;loadAccounts()};for(const id of ['account-name','account-sec-uid'])byId(id).oninput=()=>{clearTimeout(A.timer);A.timer=setTimeout(()=>{A.page=1;loadAccounts()},300)}}
async function loadStats(){try{const d=await UI.request('/api/manage/accounts/stats');for(const [key,val] of [['total','m-total'],['active','m-active'],['paused','m-paused'],['never_collected','m-never']])UI.setText(val,UI.formatNum(d[key]));const group=byId('account-group'),chosen=group.value,rows=await UI.request('/api/manage/accounts/groups');group.replaceChildren(new Option('全部分组',''));for(const name of rows)group.add(new Option(name,name));group.value=chosen}catch(e){UI.toast(e.message,true)}}
async function loadAccounts(){const tbody=byId('account-rows');tbody.replaceChildren();const waiting=UI.el('tr');const td=UI.td(waiting,'正在读取账号…');td.colSpan=7;tbody.append(waiting);try{const data=await UI.request('/api/manage/accounts?'+UI.qs({page:A.page,page_size:A.size,name:byId('account-name').value.trim(),sec_uid:byId('account-sec-uid').value.trim(),platform:byId('account-platform').value,group:byId('account-group').value,status:byId('account-status').value,sort:byId('account-sort').value}));A.rows=data.items;tbody.replaceChildren();if(!data.items.length){const tr=UI.el('tr');const empty=UI.td(tr,'暂无符合条件的账号');empty.className='empty';empty.colSpan=7;tbody.append(tr)}else for(const row of data.items)appendAccount(tbody,row);UI.pagination(byId('account-pagination'),data,p=>{A.page=p;loadAccounts()},s=>{A.size=s;A.page=1;loadAccounts()})}catch(e){tbody.replaceChildren();const tr=UI.el('tr');const td=UI.td(tr,'加载失败：'+e.message);td.colSpan=7;td.className='empty';tbody.append(tr)}}
function appendAccount(tbody,entry){const tr=UI.el('tr'),entity=UI.el('div',null,'entity'),mark=UI.el('span',entry.display_name.slice(0,1),'entity-mark'),right=UI.el('div');const name=UI.el('div',entry.name_source==='pending'?'待识别昵称':entry.display_name,'entity-title'),small=UI.el('div',entry.sec_uid.length>30?entry.sec_uid.slice(0,20)+'…'+entry.sec_uid.slice(-8):entry.sec_uid,'entity-sub');right.append(name,small);if(entry.analysis_template_name)right.append(UI.el("div",entry.analysis_template_name,"entity-sub"));entity.append(mark,right);UI.td(tr,entity);UI.td(tr,platformLabel(entry.platform));UI.td(tr,UI.pill(entry.group_name));UI.td(tr,UI.formatNum(entry.video_count));UI.td(tr,UI.formatDate(entry.last_collected_at));UI.td(tr,UI.pill(entry.status==='active'?'正常':'暂停',entry.status==='active'?'good':'warn'));const actions=UI.el('div',null,'actions'),collect=UI.action('采集作品',()=>collectAccount(entry));collect.disabled=entry.status!=='active';collect.title=entry.status==='active'?'':'账号已暂停';actions.append(collect,UI.action('查看素材',()=>location.href='/videos?account='+encodeURIComponent(entry.account_id)),UI.action('编辑',()=>accountForm(entry)),UI.action('删除',()=>removeAccount(entry),true));UI.td(tr,actions);tbody.append(tr)}
function accountForm(entry) {
  const isEdit = Boolean(entry);
  const panel = UI.el('form');
  const platform = UI.select('平台', ['douyin', 'wechat_channels', 'xiaohongshu'].map(value => [value, PLATFORM_LABELS[value]]), entry?.platform || 'douyin');
  platform.input.disabled = isEdit;
  const template = UI.select('文案分析模板', [], '');
  template.input.setAttribute('aria-label', '文案分析模板');
  template.wrap.hidden = true;
  template.input.disabled = true;
  let templatesReady = false;
  UI.request('/api/manage/analysis-templates').then(result => {
    template.input.replaceChildren(...result.items.map(item =>
      new Option(item.name + ' · V' + item.version, item.template_id)));
    template.input.value = UI.templateId || result.items[0]?.template_id || 'default';
    template.input.disabled = false;
    templatesReady = true;
  }).catch(error => UI.toast(error.message, true));
  const source = UI.field('博主主页链接', entry?.profile_url || '', 'url', 'https://www.douyin.com/user/MS4...');
  source.input.readOnly = isEdit;
  const nickname = UI.field('博主昵称', '', 'search', '输入博主昵称');
  nickname.input.maxLength = 100;
  const identity = UI.field('博主账号 ID', entry?.sec_uid || '');
  identity.input.readOnly = true;
  const name = UI.field('账号名称', entry?.name_source === 'pending' ? '' : entry?.display_name || '', 'text', '可留空，使用博主昵称');
  const group = UI.field('分组', entry?.group_name || '未分组', 'text', '例如：通勤穿搭');
  const tags = UI.field('标签', (entry?.tags || []).join('，'), 'text', '用逗号分隔');
  const status = UI.select('账号状态', [['active', '正常'], ['paused', '暂停']], entry?.status || 'active');
  const note = UI.field('备注', entry?.note || '', 'textarea');

  const wechat = UI.el('div', null, 'account-wechat-search');
  const controls = UI.el('div', null, 'account-search-controls');
  const searchButton = UI.el('button', '搜索');
  searchButton.type = 'button';
  controls.append(nickname.wrap, searchButton);
  const feedback = UI.el('p', '', 'muted');
  feedback.setAttribute('role', 'status');
  const results = UI.el('div', null, 'account-search-results');
  const more = UI.el('button', '加载更多');
  more.type = 'button';
  more.hidden = true;
  wechat.append(controls, feedback, results, more);
  panel.append(platform.wrap, template.wrap, source.wrap, identity.wrap, wechat);
  for (const field of [name, group, tags, status, note]) panel.append(field.wrap);

  const isWechat = () => platform.input.value === 'wechat_channels';
  const isXhs = () => platform.input.value === 'xiaohongshu';
  const isSearchable = () => isWechat() || isXhs();
  let selected, cursor, searchId, searchRevision = 0, saving = false;
  const shown = new Set();
  function resetSearch() {
    searchRevision++;
    selected = cursor = searchId = null;
    shown.clear();
    feedback.textContent = '';
    results.replaceChildren();
    searchButton.disabled = false;
    more.disabled = true;
    more.hidden = true;
  }
  function showSource() {
    // WeChat Channels can only be added by nickname search; Douyin and
    // Xiaohongshu accept a pasted profile link.
    source.wrap.hidden = isWechat();
    source.wrap.firstElementChild.textContent = isXhs() ? '小红书博主主页链接' : '抖音博主主页链接';
    source.input.placeholder = isXhs()
      ? 'https://www.xiaohongshu.com/user/profile/...'
      : 'https://www.douyin.com/user/MS4...';
    identity.wrap.hidden = !isSearchable() || !isEdit;
    wechat.hidden = !isSearchable() || isEdit;
    if (!isEdit) name.input.placeholder = isSearchable() ? '可留空，使用所选博主昵称' : '可留空，采集后自动识别';
  }
  function addCreator(creator) {
    const key = creator.user_id || creator.username;
    if (!key || shown.has(key)) return;
    shown.add(key);
    const row = UI.el('label', null, 'account-search-result');
    const option = UI.el('input');
    option.type = 'radio';
    option.name = 'account-creator';
    option.onchange = () => { if (option.checked) selected = creator; };
    row.append(option);
    if (creator.avatar_url) {
      const avatar = UI.el('img');
      avatar.src = creator.avatar_url;
      avatar.alt = '';
      avatar.loading = 'lazy';
      row.append(avatar);
    }
    const copy = UI.el('span', null, 'account-search-result-copy');
    copy.append(UI.el('strong', creator.nickname));
    if (creator.description) copy.append(UI.el('small', creator.description));
    if (creator.fans) copy.append(UI.el('small', creator.fans));
    copy.append(UI.el('small', creator.red_id ? creator.red_id + ' · ' + key : key));
    row.append(copy);
    results.append(row);
  }
  function creatorSource(creator) {
    if (isXhs()) return creator.user_id;
    return creator.username;
  }
  async function search(append = false) {
    const query = nickname.input.value.trim();
    if (!query) { nickname.input.focus(); return; }
    if (!append) resetSearch();
    const revision = ++searchRevision;
    const label = PLATFORM_LABELS[platform.input.value];
    searchButton.disabled = more.disabled = true;
    feedback.textContent = '正在搜索' + label + '…';
    try {
      const data = isXhs()
        ? await UI.request('/api/manage/accounts/xhs-search', {
            method: 'POST', body: {nickname: query, page: append ? (cursor || 1) + 1 : 1, search_id: append ? searchId : null},
          })
        : await UI.request('/api/manage/accounts/wechat-search', {
            method: 'POST', body: {nickname: query, cursor: append ? cursor : null},
          });
      if (revision !== searchRevision || !panel.isConnected) return;
      data.items.forEach(addCreator);
      if (isXhs()) {
        // The App V2 user search pages by number, not by cursor.
        searchId = data.search_id || searchId;
        cursor = (append ? (cursor || 1) : 1) + (data.items.length ? 1 : 0);
        more.hidden = !data.items.length;
      } else {
        cursor = data.cursor;
        more.hidden = !cursor;
      }
      feedback.textContent = shown.size ? '请选择要添加的博主。' : '这一页没有匹配的' + label + '。';
    } catch (error) {
      if (revision === searchRevision) feedback.textContent = error.message;
    } finally {
      if (revision === searchRevision) {
        searchButton.disabled = false;
        more.disabled = isXhs() ? more.hidden : !cursor;
      }
    }
  }

  // A shared note link is the usual way a Xiaohongshu creator is copied, so the
  // form resolves the note's author into a profile before registering the account.
  const NOTE_LINK = /^https?:\/\/(?:www\.)?xiaohongshu\.com\/(?:explore|discovery\/item)\//i;
  async function resolveXhsSource(value) {
    if (!NOTE_LINK.test(value)) return value;
    UI.toast('正在从这条笔记找到作者…');
    const author = await UI.request('/api/manage/accounts/xhs-note-author', {method: 'POST', body: {source: value}});
    source.input.value = author.profile_url;
    if (!name.input.value.trim() && author.nickname) name.input.value = author.nickname;
    UI.toast('已识别作者：' + (author.nickname || author.user_id));
    return author.profile_url;
  }

  async function save(andCollect) {
    if (saving) return;
    if (!templatesReady || !template.input.value) {
      UI.toast('请先选择文案分析模板。', true);
      return;
    }
    // WeChat Channels only exists through nickname search. Xiaohongshu accepts
    // either a picked creator or a pasted profile/note link, Douyin a profile link.
    if (!isEdit && isWechat() && !selected) {
      UI.toast('请先搜索昵称并选择微信视频号账号。', true);
      nickname.input.focus();
      return;
    }
    if (!isEdit && !isWechat() && !selected && !source.input.value.trim()) {
      UI.toast(isXhs() ? '请粘贴小红书博主主页链接，或先搜索昵称选择账号。' : '请粘贴抖音博主主页链接。', true);
      source.input.focus();
      return;
    }
    saving = true;
    try {
      const data = {
        group_name: group.input.value, tags: UI.validateTags(tags.input.value),
        status: status.input.value, note: note.input.value, analysis_template_id: template.input.value,
      };
      if (!isEdit) {
        data.platform = platform.input.value;
        // A picked search result wins; otherwise resolve the pasted Xiaohongshu link.
        data.source = selected ? creatorSource(selected) : await resolveXhsSource(source.input.value.trim());
        if (isWechat()) data.nickname = selected.nickname;
        if (isXhs() && selected?.nickname) data.nickname = selected.nickname;
      }
      const previousName = entry?.name_source === 'pending' ? '' : entry?.display_name || '';
      if (!isEdit || name.input.value.trim() !== previousName) data.display_name = name.input.value;
      const saved = await UI.request(isEdit ? '/api/manage/accounts/' + entry.account_id : '/api/manage/accounts',
        {method: isEdit ? 'PUT' : 'POST', body: data});
      UI.closeDrawer();
      await Promise.all([loadStats(), loadAccounts()]);
      if (andCollect) await startCollection(saved);
      else UI.toast(isEdit ? '账号已保存' : '账号已新增');
    } catch (error) {
      UI.toast(error.message, true);
    } finally {
      saving = false;
    }
  }

  platform.input.onchange = () => { resetSearch(); showSource(); };
  nickname.input.oninput = resetSearch;
  nickname.input.onkeydown = event => {
    if (event.key === 'Enter') { event.preventDefault(); if (!searchButton.disabled) search(); }
  };
  searchButton.onclick = () => search();
  more.onclick = () => search(true);
  panel.onsubmit = event => { event.preventDefault(); save(false); };
  showSource();
  const buttons = [{label: '取消', onclick: UI.closeDrawer}, {label: '保存', primary: isEdit, onclick: () => save(false)}];
  if (!isEdit) buttons.push({label: '保存并采集', primary: true, onclick: () => save(true)});
  UI.openDrawer(isEdit ? '编辑账号' : '新增账号', panel, buttons);
}


async function removeAccount(entry){if(!confirm(`确定移除对标账号「${entry.display_name}」？\n历史视频、原文件和转写结果会保留。`))return;try{await UI.request('/api/manage/accounts/'+entry.account_id,{method:'DELETE'});UI.toast('账号已移除，历史视频仍然保留');await Promise.all([loadStats(),loadAccounts()])}catch(e){UI.toast(e.message,true)}}
async function startCollection(entry,options={recent_days:7,sort:'newest',candidate_count:50}){const result=await UI.request('/api/manage/accounts/'+entry.account_id+'/collect',{method:'POST',body:options});UI.toast(result.reused?'该账号已有采集任务正在执行':'采集任务已提交');await UI.refreshTaskBadge('account-tasks','accounts');setTimeout(()=>UI.openTaskDialog({scope:'accounts',title:'采集任务',objectId:entry.account_id}),0);return result}
async function collectAllActive(){const button=byId('collect-all-accounts');if(button.disabled)return;button.disabled=true;button.textContent='正在提交…';try{let page=1,totalPages=1;const accounts=[];do{const data=await UI.request('/api/manage/accounts?'+UI.qs({page,page_size:50,status:'active'}));accounts.push(...data.items);totalPages=data.total_pages;page++}while(page<=totalPages);if(!accounts.length){UI.toast('没有正常跟踪的对标账号');return}let queued=0,reused=0;const errors=[];for(const entry of accounts){try{const result=await UI.request('/api/manage/accounts/'+entry.account_id+'/collect',{method:'POST',body:{recent_days:0,sort:'newest',candidate_count:100}});if(result.reused)reused++;else queued++}catch(error){errors.push(entry.display_name+': '+error.message)}}const summary=[];if(queued)summary.push('已提交 '+queued+' 个账号');if(reused)summary.push(reused+' 个账号已有任务');if(errors.length)summary.push(errors.length+' 个失败：'+errors[0]);UI.toast(summary.join(' · '),errors.length>0);await UI.refreshTaskBadge('account-tasks','accounts');if(queued||reused)UI.openTaskDialog({scope:'accounts',title:'采集任务'})}catch(error){UI.toast(error.message,true)}finally{button.disabled=false;button.textContent='一键采集更新'}}
function collectAccount(entry){if(entry.status!=='active')return;const panel=UI.el('div');panel.append(UI.el('h3',entry.display_name));const days=UI.select('发布时间',[['7','最近 7 天'],['1','最近 24 小时'],['180','最近半年'],['0','不限时间']],'7');const sort=UI.select('作品排序',[['newest','最新发布'],['likes','点赞最多']],'newest');const count=UI.select('采集数量',[['20','20 条'],['50','50 条'],['100','100 条']],'50');for(const field of [days,sort,count])panel.append(field.wrap);const submit=async()=>{try{await startCollection(entry,{recent_days:Number(days.input.value),sort:sort.input.value,candidate_count:Number(count.input.value)});UI.closeDrawer()}catch(e){UI.toast(e.message,true)}};UI.openDrawer('采集作品',panel,[{label:'取消',onclick:UI.closeDrawer},{label:'开始采集',primary:true,onclick:submit}])}
async function loadTikHubBalance(force=false){
  const pill=byId('tikhub-balance'),val=byId('tikhub-balance-value'),dot=byId('tikhub-balance-dot'),btn=byId('tikhub-balance-refresh');
  if(!pill||!val)return;
  if(btn)btn.disabled=true;
  if(force)val.textContent='刷新中…';
  try{
    const d=await UI.request('/api/manage/tikhub/balance'+(force?'?refresh=1':''));
    if(!d.configured){
      val.textContent='未配置';
      if(dot)dot.dataset.tone='warn';
      pill.title='未配置 TIKHUB_API_KEY';
      return;
    }
    if(!d.ok){
      val.textContent='查询失败';
      if(dot)dot.dataset.tone='err';
      pill.title=d.error||'TikHub 余额查询失败，点击右侧刷新重试';
      return;
    }
    const total=Number(d.total??d.balance??0);
    const fmt=n=>'$'+Number(n||0).toFixed(3).replace(/0$/,'');
    val.textContent=fmt(total);
    if(dot)dot.dataset.tone=total>=1?'ok':total>0.05?'warn':'err';
    const parts=[];
    if(d.email)parts.push('账号：'+d.email);
    parts.push('充值余额：'+fmt(d.balance));
    if(Number(d.free_credit||0)>0)parts.push('免费额度：'+fmt(d.free_credit));
    if(d.updated_at)parts.push('更新：'+d.updated_at.slice(11,19));
    pill.title=parts.join(' ｜ ');
  }catch(e){
    val.textContent='查询失败';
    if(dot)dot.dataset.tone='err';
    pill.title=e.message||'TikHub 余额查询失败';
  }finally{
    if(btn)btn.disabled=false;
  }
}
initActions();Promise.all([loadStats(),loadAccounts(),loadTikHubBalance(false),UI.refreshTaskBadge('account-tasks','accounts')]);
