(() => {
  if (typeof UI === 'undefined') return;

  const activeStatuses = new Set(['queued', 'running']);
  const statusOptions = [
    ['', '全部状态'],
    ['queued', '排队中'],
    ['running', '处理中'],
    ['done', '已完成'],
    ['failed', '失败'],
    ['interrupted', '已中断']
  ];

  const dateLabel = UI.localAnalysisDate;

  const sourceLabel = type => ({ transcript: '视频口播', test_json: '测试样本', test_text: '测试文本' }[type] || type || '文案');

  const detailText = item => {
    const details = item.error_details ?? item.validation ?? item.validation_json;
    if (details == null || details === '') return '';
    if (Array.isArray(details) && details.every(detail => typeof detail === 'string')) return details.join('\n');
    if (typeof details === 'string') {
      try { return JSON.stringify(JSON.parse(details), null, 2); } catch { return details; }
    }
    try { return JSON.stringify(details, null, 2); } catch { return String(details); }
  };

  const copyText = async value => {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(value);
      return;
    }
    const field = UI.el('textarea');
    field.value = value;
    field.setAttribute('readonly', '');
    field.className = 'analysis-task-copy-buffer';
    document.body.append(field);
    field.select();
    const copied = document.execCommand('copy');
    field.remove();
    if (!copied) throw new Error('当前浏览器不支持复制');
  };

  const makeMeta = (label, value, raw = '') => {
    const node = UI.el('span', null, 'analysis-task-meta-item');
    node.append(UI.el('span', label, 'analysis-task-meta-label'), UI.el('time', value, 'analysis-task-meta-value'));
    if (raw) node.lastChild.dateTime = raw;
    return node;
  };

  const makeCard = (item, back) => {
    const card = UI.el('article', null, 'analysis-task-card');
    card.dataset.taskId = item.task_id || '';
    const head = UI.el('div', null, 'analysis-task-card-head');
    const titleBlock = UI.el('div', null, 'analysis-task-title-block');
    const title = UI.el('h3', item.object_name || '未命名文案', 'analysis-task-title');
    const source = UI.el('div', null, 'analysis-task-source');
    const sourceName = UI.el('span', sourceLabel(item.source_type), 'analysis-task-source-name');
    const videoId = item.video_id ? UI.el('span', '视频 ID：' + item.video_id, 'analysis-task-video-id') : null;
    source.append(sourceName);
    if (videoId) source.append(videoId);
    titleBlock.append(title, source);
    const badge = UI.pill(UI.statusLabel(item.status), UI.statusTone(item.status));
    badge.classList.add('analysis-task-status');
    head.append(titleBlock, badge);

    const stage = UI.el('div', null, 'analysis-task-stage');
    stage.append(UI.el('span', null, 'analysis-task-stage-dot'), UI.el('span', item.stage || '暂无阶段信息', 'analysis-task-stage-text'));
    const meta = UI.el('div', null, 'analysis-task-meta');
    const created = makeMeta('创建', dateLabel(item.created_at), item.created_at || '');
    const started = makeMeta('开始', dateLabel(item.started_at), item.started_at || '');
    const completed = makeMeta('结束', dateLabel(item.completed_at), item.completed_at || '');
    meta.append(created, started, completed);

    const failure = UI.el('section', null, 'analysis-task-failure');
    const failureHead = UI.el('div', null, 'analysis-task-failure-head');
    const reason = UI.el('p', item.error || '任务失败，服务未返回原因。', 'analysis-task-failure-reason');
    const copy = UI.el('button', '复制原因与详情', 'analysis-task-copy');
    copy.type = 'button';
    copy.addEventListener('click', async () => {
      const latest = card._analysisTask || item;
      const parts = ['失败原因：' + (latest.error || '任务失败，服务未返回原因。')];
      const details = detailText(latest);
      if (details) parts.push('错误详情：\n' + details);
      try { await copyText(parts.join('\n\n')); UI.toast('已复制失败原因与详情'); }
      catch (error) { UI.toast(error.message || '复制失败', true); }
    });
    failureHead.append(UI.el('strong', '失败原因'), copy);
    failure.append(failureHead, reason);
    const detailsText = detailText(item);
    if (detailsText) {
      const details = UI.el('details', null, 'analysis-task-error-details');
      details.append(UI.el('summary', '查看错误详情'));
      details.append(UI.el('pre', detailsText));
      failure.append(details);
    }

    const actions = UI.el('div', null, 'analysis-task-actions');
    const resultButton = UI.el('button', '查看分析结果', 'analysis-task-result primary');
    resultButton.type = 'button';
    resultButton.addEventListener('click', async () => {
      const latest = card._analysisTask || item;
      if (!latest.analysis_id) return;
      resultButton.disabled = true;
      try {
        const data = await UI.request('/api/analyses/' + encodeURIComponent(latest.analysis_id));
        if (card.isConnected) UI.openAnalysisResult(data, latest.object_name || '知识卡', { back });
      } catch (error) {
        UI.toast(error.message || '分析结果读取失败', true);
        resultButton.disabled = false;
      }
    });
    const resultUnavailable = UI.el('span', '知识卡已删除或不可用', 'analysis-task-result-unavailable');
    actions.append(resultButton, resultUnavailable);

    card.append(head, stage, meta, failure, actions);
    card._refs = { title, sourceName, videoId, badge, stageText: stage.lastChild, stage, created, started, completed, failure, reason, details: null, resultButton, resultUnavailable };
    card._analysisTask = item;
    updateCard(card, item);
    return card;
  };

  const updateCard = (card, item) => {
    const refs = card._refs;
    if (!refs) return;
    card._analysisTask = item;
    refs.title.textContent = item.object_name || '未命名文案';
    refs.sourceName.textContent = sourceLabel(item.source_type);
    if (item.video_id) {
      if (!refs.videoId) {
        refs.videoId = UI.el('span', '', 'analysis-task-video-id');
        card.querySelector('.analysis-task-source').append(refs.videoId);
      }
      refs.videoId.textContent = '视频 ID：' + item.video_id;
    } else if (refs.videoId) {
      refs.videoId.remove();
      refs.videoId = null;
    }
    refs.badge.textContent = UI.statusLabel(item.status);
    refs.badge.className = 'pill analysis-task-status ' + UI.statusTone(item.status);
    refs.stageText.textContent = item.stage || '暂无阶段信息';
    refs.stage.title = item.stage || '';
    card.classList.toggle('is-active', activeStatuses.has(item.status));
    refs.created.lastChild.textContent = dateLabel(item.created_at);
    refs.created.lastChild.dateTime = item.created_at || '';
    refs.started.lastChild.textContent = dateLabel(item.started_at);
    refs.started.lastChild.dateTime = item.started_at || '';
    refs.completed.lastChild.textContent = dateLabel(item.completed_at);
    refs.completed.lastChild.dateTime = item.completed_at || '';

    const error = item.error || '';
    refs.failure.hidden = !error && item.status !== 'failed';
    refs.reason.textContent = error || '任务失败，服务未返回原因。';
    const detailsText = detailText(item);
    let details = refs.failure.querySelector('.analysis-task-error-details');
    if (detailsText) {
      if (!details) {
        details = UI.el('details', null, 'analysis-task-error-details');
        details.append(UI.el('summary', '查看错误详情'), UI.el('pre'));
        refs.failure.append(details);
      }
      details.querySelector('pre').textContent = detailsText;
    } else if (details) details.remove();
    const hasResult = Boolean(item.analysis_id);
    refs.resultButton.hidden = !hasResult;
    refs.resultUnavailable.hidden = hasResult || item.status !== 'done' || item.stage === '知识卡已删除';
    refs.resultButton.disabled = !hasResult;
  };

  UI.openAnalysisTasks = function (options = {}) {
    const title = typeof options === 'string' ? options : (options.title || '分析任务');
    let page = options.page || 1, size = options.size || 10, loaded = false, busy = false, closed = false;
    let requestVersion = 0, controller = null, pollTimer = null, observer = null;
    let latestActiveCount = 0, lastPagingSignature = '';
    const root = UI.el('div', null, 'analysis-task-dialog');
    const intro = UI.el('div', null, 'analysis-task-intro');
    const overview = UI.el('div', '等待读取任务…', 'analysis-task-overview');
    intro.append(overview);

    const tools = UI.el('div', null, 'analysis-task-tools');
    const statusWrap = UI.el('label', null, 'analysis-task-filter');
    statusWrap.append(UI.el('span', '任务状态'));
    const status = UI.el('select');
    for (const [value, label] of statusOptions) status.add(new Option(label, value));
    status.value = options.status || '';
    statusWrap.append(status);
    const refresh = UI.el('button', '刷新', 'analysis-task-refresh');
    refresh.type = 'button';
    const refreshMark = UI.el('span', '↻', 'analysis-task-refresh-mark');
    refresh.prepend(refreshMark);
    tools.append(statusWrap, refresh);

    const message = UI.el('div', '正在读取分析任务…', 'analysis-task-message');
    const list = UI.el('div', null, 'analysis-task-list');
    const pager = UI.el('div', null, 'pagination analysis-task-pagination');
    root.append(intro, tools, message, list, pager);

    const stopPolling = () => {
      if (pollTimer) clearInterval(pollTimer);
      pollTimer = null;
    };
    const closeSession = () => {
      if (closed) return;
      closed = true;
      stopPolling();
      requestVersion++;
      controller?.abort();
      if (observer) observer.disconnect();
    };
    const syncPolling = rows => {
      const shouldPoll = activeStatuses.has(status.value) || rows.some(row => activeStatuses.has(row.status));
      stopPolling();
      if (!closed && shouldPoll) pollTimer = setInterval(() => load(true), 3500);
    };
    const renderRows = rows => {
      const existing = new Map([...list.children].map(card => [card.dataset.taskId, card]));
      const ordered = [];
      for (const item of rows) {
        const key = String(item.task_id || '');
        let card = existing.get(key);
        if (card) {
          existing.delete(key);
          updateCard(card, item);
        } else card = makeCard(item, () => UI.openAnalysisTasks({ title, page, size, status: status.value }));
        ordered.push(card);
      }
      for (const stale of existing.values()) stale.remove();
      for (const card of ordered) list.append(card);
      if (!ordered.length) {
        const empty = UI.el('div', null, 'analysis-task-empty');
        empty.append(UI.el('strong', '暂无任务记录'), UI.el('span', '换一个状态筛选，或稍后刷新查看新任务。'));
        list.replaceChildren(empty);
      }
    };

    const load = async (isPoll = false) => {
      if (closed || !root.isConnected) { closeSession(); return; }
      if (isPoll && busy) return;
      const version = ++requestVersion;
      controller?.abort();
      controller = new AbortController();
      busy = true;
      refresh.classList.toggle('is-loading', !isPoll);
      if (!loaded) message.textContent = '正在读取分析任务…';
      try {
        const query = UI.qs({ page, page_size: size, status: status.value });
        const response = await fetch('/api/manage/analysis-tasks?' + query, {
          signal: controller.signal, headers: {'X-Analysis-Template': UI.templateId || 'default'}
        });
        let data;
        try { data = await response.json(); } catch { throw new Error('服务器未返回有效 JSON'); }
        if (!response.ok) throw new Error(data.error || '任务读取失败');
        if (version !== requestVersion || closed || !root.isConnected) return;
        page = Number(data.page) || 1;
        size = Number(data.page_size) || size;
        const rows = Array.isArray(data.items) ? data.items : [];
        latestActiveCount = Number(data.active_count) || 0;
        renderRows(rows);
        overview.textContent = `当前页 ${rows.length} 条 · 共 ${UI.formatNum(data.total)} 条` +
          (latestActiveCount ? ` · 全部任务进行中 ${UI.formatNum(latestActiveCount)} 个` : '');
        message.textContent = activeStatuses.has(status.value) || rows.some(row => activeStatuses.has(row.status))
          ? '正在自动更新任务状态' : '';
        message.hidden = !message.textContent;
        message.className = 'analysis-task-message';
        const pagingSignature = [data.total, data.page, data.page_size, data.total_pages].join(':');
        if (pagingSignature !== lastPagingSignature) {
          lastPagingSignature = pagingSignature;
          UI.pagination(pager, data, next => { if (next !== page) { page = next; load(); } }, nextSize => {
            if (nextSize !== size) { size = nextSize; page = 1; load(); }
          });
        }
        loaded = true;
        syncPolling(rows);
      } catch (error) {
        if (error.name === 'AbortError' || version !== requestVersion || closed) return;
        message.textContent = '任务读取失败：' + (error.message || '未知错误');
        message.className = 'analysis-task-message error';
        message.hidden = false;
        if (!loaded) {
          list.replaceChildren();
          const retry = UI.el('button', '重试', 'analysis-task-retry');
          retry.type = 'button';
          retry.onclick = () => load();
          const empty = UI.el('div', '暂时无法读取任务列表', 'analysis-task-empty error');
          empty.append(retry);
          list.append(empty);
        }
      } finally {
        if (version === requestVersion) {
          busy = false;
          refresh.classList.remove('is-loading');
          controller = null;
        }
      }
    };

    status.addEventListener('change', () => { page = 1; lastPagingSignature = ''; load(); });
    refresh.addEventListener('click', () => load());
    UI.openDrawer(title, root, [{ label: '关闭', onclick: UI.closeDrawer }]);
    observer = new MutationObserver(() => {
      if (!root.isConnected) closeSession();
    });
    observer.observe(document.body, { childList: true });
    load();
  };

  document.addEventListener('click', event => {
    const trigger = event.target instanceof Element ? event.target.closest('#analysis-tasks') : null;
    if (!trigger) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    UI.openAnalysisTasks();
  }, true);
})();
