/* [DEPRECATED / 已废弃] 多模板选择与管理，保留供未来复用。
 * 当前页面路由和历史分析库访问仍依赖模板 ID；本次仅标注，不移除兼容逻辑。
 * 后续业务只使用一个分析模板。
 */
(() => {
  const query = new URLSearchParams(location.search);
  UI.templateId = query.get('template') || localStorage.getItem('analysis-template') || 'default';
  localStorage.setItem('analysis-template', UI.templateId);
  UI.templateItems = [];

  function switchTemplate(id) {
    const url = new URL(location.href);
    url.searchParams.set('template', id);
    url.searchParams.delete('session');
    localStorage.setItem('analysis-template', id);
    location.href = url.pathname + url.search;
  }

  async function metadata() {
    const result = await UI.request('/api/manage/analysis-templates');
    UI.templateItems = result.items;
    return result.items;
  }

  async function manage() {
    const items = await metadata();
    const panel = UI.el('div', null, 'template-list');
    for (const item of items) {
      const row = UI.el('article', null, 'template-row');
      const text = UI.el('div');
      text.append(UI.el('strong', item.name), UI.el('small',
        'V' + item.version + ' · ' + item.account_count + ' 个账号'));
      const actions = UI.el('div', null, 'template-actions');
      const use = UI.action(item.template_id === UI.templateId ? '当前模板' : '使用', () => switchTemplate(item.template_id));
      use.disabled = item.template_id === UI.templateId;
      actions.append(use, UI.action('重命名', () => editName(item)), UI.action('复制', () => create(item)),
        UI.action('版本', () => versions(item)));
      row.append(text, actions);
      panel.append(row);
    }
    UI.openDrawer('文案分析模板', panel, [
      {label: '关闭', onclick: UI.closeDrawer},
      {label: '新建模板', primary: true, onclick: () => create()},
    ]);
  }

  function create(source) {
    const form = UI.el('form');
    const name = UI.field('模板名称', source ? source.name + ' 副本' : '');
    const mode = UI.select('起始结构', [['structured','通用字段模板'],['product','商品讲解'],['store_narrative','门店叙事']],source?.analysis_mode || 'structured');
    mode.input.setAttribute('aria-label','起始结构');
    mode.wrap.hidden = Boolean(source);
    form.append(name.wrap, UI.el('p', source
      ? '复制字段、关联类型和内容功能配置。新模板的知识卡、策略卡和创作会话独立保存。'
      : '从现有分析结构开始配置。字段、关联类型和内容功能都属于这个模板。', 'muted'));
    form.append(mode.wrap);
    let busy = false;
    async function save() {
      if (busy) return;
      busy = true;
      try {
        const result = await UI.request('/api/manage/analysis-templates', {method: 'POST', body: {
          name: name.input.value, source_template_id: source?.template_id, analysis_mode:mode.input.value,
        }});
        switchTemplate(result.template_id);
      } catch (error) {
        UI.toast(error.message, true);
        busy = false;
      }
    }
    form.onsubmit = event => {event.preventDefault(); save();};
    UI.openDrawer(source ? '复制分析模板' : '新建分析模板', form, [
      {label: '返回', onclick: manage}, {label: '创建并使用', primary: true, onclick: save},
    ]);
  }

  function editName(item) {
    const name = UI.field('模板名称', item.name);
    UI.openDrawer('重命名分析模板', name.wrap, [
      {label: '返回', onclick: manage}, {label: '保存', primary: true, onclick: async () => {
        try {
          await UI.request('/api/manage/analysis-templates/' + item.template_id, {method: 'PUT', body: {name: name.input.value}});
          await manage();
          await refreshSelector();
        } catch (error) {UI.toast(error.message, true);}
      }},
    ]);
  }

  async function versions(item) {
    try {
      const history = await UI.request('/api/manage/analysis-templates/' + item.template_id + '/versions');
      const list = UI.el('div', null, 'template-list');
      for (const version of history.items) {
        const row = UI.el('div', null, 'template-row');
        row.append(UI.el('strong', 'V' + version.version), UI.el('span', UI.localAnalysisDate(version.created_at)),
          UI.action('查看配置', () => versionConfig(item, version.version)));
        list.append(row);
      }
      UI.openDrawer(item.name + ' · 配置版本', list, [{label: '返回模板管理', onclick: manage}]);
    } catch (error) {UI.toast(error.message, true);}
  }

  async function versionConfig(item, number) {
    try {
      const data = await UI.request('/api/manage/analysis-templates/' + item.template_id + '/versions/' + number);
      const panel = UI.el('div', null, 'template-version-config');
      const sections = data.config.fields.map(group => ({name: '字段 · ' + group.name, rows: group.dimensions.map(dim => {
        const values = dim.subcategories.length ? dim.subcategories.map(sub => sub.name + '：' + sub.values.join('、')).join('；') : dim.values.join('、');
        const kind = {single:'单选',multi:'多选',number:'数字 · 可空',text:'文本'}[dim.type];
        return {title: dim.name + (kind ? ' · ' + kind : ''), detail: values || (dim.source ? '直接保留源记录' : dim.type==='number' ? '数字或 null，无枚举值' : '暂无枚举')};
      })}));
      const dimensionName = endpoint => data.config.fields.flatMap(group => group.dimensions)
        .find(dim => dim.id === endpoint.dimension_id)?.name || '已移除的维度';
      sections.push({name: '关联类型', rows: data.config.relation_types.map(type => ({title: type.code + ' · ' + type.name,
        detail: dimensionName(type.source) + ' → ' + dimensionName(type.target)}))},
      {name: '内容功能', rows: data.config.content_functions.map(func => ({title: func.category + ' / ' + func.name, detail: func.criteria}))});
      let selected = 0, page = 1;
      function render() {
        const sidebar = UI.el('nav', null, 'template-version-nav');
        sections.forEach((section, index) => {
          const button = UI.el('button', section.name, index === selected ? 'selected' : '');
          button.onclick = () => {selected = index; page = 1; render();};
          sidebar.append(button);
        });
        const content = UI.el('section', null, 'template-version-detail');
        const section = sections[selected], pages = Math.max(1, Math.ceil(section.rows.length / 4));
        content.append(UI.el('h3', section.name));
        for (const row of section.rows.slice((page - 1) * 4, page * 4)) {
          const card = UI.el('article');
          card.append(UI.el('strong', row.title), UI.el('p', row.detail));
          content.append(card);
        }
        const pager = UI.el('div', null, 'template-version-pager');
        const previous = UI.el('button', '上一页'), next = UI.el('button', '下一页');
        previous.disabled = page === 1;
        next.disabled = page === pages;
        previous.onclick = () => {page--; render();};
        next.onclick = () => {page++; render();};
        pager.append(previous, UI.el('span', page + ' / ' + pages + ' 页 · ' + section.rows.length + ' 项'), next);
        content.append(pager);
        panel.replaceChildren(sidebar, content);
      }
      render();
      UI.openDrawer(item.name + ' · V' + number, panel, [{label: '返回版本列表', onclick: () => versions(item)}]);
    } catch (error) {UI.toast(error.message, true);}
  }

  async function refreshSelector() {
    const select = document.getElementById('analysis-template-select');
    if (!select) return;
    const items = await metadata();
    select.replaceChildren(...items.map(item => new Option(item.name + ' · V' + item.version, item.template_id)));
    select.value = UI.templateId;
    if (!select.value) {
      select.append(new Option('模板不存在', UI.templateId));
      select.value = UI.templateId;
    }
  }

  const setNav = UI.setNav;
  UI.setNav = function (active, title) {
    setNav(active, title);
    for (const link of document.querySelectorAll('#app-sidebar a')) {
      if (['/analyses','/strategies','/write'].includes(link.getAttribute('href'))) {
        link.href += '?template=' + encodeURIComponent(UI.templateId);
      }
    }
    if (active !== '/analyses') return;
    const toolbar = UI.el('div', null, 'analysis-template-bar');
    const label = UI.el('label', '分析模板');
    label.htmlFor = 'analysis-template-select';
    const select = UI.el('select');
    select.id = 'analysis-template-select';
    select.setAttribute('aria-label', '文案分析模板');
    select.append(new Option('正在加载模板…', UI.templateId));
    select.onchange = () => switchTemplate(select.value);
    const manager = UI.el('button', '模板管理');
    manager.type = 'button';
    manager.onclick = () => manage().catch(error => UI.toast(error.message, true));
    toolbar.append(label, select, manager);
    const topbar = document.querySelector('.topbar');
    topbar.append(toolbar);
    refreshSelector().catch(error => UI.toast(error.message, true));
    window.addEventListener('focus', () => refreshSelector().catch(() => {}));
    window.addEventListener('template-config-changed', () => refreshSelector().catch(() => {}));
  };

  const openCard = UI.openAnalysisResult;
  UI.openAnalysisResult = function (data, title, options) {
    if (data?.analysis_mode && data.analysis_mode!=='product' || data?.result?.managed_fields?.source_data) return narrativeCard(data,title,options);
    const result = openCard(data, title, options);
    const hero = document.querySelector('.knowledge-card-meta');
    if (hero && data.template_id) hero.append(UI.pill(templateLabel(data)));
    return result;
  };

  function templateLabel(data) {
    const name = data.template_name || UI.templateItems.find(item => item.template_id === data.template_id)?.name;
    return (name || '分析模板') + ' · V' + data.template_version;
  }

  function narrativeCard(data,title,{back}={}) {
    const result = data.result, values = result.managed_fields;
    const sections = (data.field_groups || []).map(group => ({name:group.name,rows:group.dimensions.map(dim=>({
      title:dim.name + ' · ' + ({single:'单选',multi:'多选',text:'文本',number:'数字（可空）'}[dim.type] || '多选'),
      detail:values[group.key]?.[dim.name],raw:dim.source==='content',
    }))}));
    sections.push({name:'内容序列',rows:result.content_sequence.map(part=>({title:part.order+'. '+part.function,
      detail:part.original_text,extra:part.technique,raw:true}))},
    {name:'知识关联',rows:result.knowledge_relations.map(relation=>({title:relation.type_code,
      detail:relation.source.value+' → '+relation.target.value,extra:relation.evidence}))});
    const body=UI.el('div'),meta=UI.el('div',null,'knowledge-card-meta'),panel=UI.el('div',null,'template-version-config');
    meta.append(UI.pill(templateLabel(data),'blue'));
    body.append(meta,panel);
    let selected=0,page=1;
    function render() {
      const nav=UI.el('nav',null,'template-version-nav'),content=UI.el('section',null,'template-version-detail');
      sections.forEach((section,index)=>{const button=UI.el('button',section.name,index===selected?'selected':'');
        button.onclick=()=>{selected=index;page=1;render();};nav.append(button);});
      const section=sections[selected],pages=Math.max(1,Math.ceil(section.rows.length/4));
      content.append(UI.el('h3',section.name));
      for(const row of section.rows.slice((page-1)*4,page*4)) {
        const card=UI.el('article');
        const text=Array.isArray(row.detail)?row.detail.join('、'):row.detail;
        const value=UI.el('p',text==null?'未提及':text===''?'—':text);
        if(row.raw)value.classList.add('template-source-text');
        card.append(UI.el('strong',row.title),value);
        if(row.extra)card.append(UI.el('small',row.extra));
        content.append(card);
      }
      if(!section.rows.length)content.append(UI.el('p','暂无内容','muted'));
      const pager=UI.el('div',null,'template-version-pager'),previous=UI.el('button','上一页'),next=UI.el('button','下一页');
      previous.disabled=page===1;next.disabled=page===pages;
      previous.onclick=()=>{page--;render();};next.onclick=()=>{page++;render();};
      pager.append(previous,UI.el('span',page+' / '+pages+' 页 · '+section.rows.length+' 项'),next);content.append(pager);
      panel.replaceChildren(nav,content);
    }
    render();
    return UI.openDrawer(title || data.title || '门店叙事知识卡',body,[
      ...(back?[{label:'返回',onclick:back}]:[]),{label:'关闭',onclick:UI.closeDrawer},
    ]);
  }

})();
