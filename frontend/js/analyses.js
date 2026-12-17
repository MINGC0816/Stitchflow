/* Knowledge card list. */
(() => {
  const element = id => document.getElementById(id);
  const state = { page: 1, size: 10, query: 0, active: null, listKey: null };
  const title = element('analysis-title');
  const source = element('analysis-source');
  const list = element('analysis-body');
  const entries = element('analysis-entries');
  const message = element('analysis-state');
  const count = element('analysis-count');
  const refresh = element('analysis-refresh');
  const opening = new Set();

  UI.setNav('/analyses', '文案分析');

  function displayDate(value) {
    return typeof UI.localAnalysisDate === 'function' ? UI.localAnalysisDate(value) : UI.formatDate(value);
  }

  function showState(kind, heading, detail, action) {
    entries.hidden = true;
    message.hidden = false;
    message.className = 'knowledge-state is-' + kind;
    message.replaceChildren();
    if (kind === 'loading') {
      const spinner = UI.el('span', null, 'knowledge-spinner');
      spinner.setAttribute('aria-hidden', 'true');
      message.append(spinner, document.createTextNode(heading));
      return;
    }
    const mark = UI.el('span', kind === 'error' ? '!' : null, 'knowledge-empty-icon');
    mark.setAttribute('aria-hidden', 'true');
    message.append(mark, UI.el('h2', heading), UI.el('p', detail));
    if (action) message.append(action);
  }

  async function openCard(item, trigger) {
    if (opening.has(item.analysis_id)) return;
    opening.add(item.analysis_id);
    trigger.setAttribute('aria-busy', 'true');
    try {
      const history = item.needs_rebuild ? '?include_history=1' : '';
      const card = await UI.request('/api/analyses/' + encodeURIComponent(item.analysis_id) + history);
      UI.openAnalysisResult(card);
    } catch (error) {
      UI.toast(error.message, true);
    } finally {
      opening.delete(item.analysis_id);
      trigger.removeAttribute('aria-busy');
    }
  }

  function confirmDelete(item) {
    const content = UI.el('div', null, 'knowledge-delete');
    const name = UI.el('strong', item.title, 'knowledge-delete-name');
    const status = UI.el('p', '', 'danger-text');
    status.setAttribute('role', 'alert');
    status.hidden = true;
    content.append(name, UI.el('p', '删除这张原文案例。之后仍可从原口播重新分析。'), status);
    const drawer = UI.openDrawer('删除知识卡', content, [
      { label: '取消', onclick: UI.closeDrawer },
      { label: '删除知识卡', danger: true, onclick: erase }
    ]);
    let busy = false;
    async function erase() {
      if (busy) return;
      busy = true;
      drawer.querySelectorAll('button').forEach(button => { button.disabled = true; });
      status.hidden = true;
      try {
        await UI.request('/api/manage/analyses/' + encodeURIComponent(item.document_id), { method: 'DELETE' });
        if (content.isConnected) UI.closeDrawer();
        UI.toast('知识卡已删除');
        load();
      } catch (error) {
        status.textContent = error.message;
        status.hidden = false;
        drawer.querySelectorAll('button').forEach(button => { button.disabled = false; });
        busy = false;
      }
    }
  }

  function renderRow(item) {
    const row = UI.el('tr');
    const subject = UI.el('div', null, 'knowledge-row-subject');
    const label = UI.el('button', item.title || '未命名文案', 'knowledge-title-link');
    label.type = 'button';
    label.title = item.title || '';
    label.onclick = () => openCard(item, label);
    const meta = UI.el('div', null, 'knowledge-row-meta');
    meta.append(UI.el('span', item.source_type === 'transcript' ? '视频口播' : '测试样本', 'knowledge-source'));
    if (item.products?.[0]) meta.append(UI.el('span', item.products[0], 'knowledge-product'));
    if (item.needs_rebuild) meta.append(UI.pill('旧版 · 待重建', 'warn'));
    if (item.stale) meta.append(UI.pill('原文已更新', 'warn'));
    subject.append(label, meta);
    UI.td(row, subject);

    const focus = UI.el('div', null, 'knowledge-row-focus');
    if (item.story_fields) {
      const profile = item.story_fields.customer_profile || {}, expression = item.story_fields.copy_expression || {};
      const content=item.story_fields.content||{},language=item.story_fields.expression||{};
      for (const label of item.summary_labels??[language['内容类型']||profile['内容类型'],content['人群身份']||profile['顾客身份'],language['叙事结构']||expression['叙事结构']].flat().filter(Boolean)) focus.append(UI.el('strong',label));
      if(!focus.childElementCount)focus.append(UI.el('span','查看原文与字段','muted'));
    } else if (item.focus_tags?.length) {
      for (const [index, tag] of item.focus_tags.entries()) {
        focus.append(UI.el('strong', (index+1)+' · '+tag.value));
      }
    } else {
      focus.append(UI.el('span', item.needs_rebuild ? '—' : '尚未识别', 'muted'));
    }
    UI.td(row, focus).className = 'knowledge-row-intent';

    const facts = UI.el('div', null, 'knowledge-row-facts');
    if (item.segment_count != null) facts.append(UI.el('span', item.segment_count + ' 段文案'));
    if (item.relation_count > 0) facts.append(UI.el('span', item.relation_count + ' 条关联'));
    if (!facts.childElementCount) facts.append(UI.el('span', '—'));
    UI.td(row, facts).className = 'knowledge-row-detail';
    const time = UI.el('time', displayDate(item.created_at));
    if (item.created_at) time.dateTime = item.created_at;
    UI.td(row, time).className = 'knowledge-row-date';

    const actions = UI.el('div', null, 'knowledge-row-actions');
    const view = UI.el('button', '查看知识卡', 'knowledge-view-button');
    view.type = 'button';
    view.onclick = () => openCard(item, view);
    actions.append(view);
    if (!item.needs_rebuild) {
      const menu = UI.el('details', null, 'knowledge-row-menu');
      const toggle = UI.el('summary', '⋯');
      toggle.setAttribute('aria-label', '更多操作');
      const popover = UI.el('div', null, 'knowledge-row-popover');
      const remove = UI.el('button', '删除知识卡', 'knowledge-remove-button');
      remove.type = 'button';
      remove.onclick = () => { menu.open = false; toggle.focus(); confirmDelete(item); };
      popover.append(remove);
      menu.append(toggle, popover);
      actions.append(menu);
    }
    UI.td(row, actions).className = 'knowledge-row-buttons';
    return row;
  }

  async function load() {
    const request = ++state.query;
    const term = title.value.trim();
    const kind = source.value;
    const filtered = Boolean(term || kind);
    const key = JSON.stringify([state.page, state.size, term, kind]);
    element('analysis-reset').hidden = !filtered;
    refresh.disabled = true;
    entries.setAttribute('aria-busy', 'true');
    if (entries.hidden || state.listKey !== key) {
      showState('loading', '正在读取知识卡…');
      count.hidden = true;
    }
    try {
      const query = UI.qs({ page: state.page, page_size: state.size, title: term, source_type: kind, include_history: 1 });
      const data = await UI.request('/api/manage/analyses?' + query);
      if (request !== state.query) return;
      state.page = data.page;
      state.listKey = JSON.stringify([state.page, state.size, term, kind]);
      if (!data.items.length) {
        count.hidden = true;
        if (filtered) {
          const reset = UI.el('button', '清空筛选');
          reset.type = 'button';
          reset.onclick = clearFilters;
          showState('empty', '没有匹配的知识卡', '试试其他关键词或来源。', reset);
        } else {
          const link = UI.el('a', '前往口播文案', 'primary page-link');
          link.href = '/transcriptions';
          showState('empty', '还没有知识卡', '选择一条已转写的口播文案，开始分析。', link);
        }
        return;
      }
      list.replaceChildren(...data.items.map(renderRow));
      message.hidden = true;
      entries.hidden = false;
      count.textContent = data.total.toLocaleString('zh-CN') + ' 张知识卡';
      count.hidden = false;
      UI.pagination(element('analysis-pagination'), data, page => { state.page = page; load(); },
        size => { state.size = size; state.page = 1; load(); });
    } catch (error) {
      if (request !== state.query) return;
      const retry = UI.el('button', '重新加载');
      retry.onclick = load;
      count.hidden = true;
      showState('error', '知识卡加载失败', error.message, retry);
    } finally {
      if (request === state.query) {
        refresh.disabled = false;
        entries.removeAttribute('aria-busy');
      }
    }
  }

  let taskTimer;
  async function refreshTaskCount() {
    clearTimeout(taskTimer);
    if (document.hidden) return;
    try {
      const tasks = await UI.request('/api/manage/analysis-tasks?page=1&page_size=10');
      const active = Number(tasks.active_count) || 0;
      const badge = element('analysis-task-count');
      badge.hidden = !active;
      badge.textContent = active > 99 ? '99+' : String(active);
      if (state.active != null && state.active > active) load();
      state.active = active;
      if (active) taskTimer = setTimeout(refreshTaskCount, 8000);
    } catch {
      // Task counts are supplemental to the list.
    }
  }

  function clearFilters() {
    title.value = '';
    source.value = '';
    state.page = 1;
    load();
  }

  element('analysis-filters').addEventListener('submit', event => {
    event.preventDefault();
    state.page = 1;
    load();
  });
  element('analysis-filters').addEventListener('reset', event => { event.preventDefault(); clearFilters(); });
  source.addEventListener('change', () => { state.page = 1; load(); });
  refresh.addEventListener('click', () => { load(); refreshTaskCount(); });
  document.addEventListener('visibilitychange', refreshTaskCount);
  document.addEventListener('click', event => {
    for (const menu of list.querySelectorAll('.knowledge-row-menu[open]')) {
      if (!menu.contains(event.target)) menu.open = false;
    }
  });
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    for (const menu of list.querySelectorAll('.knowledge-row-menu[open]')) {
      menu.open = false;
      menu.querySelector('summary').focus();
    }
  });

  load();
  refreshTaskCount();
})();

