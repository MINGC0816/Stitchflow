/* CRUD for analysis relation type definitions. */
(() => {
  const endpoint = '/api/manage/analysis-relation-types';
  const button = document.getElementById('analysis-relations');
  if (!button) return;

  const text = value => String(value ?? '');
  const dimensions = fields => (fields?.groups || []).flatMap(group =>
    (group.dimensions || []).map(dimension => ({ ...dimension, groupName: group.name }))
  );
  const byDimension = (fields, id) => dimensions(fields).find(dimension => dimension.id === id);
  const groupName = (groups, key) => groups.find(group => group.key === key)?.name || (key ? `未分类（${key}）` : '未分类');

  function scopeIsBroken(scope, fields) {
    const dimension = byDimension(fields, scope?.dimension_id);
    if (!dimension) return true;
    const available = new Set((dimension.subcategories || []).map(category => category.name));
    return (scope?.subcategories || []).some(name => !available.has(name));
  }

  function scopeLabel(scope, fields) {
    const dimension = byDimension(fields, scope?.dimension_id);
    if (!dimension) return `字典维度不存在（${scope?.dimension_id || '未选择'}）`;
    const selected = Array.isArray(scope.subcategories) ? scope.subcategories : [];
    if (!selected.length) return `${dimension.name} · 整个维度`;
    const available = new Set((dimension.subcategories || []).map(category => category.name));
    const alternatives = selected.map(name => available.has(name) ? name : `${name}（已删除）`).join(' 或 ');
    return `${dimension.name} · ${alternatives}`;
  }

  function openManager() {
    const root = UI.el('div', null, 'analysis-settings relation-manager');
    const data = { items: [], groups: [], fields: { groups: [] } };
    const state = {
      filterGroup: 'fashion_internal', keyword: '', searchDraft: '',
      page: 1, pageSize: 4, total: 0, totalAll: 0, totalPages: 1,
      loading: false, loaded: false, error: '', notice: '', tone: '', requestId: 0
    };
    let drawer;

    function selectGroup(key) {
      if (state.filterGroup === key) return;
      state.filterGroup = key;
      state.page = 1;
      load();
    }

    function searchRelations() {
      const keyword = state.searchDraft.trim();
      if (keyword === state.keyword && state.page === 1) return;
      state.keyword = keyword;
      state.page = 1;
      load();
    }

    function renderPagination() {
      const pagination = UI.el('div', null, 'relation-pagination');
      const summary = UI.el('span', `第 ${state.page} / ${state.totalPages} 页 · 共 ${state.total} 项`, 'relation-pagination-summary');
      const controls = UI.el('div', null, 'relation-page-controls');
      const navButton = (label, page, selected = false, disabled = false) => {
        const node = UI.el('button', label, `relation-page-button${selected ? ' selected' : ''}`);
        node.type = 'button';
        node.disabled = disabled || state.loading;
        if (selected) node.setAttribute('aria-current', 'page');
        node.onclick = () => { if (page !== state.page) { state.page = page; load(); } };
        controls.append(node);
      };
      navButton('上一页', Math.max(1, state.page - 1), false, state.page <= 1);
      for (let page = 1; page <= state.totalPages; page++) {
        navButton(String(page), page, page === state.page);
      }
      navButton('下一页', Math.min(state.totalPages, state.page + 1), false, state.page >= state.totalPages);
      pagination.append(summary, controls);
      return pagination;
    }

    const render = () => {
      root.replaceChildren();
      const workspace = UI.el('div', null, 'relation-workspace');
      const sidebar = UI.el('aside', null, 'relation-sidebar');
      sidebar.setAttribute('aria-label', '关联分类');
      const sideHead = UI.el('div', null, 'relation-sidebar-heading');
      sideHead.append(UI.el('strong', '关联分类'));
      sidebar.append(sideHead);

      const searchArea = UI.el('div', null, 'relation-search-area');
      const searchRow = UI.el('div', null, 'relation-search-row');
      const search = UI.el('input');
      search.type = 'search';
      search.placeholder = '名称、编号或范围';
      search.value = state.searchDraft;
      search.setAttribute('aria-label', '搜索关联类型');
      search.oninput = () => { state.searchDraft = search.value; };
      search.onkeydown = event => { if (event.key === 'Enter') searchRelations(); };
      const searchButton = UI.el('button', '查询', 'relation-search-button');
      searchButton.type = 'button';
      searchButton.onclick = searchRelations;
      searchRow.append(search, searchButton);
      searchArea.append(searchRow);
      if (state.keyword) {
        const clear = UI.el('button', `清除搜索「${state.keyword}」`, 'relation-clear-search');
        clear.type = 'button';
        clear.onclick = () => { state.keyword = ''; state.searchDraft = ''; state.page = 1; load(); };
        searchArea.append(clear);
      }
      sidebar.append(searchArea);

      const nav = UI.el('nav', null, 'relation-group-nav');
      nav.setAttribute('aria-label', '关联类型分类列表');
      const groups = [{key:'', name:'全部关联类型', count:state.totalAll}, ...data.groups];
      groups.forEach(group => {
        const active = group.key === state.filterGroup;
        const item = UI.el('button', null, `relation-group-item${active ? ' selected' : ''}`);
        item.type = 'button';
        item.setAttribute('aria-pressed', String(active));
        item.append(UI.el('span', group.name, 'relation-group-name'),
          UI.el('span', String(group.count ?? 0), 'relation-group-count'));
        item.onclick = () => selectGroup(group.key);
        nav.append(item);
      });
      sidebar.append(nav);

      const detail = UI.el('section', null, 'relation-detail-panel');
      detail.setAttribute('aria-label', '关联类型列表');
      const header = UI.el('div', null, 'relation-detail-header');
      const titleWrap = UI.el('div', null, 'relation-detail-title');
      const activeName = state.filterGroup ? groupName(data.groups, state.filterGroup) : '全部关联类型';
      titleWrap.append(UI.el('h3', activeName),
        UI.el('span', `当前${state.filterGroup ? '分类' : '列表'} · ${state.total} 种关联类型`));
      header.append(titleWrap);
      if (state.loaded && !state.loading && !state.error && state.total) {
        header.append(UI.el('span', `每页 ${state.pageSize} 项`, 'relation-page-size'));
      }
      detail.append(header);

      const content = UI.el('div', null, 'relation-detail-content');
      if (state.notice) {
        const notice = UI.el('div', state.notice, `settings-message ${state.tone || ''}`);
        notice.setAttribute('role', state.tone === 'error' ? 'alert' : 'status');
        content.append(notice);
      }
      if (state.loading || !state.loaded) {
        content.append(stateCard('正在读取所选分类…', '正在加载关联类型', true));
      } else if (state.error) {
        const card = stateCard(`读取失败：${state.error}`, '无法加载关联类型');
        const retry = UI.el('button', '重试', 'primary');
        retry.type = 'button';
        retry.onclick = () => load(true);
        card.append(retry);
        content.append(card);
      } else if (!data.items.length) {
        const empty = stateCard(state.keyword ? '尝试换一个关键词，或清除搜索。' : '当前分类尚无关联类型。', '没有匹配项');
        if (state.keyword) {
          const clear = UI.el('button', '清除搜索', 'secondary');
          clear.type = 'button';
          clear.onclick = () => { state.keyword = ''; state.searchDraft = ''; state.page = 1; load(); };
          empty.append(clear);
        }
        content.append(empty);
      } else {
        const list = UI.el('div', null, 'relation-detail-list');
        data.items.forEach(item => list.append(renderItem(item)));
        content.append(list);
      }
      detail.append(content);
      if (state.loaded && !state.loading && !state.error) detail.append(renderPagination());
      workspace.append(sidebar, detail);
      root.append(workspace);
    };

    function stateCard(message, title, loading = false) {
      const card = UI.el('div', null, `settings-state${loading ? ' is-loading' : ''}`);
      card.setAttribute('aria-live', loading ? 'polite' : '');
      card.append(UI.el('strong', title), UI.el('span', message));
      return card;
    }

    function renderItem(item) {
      const card = UI.el('article', null, 'settings-card relation-card');
      const head = UI.el('div', null, 'settings-card-head');
      const identity = UI.el('div', null, 'settings-card-identity');
      identity.append(UI.el('span', item.code || '—', 'settings-code'), UI.el('h3', item.name || '未命名'));
      const badges = UI.el('div', null, 'settings-badges');
      if (!state.filterGroup) badges.append(UI.el('span', groupName(data.groups, item.group), 'settings-badge'));
      badges.append(UI.el('span', item.level === 'core' ? '核心' : '扩展', `settings-badge ${item.level === 'core' ? 'blue' : ''}`));
      head.append(identity, badges);
      card.append(head);

      const source = scopeIsBroken(item.source, data.fields);
      const target = scopeIsBroken(item.target, data.fields);
      const flow = UI.el('div', null, 'relation-flow');
      const sourceNode = UI.el('div', null, `relation-endpoint${source ? ' is-broken' : ''}`);
      sourceNode.append(UI.el('span', '来源', 'relation-endpoint-label'), UI.el('strong', scopeLabel(item.source, data.fields)));
      const arrow = UI.el('span', '→', 'relation-flow-arrow');
      arrow.setAttribute('aria-label', '指向');
      const targetNode = UI.el('div', null, `relation-endpoint${target ? ' is-broken' : ''}`);
      targetNode.append(UI.el('span', '目标', 'relation-endpoint-label'), UI.el('strong', scopeLabel(item.target, data.fields)));
      flow.append(sourceNode, arrow, targetNode);
      card.append(flow);

      if (item.example || item.note || source || target) {
        const details = UI.el('div', null, 'relation-card-details');
        if (item.example) {
          const example = UI.el('p', null, 'relation-example');
          example.append(UI.el('span', '示例：', 'relation-detail-label'), document.createTextNode(item.example));
          details.append(example);
        }
        if (item.note) {
          const note = UI.el('p', null, 'relation-note');
          note.append(UI.el('span', '说明：', 'relation-detail-label'), document.createTextNode(item.note));
          details.append(note);
        }
        if (source || target) details.append(UI.el('div', '字典引用失效；保存前请修正范围。', 'settings-inline-warning'));
        card.append(details);
      }

      const actions = UI.el('div', null, 'settings-card-actions');
      const edit = UI.el('button', '编辑范围', 'settings-action');
      edit.type = 'button';
      edit.onclick = () => openEditor(item);
      const remove = UI.el('button', '删除', 'settings-action danger');
      remove.type = 'button';
      remove.onclick = () => removeItem(item);
      actions.append(edit, remove);
      card.append(actions);
      return card;
    }

    const setBusy = value => {
      state.loading = value;
      root.querySelectorAll('button,input,select,textarea').forEach(node => { node.disabled = value; });
      drawer?.querySelectorAll('.drawer-footer button').forEach(node => { node.disabled = value; });
    };

    async function load(showToast = false) {
      const requestId = ++state.requestId;
      state.loading = true;
      state.error = '';
      state.notice = '';
      render();
      const params = UI.qs({page: 1, page_size: 50,
        category: state.filterGroup, keyword: state.keyword});
      try {
        // The relation endpoint is paginated; fetch the managed field dictionary
        // separately so cards show readable dimension names instead of false errors.
        const requests = [UI.request(`${endpoint}?${params}`)];
        if (!state.loaded || showToast) requests.push(UI.request('/api/manage/analysis-fields'));
        const [result, fields] = await Promise.all(requests);
        if (requestId !== state.requestId) return;
        // Management API only accepts 10/20/50 as fetch sizes. Collect all matching
        // results, then display four clean cards per page without backend changes.
        const allItems = Array.isArray(result.items) ? [...result.items] : [];
        const backendPages = Math.max(1, result.total_pages || 1);
        for (let page = 2; page <= backendPages; page++) {
          const query = UI.qs({page, page_size: 50, category: state.filterGroup, keyword: state.keyword});
          const next = await UI.request(`${endpoint}?${query}`);
          if (requestId !== state.requestId) return;
          allItems.push(...(next.items || []));
        }
        const displayPages = Math.max(1, Math.ceil(allItems.length / state.pageSize));
        state.page = Math.min(state.page, displayPages);
        data.items = allItems.slice((state.page - 1) * state.pageSize, state.page * state.pageSize);
        data.groups = Array.isArray(result.groups) ? result.groups : [];
        if (fields) data.fields = fields;
        state.totalPages = displayPages;
        state.total = result.total || 0;
        state.totalAll = result.total_all || 0;
        state.loaded = true;
        if (state.filterGroup && !data.groups.some(group => group.key === state.filterGroup)) {
          state.filterGroup = data.groups[0]?.key || '';
          state.page = 1;
          load();
          return;
        }
        if (showToast) UI.toast('关联类型已重新加载');
      } catch (error) {
        if (requestId !== state.requestId) return;
        state.error = error.message;
        state.loaded = true;
      } finally {
        if (requestId === state.requestId) {
          state.loading = false;
          render();
        }
      }
    }

    async function removeItem(item) {
      if (!confirm(`删除关联类型「${item.code} ${item.name}」？`)) return;
      state.loading = true;
      setBusy(true);
      state.notice = '正在删除…';
      state.tone = '';
      render();
      try {
        await UI.request(`${endpoint}/${encodeURIComponent(item.id)}`, { method: 'DELETE' });
        state.notice = '';
        UI.toast(`已删除 ${item.code}`);
        await load();
      } catch (error) {
        state.notice = `删除失败：${error.message}`;
        state.tone = 'error';
      } finally {
        state.loading = false;
        render();
        setBusy(false);
      }
    }

    function showManager() {
      drawer = UI.openDrawer('关联类型', root, [
        { label: '＋ 新增类型', primary: true, onclick: () => openEditor(null) },
        { label: '重新加载', onclick: () => load(true) },
        { label: '关闭', onclick: UI.closeDrawer }
      ]);
      setBusy(state.loading);
    }

    function openEditor(item) {
      const values = item ? JSON.parse(JSON.stringify(item)) : {
        code: '', name: '', group: data.groups[0]?.key || '', level: 'core',
        source: { dimension_id: '', subcategories: [] }, target: { dimension_id: '', subcategories: [] }, example: '', note: ''
      };
      const editor = UI.el('div', null, 'analysis-settings relation-editor');
      const intro = UI.el('div', null, 'settings-intro');
      intro.append(UI.el('small', '不选子分类时适用整个维度；多选满足任一项即可。'));
      editor.append(intro);

      const form = UI.el('div', null, 'settings-form relation-form');
      const basics = UI.el('div', null, 'settings-form-grid relation-basic-fields');
      const code = UI.field('编号', values.code, 'text', '例如 A09');
      code.input.maxLength = 20;
      code.input.autocomplete = 'off';
      code.input.required = true;
      const name = UI.field('关联类型名称', values.name, 'text', '简洁描述这种关系');
      name.input.maxLength = 80;
      name.input.required = true;
      const group = UI.select('关联分类', data.groups.map(entry => [entry.key, entry.name]), values.group);
      const level = UI.select('类型范围', [['core', '核心'], ['extended', '扩展']], values.level || 'core');
      basics.append(code.wrap, name.wrap, group.wrap, level.wrap);
      form.append(basics);

      const endpoints = UI.el('div', null, 'relation-scope-grid');
      const source = makeScopeEditor('来源', values.source, data.fields);
      const target = makeScopeEditor('目标', values.target, data.fields);
      endpoints.append(source.wrap, target.wrap);
      form.append(endpoints);

      const example = UI.field('范围示例', values.example, 'text', '例如：高腰 → 显腿长');
      example.input.maxLength = 300;
      const note = UI.field('适用说明（可选）', values.note, 'textarea', '补充适用边界或使用提醒');
      note.input.maxLength = 500;
      note.input.rows = 2;
      form.append(example.wrap, note.wrap);
      editor.append(form);
      const status = UI.el('div', null, 'settings-message relation-editor-status');
      status.hidden = true;
      editor.append(status);

      let saving = false;
      const setEditorStatus = (message, tone = '') => {
        status.textContent = message;
        status.className = `settings-message relation-editor-status ${tone}`;
        status.hidden = !message;
        if (message) status.setAttribute('role', tone === 'error' ? 'alert' : 'status');
      };
      const controls = () => editor.querySelectorAll('button,input,select,textarea');
      const payload = () => ({
        code: code.input.value.trim().toUpperCase(), name: name.input.value.trim(), group: group.input.value,
        level: level.input.value, source: source.read(), target: target.read(),
        example: example.input.value.trim(), note: note.input.value.trim()
      });
      const cancel = () => {
        if (saving) return;
        const current = payload();
        const original = item ? {
          code: text(item.code).toUpperCase(), name: text(item.name), group: text(item.group), level: text(item.level || 'core'),
          source: { dimension_id: item.source?.dimension_id || '', subcategories: [...(item.source?.subcategories || [])] },
          target: { dimension_id: item.target?.dimension_id || '', subcategories: [...(item.target?.subcategories || [])] },
          example: text(item.example), note: text(item.note)
        } : {
          code: '', name: '', group: data.groups[0]?.key || '', level: 'core',
          source: { dimension_id: '', subcategories: [] }, target: { dimension_id: '', subcategories: [] }, example: '', note: ''
        };
        if (JSON.stringify(current) !== JSON.stringify(original) && !confirm('放弃未保存的修改？')) return;
        showManager();
      };
      const save = async () => {
        if (saving) return;
        const body = payload();
        if (!body.code) return setEditorStatus('请填写编号。', 'error');
        if (!body.name) return setEditorStatus('请填写关联类型名称。', 'error');
        if (!body.group) return setEditorStatus('请选择关联分类。', 'error');
        const error = source.validate() || target.validate();
        if (error) return setEditorStatus(error, 'error');
        saving = true;
        controls().forEach(node => { node.disabled = true; });
        drawer?.querySelectorAll('.drawer-footer button').forEach(node => { node.disabled = true; });
        setEditorStatus('正在保存…');
        try {
          const url = item ? `${endpoint}/${encodeURIComponent(item.id)}` : endpoint;
          const saved = await UI.request(url, { method: item ? 'PUT' : 'POST', body });
          UI.toast(item ? `已更新 ${saved.code || body.code}` : `已新增 ${saved.code || body.code}`);
          state.notice = '';
          showManager();
          await load(false);
        } catch (error) {
          saving = false;
          setEditorStatus(`保存失败：${error.message}`, 'error');
          controls().forEach(node => { node.disabled = false; });
          drawer?.querySelectorAll('.drawer-footer button').forEach(node => { node.disabled = false; });
        }
      };
      drawer = UI.openDrawer(item ? `编辑关联类型 · ${item.code}` : '新增关联类型', editor, [
        { label: '返回', onclick: cancel },
        { label: '保存', primary: true, onclick: save }
      ]);
    }

    render();
    showManager();
    load();
  }

  function makeScopeEditor(label, initial, fields) {
    const wrapper = UI.el('section', null, 'relation-scope-editor');
    const heading = UI.el('div', null, 'relation-scope-heading');
    heading.append(UI.el('h3', label), UI.el('span', label === '来源' ? '起点' : '终点', 'relation-direction-tag'));
    wrapper.append(heading);

    const select = UI.el('select');
    select.add(new Option('选择字段维度', ''));
    for (const fieldGroup of fields?.groups || []) {
      if (!(fieldGroup.dimensions || []).length) continue;
      const optgroup = document.createElement('optgroup');
      optgroup.label = fieldGroup.name;
      fieldGroup.dimensions.forEach(dimension => optgroup.append(new Option(dimension.name, dimension.id)));
      select.append(optgroup);
    }
    const initialId = initial?.dimension_id || '';
    if (initialId && !byDimension(fields, initialId)) select.add(new Option(`字典维度已删除：${initialId}`, initialId));
    select.value = initialId;
    select.setAttribute('aria-label', `${label}字段维度`);
    wrapper.append(select);

    const selectedNames = new Set(Array.isArray(initial?.subcategories) ? initial.subcategories : []);
    let currentDimension = select.value;
    const options = UI.el('div', null, 'relation-category-options');
    const help = UI.el('p', null, 'relation-scope-help');
    help.setAttribute('aria-live', 'polite');

    const renderOptions = () => {
      options.replaceChildren();
      const dimension = byDimension(fields, select.value);
      if (select.value && !dimension) {
        help.textContent = '这个维度已从字典删除。请选择现有维度以修复引用。';
        help.className = 'relation-scope-help error';
        return;
      }
      if (!dimension) {
        help.textContent = '选择维度后，可指定适用的子分类。';
        help.className = 'relation-scope-help';
        return;
      }
      const categories = dimension.subcategories || [];
      const available = new Set(categories.map(category => category.name));
      const stale = select.value === initialId ? [...selectedNames].filter(name => !available.has(name)) : [];
      if (!categories.length && !stale.length) {
        help.textContent = '该维度没有子分类，整个维度均适用。';
        help.className = 'relation-scope-help';
        return;
      }
      help.textContent = '不勾选表示整个维度；勾选多个子分类表示任一项（或）。';
      help.className = 'relation-scope-help';
      categories.forEach(category => options.append(categoryCheckbox(category.name,
        selectedNames.has(category.name), category.values?.length ? `${category.values.length} 个取值` : '', false)));
      stale.forEach(name => options.append(categoryCheckbox(name, true, '字典已删除 · 取消勾选以移除', true)));
    };

    function categoryCheckbox(name, checked, caption, isStale) {
      const labelNode = UI.el('label', null, `relation-category-option${isStale ? ' stale' : ''}`);
      const checkbox = UI.el('input');
      checkbox.type = 'checkbox';
      checkbox.checked = checked;
      checkbox.onchange = () => checkbox.checked ? selectedNames.add(name) : selectedNames.delete(name);
      labelNode.append(checkbox, UI.el('span', name));
      if (caption) labelNode.append(UI.el('small', caption));
      return labelNode;
    }

    select.onchange = () => {
      if (select.value !== currentDimension) selectedNames.clear();
      currentDimension = select.value;
      renderOptions();
    };
    renderOptions();
    wrapper.append(options, help);
    return {
      wrap: wrapper,
      read() { return { dimension_id: select.value, subcategories: [...selectedNames] }; },
      validate() {
        const dimension = byDimension(fields, select.value);
        if (!dimension) return `请选择现有字段维度，修正${label}范围。`;
        const names = new Set((dimension.subcategories || []).map(category => category.name));
        if ([...selectedNames].some(name => !names.has(name))) return `请取消勾选${label}中已删除的子分类，或重新选择维度。`;
        return '';
      }
    };
  }

  button.addEventListener('click', openManager);
})();
