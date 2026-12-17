/* AI creative workspace. Server revisions are authoritative for both configuration and copy. */
(() => {
  const $ = id => document.getElementById(id);
  const el = (tag, text = null, cls = '') => UI.el(tag, text, cls);
  const api = '/api/creative/';
  const sessionPath = id => api + 'sessions/' + encodeURIComponent(id);
  const draftPath = (sid, did) => sessionPath(sid) + '/drafts/' + encodeURIComponent(did);
  const idKey = () => UI.uuid();
  const active = task => ['queued', 'running'].includes(task?.status);
  const taskNames = {generate: '生成文案', continue: '延续创作', revise: 'AI 修改'};
  const taskStates = {queued: '等待执行', running: '执行中', done: '已保存', failed: '失败', interrupted: '已中断'};
  const stepNames = {workflow: '创作任务', parse: '解析创作方向', preflight: '检查素材与要求', retrieval: '匹配原文案例', learning:'学习真实语料', learning_merge:'综合语料学习结果',
    plan: '规划创作方向', generate: '生成口播文案', quality: '检查文案质量',
    revise: '修改指定文案', save: '保存结果', model: '调用 AI',generation_retry:'仅修复问题稿',generation_exhausted:'问题汇总',
    edit_scope:'确定修改范围',revision_quality:'检查精修结果',revision_retry:'在原范围内修改',revision_exhausted:'精修问题汇总',
    repair:'定向修复问题稿',draft_locked:'锁定合格文案',batch_quality:'整批差异复查',generation_partial:'保留合格文案',plan_logic:'检查构思逻辑',plan_logic_retry:'仅修正问题构思',plan_logic_exhausted:'构思问题汇总',plan_transport_retry:'保留构思，重试连接'};
  const versionNames = {generated: 'AI 生成', manual: '手动编辑', ai: 'AI 精修', restored: '恢复历史'};
  const scopes = {all: '暂无会话', active: '暂无进行中的会话', archived: '暂无已归档的会话', deleted: '回收站为空'};
  const state = {
    session: null, options: null, optionsRequest: null, tags: new Map(), config: {}, dirty: false, stamp: 0,
    saveTimer: null, saving: null, navigating: false, submitting: new Set(), tasks: new Map(), sources: new Map(),
    scope: 'all', listRequest: 0, listPage: 0, list: [], searchTimer: null,
    batch: null, batches: [], batchPage: 0, moreBatches: false, draft: null, messages: null, panelLoad: 0,
    editing: null, source: null, task: null, taskEvent: null, reconnecting: false, pending: new Map(),
    suggestions: [], inference: null,
  };

  const request = (path, method = 'GET', body) => UI.request(path, {method, body});
  const currentId = () => state.session?.session_id;
  const requireSession = () => state.session && !state.session.archived;
  const locked = () => state.submitting.has(currentId()) || active(state.task);
  const displayDate = value => UI.localAnalysisDate(value);
  const seconds = value => '约 ' + Math.round(value) + ' 秒';
  const draftLabel = draft => '方案 ' + String(draft.number).padStart(2, '0');
  const tagText = id => {
    const tag = state.tags.get(id);
    return tag ? tag.value + (tag.inactive ? '（已停用）' : '') : id;
  };

  function button(label, handler, cls = '') {
    const value = el('button', label, cls);
    value.type = 'button';
    if (handler) value.onclick = action(handler);
    return value;
  }

  function action(handler) {
    return async (...args) => {
      try { await handler(...args); }
      catch (error) { UI.toast(error.message, true); }
    };
  }

  function empty(text, description = '') {
    const node = el('div', null, 'compose-empty');
    node.append(el('strong', text));
    if (description) node.append(el('p', description));
    return node;
  }

  function confirmDialog(title, description, label, callback, danger = false) {
    const drawer = UI.openDrawer(title, el('p', description, 'confirm-copy'), [
      {label: '取消', onclick: UI.closeDrawer},
      {label, danger, primary: !danger, onclick: action(async () => {
        await callback();
        if (drawer.isConnected) UI.closeDrawer();
      })},
    ]);
  }

  async function copy(text) {
    await navigator.clipboard.writeText(text);
    UI.toast('已复制到剪贴板');
  }

  function markSave(text, tone = '') {
    const label = $('save-state');
    label.textContent = text;
    label.dataset.tone = tone;
  }

  function briefReadiness() {
    if (!state.options?.common && !$('product-description').value.trim()) return {
      ready: false, message: '填写本次事实素材后即可生成。', target: 'product-description',
    };
    if (!$('duration').validity.valid) return {
      ready: false, message: '目标时长为必填项，请输入正整数秒数。', target: 'duration',
    };
    return {ready: true, message: '可以生成文案。'};
  }

  function updateBriefGuide() {
    updateOpeningConflict();
    if (state.session?.stage === 'brief') renderTask();
  }

  function readConfig() {
    const text = $('product-description').value;
    // Keep the existing two-field API and preserve untouched historical values.
    const brief = state.options?.common
      ? (text === state.openBrief?.text ? state.openBrief.values
        : {product_description: text, extra_requirements: ''})
      : {product_description: text, extra_requirements: $('extra-requirements').value};
    const advEl = $('store-advantages-input');
    const storeAdv = advEl ? {store_advantages: advEl.value} : {};
    return {...state.config, ...brief, ...storeAdv, duration_seconds: Number($('duration').value)};
  }

  function scheduleSave() {
    if (!requireSession()) return;
    state.stamp += 1;
    state.dirty = true;
    markSave('待保存');
    clearTimeout(state.saveTimer);
    state.saveTimer = setTimeout(() => flushConfig().catch(() => {}), 550);
  }

  async function flushConfig() {
    clearTimeout(state.saveTimer);
    while (state.dirty || state.saving) {
      if (state.saving) {
        await state.saving;
        continue;
      }
      const id = currentId(), stamp = state.stamp, revision = state.session.config.revision;
      const values = readConfig();
      markSave('保存中…');
      const pending = request(sessionPath(id) + '/config', 'PUT', {values, revision});
      state.saving = pending;
      try {
        const saved = await pending;
        if (currentId() !== id) return;
        state.session.config = saved.config;
        state.session.title = saved.title;
        $('session-title').textContent = saved.title;
        if (stamp === state.stamp) {
          state.dirty = false;
          markSave('已保存', 'saved');
        }
        const listed = state.list.find(item => item.session_id === id);
        if (listed) {
          listed.title = saved.title;
          listed.product_description = saved.config.values.product_description;
          renderSessions();
        }
      } catch (error) {
        if (currentId() === id) markSave('保存失败 · ' + error.message, 'error');
        throw error;
      } finally {
        if (state.saving === pending) state.saving = null;
      }
    }
  }

  function allowLeave() {
    if (state.editing && $('manual-content').value !== state.editing.content) {
      return window.confirm('这篇文案有未保存的编辑。离开并丢弃这些编辑？');
    }
    return true;
  }

  async function transition(operation, {discard = false} = {}) {
    if (state.navigating || !allowLeave()) return;
    state.navigating = true;
    $('new-session').disabled = true;
    $('empty-new').disabled = true;
    renderFrame();
    try {
      try { await flushConfig(); }
      catch (error) {
        if (!discard || !window.confirm('创作需求保存失败。放弃未保存的改动并继续？')) throw error;
        state.dirty = false;
      }
      await operation();
    } finally {
      state.navigating = false;
      $('new-session').disabled = false;
      $('empty-new').disabled = false;
      renderFrame();
    }
  }

  const choices = [
    {key: 'category_id', root: 'product-category', label: '商品品类', group: 'product', dimensions: ['garment_category'], single: true},
    {key: 'product_fact_ids', root: 'product-facts', label: '事实标签', group: 'product', facts: true},
    {key: 'selling_point_ids', root: 'selling-points', label: '卖点', group: 'direction', dimensions: ['selling_points']},
    {key: 'audience_ids', root: 'target-audience', label: '目标人群', group: 'direction', dimensions: ['target_audience']},
    {key: 'wearing_scene_ids', root: 'wearing-scene', label: '穿着场景', group: 'direction', dimensions: ['wearing_scene']},
    {key: 'clothing_style_ids', root: 'clothing-style', label: '服饰风格', group: 'direction', dimensions: ['fashion_style']},
    {key: 'product_fact_ids', root: 'styling-experience', label: '搭配讲法', group: 'direction', dimensions: ['styling_experience']},
    {key: 'language_expression_ids', root: 'language-expression', label: '表达风格', group: 'output', dimensions: ['language_expression']},
    {key: 'video_form_id', root: 'video-form', label: '视频形式', group: 'output', dimensions: ['video_format'], single: true},
    {key: 'opening_hook_id', root: 'opening-hook', label: '开场方式', group: 'output', dimensions: ['opening_hook'], single: true},
  ];

  function dimensionsFor(choice) {
    return choice.facts
      ? state.options.fact_dimensions.filter(dimension => dimension !== 'styling_experience')
      : choice.dimensions;
  }

  function tagsFor(choice, selected) {
    return [...state.tags.values()].filter(tag => dimensionsFor(choice).includes(tag.dimension_id)
      && (!tag.inactive || selected.includes(tag.id)));
  }

  function choiceIds(choice) {
    const value = state.config[choice.key];
    if (choice.single) return value ? [value] : [];
    if (choice.key !== 'product_fact_ids') return value || [];
    return (value || []).filter(id => {
      const isStyling = state.tags.get(id)?.dimension_id === 'styling_experience';
      return choice.facts ? !isStyling : isStyling;
    });
  }

  function setChoice(choice, ids) {
    const previous = choiceIds(choice);
    if (choice.single) {
      state.config[choice.key] = ids[0] || null;
      if (choice.key === 'category_id') state.config.category_level1 = ids[0] ? state.tags.get(ids[0])?.subcategory || null : null;
    } else if (choice.key === 'product_fact_ids') {
      const original = state.config.product_fact_ids || [];
      state.config.product_fact_ids = [...original.filter(id => !previous.includes(id) || ids.includes(id)),
        ...ids.filter(id => !original.includes(id))];
    } else state.config[choice.key] = ids;
    state.config.focus_tag_ids = (state.config.focus_tag_ids || []).filter(id => !previous.includes(id) || ids.includes(id));
  }

  function canFocus(id) {
    const tag = state.tags.get(id);
    return tag && !tag.inactive && state.options.focus_dimensions.includes(tag.dimension_id);
  }

  function toggleFocus(ids, id) {
    if (ids.includes(id)) return ids.filter(value => value !== id);
    if (ids.length < state.options.max_focus_tags) return [...ids, id];
    UI.toast('最多设置 ' + state.options.max_focus_tags + ' 项重点', true);
    return ids;
  }

  function focusButton(id, focus, handler) {
    const index = focus.indexOf(id);
    const control = button(index < 0 ? '设为重点' : '重点 ' + (index + 1), handler, 'focus-toggle');
    control.setAttribute('aria-pressed', String(index >= 0));
    control.setAttribute('aria-label', (index < 0 ? '设为重点 ' : '取消重点 ') + tagText(id));
    control.dataset.focusId = id;
    return control;
  }

  function commitBrief() {
    renderChoices();
    scheduleSave();
  }

  function subgroupFor(tag) {
    if (!tag.subcategory || tag.dimension_id === 'garment_category') return tag.subcategory || tag.dimension;
    return state.options.fact_dimensions.includes(tag.dimension_id) && tag.dimension_id !== 'styling_experience'
      ? tag.dimension + ' · ' + tag.subcategory : tag.subcategory;
  }

  async function openFieldSelector(choice) {
    if (!requireSession() || locked()) return;
    const sid = currentId();
    await refreshOptions();
    if (currentId() !== sid || !requireSession() || locked()) return;
    const stamp = state.stamp;
    const original = choiceIds(choice);
    let picked = [...original];
    let focus = [...(state.config.focus_tag_ids || [])];
    const tags = tagsFor(choice, picked);
    const categories = [...new Set(tags.map(subgroupFor))];
    const classified = categories.length > 1 || tags.some(tag => tag.subcategory);
    const selected = state.tags.get(picked[0]);
    const preferred = selected ? subgroupFor(selected)
      : choice.key === 'category_id' ? state.config.category_level1 : null;
    let category = categories.includes(preferred) ? preferred : categories[0];
    let page = 1, size = 10;

    const root = el('div', null, 'creative-selector' + (classified ? ' has-categories' : ''));
    const sidebar = el('nav', null, 'selector-sidebar');
    sidebar.setAttribute('aria-label', choice.label + '分类');
    const main = el('section', null, 'selector-main');
    const heading = el('div', null, 'selector-heading');
    const title = el('h3');
    const count = el('span', null, 'selector-count');
    heading.append(title, count);
    const search = el('input', null, 'selector-search');
    search.type = 'search';
    search.placeholder = '搜索' + choice.label;
    search.setAttribute('aria-label', search.placeholder);
    const content = el('div', null, 'selector-options');
    const pager = el('div', null, 'pagination selector-pagination');
    pager.setAttribute('aria-label', choice.label + '分页');
    main.append(heading, search, content, pager);
    const categoryButtons = new Map();
    if (classified) {
      sidebar.append(el('h3', '分类', 'selector-nav-heading'));
      for (const label of categories) {
        const item = button(label, () => {
          category = label;
          search.value = '';
          renderPage(1);
        }, 'selector-category');
        categoryButtons.set(label, item);
        sidebar.append(item);
      }
      root.append(sidebar);
    }
    root.append(main);

    function pick(tag) {
      if (picked.includes(tag.id)) {
        picked = picked.filter(id => id !== tag.id);
        focus = focus.filter(id => id !== tag.id);
      } else if (choice.single) picked = [tag.id];
      else {
        if (choice.key === 'product_fact_ids'
            && (state.config.product_fact_ids || []).length - original.length + picked.length >= 30) {
          UI.toast('事实标签与搭配讲法合计最多选择 30 项', true);
          return;
        }
        picked.push(tag.id);
      }
      paintTags();
      content.querySelector('[data-tag-id="' + CSS.escape(tag.id) + '"]')?.focus({preventScroll: true});
    }

    function renderPage(number) {
      page = number;
      content.scrollTop = 0;
      paintTags();
    }

    function paintTags() {
      const query = search.value.trim().toLocaleLowerCase();
      for (const [label, item] of categoryButtons) {
        item.setAttribute('aria-current', String(!query && label === category));
      }
      const matches = tags.filter(tag => query
        ? [tag.dimension, tag.subcategory, tag.value].join(' ').toLocaleLowerCase().includes(query)
        : !classified || subgroupFor(tag) === category);
      const totalPages = Math.max(1, Math.ceil(matches.length / size));
      title.textContent = query ? '搜索结果' : (classified ? category : '选项');
      count.textContent = '已选 ' + picked.length + ' 项';
      content.replaceChildren();
      if (!matches.length) content.append(empty(query ? '未找到匹配项' : '此分类暂无选项'));
      else {
        const list = el('ul', null, 'selector-tag-list');
        for (const tag of matches.slice((page - 1) * size, page * size)) {
          const row = el('li', null, 'selector-tag-row');
          const selected = picked.includes(tag.id);
          const item = button(tagText(tag.id), () => pick(tag), 'selector-tag-pick');
          item.dataset.tagId = tag.id;
          item.setAttribute('aria-label', tagText(tag.id));
          item.setAttribute('aria-pressed', String(selected));
          row.append(item);
          if (query && classified) row.append(el('small', subgroupFor(tag), 'selector-tag-category'));
          if (choice.group === 'direction' && selected && canFocus(tag.id)) {
            row.append(focusButton(tag.id, focus, () => {
              focus = toggleFocus(focus, tag.id);
              paintTags();
              content.querySelector('[data-focus-id="' + CSS.escape(tag.id) + '"]')?.focus({preventScroll: true});
            }));
          }
          list.append(row);
        }
        content.append(list);
      }
      UI.pagination(pager, {page, page_size: size, total: matches.length, total_pages: totalPages},
        renderPage, nextSize => {size = nextSize; renderPage(1);});
    }

    search.oninput = () => renderPage(1);
    paintTags();
    UI.openDrawer('选择' + choice.label, root, [
      {label: '取消', onclick: UI.closeDrawer},
      {label: '确认并应用', primary: true, onclick: () => {
        if (currentId() !== sid || stamp !== state.stamp || !requireSession() || locked()) {
          UI.toast('会话内容已变化，请重新选择', true);
          UI.closeDrawer();
          return;
        }
        const choiceChanged = picked.join(',') !== original.join(',');
        const currentFocus = state.config.focus_tag_ids || [];
        const focusChanged = focus.join(',') !== currentFocus.join(',');
        if (choiceChanged) setChoice(choice, picked);
        if (focusChanged) state.config.focus_tag_ids = focus;
        if (choiceChanged || focusChanged) commitBrief();
        UI.closeDrawer();
        $(choice.root).querySelector('.brief-link')?.focus();
      }},
    ]);
  }


  function renderChoices() {
    if(state.options?.common) {
      UI.commonFields.render(state.config,state.options,()=>{scheduleSave();updateBriefGuide();});
      return;
    }
    const focus = state.config.focus_tag_ids || [];
    for (const choice of choices) {
      const ids = choiceIds(choice);
      const row = el('div', null, 'brief-choice-line');
      const tags = el('div', null, 'brief-choice-tags');
      for (const id of ids) {
        const chip = el('span', null, 'choice-chip');
        const tag = state.tags.get(id);
        const value = choice.key === 'category_id' && tag?.subcategory ? tag.subcategory + ' / ' + tagText(id) : tagText(id);
        chip.append(el('span', value));
        if (choice.group === 'direction' && canFocus(id)) {
          chip.append(focusButton(id, focus, () => {
            state.config.focus_tag_ids = toggleFocus(focus, id);
            commitBrief();
            $(choice.root).querySelector('[data-focus-id="' + CSS.escape(id) + '"]')?.focus();
          }));
        }
        const clear = button('×', () => {
          setChoice(choice, ids.filter(value => value !== id));
          commitBrief();
          $(choice.root).querySelector('.brief-link')?.focus();
        });
        clear.setAttribute('aria-label', '移除 ' + tagText(id));
        chip.append(clear);
        tags.append(chip);
      }
      if (!ids.length) {
        const unset = choice.key === 'category_id' ? state.config.category_level1 || '待选择或从资料识别'
          : choice.facts ? '选填' : '交给 AI 决定';
        tags.append(el('span', unset, 'brief-unset'));
      }
      const change = button(ids.length ? '调整' : '选择', () => openFieldSelector(choice), 'brief-link');
      change.setAttribute('aria-label', (ids.length ? '调整' : '选择') + choice.label);
      row.append(el('span', choice.label, 'brief-choice-label'), tags, change);
      $(choice.root).replaceChildren(row);
    }
    renderSuggestions();
    renderFocus(focus);
    $('legacy-facts').hidden = !state.config.product_facts_text;
    $('legacy-facts-text').textContent = state.config.product_facts_text || '';
    updateBriefGuide();
  }

  function renderFocus(focus) {
    const root = $('focus-summary');
    root.replaceChildren(el('h3', '创作重点'));
    if (!focus.length) {
      root.append(el('p', '在已选条目旁标记重点，最多 ' + state.options.max_focus_tags + ' 项。', 'brief-unset'));
      return;
    }
    const list = el('ol', null, 'brief-focus-list');
    for (const [index, id] of focus.entries()) {
      const row = el('li');
      const up = button('上移', () => move(-1));
      const down = button('下移', () => move(1));
      up.disabled = index === 0;
      down.disabled = index === focus.length - 1;
      up.setAttribute('aria-label', '上移 ' + tagText(id));
      down.setAttribute('aria-label', '下移 ' + tagText(id));
      function move(offset) {
        const reordered = [...focus];
        const next = index + offset;
        [reordered[index], reordered[next]] = [reordered[next], reordered[index]];
        state.config.focus_tag_ids = reordered;
        commitBrief();
        root.querySelectorAll('li')[next].querySelector('button:not(:disabled)')?.focus();
      }
      row.append(el('span', tagText(id)), up, down);
      list.append(row);
    }
    root.append(list);
  }

  function updateOpeningConflict() {
    const warning = $('opening-conflict');
    const tag = state.tags.get(state.config.opening_hook_id);
    const clauses = $('extra-requirements').value.split(/[，。；！？,;!?\n]+|但(?:是)?|而是/);
    const excludes = /(?:不要(?!只)|不用|不以|不采用|不想|避免|禁止|别|排除|无需)(?:再|直接)?\s*(?:使用|采用|选择|用|以)?\s*[「“"《]?/g;
    const conflict = tag && clauses.some(clause => [...clause.matchAll(excludes)].some(cue => {
      const afterCue = clause.slice(cue.index + cue[0].length);
      return afterCue.startsWith(tag.value)
        || (tag.value === '痛点切入' && /^痛点\s*(?:来)?(?:开头|开场|切入)/.test(afterCue));
    }));
    warning.hidden = !conflict;
    warning.textContent = conflict ? '额外要求中禁用了「' + tag.value + '」，请核对开场方式。' : '';
    $('opening-hook').querySelector('button.brief-link')?.setAttribute('aria-describedby', conflict ? warning.id : '');
  }

  function fillConfig(values) {
    state.config = structuredClone(values);
    state.suggestions = [];
    state.inference = null;
    $('product-description').value = values.product_description || '';
    $('description-count').textContent = $('product-description').value.length + ' 字';
    $('duration').value = values.duration_seconds;
    $('extra-requirements').value = values.extra_requirements || '';
    $('inference-feedback').textContent = '';
    $('infer-product').disabled = false;
    renderChoices();
    if (state.options?.common) {
      const brief = {product_description: state.config.product_description || '',
        extra_requirements: state.config.extra_requirements || ''};
      const text = [brief.product_description, brief.extra_requirements].filter(Boolean).join('\n\n');
      state.openBrief = {text, values: brief};
      $('product-description').value = text;
      $('description-count').textContent = text.length + ' 字';
    }
  }

  function editLegacyFacts() {
    const sid = currentId();
    const input = el('textarea');
    input.value = state.config.product_facts_text || '';
    input.maxLength = 2000;
    input.rows = 5;
    input.setAttribute('aria-label', '已有补充事实');
    UI.openDrawer('编辑已有补充事实', input, [
      {label: '取消', onclick: UI.closeDrawer},
      {label: '保存', primary: true, onclick: () => {
        if (sid !== currentId() || !requireSession() || locked()) return;
        state.config.product_facts_text = input.value.trim();
        clearSuggestions();
        commitBrief();
        UI.closeDrawer();
      }},
    ]);
  }

  function clearSuggestions() {
    state.suggestions = [];
    $('inference-feedback').textContent = '';
    renderSuggestions();
  }

  function renderSuggestions() {
    for (const [rootId, choiceRoot] of [
      ['category-suggestions', 'product-category'],
      ['fact-suggestions', 'product-facts'],
      ['selling-suggestions', 'selling-points'],
      ['styling-suggestions', 'styling-experience'],
    ]) {
      const root = $(rootId);
      const choice = choices.find(entry => entry.root === choiceRoot);
      const ids = choiceIds(choice);
      root.replaceChildren();
      const suggestions = state.suggestions.filter(item => item.key === choice.key
        && dimensionsFor(choice).includes(state.tags.get(item.id)?.dimension_id) && !ids.includes(item.id));
      for (const item of suggestions) {
        const row = el('div', null, 'brief-suggestion');
        const body = el('div');
        body.append(el('strong', 'AI 建议 · ' + tagText(item.id)));
        if (item.proof) body.append(el('small', '原文「' + item.proof + '」'));
        const apply = button(choice.single && ids.length ? '替换' : '应用', () => {
          const current = choiceIds(choice);
          if (choice.key === 'product_fact_ids' && (state.config.product_fact_ids || []).length >= 30) {
            UI.toast('事实标签与搭配讲法合计最多选择 30 项', true);
            return;
          }
          setChoice(choice, choice.single ? [item.id] : [...current, item.id]);
          state.suggestions = state.suggestions.filter(suggestion => suggestion !== item);
          commitBrief();
          $(choice.root).querySelector('.brief-link')?.focus();
        }, 'brief-link');
        row.append(body, apply);
        root.append(row);
      }
    }
  }

  async function inferProduct() {
    if(state.options?.common) {
      await flushConfig();
      $('infer-product').disabled=true;
      try {await UI.commonFields.preview(readConfig());}
      finally {$('infer-product').disabled=false;}
      return;
    }
    const sid = currentId(), stamp = state.stamp;
    const values = readConfig();
    if (!values.product_description.trim()) {
      $('product-description').focus();
      throw new Error('请先填写商品资料。');
    }
    const pending = request(api + 'config/parse', 'POST', {config: values});
    state.inference = pending;
    $('infer-product').disabled = true;
    clearSuggestions();
    $('inference-feedback').textContent = '正在识别…';
    try {
      const result = await pending;
      if (sid !== currentId() || stamp !== state.stamp || locked()) return;
      const conflict = result.conflicts.find(item => item.field === 'category_id');
      const categoryId = conflict?.inferred.id || result.resolved_category?.tag_id;
      const suggestions = [
        ...result.suggested_selling_points.map(tag => ({id: tag.id, proof: tag.evidence, key: 'selling_point_ids'})),
        ...result.product_facts.filter(tag => tag.subject === 'main_product' && tag.confidence === 'high'
          && tag.source === 'extracted').map(tag => ({id: tag.tag_id, proof: tag.evidence_text, key: 'product_fact_ids'})),
      ];
      if (categoryId && categoryId !== values.category_id) {
        suggestions.unshift({id: categoryId, key: 'category_id', proof: conflict?.inferred.evidence ||
          result.resolved_category?.evidence_text});
      }
      state.suggestions = [...new Map(suggestions.map(item => [item.id, item])).values()]
        .filter(item => state.tags.has(item.id) && (item.key === 'category_id'
          ? item.id !== values.category_id : !(values[item.key] || []).includes(item.id)));
      renderSuggestions();
      const hasDirection = state.suggestions.some(item => item.key === 'selling_point_ids'
        || state.tags.get(item.id)?.dimension_id === 'styling_experience');
      $('inference-feedback').textContent = !state.suggestions.length ? '没有新的识别建议。'
        : hasDirection ? '识别完成。品类、事实和创作方向的建议已显示在对应字段旁。'
          : '识别完成。建议已显示在对应字段旁。';
    } catch (error) {
      if (sid === currentId() && stamp === state.stamp) $('inference-feedback').textContent = error.message;
    } finally {
      if (state.inference === pending) {
        state.inference = null;
        $('infer-product').disabled = false;
        if ($('inference-feedback').textContent === '正在识别…') $('inference-feedback').textContent = '';
      }
    }
  }


  function renderSessions() {
    const list = $('session-list');
    list.replaceChildren();
    const heading = text => el('h3', text, 'session-group');
    for (const [pinned, label] of [[true, '置顶会话'], [false, state.scope === 'deleted' ? '已删除会话' : '最近会话']]) {
      const items = state.list.filter(item => Boolean(item.pinned) === pinned);
      if (!items.length) continue;
      list.append(heading(label));
      for (const item of items) {
        const row = el('div', null, 'session-row' + (item.session_id === currentId() ? ' is-current' : ''));
        const select = button('', () => item.deleted_at ? restorePrompt(item) : openSession(item.session_id), 'session-open');
        if (item.session_id === currentId()) select.setAttribute('aria-current', 'true');
        const title = el('strong', item.title);
        title.title = item.title;
        const task=state.tasks.get(item.session_id);
        const desc = state.submitting.has(item.session_id) ? '正在提交' : task && (active(task)||['failed','interrupted'].includes(task.status))
          ? (task.status==='running' ? taskNames[task.kind]+'中' : taskStates[task.status])
          : item.archived ? '已归档' : (item.final_version_id ? '已定稿'
            : task?.status==='done' ? taskNames[task.kind]+'已完成' : '进行中');
        select.append(title, el('small', (item.deleted_at ? '恢复会话' : desc) + ' · ' + displayDate(item.updated_at)));
        row.append(select);
        if (!item.deleted_at) {
          const menu = button('⋯', () => manageSession(item), 'session-menu');
          menu.setAttribute('aria-label', '管理会话 ' + item.title);
          row.append(menu);
        }
        list.append(row);
      }
    }
    if (!state.list.length) list.append(empty($('session-search').value.trim() ? '未找到匹配会话' : scopes[state.scope]));
    $('session-filters').querySelectorAll('button').forEach(node =>
      node.setAttribute('aria-pressed', String(node.dataset.scope === state.scope)));
    $('trash-toggle').textContent = state.scope === 'deleted' ? '返回全部会话' : '回收站';
  }

  async function loadList(reset = true) {
    const requestNumber = ++state.listRequest, page = reset ? 1 : state.listPage + 1;
    const query = UI.qs({q: $('session-search').value.trim(), scope: state.scope, page, page_size: 20});
    const data = await request(api + 'sessions?' + query);
    if (requestNumber !== state.listRequest) return data;
    state.list = reset ? data.items : [...new Map([...state.list, ...data.items].map(item=>[item.session_id,item])).values()];
    for(const item of data.items)rememberTask(item.latest_task);
    state.listPage = page;
    $('session-more').hidden = page >= data.total_pages;
    renderSessions();
    for(const task of state.tasks.values())if(active(task))watchTask(task);
    return data;
  }

  function renderFrame() {
    const item = state.session;
    $('workspace-empty').hidden = Boolean(item);
    $('workspace-current').hidden = !item;
    if (!item) return;
    $('session-title').textContent = item.title;
    $('archived-note').hidden = !item.archived;
    $('stage-tabs').querySelectorAll('button').forEach(node => {
      const stage = node.dataset.stage;
      node.setAttribute('aria-current', stage === item.stage ? 'step' : 'false');
      node.classList.toggle('active', stage === item.stage);
      node.disabled = state.navigating || (stage === 'selection' ? !item.draft_count
        : stage === 'refine' && !item.selected_draft_id);
    });
    for (const stage of ['brief', 'selection', 'refine']) $('stage-' + stage).hidden = item.stage !== stage;
    $('generate').hidden = item.stage !== 'brief' || Boolean(item.archived);
    $('config-fields').disabled = Boolean(item.archived || locked() || state.navigating);
    $('generate').disabled = locked() || state.navigating;
    $('regenerate').disabled = Boolean(item.archived || locked() || state.navigating);
    $('action-bar').hidden = item.stage !== 'brief' && !state.task && !state.submitting.has(currentId());
    renderTask();
  }

  function assignSession(item, {fill = true} = {}) {
    const changedSession = currentId() !== item.session_id;
    if (fill) {
      state.editing = null;
      state.taskEvent = null;
      state.batch = null;
      state.draft = null;
      state.batches = [];
      state.batchPage = 0;
      state.moreBatches = false;
      state.dirty = false;
      state.stamp += 1;
      state.panelLoad += 1;
      $('stage-body').inert = false;
      $('stage-body').removeAttribute('aria-busy');
      $('draft-list').replaceChildren();
      $('batch-select').replaceChildren();
      $('draft-content').textContent = '';
      $('draft-title').textContent = '';
      $('draft-meta').textContent = '';
      $('assistant-target').textContent = '';
      $('conversation').replaceChildren();
      $('manual-content').hidden = true;
      $('final-note').hidden = true;
      $('workspace-error').hidden = true;
    }
    state.session = item;
    state.task = rememberTask(item.latest_task)||state.tasks.get(item.session_id)||null;
    if (fill) {
      fillConfig(item.config.values);
      if (changedSession) $('stage-brief').querySelector('.stage-scroll').scrollTop = 0;
      markSave('已保存', 'saved');
      $('revision-instruction').value = '';
    }
    history.replaceState(null, '', '/write?template=' + encodeURIComponent(UI.templateId) + '&session=' + encodeURIComponent(item.session_id));
    renderFrame();
    renderSessions();
  }

  async function openSession(id) {
    if (id === currentId()) return;
    await transition(async () => {
      const item = await request(sessionPath(id));
      closeStream();
      assignSession(item);
      await showStage();
      watchTask();
    }, {discard: true});
  }

  async function newSession() {
    await transition(async () => {
      const item = await request(api + 'sessions', 'POST', {});
      closeStream();
      state.scope = 'all';
      $('session-search').value = '';
      assignSession(item);
      $('product-description').focus();
      loadList().catch(error => UI.toast(error.message, true));
    }, {discard: true});
  }

  async function saveView(stage, data = {}) {
    await transition(async () => {
      const id = currentId();
      const next = await request(sessionPath(id) + '/view', 'PUT', {stage, ...data});
      if (currentId() !== id) return;
      state.editing = null;
      if (stage !== 'refine' || state.draft?.draft_id !== next.selected_draft_id) $('revision-instruction').value = '';
      assignSession(next, {fill: false});
      await showStage();
    });
  }

  async function updateSession(id, payload) {
    const next = await request(sessionPath(id), 'PUT', payload);
    if (id === currentId()) assignSession(next, {fill: false});
    await loadList();
  }

  function renameSession(item) {
    const form = el('form', null, 'compose-dialog');
    const label = el('label', null, 'field'), name = el('input');
    name.value = item.title;
    name.required = true;
    name.maxLength = 80;
    label.append(el('span', '会话名称'), name);
    form.append(label);
    const save = action(async () => {
      if (item.session_id === currentId()) await flushConfig();
      await updateSession(item.session_id, {title: name.value.trim()});
      if (drawer.isConnected) UI.closeDrawer();
    });
    form.onsubmit = event => { event.preventDefault(); save(); };
    const drawer = UI.openDrawer('重命名会话', form, [{label: '取消', onclick: UI.closeDrawer},
      {label: '保存名称', primary: true, onclick: save}]);
    name.focus();
    name.select();
  }

  function manageSession(item) {
    const id = item.session_id;
    const panel = el('div', null, 'compose-dialog manage-dialog');
    panel.append(el('h3', item.title), el('p', '最后更新 ' + displayDate(item.updated_at), 'muted'));
    const mutate = payload => async () => {
      if (currentId() === id) await flushConfig();
      await updateSession(id, payload);
      if (drawer.isConnected) UI.closeDrawer();
    };
    panel.append(
      button('重命名', () => renameSession(item)),
      button(item.pinned ? '取消置顶' : '置顶会话', mutate({pinned: !item.pinned})),
      button(item.archived ? '恢复归档' : '归档会话', mutate({archived: !item.archived})),
      button('删除会话', () => confirmDialog('删除会话', '「' + item.title + '」将移入回收站，可以恢复。', '确认删除', async () => {
        if (id === currentId() && !allowLeave()) return;
        if (id === currentId()) await flushConfig();
        await request(sessionPath(id), 'DELETE');
        if (id === currentId()) {
          closeStream();
          state.session = null;
          state.editing = null;
          history.replaceState(null, '', '/write?template=' + encodeURIComponent(UI.templateId));
          renderFrame();
        }
        await loadList();
      }, true), 'danger'),
    );
    const drawer = UI.openDrawer('管理会话', panel, [{label: '关闭', onclick: UI.closeDrawer}]);
  }

  function restorePrompt(item) {
    confirmDialog('恢复会话', '将「' + item.title + '」从回收站恢复。', '恢复会话', async () => {
      await request(sessionPath(item.session_id) + '/restore', 'POST', {});
      await loadList();
    });
  }

  async function getBatches(append = false) {
    const id = currentId(), page = append ? state.batchPage + 1 : 1;
    const data = await request(sessionPath(id) + '/batches?' + UI.qs({page, page_size: 15}));
    if (currentId() !== id) return;
    state.batches = append ? [...state.batches, ...data.items] : data.items;
    state.batchPage = page;
    state.moreBatches = page < data.total_pages;
  }

  async function showStage() {
    const item = state.session;
    const path = sessionPath(item.session_id);
    const status = $('workspace-error');
    const panel = $('stage-body');
    const load = ++state.panelLoad;
    const current = () => state.panelLoad === load;
    status.hidden = true;
    panel.inert = true;
    panel.setAttribute('aria-busy', 'true');
    try {
      if (item.stage === 'selection') {
        const [batch] = await Promise.all([
          request(path + '/batches/' + item.selected_batch_id), getBatches(),
        ]);
        if (!current()) return;
        state.batch = batch;
        renderBatches();
        renderDrafts();
      } else if (item.stage === 'refine') {
        const prefix = draftPath(item.session_id, item.selected_draft_id);
        const [draft, messages] = await Promise.all([request(prefix), request(prefix + '/messages')]);
        if (!current()) return;
        state.draft = draft;
        state.messages = messages;
        renderEditor();
      }
    } catch (error) {
      if (current()) {
        status.textContent = error.message;
        status.hidden = false;
      }
    } finally {
      if (current()) {
        panel.inert = false;
        panel.removeAttribute('aria-busy');
      }
    }
  }

  function renderBatches() {
    const select = $('batch-select');
    const selected = state.batch;
    if (!selected) return;
    const visible = state.batches.some(item => item.batch_id === selected.batch_id) ? state.batches : [...state.batches, selected];
    select.replaceChildren(...visible.map(item =>
      new Option('第 ' + item.number + ' 批' + (item.reference_version_id ? ' · 延续创作' : ''), item.batch_id)));
    select.value = selected.batch_id;
    $('batch-more').hidden = !state.moreBatches;
    $('batch-meta').textContent = selected.drafts.length + ' 篇文案 · ' + displayDate(selected.created_at);
    if(selected.generation_summary?.partial)$('batch-meta').textContent += ' · 已保留 ' + selected.generation_summary.accepted_count + '/' + selected.generation_summary.requested_count + ' 篇合格稿';
  }

  function previewDraft(draft) {
    const root = el('div', null, 'compose-dialog draft-preview');
    root.append(el('p', draftLabel(draft) + ' · V' + draft.current_version.number + ' · ' + seconds(draft.current_version.estimated_seconds), 'muted'),
      el('div', draft.current_version.content, 'copy-body'));
    UI.openDrawer(draft.name, root, [{label: '关闭', onclick: UI.closeDrawer},
      {label: '复制文案', primary: true, onclick: action(() => copy(draft.current_version.content))}]);
  }

  function renderDrafts() {
    const root = $('draft-list');
    root.replaceChildren();
    const summary=state.batch?.generation_summary;
    if(summary?.partial){
      const details=el('details',null,'quality-details');
      details.append(el('summary',summary.completion_message || '两次修复结束，已显示合格稿；其余稿件的问题说明'));
      for(const issue of summary.problems||[])details.append(el('p',issue.plan_id+' · '+issue.message));
      for(const warning of summary.warnings||[])details.append(el('p',warning));
      root.append(details);
    }
    for (const draft of state.batch?.drafts || []) {
      const version = draft.current_version;
      const card = el('article', null, 'compose-card draft-option');
      const head = el('div', null, 'draft-option-meta');
      head.append(el('span', draftLabel(draft), 'draft-index'), el('span', seconds(version.estimated_seconds)));
      card.append(head, el('h3', draft.name));
      const evidence = el('details', null, 'studio-draft-evidence');
      evidence.append(el('summary', '创作依据'));
      const directions = el('dl', null, 'draft-directions');
      const directionRows=state.options?.audience_first
        ? [['本篇内容',draft.creative_angle],['参考原文',draft.plan.style_reference?.title?.split('#')[0]||'按人群自主构思']]
        : [['创作角度',draft.creative_angle],['表达方向',draft.plan.differentiation],['主要参考',draft.plan.style_reference?.title?.split('#')[0]||'按人群自主构思']];
      for (const [key, value] of directionRows) {
        directions.append(el('dt', key), el('dd', value));
      }
      const presetGuide=draft.plan?.normalized?.style_preset_guide;
      if(presetGuide?.label)directions.append(el('dt','对标风格'),el('dd',presetGuide.label+(draft.plan?.style_slot_role?' · '+draft.plan.style_slot_role:'')));
      const learned=draft.plan?.normalized?.corpus_learning;
      if(learned)directions.append(el('dt','创作知识'),el('dd',learned.insights?.length ? (learned.version_label||('版本 '+String(learned.version||'历史').slice(0,8))) : '未使用（仅参考原文）'));
      evidence.append(directions);
      const references=el('div',null,'draft-reference-actions');
      if (draft.plan.writing_references?.length) {
        references.append(button('参考原文', () => UI.commonFields.showWritingReferences(draft.plan), 'text-button'));
      }
      if(draft.plan.retrieval)references.append(button('匹配依据',()=>UI.commonFields.showRetrieval(draft.plan.retrieval),'text-button'));
      if(references.childElementCount)evidence.append(references);
      const quality = version.quality;
      const qualityRow = el('div', null, 'quality-row');
      if(quality?.visual_dependency){
        const visual=quality.visual_dependency;
        const badge=UI.pill('画面依赖：'+visual.level,visual.level==='低'?'good':'warn');badge.title=visual.reason;qualityRow.append(badge);
        const detail=el('details',null,'quality-details');detail.append(el('summary','画面适配说明'),el('p',visual.reason));
        for(const quote of visual.evidence||[])detail.append(el('blockquote',quote));qualityRow.append(detail);
      }
      if(quality?.checks){
        for(const [key,label] of [['facts','需求检查'],['delivery','口播检查']]){
          const check=quality.checks[key];qualityRow.append(UI.pill(label+(check.passed?'通过':'有问题'),check.passed?'good':'warn'));
        }
      }else qualityRow.append(UI.pill(quality ? (quality.passed ? 'AI 质检通过' : 'AI 质检有问题') : '此版本未质检',
        quality ? (quality.passed ? 'good' : 'warn') : ''));
      if (quality && !quality.duration_within_range) qualityRow.append(UI.pill('时长偏离目标', 'warn'));
      if (quality?.issues.length) {
        const details = el('details', null, 'quality-details');
        details.append(el('summary', '查看质检意见'));
        const issues = el('ul');
        for (const issue of quality.issues) issues.append(el('li', issue));
        details.append(issues);
        qualityRow.append(details);
      }
      evidence.append(qualityRow);
      card.append(el('div', version.content, 'draft-excerpt'), evidence);
      const actions = el('div', null, 'draft-option-actions');
      const main = button('选择并精修', () => saveView('refine', {draft_id: draft.draft_id}), 'primary');
      const refineActions = el('div', null, 'draft-secondary');
      const extend = button('延续创作', () => beginTask('continue', draft), 'text-button');
      extend.disabled = !requireSession() || locked();
      refineActions.append(button('查看全文', () => previewDraft(draft), 'text-button'),
        button('复制', () => copy(version.content), 'text-button'), extend);
      actions.append(refineActions, main);
      card.append(actions);
      root.append(card);
    }
    if (!root.childElementCount) root.append(empty('当前会话没有方案', '可以返回创作需求后生成文案。'));
  }

  function renderMessages(scrollToEnd = true) {
    const panel = $('conversation');
    panel.replaceChildren();
    panel.append(button('本篇修改上下文',async()=>{
      const draft=await request(draftPath(currentId(),state.draft.draft_id)),context=draft.editing_context;
      const root=el('div',null,'compose-dialog');root.append(el('p','以当前 V'+draft.current_version.number+' 为修改底稿；历史只作参考。'));
      root.append(el('h3','本篇创作要求'));
      const brief=context.base_brief||{};root.append(el('p','目标时长：'+(brief.duration_seconds||'未指定')+' 秒'));
      root.append(el('p',Object.values(brief.directions||{}).flat().join('、')||'按本篇文案方向'));
      if(brief.extra_requirements)root.append(el('p',brief.extra_requirements));
      root.append(el('h3','持续要求'));
      for(const requirement of context.persistent_requirements)root.append(el('p',requirement.text));
      if(!context.persistent_requirements.length)root.append(el('p','暂无。本次“只改开头”等临时范围不会自动成为持续要求。'));
      root.append(el('h3','最近有效修改'));
      for(const round of context.recent_rounds)root.append(el('p','V'+round.version_number+' · '+round.instruction),el('p',round.summary));
      if(!context.recent_rounds.length)root.append(el('p','当前分支暂无已完成的 AI 修改。'));
      if(context.earlier_summary.round_count)root.append(el('p','更早还有 '+context.earlier_summary.round_count+' 轮修改；当前效果以正文为准，持续要求单独保留。'));
      UI.openDrawer('本篇修改上下文',root,[{label:'关闭',onclick:UI.closeDrawer}]);
    },'text-button'));
    const data = state.messages;
    if (!data?.items.length) {
      panel.append(empty('还没有修改记录', '输入具体要求，AI 会为这篇文案保存新版本。'));
      return;
    }
    if (data.page < data.total_pages) panel.append(button('更早的对话', async () => {
      const draft = state.draft, sid = currentId();
      const next = await request(draftPath(sid, draft.draft_id) + '/messages?page=' + (data.page + 1));
      if (currentId() !== sid || state.draft !== draft) return;
      state.messages = {...next, items: [...data.items, ...next.items]};
      renderMessages(false);
    }, 'text-button older-messages'));
    for (const message of [...data.items].reverse()) {
      const bubble = el('div', null, 'conversation-message ' + message.role);
      const role = {user: '你', assistant: 'AI', system: '版本记录'}[message.role];
      bubble.append(el('small', role + ' · ' + displayDate(message.created_at)), el('p', message.content));
      panel.append(bubble);
    }
    if (scrollToEnd) panel.scrollTop = panel.scrollHeight;
  }

  function renderEditor() {
    const draft = state.draft;
    if (!draft) return;
    const version = draft.current_version, final = state.session.final_version;
    $('draft-title').textContent = draft.name;
    $('draft-meta').textContent = draftLabel(draft) + ' · V' + version.number + ' · ' + seconds(version.estimated_seconds);
    $('assistant-target').textContent = '正在修改：' + draftLabel(draft) + ' · V' + version.number;
    $('draft-content').textContent = version.content;
    $('final-note').hidden = !final;
    if (final) {
      const same = final.version_id === version.version_id;
      $('final-description').textContent = same ? '当前 V' + final.number + ' 已确认定稿。'
        : (final.draft_id === draft.draft_id ? '定稿为 V' + final.number : '另一篇方案已定稿') + '。本次编辑保存为新版本。';
    }
    $('finalize').textContent = final?.version_id === version.version_id ? '已定稿' : '确认定稿';
    renderEditState();
    renderMessages();
  }

  function renderEditState() {
    const editing = Boolean(state.editing);
    const writable = requireSession() && !locked();
    $('draft-content').hidden = editing;
    $('manual-content').hidden = !editing;
    $('save-edit').hidden = !editing;
    $('cancel-edit').hidden = !editing;
    $('edit-draft').hidden = editing;
    $('edit-draft').disabled = !writable;
    $('save-edit').disabled = !writable;
    $('send-revision').disabled = !writable || editing;
    $('revision-instruction').disabled = !writable || editing;
    $('quick-instructions').querySelectorAll('button').forEach(node => { node.disabled = !writable || editing; });
    $('finalize').disabled = !writable || editing ||
      state.session?.final_version_id === state.draft?.current_version.version_id;
  }

  function startEdit() {
    const version = state.draft.current_version;
    state.editing = version;
    $('manual-content').value = version.content;
    renderEditState();
    $('manual-content').focus();
  }

  async function saveVersion(data, restore = false) {
    const id = currentId(), draft = state.draft;
    const endpoint = draftPath(id, draft.draft_id) + (restore ? '/restore' : '/versions');
    const saved = await request(endpoint, 'POST', data);
    if (currentId() !== id || state.draft !== draft) return;
    state.editing = null;
    draft.current_version = saved;
    await showStage();
    UI.toast('已保存 V' + saved.number);
  }

  async function openHistory() {
    const id = currentId(), draft = state.draft;
    const prefix = draftPath(id, draft.draft_id);
    const root = el('div', null, 'compose-dialog version-dialog');
    const current = draft.current_version;
    async function show(page) {
      const data = await request(prefix + '/versions?page=' + page);
      if (currentId() !== id || state.draft !== draft) return;
      root.replaceChildren();
      for (const version of data.items) {
        const section = el('section', null, 'version-item');
        const head = el('div', null, 'version-head'), meta = el('div');
        meta.append(el('strong', 'V' + version.number + ' · ' + versionNames[version.method]),
          el('small', displayDate(version.created_at) + ' · ' + version.summary));
        const tools = el('div', null, 'toolbar-actions');
        tools.append(button('查看', () => {
          const detail = el('div', null, 'compose-dialog');
          detail.append(el('div', version.content, 'copy-body'));
          UI.openDrawer('查看 V' + version.number, detail,
            [{label: '返回版本历史', onclick: action(openHistory)},
              {label: '复制', primary: true, onclick: action(() => copy(version.content))}]);
        }, 'text-button'));
        if (version.version_id !== current.version_id) {
          tools.append(button('与当前比较', () => {
            const compare = el('div', null, 'compose-dialog version-compare');
            for (const value of [version, current]) {
              const side = el('section');
              side.append(el('h3', 'V' + value.number), el('div', value.content, 'copy-body'));
              compare.append(side);
            }
            UI.openDrawer('对比 V' + version.number + ' 和 V' + current.number, compare,
              [{label: '返回版本历史', onclick: action(openHistory)}]);
          }, 'text-button'));
          if (requireSession() && !locked() && !state.editing) tools.append(button('恢复', async () => {
            await saveVersion({version_id: current.version_id, restore_version_id: version.version_id}, true);
            await openHistory();
          }));
        } else tools.append(UI.pill('当前版本', 'blue'));
        head.append(meta, tools);
        section.append(head);
        root.append(section);
      }
      if (data.total_pages > 1) {
        const pager = el('div', null, 'version-pager');
        const prev = button('上一页', () => show(page - 1));
        const next = button('下一页', () => show(page + 1));
        prev.disabled = page === 1;
        next.disabled = page >= data.total_pages;
        pager.append(prev, el('span', page + ' / ' + data.total_pages), next);
        root.append(pager);
      }
    }
    await show(1);
    UI.openDrawer('文案版本历史', root, [{label: '关闭', onclick: UI.closeDrawer}]);
  }

  async function switchDraft() {
    const id = currentId(), root = el('div', null, 'compose-dialog');
    const path = sessionPath(id) + '/batches';
    const picker = el('select'), options = el('div', null, 'switch-list'), pager = el('div', null, 'toolbar-actions');
    const label = el('label', null, 'field');
    label.append(el('span', '生成批次'), picker);
    root.append(label, pager, options);
    async function list(batchId) {
      const batch = await request(path + '/' + batchId);
      options.replaceChildren();
      for (const draft of batch.drafts) options.append(button(draftLabel(draft) + ' · ' + draft.name, async () => {
        await saveView('refine', {draft_id: draft.draft_id});
        if (state.session.selected_draft_id === draft.draft_id) UI.closeDrawer();
      }));
    }
    async function page(number, selected = '') {
      const data = await request(path + '?page=' + number);
      picker.replaceChildren(...data.items.map(item => new Option('第 ' + item.number + ' 批', item.batch_id)));
      if (selected && !data.items.some(item => item.batch_id === selected)) picker.append(new Option('当前方案所属批次', selected));
      if (selected) picker.value = selected;
      pager.replaceChildren();
      if (number > 1) pager.append(button('较新批次', () => page(number - 1)));
      if (number < data.total_pages) pager.append(button('较早批次', () => page(number + 1)));
      if (picker.value) await list(picker.value);
    }
    picker.onchange = action(() => list(picker.value));
    await page(1, state.draft.batch_id);
    UI.openDrawer('切换方案', root, [{label: '取消', onclick: UI.closeDrawer}]);
  }

  function finalize() {
    const draft = state.draft, id = currentId(), version = draft.current_version;
    const description = '将「' + draft.name + '」V' + version.number + ' 保存为会话定稿。' +
      (state.session.final_version ? '当前定稿会保留在版本历史中。' : '');
    confirmDialog('确认定稿', description, '确认定稿', async () => {
      const next = await request(draftPath(id, draft.draft_id) + '/final', 'POST', {version_id: version.version_id});
      if (id === currentId()) {
        assignSession(next, {fill: false});
        renderEditor();
      }
      await loadList();
      UI.toast('定稿已保存');
    });
  }

  function rememberTask(task) {
    if(!task)return null;
    const previous=state.tasks.get(task.session_id);
    if(previous && (previous.created_at>task.created_at || (previous.task_id===task.task_id&&!active(previous)&&active(task))))return previous;
    state.tasks.set(task.session_id,task);
    return task;
  }

  function closeStream(taskId) {
    if(taskId){
      state.sources.get(taskId)?.close();
      state.sources.delete(taskId);
    }
    if(!taskId||state.source?.taskId===taskId){
      state.source=null;
      state.reconnecting=false;
    }
  }

  function renderTask() {
    const task = state.task, node = $('task-status');
    node.replaceChildren();
    if (state.submitting.has(currentId())) node.append(el('span', '正在提交创作任务…'));
    else if (task) {
      const status = taskStates[task.status];
      if (active(task)) {
        const step = state.taskEvent?.stage;
        const total = task.kind === 'revise' ? 2 : 6;
        const number = step === 'save' ? total : state.taskEvent?.payload.step;
        const label = state.taskEvent?.payload.message || (step && step !== 'workflow' ? stepNames[step] : status);
        const progress = el('progress');
        progress.setAttribute('aria-label', '创作进度');
        progress.max = total;
        if (number) progress.value = number;
        node.append(progress, el('strong', taskNames[task.kind] + ' · ' + label +
          (number ? '（' + number + '/' + total + '）' : '')));
        if (state.reconnecting) node.append(el('span', '正在重连实时进度', 'muted'));
      } else {
        const message = task.error ? status + ' · ' + task.error : task.result?.partial
          ? (task.result.completion_message || '两次修复结束，已保存并显示 ' + task.result.accepted_count + '/' + task.result.requested_count + ' 篇合格稿')
          : taskNames[task.kind] + '已完成，结果已保存';
        node.append(el('span', message, task.error ? 'task-error' : 'task-saved'));
      }
    } else if (state.session?.stage === 'brief') {
      const status = briefReadiness();
      node.append(el('span', status.message, status.ready ? 'task-saved' : 'muted'));
    }
    $('retry-task').hidden = !requireSession() || !['failed', 'interrupted'].includes(task?.status);
    $('retry-task').disabled = state.submitting.has(currentId());
  }

  async function refreshAfterTask(sid, taskId) {
    const next = await request(sessionPath(sid));
    if (currentId() !== sid || state.task?.task_id !== taskId) return;
    assignSession(next, {fill: false});
    await showStage();
    await loadList();
    watchTask();
  }

  function watchTask(task = state.task) {
    task=rememberTask(task);
    if (!active(task)) return;
    const isCurrent=()=>currentId()===task.session_id&&state.task?.task_id===task.task_id;
    const existing=state.sources.get(task.task_id);
    if(existing){
      if(isCurrent()){
        state.source=existing;
        state.taskEvent=existing.lastEvent||null;
        state.reconnecting=!!existing.reconnecting;
      }
      return;
    }
    // Leave HTTP connections available for editing and submitting other sessions.
    // Dropping a progress connection never cancels the durable background task.
    if(state.sources.size>=4){
      if(!isCurrent())return;
      const background=[...state.sources.values()].find(source=>source.sessionId!==currentId());
      if(background)closeStream(background.taskId);else return;
    }
    const path = sessionPath(task.session_id) + '/tasks/' + task.task_id;
    const source = new EventSource(path + '/stream?template=' + encodeURIComponent(UI.templateId));
    source.taskId=task.task_id;source.sessionId=task.session_id;
    state.sources.set(task.task_id,source);
    if(isCurrent())state.source=source;
    const valid=()=>state.sources.get(task.task_id)===source;
    source.onopen=()=>{
      if(!valid())return;
      source.reconnecting=false;
      if(isCurrent()){state.reconnecting=false;renderTask();}
    };
    source.onmessage=event=>{
      if(!valid())return;
      source.lastEvent=JSON.parse(event.data);
      if(source.lastEvent.status==='running'&&state.tasks.get(task.session_id)?.status==='queued'){
        const running=rememberTask({...task,status:'running'});
        if(isCurrent())state.task=running;
        renderSessions();
      }
      if(isCurrent()){state.taskEvent=source.lastEvent;renderTask();}
    };
    source.onerror=()=>{
      if(!valid())return;
      source.reconnecting=true;
      if(isCurrent()){state.reconnecting=true;renderTask();}
    };
    source.addEventListener('complete',action(async event=>{
      if(!valid())return;
      const current=isCurrent();
      closeStream(task.task_id);
      const completed=rememberTask(JSON.parse(event.data));
      if(current){
        state.task=completed;
        renderFrame();
        await refreshAfterTask(task.session_id,task.task_id);
      }else await loadList();
      for(const pending of state.tasks.values())if(active(pending))watchTask(pending);
    }));
  }

  async function submitTask(path, body) {
    const sid = currentId();
    const fingerprint = JSON.stringify([path, body]);
    if (!state.pending.has(fingerprint)) state.pending.set(fingerprint, idKey());
    const task = rememberTask(await request(path, 'POST', {...body, request_key: state.pending.get(fingerprint)}));
    state.pending.delete(fingerprint);
    renderSessions();
    if (active(task)) watchTask(task);
    if (currentId() !== sid) return;
    state.task = task;
    state.taskEvent = null;
    if (task.kind === 'revise') {
      $('revision-instruction').value = '';
      if (state.session.stage === 'refine') await showStage();
    }
    if (active(task)) watchTask();
    else await refreshAfterTask(sid, task.task_id);
  }

  async function beginTask(kind, draft = null) {
    if (!requireSession() || locked() || state.navigating || state.editing) return;
    if (kind === 'generate') {
      const status = briefReadiness();
      if (!status.ready) {
        if (state.session.stage === 'brief') $(status.target).focus();
        throw new Error(status.message);
      }
    }
    const sid = currentId();
    state.submitting.add(sid);
    renderFrame();
    if (state.session.stage === 'refine') renderEditState();
    try {
      await flushConfig();
      if (currentId() !== sid) return;
      const data = {kind, config_revision: state.session.config.revision};
      if (draft) {
        data.draft_id = draft.draft_id;
        data.version_id = draft.current_version.version_id;
      }
      if (kind === 'revise') {
        data.instruction = $('revision-instruction').value.trim();
        if (!data.instruction) throw new Error('请输入修改要求。');
      }
      await submitTask(sessionPath(sid) + '/tasks', data);
    } finally {
      state.submitting.delete(sid);
      renderFrame();
      if (state.session?.stage === 'selection') renderDrafts();
      if (state.session?.stage === 'refine') renderEditState();
    }
  }

  async function retryTask() {
    if (locked() || state.navigating || state.editing) return;
    const sid = currentId(), task = state.task;
    state.submitting.add(sid);
    renderFrame();
    try {
      await flushConfig();
      if (sid === currentId()) await submitTask(sessionPath(sid) + '/tasks/' + task.task_id + '/retry', {});
    } finally {
      state.submitting.delete(sid);
      renderFrame();
      if (state.session?.stage === 'refine') renderEditState();
    }
  }

  async function openProcess() {
    const sid = currentId(), path = sessionPath(sid) + '/tasks';
    const root = el('div', null, 'compose-dialog task-dialog'), toolbar=el('div',null,'workspace-task-toolbar'), records=el('div'), refresh=button('刷新'), updated=el('small');
    root.append(toolbar,records);toolbar.append(refresh,updated);const filters=UI.workspaceTaskFilters(toolbar);let currentPage=1,reading=false;
    async function page(number) {
      if(reading)return;reading=true;currentPage=number;refresh.disabled=true;
      try{const data = await request(path + '?page=' + number);
      records.replaceChildren();
      const visible=data.items.filter(task=>filters.matches({...task,label:taskNames[task.kind]}));
      for (const task of visible) {
        const row = el('div', null, 'task-list-row');
        row.append(el('div', taskNames[task.kind] + ' · ' + taskStates[task.status] + ' · ' + displayDate(task.created_at)),
          button('详情', async () => {
            const data = await request(path + '/' + task.task_id + '/events');
            const log = el('div', null, 'compose-dialog task-dialog');
            for (const event of data.items) {
              const block = el('div', null, 'process-event');
              block.append(el('strong', (stepNames[event.stage] || event.stage) + ' · ' + (taskStates[event.status] || event.status)),
                el('small', displayDate(event.created_at)));
              if (event.payload.error) block.append(el('p', event.payload.error));
              if(event.payload.message)block.append(el('p',event.payload.message));
              for(const issue of event.payload.problems||[])block.append(el('p',issue.plan_id+' · '+issue.message));
              if (event.stage === 'retrieval') {
                const names = (event.payload.strategies || []).map(strategy => strategy.strategy_name).join('、');
                const references = (event.payload.cases || []).map(item => item.title).join('、');
                if(!state.options?.audience_first)block.append(el('p', names ? '匹配策略 · ' + names : '未匹配策略卡'));
                if (references) block.append(el('p', '参考原文 · ' + references));
                if(event.payload.explanation)block.append(el('p',event.payload.explanation));
              }
              log.append(block);
            }
            if (data.task.error) log.append(el('p', data.task.error, 'task-error'));
            UI.openDrawer('创作过程详情', log, [{label: '返回任务列表', onclick: action(openProcess)}]);
          }, 'text-button'));
        if(task.error)row.append(el('p',task.error,'task-error'));records.append(row);
      }
      if (!visible.length) records.append(empty('当前页没有匹配任务'));
      if (number > 1) records.append(button('上一页', () => page(number - 1)));
      if (number < data.total_pages) records.append(button('下一页', () => page(number + 1)));
      updated.textContent='更新于 '+UI.formatDate(new Date().toISOString());
      }catch(error){records.replaceChildren(el('p','读取任务失败：'+error.message,'task-error'));}finally{reading=false;refresh.disabled=false;}
    }
    refresh.onclick=()=>page(currentPage);filters.onchange=()=>page(currentPage);
    UI.openDrawer('创作任务进度', root, [{label: '关闭', onclick: UI.closeDrawer}]);page(1);UI._modalTimer=setInterval(()=>{if(root.isConnected)page(currentPage);},3500);
  }

  function bind() {
    $('new-session').onclick = action(newSession);
    $('empty-new').onclick = action(newSession);
    $('session-search').oninput = () => {
      clearTimeout(state.searchTimer);
      state.listRequest += 1;
      state.searchTimer = setTimeout(action(() => loadList()), 260);
    };
    $('session-filters').onclick = action(async event => {
      const scope = event.target.closest('button')?.dataset.scope;
      if (!scope) return;
      state.scope = scope;
      await loadList();
    });
    $('session-more').onclick = action(() => loadList(false));
    $('trash-toggle').onclick = action(async () => {
      state.scope = state.scope === 'deleted' ? 'all' : 'deleted';
      await loadList();
    });
    $('rename-session').onclick = () => renameSession(state.session);
    $('manage-session').onclick = () => manageSession(state.session);
    $('process-button').onclick = action(openProcess);
    $('stage-tabs').onclick = action(event => {
      const stage = event.target.closest('button')?.dataset.stage;
      if (stage && stage !== state.session.stage) return saveView(stage);
    });
    if ($('back-to-brief')) $('back-to-brief').onclick = action(() => saveView('brief'));
    if ($('back-to-selection')) $('back-to-selection').onclick = action(() => saveView('selection'));
    $('config-form').onsubmit = event => event.preventDefault();
    $('config-form').oninput = event => {
      if (event.target === $('product-description')) {
        $('description-count').textContent = event.target.value.length + ' 字';
        clearSuggestions();
      }
      scheduleSave();
      updateBriefGuide();
    };
    $('infer-product').onclick = action(inferProduct);
    $('edit-legacy-facts').onclick = editLegacyFacts;
    $('generate').onclick = action(() => beginTask('generate'));
    $('regenerate').onclick = action(() => beginTask('generate'));
    $('batch-select').onchange = action(event => saveView('selection', {batch_id: event.target.value}));
    $('batch-more').onclick = action(async () => { await getBatches(true); renderBatches(); });
    $('retry-task').onclick = action(retryTask);
    $('edit-draft').onclick = startEdit;
    $('cancel-edit').onclick = () => { state.editing = null; renderEditState(); };
    $('save-edit').onclick = action(() => saveVersion({version_id: state.editing.version_id,
      content: $('manual-content').value}));
    $('open-versions').onclick = action(openHistory);
    $('switch-draft').onclick = action(switchDraft);
    $('copy-draft').onclick = action(() => copy(state.draft.current_version.content));
    $('copy-final').onclick = action(() => copy(state.session.final_version.content));
    $('finalize').onclick = finalize;
    $('make-video').onclick = action(() => { const final = state.session?.final_version; if (final) location.href = '/video-projects?' + UI.qs({new:'1',session:state.session.session_id,version:final.version_id}); });
    if ($('make-model-outfit')) $('make-model-outfit').onclick = action(() => { const final = state.session?.final_version; if (final) location.href = '/model-outfits?' + UI.qs({new:'1',session:state.session.session_id,version:final.version_id}); });
    for (const label of ['保持目标时长', '优化开头', '加强真实感', '增强卖点表达', '更口语化', '调整表达角度']) {
      $('quick-instructions').append(button(label, () => {
        $('revision-instruction').value = label;
        $('revision-instruction').focus();
      }));
    }
    $('revision-form').onsubmit = event => {
      event.preventDefault();
      action(() => beginTask('revise', state.draft))();
    };
    window.addEventListener('beforeunload', event => {
      if (state.dirty || state.saving || (state.editing && $('manual-content').value !== state.editing.content)) {
        event.preventDefault();
        event.returnValue = '';
      }
    });
  }

  function refreshOptions() {
    if (!state.optionsRequest) {
      state.optionsRequest = request(api + 'options').then(options => {
        if (state.options && options.dictionary_revision === state.options.dictionary_revision
            && options.inactive_tags.length === state.options.inactive_tags.length) return;
        state.options = options;
        if(options.common) {
          UI.commonFields.prepare(options);state.tags=new Map();
          if(state.session)renderChoices();return;
        }
        const narrative = options.analysis_mode === 'store_narrative';
        $('stage-brief').classList.toggle('narrative-brief',narrative);
        $('brief-product-title').textContent = narrative ? '叙事素材' : '主推商品';
        document.querySelector('label[for="product-description"]').textContent = narrative ? '真实故事与门店资料' : '商品资料';
        if(narrative) $('product-description').placeholder = '填写这次要讲的真实经历、人物、到店过程、产品与成交信息。没有提供的事实不会从参考案例搬入。';
        state.tags = new Map(options.tags.map(tag => [tag.id, tag]));
        for (const tag of options.inactive_tags) state.tags.set(tag.id, {...tag, inactive: true});
        if (state.session) renderChoices();
      }).finally(() => { state.optionsRequest = null; });
    }
    return state.optionsRequest;
  }

  async function init() {
    UI.setNav('/write', '文案工厂');
    await refreshOptions();
    bind();
    window.addEventListener('focus', () => refreshOptions().catch(() => {}));
    const initial = await loadList();
    const sourceVideo=new URLSearchParams(location.search).get('video');
    if(sourceVideo && state.options?.audience_first){
      const sources=await request('/api/manage/cases?video_id='+encodeURIComponent(sourceVideo));
      await newSession();
      if(sources.items.length){
        const source=sources.items[0];
        state.config.reference_source_id=source.source_id;
        state.config.content_type=source.content_types[0];
        const person=source.audience_profiles.find(p=>p.roles.includes('主要穿衣人'));
        if(person){
          for(const field of state.options.person_fields){
            const values=Array.isArray(person.fields[field])?person.fields[field]:person.fields[field]?[person.fields[field]]:[];
            if(values.length)state.config.directions[field]=values;
          }
          state.config.primary_audience=null;
        }
        renderChoices();scheduleSave();await flushConfig();
        UI.toast('已选用这篇原文作为参考，可调整人群后创作。');
      }else{
        const transcript=await request('/api/transcriptions/'+encodeURIComponent(sourceVideo));
        $('product-description').value=transcript.corrected_text||transcript.raw_text||'';
        scheduleSave();await flushConfig();
        UI.toast('该原文尚未完成分析，已填入补充资料。');
      }
      return;
    }
    const requested = new URLSearchParams(location.search).get('session');
    if (requested) {
      try { await openSession(requested); }
      catch {
        history.replaceState(null, '', '/write?template=' + encodeURIComponent(UI.templateId));
        if (initial.items.length) await openSession(initial.items[0].session_id);
      }
    } else if (initial.items.length) await openSession(initial.items[0].session_id);
  }

  action(init)();
})();

