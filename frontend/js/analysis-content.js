/* CRUD for content functions used to segment analyzed copy. */
(() => {
  const endpoint = '/api/manage/analysis-content-functions';
  const button = document.getElementById('analysis-content-functions');
  if (!button) return;

  const text = value => String(value ?? '');

  function openManager() {
    // The endpoint already provides ordered categories and pagination metadata.
    const root = UI.el('div', null, 'analysis-settings relation-manager content-functions-manager');
    const data = { items: [], groups: [] };
    const state = {
      category: '', keyword: '', searchDraft: '', page: 1, pageSize: 4,
      total: 0, totalAll: 0, totalPages: 1,
      loading: false, loaded: false, error: '', notice: '', tone: '', requestId: 0
    };
    let drawer;

    function selectCategory(category) {
      if (state.category === category) return;
      state.category = category;
      state.page = 1;
      load();
    }

    function searchFunctions() {
      const keyword = state.searchDraft.trim();
      if (keyword === state.keyword && state.page === 1) return;
      state.keyword = keyword;
      state.page = 1;
      load();
    }

    function renderPagination() {
      const pagination = UI.el('div', null, 'relation-pagination content-function-pagination');
      pagination.append(UI.el('span', `第 ${state.page} / ${state.totalPages} 页 · 共 ${state.total} 项`, 'relation-pagination-summary'));
      const controls = UI.el('div', null, 'relation-page-controls');
      const addButton = (label, target, selected = false, disabled = false) => {
        const node = UI.el('button', label, `relation-page-button${selected ? ' selected' : ''}`);
        node.type = 'button';
        node.disabled = state.loading || disabled;
        if (selected) node.setAttribute('aria-current', 'page');
        node.onclick = () => {
          if (target === state.page) return;
          state.page = target;
          render();
          root.querySelector('.relation-detail-content')?.scrollTo(0, 0);
        };
        controls.append(node);
      };
      addButton('上一页', Math.max(1, state.page - 1), false, state.page <= 1);
      const pageCount = state.totalPages;
      const first = Math.max(1, Math.min(state.page - 2, pageCount - 4));
      const last = Math.min(pageCount, first + 4);
      for (let page = first; page <= last; page++) addButton(String(page), page, page === state.page);
      addButton('下一页', Math.min(pageCount, state.page + 1), false, state.page >= pageCount);
      pagination.append(controls);
      return pagination;
    }

    const render = () => {
      root.replaceChildren();
      const workspace = UI.el('div', null, 'relation-workspace content-function-workspace');
      const sidebar = UI.el('aside', null, 'relation-sidebar content-function-sidebar');
      sidebar.setAttribute('aria-label', '内容功能分类');
      const sideHead = UI.el('div', null, 'relation-sidebar-heading');
      sideHead.append(UI.el('strong', '功能分类'));
      sidebar.append(sideHead);

      const searchArea = UI.el('div', null, 'relation-search-area');
      const searchRow = UI.el('div', null, 'relation-search-row');
      const search = UI.el('input');
      search.type = 'search';
      search.placeholder = '功能名称或判断标准';
      search.value = state.searchDraft;
      search.setAttribute('aria-label', '搜索内容功能');
      search.oninput = () => { state.searchDraft = search.value; };
      search.onkeydown = event => { if (event.key === 'Enter') searchFunctions(); };
      const searchButton = UI.el('button', '查询', 'relation-search-button');
      searchButton.type = 'button';
      searchButton.onclick = searchFunctions;
      searchRow.append(search, searchButton);
      searchArea.append(searchRow);
      if (state.keyword) {
        const clear = UI.el('button', `清除搜索「${state.keyword}」`, 'relation-clear-search');
        clear.type = 'button';
        clear.onclick = () => { state.keyword = ''; state.searchDraft = ''; state.page = 1; load(); };
        searchArea.append(clear);
      }
      sidebar.append(searchArea);
      const nav = UI.el('nav', null, 'relation-group-nav content-function-category-nav');
      nav.setAttribute('aria-label', '内容功能分类列表');
      const groups = [{key: '', name: '全部内容功能', count: state.totalAll}, ...data.groups];
      groups.forEach(group => {
        const active = group.key === state.category;
        const item = UI.el('button', null, `relation-group-item content-function-category-item${active ? ' selected' : ''}`);
        item.type = 'button';
        item.setAttribute('aria-pressed', String(active));
        item.append(UI.el('span', group.name, 'relation-group-name'),
          UI.el('span', String(group.count ?? 0), 'relation-group-count'));
        item.onclick = () => selectCategory(group.key);
        nav.append(item);
      });
      sidebar.append(nav);

      const detail = UI.el('section', null, 'relation-detail-panel content-function-detail-panel');
      detail.setAttribute('aria-label', '内容功能列表');
      const header = UI.el('div', null, 'relation-detail-header');
      const titleWrap = UI.el('div', null, 'relation-detail-title');
      titleWrap.append(UI.el('h3', state.category || '全部内容功能'),
        UI.el('span', `当前${state.category ? '分类' : '列表'} · ${state.total} 项内容功能`));
      header.append(titleWrap);
      if (state.loaded && !state.loading && !state.error && state.total)
        header.append(UI.el('span', `每页 ${state.pageSize} 项`, 'relation-page-size'));
      detail.append(header);

      const content = UI.el('div', null, 'relation-detail-content content-function-detail-content');
      if (state.notice) {
        const notice = UI.el('div', state.notice, `settings-message ${state.tone || ''}`);
        notice.setAttribute('role', state.tone === 'error' ? 'alert' : 'status');
        content.append(notice);
      }
      if (state.loading || !state.loaded) {
        content.append(stateCard('正在读取配置…', '正在加载内容功能', true));
      } else if (state.error) {
        const card = stateCard(`读取失败：${state.error}`, '无法加载内容功能');
        const retry = UI.el('button', '重试', 'primary');
        retry.type = 'button';
        retry.onclick = () => load(true);
        card.append(retry);
        content.append(card);
      } else if (!state.total) {
        const empty = stateCard(state.keyword ? '请换一个关键词，或清除搜索。' : '当前分类尚无内容功能。', '没有匹配项');
        if (state.keyword) {
          const clear = UI.el('button', '清除搜索', 'secondary');
          clear.type = 'button';
          clear.onclick = () => { state.keyword = ''; state.searchDraft = ''; state.page = 1; load(); };
          empty.append(clear);
        }
        content.append(empty);
      } else {
        const list = UI.el('div', null, 'content-function-detail-list');
        const start = (state.page - 1) * state.pageSize;
        data.items.slice(start, start + state.pageSize).forEach(item => list.append(renderItem(item)));
        content.append(list);
      }
      detail.append(content);
      if (state.loaded && !state.loading && !state.error) detail.append(renderPagination());
      workspace.append(sidebar, detail);
      root.append(workspace);
    };

    function stateCard(message, title, loading = false) {
      const card = UI.el('div', null, `settings-state${loading ? ' is-loading' : ''}`);
      card.append(UI.el('strong', title), UI.el('span', message));
      return card;
    }

    function renderItem(item) {
      const card = UI.el('article', null, 'settings-card content-function-card');
      const head = UI.el('div', null, 'settings-card-head');
      const title = UI.el('div', null, 'settings-card-identity');
      title.append(UI.el('h3', item.name || '未命名'));
      head.append(title);
      if (!state.category) head.append(UI.el('span', item.category || '未分类', 'settings-badge'));
      card.append(head);
      const criteria = UI.el('div', null, 'content-function-rule');
      criteria.append(UI.el('span', '判断标准', 'content-function-rule-label'), UI.el('p', item.criteria || '尚未填写'));
      card.append(criteria);
      const actions = UI.el('div', null, 'settings-card-actions');
      const edit = UI.el('button', '编辑', 'settings-action');
      edit.type = 'button';
      edit.onclick = () => openEditor(item);
      const remove = UI.el('button', '删除', 'settings-action danger');
      remove.type = 'button';
      remove.disabled = state.totalAll <= 1;
      if (remove.disabled) remove.title = '至少保留一项内容功能';
      remove.onclick = () => removeItem(item);
      actions.append(edit, remove);
      card.append(actions);
      return card;
    }

    const setBusy = value => {
      root.querySelectorAll('button,input,select,textarea').forEach(node => { node.disabled = value; });
      drawer?.querySelectorAll('.drawer-footer button').forEach(node => { node.disabled = value; });
    };

    async function load(showToast = false) {
      const requestId = ++state.requestId;
      state.loading = true;
      state.error = '';
      state.notice = '';
      render();
      try {
        const args = {page: 1, page_size: 50, category: state.category, keyword: state.keyword};
        const result = await UI.request(`${endpoint}?${UI.qs(args)}`);
        if (requestId !== state.requestId) return;
        const allItems = Array.isArray(result.items) ? [...result.items] : [];
        for (let page = 2; page <= Math.max(1, result.total_pages || 1); page++) {
          const next = await UI.request(`${endpoint}?${UI.qs({...args, page})}`);
          if (requestId !== state.requestId) return;
          allItems.push(...(next.items || []));
        }
        data.items = allItems;
        data.groups = Array.isArray(result.groups) ? result.groups : [];
        state.total = Number(result.total ?? allItems.length);
        state.totalAll = Number(result.total_all ?? allItems.length);
        state.totalPages = Math.max(1, Math.ceil(allItems.length / state.pageSize));
        state.page = Math.min(state.page, state.totalPages);
        state.loaded = true;
        if (state.category && !data.groups.some(group => group.key === state.category)) {
          state.category = '';
          state.page = 1;
          load();
          return;
        }
        if (showToast) UI.toast('内容功能已重新加载');
      } catch (error) {
        if (requestId !== state.requestId) return;
        state.error = error.message;
        state.loaded = true;
      } finally {
        if (requestId === state.requestId) {
          state.loading = false;
          render();
          setBusy(false);
        }
      }
    }

    async function removeItem(item) {
      if (state.totalAll <= 1) return;
      if (!confirm(`删除内容功能「${item.name}」？`)) return;
      const requestId = ++state.requestId;
      state.loading = true;
      state.notice = '正在删除…';
      state.tone = '';
      render();
      setBusy(true);
      try {
        await UI.request(`${endpoint}/${encodeURIComponent(item.id)}`, { method: 'DELETE' });
        if (requestId !== state.requestId) return;
        state.notice = '';
        UI.toast(`已删除「${item.name}」`);
        await load();
      } catch (error) {
        if (requestId !== state.requestId) return;
        state.notice = `删除失败：${error.message}`;
        state.tone = 'error';
      } finally {
        if (requestId === state.requestId) {
          state.loading = false;
          render();
          setBusy(false);
        }
      }
    }

    function showManager() {
      drawer = UI.openDrawer('内容功能', root, [
        { label: '＋ 新增功能', primary: true, onclick: () => openEditor(null) },
        { label: '重新加载', onclick: () => load(true) },
        { label: '关闭', onclick: UI.closeDrawer }
      ]);
      setBusy(state.loading);
    }

    function openEditor(item) {
      const current = item ? { ...item } : { category: state.category, name: '', criteria: '' };
      const editor = UI.el('div', null, 'analysis-settings content-function-editor');

      const form = UI.el('div', null, 'settings-form content-function-form');
      const category = UI.field('分类', current.category, 'text', '例如：吸引注意');
      category.input.maxLength = 40;
      category.input.autocomplete = 'off';
      category.input.required = true;
      const categories = data.groups.map(entry => text(entry.key).trim()).filter(Boolean);
      const listId = `content-function-categories-${Math.random().toString(36).slice(2)}`;
      const datalist = UI.el('datalist');
      datalist.id = listId;
      categories.forEach(name => datalist.append(new Option(name, name)));
      category.input.setAttribute('list', listId);
      form.append(datalist);

      const name = UI.field('内容功能名称', current.name, 'text', '简短描述这一段文案的作用');
      name.input.maxLength = 40;
      name.input.autocomplete = 'off';
      name.input.required = true;
      const criteria = UI.field('判断标准', current.criteria, 'textarea', '说明什么情况下应归为此功能');
      criteria.input.maxLength = 300;
      criteria.input.rows = 4;
      criteria.input.required = true;
      form.append(category.wrap, name.wrap, criteria.wrap);

      const counters = UI.el('div', null, 'settings-counters');
      const categoryCount = UI.el('span');
      const nameCount = UI.el('span');
      const criteriaCount = UI.el('span');
      counters.append(categoryCount, nameCount, criteriaCount);
      const updateCounts = () => {
        categoryCount.textContent = `分类 ${category.input.value.length}/40`;
        nameCount.textContent = `名称 ${name.input.value.length}/40`;
        criteriaCount.textContent = `判断标准 ${criteria.input.value.length}/300`;
      };
      [category.input, name.input, criteria.input].forEach(input => input.addEventListener('input', updateCounts));
      form.append(counters);
      editor.append(form);
      const status = UI.el('div', null, 'settings-message content-function-editor-status');
      status.hidden = true;
      editor.append(status);

      let saving = false;
      const setStatus = (message, tone = '') => {
        status.textContent = message;
        status.className = `settings-message content-function-editor-status ${tone}`;
        status.hidden = !message;
        if (message) status.setAttribute('role', tone === 'error' ? 'alert' : 'status');
      };
      const controls = () => editor.querySelectorAll('button,input,select,textarea');
      const payload = () => ({ category: category.input.value.trim(), name: name.input.value.trim(), criteria: criteria.input.value.trim() });
      const original = { category: current.category, name: current.name, criteria: current.criteria };
      const cancel = () => {
        if (saving) return;
        if (JSON.stringify(payload()) !== JSON.stringify(original) && !confirm('放弃未保存的修改？')) return;
        showManager();
      };
      const save = async () => {
        if (saving) return;
        const body = payload();
        if (!body.category) return setStatus('请填写分类。', 'error');
        if (body.category.length > 40) return setStatus('分类最多 40 个字符。', 'error');
        if (!body.name) return setStatus('请填写内容功能名称。', 'error');
        if (body.name.length > 40) return setStatus('内容功能名称最多 40 个字符。', 'error');
        if (!body.criteria) return setStatus('请填写判断标准。', 'error');
        if (body.criteria.length > 300) return setStatus('判断标准最多 300 个字符。', 'error');
        saving = true;
        controls().forEach(node => { node.disabled = true; });
        drawer?.querySelectorAll('.drawer-footer button').forEach(node => { node.disabled = true; });
        setStatus('正在保存…');
        try {
          const url = item ? `${endpoint}/${encodeURIComponent(item.id)}` : endpoint;
          const saved = await UI.request(url, { method: item ? 'PUT' : 'POST', body });
          UI.toast(item ? `已更新「${saved.name || body.name}」` : `已新增「${saved.name || body.name}」`);
          state.notice = '';
          showManager();
          await load(false);
        } catch (error) {
          saving = false;
          setStatus(`保存失败：${error.message}`, 'error');
          controls().forEach(node => { node.disabled = false; });
          drawer?.querySelectorAll('.drawer-footer button').forEach(node => { node.disabled = false; });
        }
      };
      drawer = UI.openDrawer(item ? `编辑内容功能 · ${item.name}` : '新增内容功能', editor, [
        { label: '返回', onclick: cancel },
        { label: '保存', primary: true, onclick: save }
      ]);
      updateCounts();
    }

    render();
    showManager();
    load();
  }

  button.addEventListener('click', openManager);
})();
