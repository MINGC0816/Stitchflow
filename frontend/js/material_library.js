/* 整合素材库 2.0：阶段与衣物检索 + 全面视觉理解（阶段/衣物/精华区间/原声）+ 配货↔整理配对。 */
(() => {
'use strict';
const $ = id => document.getElementById(id), E = UI.el;
const api = '/api/production/';
const media = p => p ? '/production-media/' + String(p).split('/').map(encodeURIComponent).join('/') : '';
const sec = ms => (ms / 1000).toFixed(1) + ' 秒';
const secShort = ms => (ms / 1000).toFixed(1) + 's';
const button = (label, fn, cls = '') => { const b = E('button', label, cls); b.type = 'button'; b.onclick = fn; return b; };
UI.setNav('/material-library', '整合素材库');

const state = { store: 'jingsilu', stage: '', date: '', garment: '', q: '', page: 1, size: 24, rows: [], selected: new Set(), facets: null, pairs: null, pollTimer: null };

function say(t, err) { const n = $('ml-status'); if (n) { n.textContent = t || ''; n.className = 'ml-status' + (err ? ' error' : ''); } }

async function facets() {
  const qs = state.store ? ('?' + UI.qs({ store_id: state.store })) : '';
  state.facets = await UI.request(api + 'materials/facets' + qs, { cache: 'no-store' });
  const storeSel = $('ml-store');
  if (storeSel && state.facets.stores?.length) {
    const keepStore = state.store || storeSel.value;
    storeSel.replaceChildren(...state.facets.stores.map(s => new Option(s.name, s.id)));
    storeSel.value = state.facets.stores.some(s => s.id === keepStore) ? keepStore : state.facets.stores[0].id;
    state.store = storeSel.value;
  }
  const stage = $('ml-stage'), date = $('ml-date'), garment = $('ml-garment');
  const keepS = stage.value, keepD = date.value, keepG = garment.value;
  stage.replaceChildren(new Option('全部阶段', ''),
    ...state.facets.stages.map(s => new Option(`${s.name}（${s.count}）`, s.key)));
  date.replaceChildren(new Option('全部日期', ''), ...state.facets.dates.map(d => new Option(d, d)));
  garment.replaceChildren(new Option('全部衣物', ''), ...state.facets.garments.map(g => new Option(g, g)));
  stage.value = [...stage.options].some(o => o.value === keepS) ? keepS : '';
  date.value = [...date.options].some(o => o.value === keepD) ? keepD : '';
  garment.value = [...garment.options].some(o => o.value === keepG) ? keepG : '';
  state.stage = stage.value; state.date = date.value; state.garment = garment.value;
}

function stageName(key) {
  return (state.facets?.stages.find(s => s.key === key)?.name) || ({ pick: '配货', fold: '桌面整理', pack: '打包发货', iron: '熨烫' }[key]) || key || '未分阶段';
}

async function load() {
  try {
    const q = UI.qs({ store_id: state.store, stage: state.stage, date: state.date, garment: state.garment, q: state.q,
                      page: state.page, page_size: state.size });
    const selectedStore = state.store;
    const data = await UI.request(api + 'materials?' + q, { cache: 'no-store' });
    if (selectedStore !== state.store) return;
    state.rows = data.items;
    const us = data.understanding_stats;
    $('ml-count').textContent = us
      ? `共 ${data.total} 条素材 · 已视觉理解 ${us.understood}/${us.total} 条${us.confirmed ? `（已确认 ${us.confirmed} 条）` : ''}`
      : `共 ${data.total} 条素材`;
    const root = $('ml-grid'); root.replaceChildren();
    if (!data.items.length) {
      root.append(E('div', '没有符合条件的素材。请检查阶段、日期或衣物筛选。', 'ml-empty'));
    }
    const validIds = new Set(data.items.map(it => it.id));
    for (const sid of [...state.selected]) if (!validIds.has(sid)) state.selected.delete(sid);
    for (const item of data.items) {
      const card = E('article', null, 'ml-card' + (state.selected.has(item.id) ? ' is-selected' : ''));
      const thumbWrap = E('div', null, 'ml-thumb-wrap');
      const chk = E('input');
      chk.type = 'checkbox'; chk.className = 'ml-card-check'; chk.checked = state.selected.has(item.id);
      chk.setAttribute('aria-label', '选择素材 ' + item.name);
      chk.onclick = e => {
        e.stopPropagation();
        if (chk.checked) state.selected.add(item.id);
        else state.selected.delete(item.id);
        card.classList.toggle('is-selected', chk.checked);
        updateSelectionUI();
      };
      const thumb = E('button', null, 'ml-thumb'); thumb.type = 'button'; thumb.title = item.name;
      const img = E('img'); img.loading = 'lazy'; img.alt = item.name;
      if (item.cover) img.src = media(item.cover);
      thumb.append(img, E('span', sec(item.duration_ms), 'ml-duration'));
      thumb.onclick = () => play(item);
      thumbWrap.append(chk, thumb);

      const body = E('div', null, 'ml-card-body');
      const title = E('h3');
      title.append(button(item.name, () => play(item), 'ml-name-button'));
      body.append(title);

      const tags = E('div', null, 'ml-tags');
      if (item.outfit) tags.append(E('span', item.outfit, 'ml-outfit'));
      const u = item.understanding;
      const effStage = item.tags.stage || u?.stage;
      if (effStage) tags.append(E('span', stageName(effStage), 'ml-stage'));
      if (u?.understood) {
        tags.append(E('span', u.confirmed ? '已确认精华' : '已视觉理解', u.confirmed ? 'ml-u-confirmed' : 'ml-u-done'));
      } else {
        tags.append(E('span', '待理解', 'ml-u-pending'));
      }
      if (item.tags.shoot_date) tags.append(E('span', item.tags.shoot_date, 'ml-date'));
      for (const g of item.tags.garments || []) {
        const label = typeof g === 'string' ? g : `${g.color || ''}${g.kind || ''}`;
        if (label) tags.append(E('span', label, 'ml-garment'));
      }
      body.append(tags);

      if (u?.best_window && typeof u.best_window.start_ms === 'number' && typeof u.best_window.end_ms === 'number') {
        const bw = u.best_window;
        const hlText = `精华 ${secShort(bw.start_ms)}–${secShort(bw.end_ms)}` + (u.has_speech ? ' · 含原声' : '');
        body.append(E('small', hlText, 'ml-hl-chip'));
      }
      const noteText = u?.visual_summary || item.tags.note;
      if (noteText) body.append(E('small', noteText, 'ml-note'));
      const hands = (item.tags.hands || []);
      if (hands.length) body.append(E('small', '手部：' + hands.join(' / '), 'ml-hands'));

      const actions = E('div', null, 'ml-card-actions');
      const previewBtn = button('预览 / 标注', e => { e.stopPropagation(); play(item); }, 'ml-action-btn');
      const delBtn = button('删除', e => { e.stopPropagation(); deleteMaterials([item]); }, 'ml-del-btn');
      delBtn.title = '从整合素材库删除该视频';
      actions.append(previewBtn, delBtn);
      body.append(actions);

      card.append(thumbWrap, body);
      root.append(card);
    }
    updateSelectionUI();
    UI.pagination($('ml-pagination'), data, p => { state.page = p; load(); },
                  n => { state.size = n; state.page = 1; load(); });
  } catch (e) { say(e.message, true); }
}

function updateSelectionUI() {
  const count = state.selected.size;
  const delBtn = $('ml-batch-delete');
  const selBtn = $('ml-select-all');
  if (delBtn) {
    delBtn.hidden = !count;
    delBtn.textContent = count ? `批量删除（${count}）` : '批量删除';
  }
  if (selBtn) {
    const allSel = state.rows.length > 0 && state.rows.every(r => state.selected.has(r.id));
    selBtn.textContent = allSel ? '取消全选' : '全选当前';
    selBtn.disabled = !state.rows.length;
  }
}

async function deleteMaterials(items, onDeleted) {
  const list = (items || []).filter(Boolean);
  if (!list.length) return;
  const prompt = list.length === 1
    ? `确定从整合素材库中删除「${list[0].name}」吗？\n删除后将不再参与后续整合模式，且会清除关联配对记录（不影响原始文件与剧情素材库）。`
    : `确定从整合素材库中批量删除已选的 ${list.length} 条视频素材吗？\n删除后将不再参与后续整合模式，且会清除关联配对记录（不影响原始文件与剧情素材库）。`;
  if (!confirm(prompt)) return;
  try {
    if (list.length === 1) {
      await UI.request(api + 'materials/' + encodeURIComponent(list[0].id), { method: 'DELETE' });
      state.selected.delete(list[0].id);
      UI.toast(`已删除「${list[0].name}」`);
    } else {
      const res = await UI.request(api + 'materials/delete', {
        method: 'POST',
        body: { asset_ids: list.map(x => x.id) },
      });
      for (const id of (res.deleted || [])) state.selected.delete(id);
      UI.toast(`已批量删除 ${res.count || 0} 条素材`);
    }
    if (onDeleted) onDeleted();
    try { await facets(); } catch {}
    await load();
    await loadPairs();
  } catch (e) {
    UI.toast(e.message, true);
    say(e.message, true);
  }
}

function deleteMaterial(item, onDeleted) {
  return deleteMaterials([item], onDeleted);
}

let openedPlayer = null;

async function play(item) {
  if (openedPlayer) {
    try { openedPlayer.pause(); openedPlayer.removeAttribute('src'); openedPlayer.load(); } catch {}
    openedPlayer = null;
  }
  const root = E('div', null, 'ml-player');
  const video = E('video'); video.controls = true; video.playsInline = true; video.preload = 'metadata';
  video.style.width = '100%';
  openedPlayer = video;
  if (item.path) root.append(video);
  else root.append(E('p', '这个素材暂时没有可播放的文件。', 'muted'));

  const detailHost = E('div', null, 'ml-detail-host');
  detailHost.append(E('p', '正在读取视觉理解与精华标注…', 'muted'));
  root.append(detailHost);

  const close = () => {
    try { video.pause(); video.removeAttribute('src'); video.load(); } catch {}
    openedPlayer = null;
    UI.closeDrawer();
  };

  let detailData = null;
  try {
    detailData = await UI.request(api + 'materials/detail?asset_id=' + encodeURIComponent(item.id), { cache: 'no-store' });
  } catch (e) {
    detailData = { asset: item, tags: item.tags || {}, understanding: item.understanding || null };
  }

  const u = detailData.understanding;
  const durMs = item.duration_ms || detailData.asset?.metadata?.duration_ms || 0;
  detailHost.replaceChildren();

  const headerInfo = E('div', null, 'ml-player-info');
  headerInfo.append(
    E('b', item.name),
    E('div', `${stageName(item.tags.stage || u?.stage)} · ${sec(durMs)} · ${item.tags.shoot_date || ''} · ${(u && (u.understood || u.status === 'done')) ? (u.confirmed ? '已人工确认' : u.source === 'vlm' ? 'VLM 深度视觉理解' : '视觉切片+原声融合') : '尚未视觉理解'}`, 'subtle')
  );
  detailHost.append(headerInfo);

  // Highlight moment quick-jump buttons
  if (u?.highlights?.length) {
    const hlBox = E('div', null, 'ml-hl-list');
    hlBox.append(E('div', '识别到的精华动作片段（点击直接定位播放）', 'ml-section-title'));
    for (const h of u.highlights) {
      const b = button(
        `▶ ${secShort(h.start_ms)}–${secShort(h.end_ms)} · ${h.label || '精华'} · ${h.description || ''}${h.has_speech ? '（含原声）' : ''}`,
        () => {
          video.currentTime = h.start_ms / 1000;
          video.play().catch(() => {});
        },
        'ml-hl-btn'
      );
      hlBox.append(b);
    }
    detailHost.append(hlBox);
  }

  // Speech transcript preview
  if (u?.speech?.has_speech && u.speech.transcript) {
    const spBox = E('div', null, 'note');
    spBox.style.margin = '10px 0';
    spBox.append(E('b', '现场原声识别：'), E('span', u.speech.transcript));
    detailHost.append(spBox);
  }

  // Editable form for stage, garment labels, and highlight window
  const form = E('div', null, 'ml-edit-form');
  const stageSel = UI.select('所属阶段', [['pick', '配货'], ['fold', '桌面整理'], ['pack', '打包发货'], ['iron', '熨烫']],
    (u?.stage || item.tags.stage || 'pick'));
  const bw = u?.best_window || { start_ms: 0, end_ms: Math.min(durMs || 5000, 5000) };
  const startInput = UI.field('精华起点（秒）', (Number(bw.start_ms || 0) / 1000).toFixed(1), 'number');
  startInput.input.step = '0.1'; startInput.input.min = '0';
  const endInput = UI.field('精华终点（秒）', (Number(bw.end_ms || durMs || 5000) / 1000).toFixed(1), 'number');
  endInput.input.step = '0.1'; endInput.input.min = '0.5';

  const pickRow = E('div', null, 'ml-pick-row');
  pickRow.append(
    button('取当前画面为起点', () => { startInput.input.value = (video.currentTime || 0).toFixed(1); }),
    button('取当前画面为终点', () => { endInput.input.value = (video.currentTime || 0).toFixed(1); }),
    button('试播精华区间', () => {
      const s = Math.max(0, Number(startInput.input.value) || 0);
      const e = Math.max(s + 0.5, Number(endInput.input.value) || s + 3);
      video.currentTime = s;
      video.play().catch(() => {});
      const stopAt = () => { if (video.currentTime >= e) { video.pause(); video.removeEventListener('timeupdate', stopAt); } };
      video.addEventListener('timeupdate', stopAt);
    })
  );

  const garmentStr = (u?.garments?.length ? u.garments : (item.tags.garments || []))
    .map(g => typeof g === 'string' ? g : (g.label || `${g.color || ''}${g.kind || ''}`)).filter(Boolean).join('，');
  const garmentField = UI.field('衣物款式标签（逗号分隔，用于自动同款配对）', garmentStr, 'text', '如：灰卫衣，米白开衫');
  const summaryField = UI.field('画面理解概述', u?.visual_summary || item.tags.note || '', 'text', '简述核心动作与服装特征');

  const row2 = E('div', null, 'grid-2');
  row2.append(startInput.wrap, endInput.wrap);
  form.append(stageSel.wrap, row2, pickRow, garmentField.wrap, summaryField.wrap);

  const prodLink = E('a', '在剧情素材库中查看原素材');
  prodLink.href = '/production-assets?asset_id=' + encodeURIComponent(item.id);
  prodLink.style.fontSize = '12px';
  form.append(prodLink);
  detailHost.append(form);

  let saving = false;
  const saveManual = async () => {
    if (saving) return;
    saving = true;
    try {
      const garments = garmentField.input.value.split(/[，,、/]/).map(x => x.trim()).filter(Boolean);
      await UI.request(api + 'materials/highlights', {
        method: 'POST',
        body: {
          asset_id: item.id,
          stage: stageSel.input.value,
          start_ms: Math.round((Number(startInput.input.value) || 0) * 1000),
          end_ms: Math.round((Number(endInput.input.value) || 0) * 1000),
          garments,
          visual_summary: summaryField.input.value.trim(),
        },
      });
      UI.toast('已保存并确认视觉精华标注');
      close();
      await Promise.all([facets(), load(), loadPairs()]);
    } catch (e) {
      UI.toast(e.message, true);
    } finally { saving = false; }
  };

  const rerunOne = async () => {
    if (saving) return;
    saving = true;
    try {
      await UI.request(api + 'materials/understand', {
        method: 'POST',
        body: { asset_ids: [item.id], only_missing: false, allow_vlm: true },
      });
      UI.toast('已提交该素材的视觉理解任务');
      close();
      pollUnderstanding();
    } catch (e) {
      UI.toast(e.message, true);
    } finally { saving = false; }
  };

  UI.openDrawer('素材视觉理解与精华标注', root, [
    { label: '删除素材', danger: true, onclick: () => deleteMaterial(item, close) },
    { label: '关闭', onclick: close },
    { label: '重新视觉理解', onclick: rerunOne },
    { label: '保存并确认精华', primary: true, onclick: saveManual },
  ]);
  video.src = media(item.path);
}

async function startUnderstand(onlyMissing = true) {
  const btn = $('ml-understand');
  if (btn) btn.disabled = true;
  say('正在启动整合素材库全面视觉理解（阶段 + 衣物 + 精华动作 + 原声语段）…');
  try {
    const res = await UI.request(api + 'materials/understand', {
      method: 'POST',
      body: { store_id: state.store, only_missing: onlyMissing, allow_vlm: true },
    });
    if (res.total === 0 && !res.running) {
      say(res.message || '当前店铺全部素材已完成视觉理解', false);
      if (btn) btn.disabled = false;
      return;
    }
    pollUnderstanding();
  } catch (e) {
    say(e.message, true);
    if (btn) btn.disabled = false;
  }
}

function pollUnderstanding() {
  if (state.pollTimer) clearInterval(state.pollTimer);
  const check = async () => {
    try {
      const st = await UI.request(api + 'materials/understand/status?store_id=' + encodeURIComponent(state.store), { cache: 'no-store' });
      const btn = $('ml-understand');
      if (st.running) {
        say(`视觉理解进行中：已完成 ${st.completed}/${st.total}${st.failed ? `（失败 ${st.failed}）` : ''}…`, false);
        if (btn) btn.disabled = true;
      } else {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
        if (btn) btn.disabled = false;
        if (st.total > 0) {
          say(`视觉理解完成：成功 ${st.completed}/${st.total} 条${st.failed ? `，失败 ${st.failed} 条` : ''}，已自动更新标签与款式配对。`, st.failed > 0 && st.completed === 0);
          await Promise.all([facets(), load(), loadPairs()]);
        }
      }
    } catch {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  };
  check();
  state.pollTimer = setInterval(check, 2000);
}

async function loadPairs() {
  try {
    state.pairs = await UI.request(api + 'materials/pairs?store_id=' + encodeURIComponent(state.store), { cache: 'no-store' });
    const root = $('ml-pairs');
    root.replaceChildren();
    if (!state.pairs.items.length) {
      root.append(E('div', '还没有配对记录。请先点击「一键视觉理解」或「重新配对」。', 'ml-empty'));
    }
    let lastDate = null;
    for (const row of state.pairs.items) {
      if (row.shoot_date !== lastDate) {
        lastDate = row.shoot_date;
        root.append(E('div', `拍摄日 ${row.shoot_date}`, 'ml-pair-date'));
      }
      const item = E('div', null, 'ml-pair' + (row.status === 'paired' ? '' : ' warn'));
      const idx = E('b', String(row.outfit_index), 'ml-pair-index');
      const materialLink = (name, id) => {
        if (!id) return E('span', name || '未选择', 'ml-pair-name');
        const link = E('a', name, 'ml-pair-name');
        link.href = '/production-assets?asset_id=' + encodeURIComponent(id);
        return link;
      };
      const pick = materialLink(row.pick_name, row.pick_asset_id);
      const fold = materialLink(row.fold_name, row.fold_asset_id);
      item.append(idx, pick, E('span', '→', 'ml-pair-arrow'), fold,
        UI.pill(row.status === 'paired' ? '已配对' : row.status === 'manual' ? '人工指定' : '待确认',
                row.status === 'paired' ? 'good' : row.status === 'manual' ? 'blue' : 'warn'));
      item.append(UI.action('换整理素材', () => pickFold(row)));
      root.append(item);
    }
    const lonely = state.pairs.lonely || [];
    if (lonely.length) {
      root.append(E('div', `未配对的素材 ${lonely.length} 条`, 'ml-pair-date'));
      for (const row of lonely) root.append(E('div', `${stageName(row.stage)} · ${row.name}`, 'ml-pair-lonely'));
    }
  } catch (e) { say(e.message, true); }
}

async function pickFold(row) {
  try {
    const data = await UI.request(api + 'materials?' + UI.qs({
      store_id: row.store_id, stage: 'fold', date: row.shoot_date, page_size: 100
    }), { cache: 'no-store' });
    const root = E('div', null, 'ml-pickfold');
    const feedback = E('p', '', 'ml-status');
    feedback.setAttribute('role', 'status');
    const save = button('保存配对', async () => {
      if (!selected || save.disabled) return;
      save.disabled = true;
      try {
        await UI.request(api + 'materials/pairs/bind', { method: 'POST',
          body: { pair_id: row.id, fold_asset_id: selected } });
        UI.closeDrawer();
        await loadPairs();
        say('已保存整理素材配对', false);
      } catch (e) {
        feedback.textContent = e.message;
      } finally { save.disabled = false; }
    }, 'primary');
    let selected = '';
    save.disabled = true;
    if (!data.items.length) {
      root.append(E('p', '该店铺当天暂无已标记为桌面整理的素材。', 'ml-empty'));
    }
    for (const item of data.items) {
      const line = E('label', null, 'ml-pickfold-row');
      const radio = E('input');
      radio.type = 'radio'; radio.name = 'ml-fold-candidate'; radio.value = item.id;
      radio.onchange = () => { selected = item.id; save.disabled = false; };
      const label = E('div');
      label.append(E('b', item.name), E('small', (item.tags.garments || [])
        .map(g => typeof g === 'string' ? g : ((g.color || '') + (g.kind || ''))).join(' / ')));
      line.append(radio, label);
      if (item.id === row.fold_asset_id) line.append(E('span', '当前配对', 'muted'));
      root.append(line);
    }
    root.append(feedback, save);
    UI.openDrawer('选择这条配货对应的整理素材', root, [{ label: '取消', onclick: UI.closeDrawer }]);
  } catch (e) { say(e.message, true); }
}

async function rebuild() {
  const btn = $('ml-rebuild'); btn.disabled = true; say('正在按衣物标签重新配对…');
  try {
    const r = await UI.request(api + 'materials/pairs/rebuild', { method: 'POST', body: { store_id: state.store } });
    await loadPairs();
    say(`已重配 ${r.days.length} 个拍摄日`, false);
  } catch (e) { say(e.message, true); }
  finally { btn.disabled = false; }
}

function bindUI() {
  for (const id of ['ml-stage', 'ml-date', 'ml-garment'])
    $(id).onchange = () => { state.stage = $('ml-stage').value; state.date = $('ml-date').value; state.garment = $('ml-garment').value; state.page = 1; load(); };
  $('ml-query').onclick = () => { state.q = $('ml-q').value.trim(); state.page = 1; load(); };
  $('ml-q').onkeydown = e => { if (e.key === 'Enter') $('ml-query').click(); };
  $('ml-reset').onclick = () => { $('ml-stage').value = ''; $('ml-date').value = ''; $('ml-garment').value = ''; $('ml-q').value = ''; state.stage = state.date = state.garment = state.q = ''; state.page = 1; load(); };
  $('ml-rebuild').onclick = rebuild;
  if ($('ml-understand')) $('ml-understand').onclick = () => startUnderstand(true);
  if ($('ml-select-all')) $('ml-select-all').onclick = () => {
    const allSel = state.rows.length > 0 && state.rows.every(r => state.selected.has(r.id));
    if (allSel) {
      for (const r of state.rows) state.selected.delete(r.id);
    } else {
      for (const r of state.rows) state.selected.add(r.id);
    }
    document.querySelectorAll('#ml-grid .ml-card').forEach((card, i) => {
      const item = state.rows[i];
      if (!item) return;
      const checked = state.selected.has(item.id);
      card.classList.toggle('is-selected', checked);
      const chk = card.querySelector('.ml-card-check');
      if (chk) chk.checked = checked;
    });
    updateSelectionUI();
  };
  if ($('ml-batch-delete')) $('ml-batch-delete').onclick = () => {
    const chosen = state.rows.filter(r => state.selected.has(r.id));
    deleteMaterials(chosen);
  };
  $('ml-store').onchange = async () => {
    state.store = $('ml-store').value;
    state.stage = ''; state.date = ''; state.garment = '';
    $('ml-stage').value = ''; $('ml-date').value = ''; $('ml-garment').value = '';
    state.page = 1;
    try { await facets(); } catch (e) { say(e.message, true); }
    load();
    loadPairs();
  };
  bindUploadUI();
}

const FIXED_OUTFITS = ['第一套', '第二套', '第三套', '第四套', '第五套'];
const UPLOAD_STAGES = [
  { key: 'pick', num: '01', name: '配货', folder: '01_配货' },
  { key: 'fold', num: '02', name: '桌面整理', folder: '02_桌面整理' },
  { key: 'pack', num: '03', name: '打包发货', folder: '03_打包发货' },
];
let mlUpMode = 'single', mlUpOutfit = '第一套', mlUpStage = null;
let mlMatrixOutfits = ['第一套', '第二套', ''];
let mlMatrixFiles = new Map();

function todayIsoDate() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}
function getKnownStores() {
  const base = [
    { id: 'gaoxin', name: '高新店' },
    { id: 'jingsilu', name: '经四路店' },
    { id: 'wanxiangcheng', name: '万象城店' },
  ];
  const map = new Map(base.map(s => [s.name, s]));
  for (const s of (state.facets?.stores || [])) {
    if (s?.name && !map.has(s.name)) map.set(s.name, s);
  }
  return [...map.values()];
}
function readMlUpStoreName() {
  const sel = $('ml-up-store-sel');
  return (sel.value === '__new__' ? $('ml-up-store-new').value : sel.value).trim();
}
function readMlUpDate() {
  const sel = $('ml-up-date-sel');
  return (sel.value === '__new__' ? $('ml-up-date-new').value : sel.value).trim();
}
function syncMlUpDateCombo(preferredDate, customDates) {
  const today = todayIsoDate();
  const existing = [...(customDates !== undefined ? customDates : (state.facets?.dates || []))].filter(Boolean);
  const opts = [];
  if (!existing.includes(today)) opts.push({ value: today, label: `${today}（今天）` });
  for (const d of existing) opts.push({ value: d, label: d === today ? `${d}（今天）` : d });
  const sel = $('ml-up-date-sel'), wrap = $('ml-up-date-new-wrap'), inp = $('ml-up-date-new');
  sel.replaceChildren(
    ...opts.map(o => new Option(o.label, o.value)),
    new Option('＋ 选择其他日期…', '__new__')
  );
  const target = preferredDate || today;
  if (opts.some(o => o.value === target)) {
    sel.value = target; wrap.hidden = true; inp.value = today;
  } else if (target) {
    sel.value = '__new__'; wrap.hidden = false; inp.value = target;
  } else {
    sel.value = opts[0]?.value || '__new__';
    wrap.hidden = sel.value !== '__new__';
    inp.value = today;
  }
  updateMlUpPreview();
}
function syncMlUpStoreCombo(preferredStoreName, preferredDate) {
  const stores = getKnownStores();
  const sel = $('ml-up-store-sel'), wrap = $('ml-up-store-new-wrap'), inp = $('ml-up-store-new');
  sel.replaceChildren(
    ...stores.map(s => new Option(s.name, s.name)),
    new Option('＋ 新建门店…', '__new__')
  );
  const target = preferredStoreName || stores.find(s => s.id === state.store)?.name || stores[0]?.name || '经四路店';
  if (stores.some(s => s.name === target)) {
    sel.value = target; wrap.hidden = true; inp.value = '';
  } else {
    sel.value = '__new__'; wrap.hidden = false; inp.value = target;
  }
  syncMlUpDateCombo(preferredDate);
}
function renderMlUpPills() {
  const outfitOpts = [...FIXED_OUTFITS.map(o => ({ value: o, label: o })), { value: '', label: '当日共用（不区分套装）' }];
  $('ml-up-outfit-pills').replaceChildren(...outfitOpts.map(o => {
    const b = button(o.label, () => { mlUpOutfit = o.value; renderMlUpPills(); updateMlUpPreview(); },
      'ml-pill-btn' + (mlUpOutfit === o.value ? ' active' : ''));
    return b;
  }));
  $('ml-up-stage-pills').replaceChildren(...UPLOAD_STAGES.map(s => {
    const b = button(`${s.num} ${s.name}`, () => { mlUpStage = s.key; renderMlUpPills(); updateMlUpPreview(); },
      'ml-pill-btn' + (mlUpStage === s.key ? ' active' : ''));
    return b;
  }));
}
function buildMlSingleDir() {
  const st = readMlUpStoreName();
  if (!st) return { error: '请选择或输入门店名称' };
  const dt = readMlUpDate();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(dt)) return { error: '请选择有效的拍摄日期（YYYY-MM-DD）' };
  if (mlUpOutfit && !FIXED_OUTFITS.includes(mlUpOutfit)) return { error: '请选择有效的所属套装' };
  const stDef = UPLOAD_STAGES.find(x => x.key === mlUpStage);
  if (!stDef) return { error: '请点选具体的「拍摄阶段」（01 配货 / 02 桌面整理 / 03 打包发货）' };
  const segs = [st, dt, ...(mlUpOutfit ? [mlUpOutfit] : []), stDef.folder];
  return { dir: segs.join('/') };
}
function updateMlUpPreview() {
  const box = $('ml-up-path-preview');
  if (!box) return;
  const res = buildMlSingleDir();
  if (res.error) {
    box.className = 'ml-path-box warn';
    box.textContent = '待补全项：' + res.error;
  } else {
    box.className = 'ml-path-box';
    box.textContent = '归档目录：' + res.dir.replaceAll('/', ' / ');
  }
}
function syncMlUpModeUI() {
  document.querySelectorAll('[data-mlmode]').forEach(b => b.classList.toggle('active', b.dataset.mlmode === mlUpMode));
  $('ml-up-structured').hidden = mlUpMode === 'folder';
  $('ml-up-folder-wrap').hidden = mlUpMode !== 'folder';
  $('ml-up-single-section').hidden = mlUpMode !== 'single';
  $('ml-up-matrix-section').hidden = mlUpMode !== 'matrix';
  if (mlUpMode === 'matrix') renderMlMatrixCards();
  updateMlUpPreview();
}
function mlMatrixKey(outfit, stageKey) { return `${outfit}::${stageKey}`; }
function updateMlMatrixSummary() {
  let total = 0, slots = 0;
  for (const arr of mlMatrixFiles.values()) { if (arr.length) { total += arr.length; slots++; } }
  $('ml-matrix-summary').textContent = `当前共选 ${total} 个视频` + (slots ? `（涵盖 ${slots} 个阶段格子）` : '');
  const nextOutfit = FIXED_OUTFITS.find(o => !mlMatrixOutfits.includes(o));
  $('ml-add-matrix-outfit').hidden = !nextOutfit;
  if (nextOutfit) $('ml-add-matrix-outfit').textContent = `＋ 增加${nextOutfit}`;
}
function renderMlMatrixCards() {
  const wrap = $('ml-matrix-cards');
  wrap.replaceChildren(...mlMatrixOutfits.map(outfit => {
    const card = E('div', null, 'ml-matrix-card');
    const head = E('div', null, 'ml-up-head');
    head.append(E('b', outfit ? `${outfit}（三阶段视频）` : '当日共用（不区分套装：如统一打包发货）'), E('div', null, 'spacer'));
    if (outfit && outfit !== '第一套') {
      const rm = button('移除该套', () => {
        for (const s of UPLOAD_STAGES) mlMatrixFiles.delete(mlMatrixKey(outfit, s.key));
        mlMatrixOutfits = mlMatrixOutfits.filter(x => x !== outfit);
        renderMlMatrixCards();
      });
      rm.style.fontSize = '11.5px'; rm.style.height = '26px';
      head.append(rm);
    }
    const grid = E('div', null, 'ml-matrix-slots');
    for (const s of UPLOAD_STAGES) {
      const key = mlMatrixKey(outfit, s.key);
      const picked = mlMatrixFiles.get(key) || [];
      const slot = E('div', null, 'ml-m-slot' + (picked.length ? ' has-files' : ''));
      const title = E('b', `${s.num} ${s.name}`);
      const cnt = E('div', picked.length ? `已选 ${picked.length} 条` : '未选视频', 'slot-cnt');
      if (picked.length) cnt.title = picked.map(f => f.name).join('\n');
      const inp = E('input');
      inp.type = 'file'; inp.multiple = true; inp.accept = '.mov,.mp4,.m4v,.mkv,.webm'; inp.hidden = true;
      inp.onchange = () => {
        const valid = [...inp.files].filter(f => /\.(mp4|mov|m4v|mkv|webm)$/i.test(f.name));
        if (valid.length) mlMatrixFiles.set(key, [...(mlMatrixFiles.get(key) || []), ...valid]);
        renderMlMatrixCards();
      };
      const btns = E('div', null, 'slot-btns');
      btns.append(button(picked.length ? '＋ 追加' : '选视频', () => inp.click()));
      if (picked.length) btns.append(button('清空', () => { mlMatrixFiles.delete(key); renderMlMatrixCards(); }));
      slot.ondragover = e => { e.preventDefault(); slot.classList.add('drag'); };
      slot.ondragleave = () => slot.classList.remove('drag');
      slot.ondrop = e => {
        e.preventDefault(); slot.classList.remove('drag');
        const valid = [...(e.dataTransfer?.files || [])].filter(f => /\.(mp4|mov|m4v|mkv|webm)$/i.test(f.name));
        if (valid.length) { mlMatrixFiles.set(key, [...(mlMatrixFiles.get(key) || []), ...valid]); renderMlMatrixCards(); }
      };
      slot.append(title, cnt, btns, inp);
      grid.append(slot);
    }
    card.append(head, grid);
    return card;
  }));
  updateMlMatrixSummary();
}

function setMlUpProgress(msg, isErr = false) {
  const el = $('ml-up-progress');
  if (!el) return;
  el.style.color = isErr ? '#B42318' : '#157347';
  el.textContent = msg;
}
function setMlUpBusy(busy) {
  for (const id of ['ml-do-upload-single', 'ml-do-upload-matrix', 'ml-do-upload-folder']) {
    if ($(id)) $(id).disabled = busy;
  }
}

async function finishMaterialUploadBatch(uploadedIds, lastStoreId, autoUnderstand, summaryMsg, hasError, opts = {}) {
  const storeIds = [...new Set((opts.storeIds || (lastStoreId ? [lastStoreId] : [])).filter(Boolean))];
  if (opts.rebuildPairs && storeIds.length) {
    for (const sid of storeIds) {
      try { await UI.request(api + 'materials/pairs/rebuild', { method: 'POST', body: { store_id: sid } }); } catch {}
    }
  }
  if (lastStoreId && lastStoreId !== state.store) {
    state.store = lastStoreId;
  }
  await facets();
  if ($('ml-store') && lastStoreId) $('ml-store').value = state.store;
  await load();
  await loadPairs();
  setMlUpProgress(summaryMsg, hasError);
  if (autoUnderstand && uploadedIds.length) {
    try {
      await UI.request(api + 'materials/understand', {
        method: 'POST',
        body: {
          asset_ids: [...new Set(uploadedIds)],
          store_id: storeIds.length === 1 ? storeIds[0] : '',
          only_missing: opts.onlyMissing !== undefined ? !!opts.onlyMissing : false,
          allow_vlm: true,
        },
      });
      pollUnderstanding();
    } catch {}
  }
}

async function doMlUploadSingle() {
  const check = buildMlSingleDir();
  if (check.error) { setMlUpProgress(check.error, true); return; }
  const files = [...$('ml-up-files').files].filter(f => /\.(mp4|mov|m4v|mkv|webm)$/i.test(f.name));
  if (!files.length) { setMlUpProgress('请先选择至少 1 个视频文件', true); return; }
  const savedStore = readMlUpStoreName(), savedDate = readMlUpDate();
  const autoU = $('ml-up-auto-u').checked;
  setMlUpBusy(true);
  const uploadedIds = [], errs = [];
  let done = 0, lastStoreId = '';
  try {
    for (let i = 0; i < files.length; i++) {
      const f = files[i];
      const rel = `${check.dir}/${f.name}`;
      setMlUpProgress(`正在上传 (${i + 1}/${files.length})：${f.name} …`);
      const res = await fetch(`${api}materials/upload?strict=1&path=${encodeURIComponent(rel)}`, { method: 'POST', body: f });
      const data = await res.json();
      if (res.ok) {
        done++;
        if (data.asset_id) uploadedIds.push(data.asset_id);
        if (data.store_id) lastStoreId = data.store_id;
      } else {
        errs.push(`${f.name}：${data.error || '上传失败'}`);
      }
    }
    $('ml-up-files').value = '';
    $('ml-up-files-hint').textContent = '';
    const msg = `成功导入 ${done} 条视频至「${check.dir.replaceAll('/', ' / ')}」` +
      (autoU && uploadedIds.length ? '，已启动自动视觉理解与配对。' : '。') +
      (errs.length ? ' 失败：' + errs.join('；') : '');
    await finishMaterialUploadBatch(uploadedIds, lastStoreId, autoU, msg, errs.length > 0 && done === 0);
    syncMlUpStoreCombo(savedStore, savedDate);
    renderMlUpPills();
    updateMlUpPreview();
  } catch (e) {
    setMlUpProgress(e.message, true);
  } finally {
    setMlUpBusy(false);
  }
}

async function doMlUploadMatrix() {
  const st = readMlUpStoreName(), dt = readMlUpDate();
  if (!st) { setMlUpProgress('请选择或输入门店名称', true); return; }
  if (!/^\d{4}-\d{2}-\d{2}$/.test(dt)) { setMlUpProgress('请选择有效的拍摄日期（YYYY-MM-DD）', true); return; }
  const tasks = [];
  for (const outfit of mlMatrixOutfits) {
    for (const s of UPLOAD_STAGES) {
      const arr = mlMatrixFiles.get(mlMatrixKey(outfit, s.key)) || [];
      for (const f of arr) {
        const segs = [st, dt, ...(outfit ? [outfit] : []), s.folder, f.name];
        tasks.push({ file: f, rel: segs.join('/'), label: `${outfit || '当日共用'}·${s.name}` });
      }
    }
  }
  if (!tasks.length) { setMlUpProgress('请在下方阶段格子中至少选入 1 个视频文件', true); return; }
  const autoU = $('ml-up-matrix-auto-u').checked;
  setMlUpBusy(true);
  const uploadedIds = [], errs = [];
  let done = 0, lastStoreId = '';
  try {
    for (let i = 0; i < tasks.length; i++) {
      const t = tasks[i];
      setMlUpProgress(`正在上传 (${i + 1}/${tasks.length}) [${t.label}] ${t.file.name} …`);
      const res = await fetch(`${api}materials/upload?strict=1&path=${encodeURIComponent(t.rel)}`, { method: 'POST', body: t.file });
      const data = await res.json();
      if (res.ok) {
        done++;
        if (data.asset_id) uploadedIds.push(data.asset_id);
        if (data.store_id) lastStoreId = data.store_id;
      } else {
        errs.push(`${t.label}/${t.file.name}：${data.error || '上传失败'}`);
      }
    }
    if (done > 0) { mlMatrixFiles.clear(); renderMlMatrixCards(); }
    const msg = `整单批量导入完成：成功 ${done}/${tasks.length} 条` +
      (autoU && uploadedIds.length ? '，已启动自动视觉理解与同款配对。' : '。') +
      (errs.length ? ' 失败：' + errs.join('；') : '');
    await finishMaterialUploadBatch(uploadedIds, lastStoreId, autoU, msg, errs.length > 0 && done === 0);
    syncMlUpStoreCombo(st, dt);
  } catch (e) {
    setMlUpProgress(e.message, true);
  } finally {
    setMlUpBusy(false);
  }
}

async function doMlUploadFolder() {
  const input = $('ml-up-folder');
  const raw = [...input.files].filter(f => /\.(mp4|mov|m4v|mkv|webm)$/i.test(f.name));
  const nonExample = raw.filter(f => {
    const rp = (f.webkitRelativePath || '').replace(/\\/g, '/');
    return !rp.split('/').some(p => /^示例|^example|^\./i.test(p.trim()));
  });
  if (!nonExample.length) { setMlUpProgress('未找到可导入的视频文件（示例空目录会自动忽略）', true); return; }
  // 同目录同大小重复副本（如 xxx(1).mov 与 xxx.mov）上传前直接去重，避免浪费带宽
  const sorted = [...nonExample].sort((a, b) => {
    const aCopy = /\(\d+\)\.[^.]+$/.test(a.name) ? 1 : 0;
    const bCopy = /\(\d+\)\.[^.]+$/.test(b.name) ? 1 : 0;
    return aCopy - bCopy || a.name.localeCompare(b.name);
  });
  const seenDirSize = new Set();
  const files = [];
  let localDupSkipped = 0;
  for (const f of sorted) {
    const rp = (f.webkitRelativePath || f.name).replace(/\\/g, '/');
    const dir = rp.includes('/') ? rp.slice(0, rp.lastIndexOf('/')) : '';
    const key = `${dir}::${f.size}`;
    if (seenDirSize.has(key)) { localDupSkipped++; continue; }
    seenDirSize.add(key);
    files.push(f);
  }
  const autoU = $('ml-up-folder-auto-u').checked;
  const knownStoreNames = getKnownStores().map(s => s.name);
  setMlUpBusy(true);
  const uploadedIds = [], errs = [], touchedStores = new Set();
  let done = 0, serverDup = 0, skipped = 0, pendingStage = 0, lastStoreId = '';
  try {
    for (let i = 0; i < files.length; i++) {
      const f = files[i];
      let rel = (f.webkitRelativePath || f.name).replace(/\\/g, '/');
      const parts = rel.split('/').filter(Boolean);
      const si = parts.findIndex(p => knownStoreNames.includes(p));
      if (si >= 0) rel = parts.slice(si).join('/');
      setMlUpProgress(`正在导入 (${i + 1}/${files.length})：${rel} …`);
      const res = await fetch(`${api}materials/upload?skip_rebuild=1&store_id=${encodeURIComponent(state.store)}&path=${encodeURIComponent(rel)}`, {
        method: 'POST', body: f,
      });
      const txt = await res.text();
      let data = {};
      try { data = JSON.parse(txt); } catch {}
      if (res.ok) {
        if (data.skipped) skipped++;
        else {
          done++;
          if (data.duplicate) serverDup++;
          if (data.stage_pending) pendingStage++;
          if (data.asset_id) uploadedIds.push(data.asset_id);
          if (data.store_id) { lastStoreId = data.store_id; touchedStores.add(data.store_id); }
        }
      } else {
        errs.push(`${f.name}：${data.error || ('导入失败 HTTP ' + res.status)}`);
      }
    }
    input.value = '';
    const notes = [];
    if (serverDup) notes.push(`复用已有素材更新目录 ${serverDup} 条`);
    if (localDupSkipped) notes.push(`本地跳过重复副本 ${localDupSkipped} 条`);
    if (skipped) notes.push(`跳过示例目录 ${skipped} 条`);
    if (pendingStage) notes.push(`待 AI 识别阶段 ${pendingStage} 条`);
    const msg = `文件夹导入完成：成功 ${done} 条` +
      (notes.length ? `（${notes.join('，')}）` : '') +
      (autoU && uploadedIds.length ? '，已启动缺失素材视觉理解与同款配对。' : '。') +
      (errs.length ? ' 失败：' + errs.slice(0, 5).join('；') + (errs.length > 5 ? ` 等 ${errs.length} 条` : '') : '');
    await finishMaterialUploadBatch(uploadedIds, lastStoreId, autoU, msg, errs.length > 0 && done === 0, {
      onlyMissing: true,
      rebuildPairs: true,
      storeIds: [...touchedStores],
    });
  } catch (e) {
    setMlUpProgress(e.message, true);
  } finally {
    setMlUpBusy(false);
  }
}

function bindUploadUI() {
  const dlg = $('ml-upload-dlg');
  if (!dlg || !$('ml-add')) return;
  $('ml-up-close').onclick = () => dlg.close();
  document.querySelectorAll('[data-mlmode]').forEach(b => b.onclick = () => {
    mlUpMode = b.dataset.mlmode;
    setMlUpProgress('');
    syncMlUpModeUI();
  });
  $('ml-up-store-sel').onchange = async () => {
    const isNew = $('ml-up-store-sel').value === '__new__';
    $('ml-up-store-new-wrap').hidden = !isNew;
    if (isNew) {
      $('ml-up-store-new').focus();
      syncMlUpDateCombo(todayIsoDate(), []);
      return;
    }
    const stObj = getKnownStores().find(s => s.name === $('ml-up-store-sel').value);
    let storeDates = [];
    if (stObj?.id) {
      try {
        const f = await UI.request(api + 'materials/facets?' + UI.qs({ store_id: stObj.id }), { cache: 'no-store' });
        storeDates = f.dates || [];
      } catch {}
    }
    syncMlUpDateCombo(todayIsoDate(), storeDates);
  };
  $('ml-up-store-new').oninput = updateMlUpPreview;
  $('ml-up-date-sel').onchange = () => {
    const isNew = $('ml-up-date-sel').value === '__new__';
    $('ml-up-date-new-wrap').hidden = !isNew;
    if (isNew) $('ml-up-date-new').focus();
    updateMlUpPreview();
  };
  $('ml-up-date-new').oninput = updateMlUpPreview;
  $('ml-up-files').onchange = () => {
    const valid = [...$('ml-up-files').files].filter(f => /\.(mp4|mov|m4v|mkv|webm)$/i.test(f.name));
    $('ml-up-files-hint').textContent = valid.length ? `已选择 ${valid.length} 个文件：${valid.map(f => f.name).join('、')}` : '';
  };
  $('ml-up-drop').ondragover = e => { e.preventDefault(); $('ml-up-drop').classList.add('drag'); };
  $('ml-up-drop').ondragleave = () => $('ml-up-drop').classList.remove('drag');
  $('ml-up-drop').ondrop = e => {
    e.preventDefault(); $('ml-up-drop').classList.remove('drag');
    if (e.dataTransfer?.files?.length) { $('ml-up-files').files = e.dataTransfer.files; $('ml-up-files').onchange(); }
  };
  $('ml-add-matrix-outfit').onclick = () => {
    const nextOutfit = FIXED_OUTFITS.find(o => !mlMatrixOutfits.includes(o));
    if (!nextOutfit) return;
    const sharedIdx = mlMatrixOutfits.indexOf('');
    if (sharedIdx >= 0) mlMatrixOutfits.splice(sharedIdx, 0, nextOutfit);
    else mlMatrixOutfits.push(nextOutfit);
    renderMlMatrixCards();
  };
  $('ml-clear-matrix').onclick = () => { mlMatrixFiles.clear(); renderMlMatrixCards(); };
  $('ml-do-upload-single').onclick = doMlUploadSingle;
  $('ml-do-upload-matrix').onclick = doMlUploadMatrix;
  $('ml-do-upload-folder').onclick = doMlUploadFolder;

  $('ml-add').onclick = () => {
    const curStoreName = getKnownStores().find(s => s.id === state.store)?.name || '经四路店';
    mlUpStage = UPLOAD_STAGES.some(s => s.key === state.stage) ? state.stage : null;
    if (!FIXED_OUTFITS.includes(mlUpOutfit)) mlUpOutfit = '第一套';
    syncMlUpStoreCombo(curStoreName, state.date || todayIsoDate());
    renderMlUpPills();
    syncMlUpModeUI();
    $('ml-up-files').value = '';
    $('ml-up-files-hint').textContent = '';
    setMlUpProgress('');
    dlg.showModal();
  };
}

(async () => {
  bindUI();
  try { await facets(); } catch (e) { say(e.message, true); }
  await load();
  await loadPairs();
  // Check if a background batch is already running
  try {
    const st = await UI.request(api + 'materials/understand/status?store_id=' + encodeURIComponent(state.store), { cache: 'no-store' });
    if (st.running) pollUnderstanding();
  } catch {}
})();
})();
