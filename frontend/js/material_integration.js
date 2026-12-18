/* 整合模式：第一视角素材按配货 → 整理叠衣 → 打包重排，保留原声。 */
(() => {
'use strict';
const $ = id => document.getElementById(id), E = UI.el, api = '/api/material-integration';
UI.setNav('/material-integration', '整合模式');
const captionTrack = $('mi-player').addTextTrack('captions', '原声字幕', 'zh');
captionTrack.mode = 'hidden';
let captionsVisible = true;
const DEFAULT_SUB_STYLE = { font: 'yahei', size: 72, color: '#FFFFFF' };
const FONT_FAMILIES = {
  yahei: '"PingFang SC","Noto Sans SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif',
  heiti: '"Noto Sans SC","Noto Sans CJK SC",SimHei,"Microsoft YaHei",sans-serif',
  songti: '"Noto Serif SC","Noto Serif CJK SC",SimSun,serif',
  kaiti: 'KaiTi,STKaiti,"Noto Serif CJK SC",serif',
  fangsong: 'FangSong,STFangsong,"Noto Serif CJK SC",serif',
  system: '"PingFang SC","Noto Sans SC",system-ui,sans-serif',
};
const displayCaptionText = text => String(text || '').replace(/\p{P}+/gu, '').trim();
const coverApiBase = api + '/plans';
const media = path => path ? '/production-media/' + String(path).split('/').map(encodeURIComponent).join('/') : '';
const mmss = ms => { const n = Math.max(0, Math.round(ms / 1000)); return String(Math.floor(n / 60)).padStart(2, '0') + ':' + String(n % 60).padStart(2, '0'); };
const sec = ms => (ms / 1000).toFixed(1) + ' 秒';
const button = (label, fn, cls = '') => { const b = E('button', label, cls); b.type = 'button'; b.onclick = fn; return b; };
const state = { plan: null, options: null, page: 1, poll: null, previewPoll: null, active: -1 };

function say(text, kind = '') { const n = $('mi-status'); n.textContent = text || ''; n.className = 'mi-status' + (kind ? ' ' + kind : ''); }

function pageNav(root, data, go) {
  root.replaceChildren(button('上一页', () => go(data.page - 1)), E('span', `共 ${data.total} 条 · 第 ${data.page} / ${data.total_pages} 页`, 'muted'), button('下一页', () => go(data.page + 1)));
  root.firstChild.disabled = data.page <= 1; root.lastChild.disabled = data.page >= data.total_pages;
}

/* ---------- 列表 ---------- */
async function list() {
  try {
    const d = await UI.request(api + '?' + UI.qs({ page: state.page }), { cache: 'no-store' });
    $('mi-count').textContent = `共 ${d.total} 条整合方案`;
    const rows = $('mi-rows'); rows.replaceChildren();
    if (!d.items.length) {
      const tr = E('tr'), td = E('td', '还没有整合方案。点击「生成整合方案」，按经四路店第一视角素材排出配货、整理、打包三段，并让前后衣服对上。', 'empty');
      td.colSpan = 7; tr.append(td); rows.append(tr);
    }
    for (const item of d.items) {
      const tr = E('tr');
      UI.td(tr, (() => { const box = E('div', null, 'entity');
        const thumb = E('img', null, 'mi-list-cover');
        thumb.alt = '封面';
        thumb.loading = 'lazy';
        thumb.dataset.coverPid = item.id;
        thumb.dataset.coverApi = coverApiBase;
        thumb.src = `${coverApiBase}/${encodeURIComponent(item.id)}/cover?thumb=1`;
        thumb.title = '点击自定义封面';
        thumb.onclick = e => { e.stopPropagation(); openCoverModal(item.id); };
        const body = E('div');
        body.append(E('div', `${item.store_name}${item.edited ? ' · 剪辑版' : ''} · ${item.shot_count} 段镜头`, 'entity-title'),
          E('div', `${sec(item.duration_ms)} · ${item.aspect_ratio} · ${UI.formatDate(item.created_at)}`, 'entity-sub'));
        box.append(thumb, body); return box; })());
      const stageCell = E('div', null, 'actions');
      for (const s of item.stages) stageCell.append(UI.pill(`${s.name} ${s.count || '—'}`, s.count ? 'blue' : 'warn'));
      UI.td(tr, stageCell);
      UI.td(tr, item.outfit_count ? `${item.matched_fold_count}/${item.outfit_count} 套对上` : '—');
      UI.td(tr, sec(item.duration_ms));
      UI.td(tr, UI.formatDate(item.created_at));
      UI.td(tr, UI.pill(item.output ? '已生成成片' : '未渲染', item.output ? 'good' : ''));
      const actions = E('div', null, 'actions');
      actions.append(UI.action('打开方案', () => openPlan(item.id)));
      actions.append(UI.action('封面', () => openCoverModal(item.id)));
      if (item.output) { const a = E('a', '下载成片'); a.href = api + '/plans/' + item.id + '/download'; a.setAttribute('download', ''); actions.append(a); }
      actions.append(UI.action('删除', () => removePlan(item), true));
      UI.td(tr, actions);
      rows.append(tr);
    }
    if (!d.items.length && state.page > 1 && d.total > 0) { state.page = d.total_pages; return list(); }
    pageNav($('mi-pages'), d, n => { state.page = n; list(); });
  } catch (e) { say(e.message, 'error'); }
}

async function removePlan(item) {
  const title = `${item.store_name}${item.edited ? ' · 剪辑版' : ''} · ${item.shot_count} 段镜头`;
  if (!confirm(`确定删除「${title}」整合方案吗？\n删除后将一并清除该方案的预览和已导出成片，不会影响原始素材。`)) return;
  try {
    await UI.request(api + '/plans/' + item.id + '/delete', { method: 'POST', body: {} });
    if (state.plan && state.plan.id === item.id) closePlan(true);
    say('已删除整合方案');
    await list();
  } catch (e) { say(e.message, 'error'); }
}

/* ---------- 设置 ---------- */
function drawStageChoices() {
  const root = $('mi-stages'); if (!root) return;
  root.replaceChildren();
  for (const stage of state.options.stages) {
    const label = E('div', null, 'mi-stage-choice fixed');
    label.append(E('span', '固定', 'mi-fixed-mark'));
    const body = E('div'); body.append(E('b', stage.name), E('small', stage.hint || ''));
    label.append(body); root.append(label);
  }
}

function insufficient(message) {
  UI.openDrawer('所选日期素材不足', E('p', message), [{ label: '确定', onclick: UI.closeDrawer }]);
}

async function intakeDates(storeId) {
  const counts = new Map();
  let page = 1, data;
  do {
    data = await UI.request('/api/production/materials?' +
      UI.qs({store_id: storeId, page, page_size: 100}), {cache:'no-store'});
    for (const item of data.items) {
      const day = item.tags.shoot_date, stage = item.tags.stage;
      if (item.category !== '第一视角' || !day || !['pick','fold','pack'].includes(stage)) continue;
      if (!counts.has(day)) counts.set(day, {pick:0,fold:0,pack:0});
      counts.get(day)[stage]++;
    }
    page++;
  } while (page <= data.total_pages);
  return counts;
}

async function openSetup() {
  if (!leaveEditor()) return;
  {
    try { state.options = await UI.request(api + '/options', { cache: 'no-store' }); }
    catch (e) { say(e.message, 'error'); return; }
  }
  $('mi-setup').hidden = false; $('mi-plan').hidden = true; state.plan = null;
  if ($('mi-list-card')) $('mi-list-card').hidden = false;
  if (new URLSearchParams(location.search).has('id')) history.replaceState(null, '', location.pathname);
  const store = $('mi-store'), old = store.value;
  store.replaceChildren(...state.options.stores.map(s => new Option(`${s.name}（${s.assets} 条素材）`, s.id)));
  store.value = old || (state.options.stores.find(s => s.id === 'jingsilu') ? 'jingsilu' : state.options.stores[0].id);
  drawStageChoices();
  const tplSel = $('mi-style-template');
  if (tplSel && state.options?.style_templates?.items) {
    const prev = tplSel.value;
    tplSel.replaceChildren(
      ...state.options.style_templates.items.map(t =>
        new Option(`${t.account_name}（${t.sample_video_count} 条参考 / 中位 ${(t.rhythm?.median_shot_ms/1000||2.8).toFixed(1)}s）`, t.template_id)
      )
    );
    if (prev && [...tplSel.options].some(o => o.value === prev)) tplSel.value = prev;
  }
  const days = $('mi-date');
  let epoch = 0;
  function updateNote() {
    const note = $('mi-setup-note'); if (!note) return;
    const selected = state.setupDates?.get(days.value);
    const labels = c => '配货 ' + c.pick + ' · 整理 ' + c.fold + ' · 打包 ' + c.pack;
    if (!selected) {
      if ($('mi-setup-note')) $('mi-setup-note').textContent = '该店铺暂无可选拍摄日期';
      return;
    }
    const ready = selected.usable.pick > 0 && selected.usable.fold > 0 && selected.usable.pack > 0;
    const draftOnly = !ready && selected.usable.pick > 0 && selected.usable.fold > 0;
    if ($('mi-setup-note')) $('mi-setup-note').textContent = '整合素材库 ' + labels(selected.usable) +
      (ready ? '（三段齐全，可直接生成成片）' : draftOnly ? '（缺少打包，可勾选「仅配货和整理核对预览」）' : '（素材不全）');
  }
  async function updateDays() {
    const request = ++epoch;
    const previous = days.value;
    days.replaceChildren();
    state.setupDates = new Map();
    if ($('mi-setup-note')) $('mi-setup-note').textContent = '正在读取拍摄日期…';
    const selected = state.options.stores.find(s => s.id === store.value);
    try {
      const intake = await intakeDates(selected.id);
      if (request !== epoch) return;
      const empty = () => ({pick:0,fold:0,pack:0});
      const archived = new Map(selected.dates.map(row => [row.date,row.counts || empty()]));
      const dates = [...new Set([...intake.keys(),...archived.keys()])].sort().reverse();
      state.setupDates = new Map(dates.map(day => {
        const inc = intake.get(day) || empty();
        const chk = archived.get(day) || empty();
        const usable = {
          pick: Math.max(inc.pick || 0, chk.pick || 0),
          fold: Math.max(inc.fold || 0, chk.fold || 0),
          pack: Math.max(inc.pack || 0, chk.pack || 0),
        };
        return [day, { intake: inc, checked: chk, usable }];
      }));
      days.replaceChildren(...dates.map(d => {
        const u = state.setupDates.get(d).usable;
        const tag = (u.pick && u.fold && u.pack) ? '可成片' : (u.pick && u.fold) ? '缺打包' : '待补齐';
        return new Option(`${d}（配${u.pick}/整${u.fold}/包${u.pack} · ${tag}）`, d);
      }));
      if (dates.includes(previous)) {
        days.value = previous;
      } else {
        const bestDay = dates.find(d => {
          const u = state.setupDates.get(d).usable;
          return u.pick > 0 && u.fold > 0 && u.pack > 0;
        });
        if (bestDay) days.value = bestDay;
      }
      updateNote();
    } catch (e) {
      if (request === epoch) if ($('mi-setup-note')) $('mi-setup-note').textContent = '拍摄日期加载失败：' + e.message;
    }
  }
  store.onchange = updateDays;
  days.onchange = updateNote;
  updateDays();
  $('mi-setup').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

async function createPlan() {
  if (!$('mi-date').value) { say('请选择拍摄日期', 'error'); return; }
  const selected = state.setupDates?.get($('mi-date').value);
  const required = $('mi-verification-draft').checked ? ['pick','fold'] : ['pick','fold','pack'];
  const names = {pick:'配货',fold:'整理叠衣',pack:'打包发货'};
  if (selected) {
    const usable = selected.usable || selected.intake;
    const missing = required.filter(stage => !usable[stage]);
    if (missing.length) {
      const tip = (missing.length === 1 && missing[0] === 'pack' && usable.pick > 0 && usable.fold > 0)
        ? '。可切换至标有「可成片」的日期，或勾选下方「生成同款核对预览（仅配货和整理）」。'
        : '。请先在整合素材库补齐该日期的第一视角素材，或切换其他拍摄日期。';
      insufficient('所选日期缺少：' + missing.map(s => names[s]).join('、') + tip);
      return;
    }
  }
  const payload = {
    store_id: $('mi-store').value,
    date: $('mi-date').value,
    target_ms: Number($('mi-target').value),
    max_shot_ms: Number($('mi-shot').value),
    aspect_ratio: $('mi-aspect').value,
    layout_mode: $('mi-layout') ? $('mi-layout').value : 'three_stage',
    style_template_id: $('mi-style-template') ? $('mi-style-template').value : '',
    use_highlights: $('mi-use-highlights') ? $('mi-use-highlights').checked : true,
    bgm_enabled: $('mi-bgm-enabled') ? $('mi-bgm-enabled').checked : true,
    verification_draft: $('mi-verification-draft').checked,
  };
  const btn = $('mi-create'); btn.disabled = true; say('正在按画面内容归类并配对衣服…');
  try {
    const plan = await UI.request(api, { method: 'POST', body: payload });
    state.plan = plan; $('mi-setup').hidden = true;
    drawPlan(); say(`已排出 ${plan.shots.length} 段镜头 · ${sec(plan.duration_ms)} · ${plan.outfit_count} 套造型（${plan.matched_fold_count} 段整理对上）`, 'good');
  } catch (e) {
    if (/暂无|没有已核对|三个阶段/.test(e.message)) insufficient(e.message);
    else say(e.message, 'error');
  }
  finally { btn.disabled = false; }
}

/* ---------- 方案 ---------- */
function closePlan(fromPopState = false) {
  if (!leaveEditor()) return false;
  clearTimeout(state.poll); state.poll = null;
  clearTimeout(state.previewPoll); state.previewPoll = null;
  const player = $('mi-player');
  if (player) player.pause();
  state.plan = null;
  $('mi-plan').hidden = true;
  $('mi-setup').hidden = true;
  if ($('mi-list-card')) $('mi-list-card').hidden = false;
  if (!fromPopState && new URLSearchParams(location.search).has('id')) {
    history.replaceState(null, '', location.pathname);
  }
  say('');
  list();
  window.scrollTo({ top: 0, behavior: 'smooth' });
  return true;
}

function drawPlan() {
  const plan = state.plan; if (!plan) return;
  $('mi-plan').hidden = false;
  if ($('mi-list-card')) $('mi-list-card').hidden = true;
  if (new URLSearchParams(location.search).get('id') !== plan.id) {
    history.pushState({ planId: plan.id }, '', location.pathname + '?id=' + encodeURIComponent(plan.id));
  }
  $('mi-plan-title').textContent = `整合方案 · ${plan.store_name}`;
  $('mi-plan-meta').textContent = `${plan.aspect_ratio} · ${plan.shots.length} 段镜头 · ${sec(plan.duration_ms)} · ${plan.outfit_count} 套造型`;
  if (plan.editing_style?.verified_pick_shots || plan.editing_style?.snapped_shots) {
    const style = plan.editing_style;
    $('mi-plan-meta').append(document.createTextNode(' · 剪辑参考 ' + style.name +
      (plan.edited_from ? '（生成时）' : '')));
  }
  document.querySelector('.mi-player-shell').classList.toggle('wide', plan.aspect_ratio === '16:9');

  const bar = $('mi-stage-bar'); bar.replaceChildren();
  plan.stages.forEach((stage, i) => {
    if (i) bar.append(E('span', '→', 'mi-stage-arrow'));
    const chip = E('div', null, 'mi-stage-chip' + (stage.items.length ? '' : ' empty'));
    chip.append(E('strong', `${i + 1}. ${stage.name}`),
      E('span', stage.items.length ? `${stage.items.length} 段 · ${sec(stage.items.reduce((n, x) => n + x.shot_ms, 0))}` : (stage.note || '没有识别到该阶段的画面')));
    bar.append(chip);
  });

  // 造型对照：第 N 套在配货段挑的是什么衣服，整理段就叠这套。
  const outfits = plan.outfits || [];
  let outfitBar = $('mi-outfits');
  if (!outfitBar) { outfitBar = E('div', null, 'mi-outfits'); outfitBar.id = 'mi-outfits'; $('mi-stage-bar').after(outfitBar); }
  outfitBar.replaceChildren();
  for (const o of outfits) {
    const chip = E('span', null, 'mi-outfit');
    chip.append(E('b', String(o.index)), document.createTextNode(o.garments.join(' · ')));
    outfitBar.append(chip);
  }
  outfitBar.hidden = !outfits.length;

  originalCues = [];
  timelinePosition = 0;
  syncCoverAndSubtitleUI(plan);
  drawTracks();
  state.active = -1; setupPlayer(); select(0, false);
  $('mi-speed').value = plan.speed === null ? '' : String(plan.speed || 1);
  $('mi-jianying').onclick = () => {
    if (!state.plan || state.plan.can_edit === false) return;
    if (window.JianyingBridge) {
      window.JianyingBridge.open({
        baseUrl: api + '/plans/' + encodeURIComponent(state.plan.id),
        title: '整合模式',
        description: '导出为剪映多轨草稿：每个配货/整理/打包镜头均为独立可剪辑视频片段（保留现场原声与倍速），原声字幕为独立可改文本轨，同素材自动去重，不影响现有成片。',
      });
    } else {
      window.open(api + '/plans/' + state.plan.id + '/jianying', '_blank');
    }
  };
  loadCaptions(plan.id);
  const readOnly = plan.can_edit === false;
  $('mi-edit').disabled = readOnly;
  $('mi-save-speed').disabled = readOnly;
  $('mi-speed').disabled = readOnly;
  $('mi-jianying').hidden = readOnly;
  $('mi-pov-note').hidden = !readOnly;
  $('mi-pov-note').textContent = plan.verification_draft
    ? '同款核对预览：仅包含已核对的配货和整理镜头，缺少同款打包画面。'
    : '此历史方案尚未通过同批次同款核验，仅可查看。';
  if (plan.verification_draft) $('mi-plan-title').textContent = '同款核对预览 · ' + plan.store_name;
  $('mi-export').disabled = readOnly;
  $('mi-export-state').textContent = '';
  $('mi-download').hidden = !plan.output?.exists;
  if (plan.output?.exists) $('mi-download').href = plan.output.url;
  clearTimeout(state.poll);
  if (!readOnly) pollExports();
}

/* ---------- 整片预览（单源播放，不再逐段换源） ---------- */
function setupPlayer() {
  const plan = state.plan, player = $('mi-player');
  const wait = $('mi-player-wait');
  clearTimeout(state.previewPoll);
  if (plan.preview?.ready) {
    wait.hidden = true;
    if (!player.src.endsWith(plan.preview.url)) {
      player.src = plan.preview.url;
      player.load();
    }
    return;
  }
  player.removeAttribute('src'); player.load();
  wait.hidden = false; wait.textContent = '预览正在生成，稍后自动开始播放…';
  state.previewPoll = setTimeout(async () => {
    if (state.plan?.id !== plan.id) return;
    try {
      const updated = await UI.request(api + '/plans/' + plan.id, { cache: 'no-store' });
      if (state.plan?.id !== plan.id) return;
      state.plan = updated;
      if (state.plan.preview?.ready) { setupPlayer(); select(0, false); }
      else setupPlayer();
    } catch (e) { $('mi-play-state').textContent = e.message; }
  }, 2500);
}

let captionRequest = 0;
async function loadCaptions(id) {
  const request = ++captionRequest;
  captionStatus = '正在加载原声字幕…';
  drawTracks();
  for (const cue of Array.from(captionTrack.cues || [])) captionTrack.removeCue(cue);
  const status = $('mi-caption-state');
  status.textContent = '正在加载原声字幕…';
  try {
    const result = await UI.request(api + '/plans/' + id + '/captions', { cache: 'no-store' });
    if (request !== captionRequest || state.plan?.id !== id) return;
    originalCues = result.cues;
    captionStatus = result.failures ? '部分素材转写失败' : '没有可用的原声字幕';
    drawTracks();
    status.textContent = result.failures ? '部分素材转写失败，可重新加载字幕' :
      (result.cues.length ? '' : '这段素材没有可用的原声字幕');
  } catch (e) {
    if (request === captionRequest && state.plan?.id === id) {
      captionStatus = status.textContent = '字幕加载失败：' + e.message;
      drawTracks();
    }
  }
}

async function saveSpeed() {
  const plan = state.plan;
  const speed = Number($('mi-speed').value);
  if (!plan || !speed || speed === plan.speed || (speed === 1 && plan.speed === undefined)) return;
  const control = $('mi-save-speed');
  control.disabled = true;
  try {
    const updated = await UI.request(api + '/plans/' + plan.id + '/speed',
      { method: 'POST', body: { speed } });
    if (state.plan?.id === plan.id) { state.plan = updated; drawPlan(); }
    list();
  } catch (e) { say(e.message, 'error'); }
  finally { control.disabled = false; }
}

function seekTo(ms) {
  const player = $('mi-player');
  if (!player.src || !player.duration) return;
  player.currentTime = Math.min(Math.max(0, ms / 1000), Math.max(0, player.duration - 0.05));
}

function select(i, seek = true) {
  const shot = state.plan?.shots[i];
  if (!shot) return;
  state.active = i;
  if (seek) seekTo(shot.start_ms);
  $('mi-monitor-title').textContent = '成片 · 镜头 ' + (i + 1) + ' / ' + state.plan.shots.length;
  $('mi-now').replaceChildren(
    E('b', shot.stage_name + ' · ' + sec(shot.duration_ms)),
    E('div', shot.asset_name || shot.text || ''));
  updateTrackPosition(seek ? shot.start_ms : $('mi-player').currentTime * 1000, seek);
}

function watchTime() {
  const player = $('mi-player');
  player.ontimeupdate = () => {
    if (editor || !state.plan) return;
    const ms = player.currentTime * 1000;
    const index = state.plan.shots.findIndex(shot => ms >= shot.start_ms && ms < shot.end_ms);
    if (index >= 0 && index !== state.active) select(index, false);
    updateTrackPosition(ms);
  };
  player.onended = () => { $('mi-play-state').textContent = '整个方案已播放完毕'; };
}

/* ---------- 导出 ---------- */
async function exportPlan() {
  if (!state.plan) return;
  $('mi-export').disabled = true;
  try {
    const job = await UI.request(api + '/plans/' + state.plan.id + '/exports', { method: 'POST', body: {} });
    $('mi-export-state').textContent = job.stage || '等待渲染';
    pollExports(job.id);
  } catch (e) { say(e.message, 'error'); $('mi-export').disabled = false; }
}

function pollExports() {
  clearTimeout(state.poll);
  if (!state.plan) return;
  const tick = async () => {
    try {
      const d = await UI.request(api + '/plans/' + state.plan.id + '/exports', { cache: 'no-store' });
      const job = d.items[0];
      if (!job) return;
      $('mi-export-state').textContent = `${job.stage} · ${job.progress}%`;
      if (job.status === 'done') {
        // 只更新下载入口，不重建列表：重绘会把页面滚动位置打回顶部。
        const plan = await UI.request(api + '/plans/' + state.plan.id, { cache: 'no-store' });
        state.plan.output = plan.output;
        const link = $('mi-download');
        if (plan.output?.exists) { link.hidden = false; link.href = plan.output.url; }
        $('mi-export').disabled = false;
        say(`已生成原声成片 · ${job.output_size ? (job.output_size / 1048576).toFixed(1) + ' MB' : ''}`, 'good');
        return;
      }
      if (['failed', 'interrupted', 'missing'].includes(job.status)) {
        $('mi-export-state').textContent = job.error || '渲染失败';
        $('mi-export').disabled = false; return;
      }
      if (['queued', 'running'].includes(job.status)) state.poll = setTimeout(tick, 2000);
    } catch (e) { $('mi-export-state').textContent = e.message; }
  };
  state.poll = setTimeout(tick, 1200);
}

async function openPlan(id) {
  if (!leaveEditor()) return;
  try {
    state.plan = await UI.request(api + '/plans/' + id, { cache: 'no-store' });
    $('mi-setup').hidden = true; drawPlan();
    $('mi-plan').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (e) { say(e.message, 'error'); }
}


let editor = null;
let originalCues = [], captionStatus = '', shownCues = [], trackShots = [];
let timelinePosition = 0, trackDuration = 0, zoom = 48;

const cutVideo = $('mi-edit-video');
const cutSeek = $('mi-source-seek');
const shotSpeed = $('mi-cut-speed');
shotSpeed.replaceChildren(...Array.from($('mi-speed').options)
  .filter(o => o.value).map(o => new Option(o.text, o.value)));
const editMessage = text => { $('mi-edit-message').textContent = text; };
const liveClips = () => editor.entries[editor.step];
const currentCut = () => editor && liveClips()[editor.selected];
const cutFrames = cut => Math.max(1, Math.round((cut.out_ms - cut.in_ms) * 0.03 / cut.speed));
const cutDuration = cut => Math.round(cutFrames(cut) * 1000 / 30);
const editorDirty = () => editor && editor.step > 0;

function leaveEditor(confirmChanges = true) {
  if (!editor) return true;
  if (editor.saving) return false;
  if (confirmChanges && editorDirty() && !window.confirm('退出后将丢失尚未另存的剪辑改动，继续？')) return false;
  editor = null;
  cutVideo.pause();
  cutVideo.removeAttribute('src');
  cutVideo.load();
  $('mi-editor').hidden = true;
  $('mi-inspector').hidden = true;
  $('mi-edit-monitor').hidden = true;
  $('mi-plan-grid').hidden = false;
  for (const node of document.querySelectorAll('.mi-plan-actions > *')) node.removeAttribute('inert');
  if (state.plan) { drawTracks(); select(Math.max(0, state.active), false); }
  return true;
}

function openEditor() {
  const plan = state.plan;
  if (!plan?.shots.length || editor) return;
  $('mi-player').pause();
  editor = { plan, step: 0, selected: Math.max(0, state.active), saving: false, entries: [
    plan.shots.map((shot, source) => ({
      source, in_ms: shot.source_start_ms, out_ms: shot.source_end_ms,
      speed: shot.edit_speed ?? plan.speed ?? 1
    }))
  ] };
  $('mi-plan-grid').hidden = true;
  $('mi-editor').hidden = false;
  $('mi-inspector').hidden = false;
  $('mi-edit-monitor').hidden = false;
  for (const node of document.querySelectorAll('.mi-plan-actions > *')) node.setAttribute('inert', '');
  drawEditor();
  $('mi-play-cut').focus();
}

function drawEditor() {
  if (!editor) return;
  const clips = liveClips();
  editor.selected = Math.max(0, Math.min(editor.selected, clips.length - 1));
  const cut = currentCut(), shot = editor.plan.shots[cut.source];
  $('mi-monitor-title').textContent = '素材 · 镜头 ' + (editor.selected + 1) + ' / ' + clips.length;
  $('mi-edit-shot-name').textContent = shot.asset_name || '当前镜头';
  $('mi-edit-shot-meta').textContent = shot.stage_name + ' · ' + sec(cutDuration(cut)) +
    ' · 可用源区间 ' + (shot.source_start_ms / 1000).toFixed(3) + '–' + (shot.source_end_ms / 1000).toFixed(3) + ' 秒';
  for (const [id, ms] of [['mi-cut-in', cut.in_ms], ['mi-cut-out', cut.out_ms]]) {
    const field = $(id);
    field.min = shot.source_start_ms / 1000;
    field.max = shot.source_end_ms / 1000;
    field.value = (ms / 1000).toFixed(3);
  }
  shotSpeed.value = cut.speed;
  $('mi-undo').disabled = !editor.step;
  $('mi-redo').disabled = editor.step === editor.entries.length - 1;
  $('mi-save-edit').disabled = !editorDirty();
  $('mi-cut-delete').disabled = clips.length === 1;
  for (const [id, adjacent] of [['mi-cut-earlier', -1], ['mi-cut-later', 1]]) {
    $(id).disabled = editor.plan.shots[clips[editor.selected + adjacent]?.source]?.stage !== shot.stage;
  }
  cutVideo.pause();
  const src = media(shot.preview || shot.preview_path || shot.path);
  if (src && new URL(src, location.href).href !== cutVideo.src) cutVideo.src = src;
  cutVideo.playbackRate = cut.speed;
  cutSeek.min = cut.in_ms;
  cutSeek.max = cut.out_ms;
  cutSeek.value = cut.in_ms;
  if (cutVideo.readyState) cutVideo.currentTime = cut.in_ms / 1000;
  $('mi-source-position').textContent = '素材 ' + (cut.in_ms / 1000).toFixed(3) + ' 秒';
  editMessage('');
  drawTracks();
  updateTrackPosition(trackShots[editor.selected].start_ms, true);
}

function commitCut(next, selected = editor.selected) {
  if (next.length > 150) { editMessage('最多可保留 150 段镜头'); return; }
  editor.entries.splice(editor.step + 1, Infinity, next);
  editor.step++;
  editor.selected = selected;
  drawEditor();
}

function applyCut() {
  const shot = editor.plan.shots[currentCut().source];
  const lower = Math.round($('mi-cut-in').valueAsNumber * 1000);
  const upper = Math.round($('mi-cut-out').valueAsNumber * 1000);
  if (!(lower >= shot.source_start_ms && upper <= shot.source_end_ms && upper - lower >= 200)) {
    editMessage('请在可用源区间内至少保留 0.2 秒。'); return;
  }
  const speed = Number(shotSpeed.value);
  const cut = currentCut();
  if (lower === cut.in_ms && upper === cut.out_ms && speed === cut.speed) return;
  const next = [...liveClips()];
  if (next.some((part, i) => i !== editor.selected && part.source === cut.source &&
      lower < part.out_ms && upper > part.in_ms)) { editMessage('截取区间与同一镜头的其他分段重叠。'); return; }
  next[editor.selected] = { ...cut, in_ms: lower, out_ms: upper, speed };
  commitCut(next);
}

function splitCut() {
  const cut = currentCut();
  const point = Number(cutSeek.value);
  if (point - cut.in_ms < 200 || cut.out_ms - point < 200) {
    editMessage('请将进度条移到镜头内部，拆分点两侧各至少保留 0.2 秒。'); return;
  }
  const next = [...liveClips()];
  next.splice(editor.selected, 1, { ...cut, out_ms: point }, { ...cut, in_ms: point });
  commitCut(next, editor.selected + 1);
}

function moveCut(delta) {
  const next = [...liveClips()];
  const from = editor.selected, to = from + delta;
  [next[from], next[to]] = [next[to], next[from]];
  commitCut(next, to);
}

async function saveEdit() {
  if (!editorDirty() || editor.saving) return;
  const active = editor;
  active.saving = true;
  $('mi-editor').inert = true;
  say('正在另存剪辑版…');
  try {
    const plan = await UI.request(api + '/plans/' + active.plan.id + '/edit',
      { method: 'POST', body: { shots: liveClips() } });
    active.saving = false;
    $('mi-editor').inert = false;
    leaveEditor(false);
    state.plan = plan;
    drawPlan();
    list();
    say('已另存剪辑版，正在准备成片预览。', 'good');
  } catch (e) {
    active.saving = false;
    $('mi-editor').inert = false;
    say('');
    editMessage(e.message);
  }
}


const trackClock = ms => String(Math.floor(ms / 60000)).padStart(2, '0') + ':' +
  (ms % 60000 / 1000).toFixed(2).padStart(5, '0');

function draftTracks() {
  let frames = 0;
  return liveClips().map(cut => {
    const start_ms = Math.round(frames * 1000 / 30);
    frames += cutFrames(cut);
    return { ...editor.plan.shots[cut.source], start_ms, end_ms: Math.round(frames * 1000 / 30), cut };
  });
}

function draftCues() {
  return trackShots.flatMap(shot => {
    const cut = shot.cut, original = editor.plan.shots[cut.source];
    const sourceRate = (original.source_end_ms - original.source_start_ms) / (original.end_ms - original.start_ms);
    const scale = (shot.end_ms - shot.start_ms) / (cut.out_ms - cut.in_ms);
    return originalCues.filter(cue => cue.end_ms > original.start_ms && cue.start_ms < original.end_ms)
      .flatMap(cue => {
        const lower = Math.max(cut.in_ms, original.source_start_ms + (cue.start_ms - original.start_ms) * sourceRate);
        const upper = Math.min(cut.out_ms, original.source_start_ms + (cue.end_ms - original.start_ms) * sourceRate);
        return upper > lower ? [{ ...cue,
          start_ms: shot.start_ms + Math.round((lower - cut.in_ms) * scale),
          end_ms: shot.start_ms + Math.round((upper - cut.in_ms) * scale) }] : [];
      });
  });
}

function placeOnTrack(node, start, end) {
  node.style.left = (start / trackDuration * 100) + '%';
  if (end !== undefined) node.style.width = ((end - start) / trackDuration * 100) + '%';
}

function drawTracks() {
  if (!state.plan) return;
  trackShots = editor ? draftTracks() : state.plan.shots;
  trackDuration = trackShots.at(-1)?.end_ms || 1;
  shownCues = editor ? draftCues() : originalCues;
  $('mi-edit-summary').textContent = trackShots.length + ' 段镜头 · ' + sec(trackDuration);
  $('mi-playhead').max = trackDuration;
  $('mi-track-inner').style.width = Math.max(1, Math.round(trackDuration / 1000 * zoom)) + 'px';
  const ruler = $('mi-ruler');
  ruler.replaceChildren();
  const interval = Math.max(1000, Math.ceil(105 / zoom) * 1000);
  for (let t = 0; t < trackDuration; t += interval) {
    const tick = E('span', trackClock(t));
    placeOnTrack(tick, t);
    ruler.append(tick);
  }
  $('mi-timeline').replaceChildren(...trackShots.map((shot, i) => {
    const tile = E('li');
    placeOnTrack(tile, shot.start_ms, shot.end_ms);
    const control = button('', () => goToTrack(shot.start_ms), 'mi-track-shot');
    const name = (i + 1) + ' · ' + shot.stage_name;
    control.title = name + ' · ' + (shot.asset_name || '');
    control.setAttribute('aria-label', control.title);
    const preview = E('div', null, 'mi-filmstrip');
    if (shot.cover) {
      const image = E('img');
      image.src = media(shot.cover);
      image.alt = '';
      image.loading = 'lazy';
      preview.append(image);
    }
    control.append(preview, E('strong', name + ' · ' + sec(shot.end_ms - shot.start_ms)));
    tile.append(control);
    return tile;
  }));
  const track = $('mi-subtitle-track'), nav = $('mi-caption-nav');
  track.replaceChildren();
  nav.replaceChildren();
  $('mi-nav-count').textContent = shownCues.length ? shownCues.length + ' 条' : '';
  if (!shownCues.length) nav.append(E('p', captionStatus || '正在加载原声字幕…', 'muted'));
  shownCues.forEach((cue, index) => {
    const block = button(cue.text, () => goToTrack(cue.start_ms), 'mi-track-cue');
    block.title = cue.text;
    placeOnTrack(block, cue.start_ms, cue.end_ms);
    track.append(block);
    const jump = button('', () => goToTrack(cue.start_ms), 'mi-caption-jump');
    jump.append(E('small', (index + 1) + ' · ' + trackClock(cue.start_ms) + ' – ' + trackClock(cue.end_ms)),
      E('span', cue.text));
    nav.append(jump);
  });
  updateTrackPosition(timelinePosition);
}

function updateTrackPosition(ms, reveal = false) {
  timelinePosition = Math.max(0, Math.min(ms, trackDuration));
  $('mi-playhead').value = timelinePosition;
  placeOnTrack($('mi-track-cursor'), timelinePosition);
  const active = editor ? editor.selected : state.active;
  Array.from($('mi-timeline').children).forEach((node, i) =>
    node.firstChild.setAttribute('aria-pressed', String(i === active)));
  const cueIndex = shownCues.findIndex(cue => ms >= cue.start_ms && ms < cue.end_ms);
  const cueText = cueIndex >= 0 ? displayCaptionText(shownCues[cueIndex].text) : '';
  const cutOverlay = $('mi-cut-caption');
  if (cutOverlay) {
    cutOverlay.hidden = !editor || !captionsVisible || !cueText;
    cutOverlay.textContent = cutOverlay.hidden ? '' : cueText;
  }
  const playerOverlay = $('mi-player-caption');
  if (playerOverlay) {
    const showInPlayer = !editor && captionsVisible && Boolean(cueText) && ms >= 450;
    playerOverlay.hidden = !showInPlayer;
    playerOverlay.textContent = showInPlayer ? cueText : '';
  }
  updateCoverOverlay(ms);
  for (const id of ['mi-subtitle-track', 'mi-caption-nav']) {
    const target = $(id);
    target.querySelector('.is-current')?.classList.remove('is-current');
    if (cueIndex >= 0) target.children[cueIndex]?.classList.add('is-current');
  }
  if (reveal) {
    const scroll = $('mi-track-scroll');
    const x = timelinePosition / trackDuration * $('mi-track-inner').clientWidth;
    if (x < scroll.scrollLeft || x >= scroll.scrollLeft + scroll.clientWidth - 6) {
      scroll.scrollLeft = Math.max(0, x - scroll.clientWidth / 5);
    }
  }
}

function goToTrack(ms) {
  let index = trackShots.findIndex(shot => ms >= shot.start_ms && ms < shot.end_ms);
  if (index < 0) index = trackShots.length - 1;
  if (index < 0) return;
  if (editor) {
    if (index !== editor.selected) { editor.selected = index; drawEditor(); }
    const shot = trackShots[index], cut = currentCut();
    const source = cut.in_ms + (ms - shot.start_ms) / (shot.end_ms - shot.start_ms) * (cut.out_ms - cut.in_ms);
    cutSeek.value = Math.round(source);
    cutVideo.pause();
    cutVideo.currentTime = source / 1000;
  } else {
    select(index, false);
    seekTo(ms);
  }
  updateTrackPosition(ms, true);
}

$('mi-playhead').oninput = () => goToTrack(Number($('mi-playhead').value));
$('mi-zoom-in').onclick = () => { zoom = Math.min(160, zoom * 1.35); drawTracks(); updateTrackPosition(timelinePosition, true); };
$('mi-zoom-out').onclick = () => { zoom = Math.max(4, zoom / 1.35); drawTracks(); updateTrackPosition(timelinePosition, true); };
$('mi-zoom-fit').onclick = () => {
  zoom = $('mi-track-scroll').clientWidth * 1000 / trackDuration;
  drawTracks();
};

$('mi-edit').onclick = openEditor;
$('mi-cancel-edit').onclick = () => { if (leaveEditor()) $('mi-edit').focus(); };
$('mi-undo').onclick = () => { editor.step--; drawEditor(); };
$('mi-redo').onclick = () => { editor.step++; drawEditor(); };
$('mi-cut-apply').onclick = applyCut;
$('mi-cut-split').onclick = splitCut;
$('mi-cut-earlier').onclick = () => moveCut(-1);
$('mi-cut-later').onclick = () => moveCut(1);
$('mi-cut-delete').onclick = () => commitCut(liveClips().filter((_, i) => i !== editor.selected));
$('mi-save-edit').onclick = saveEdit;
$('mi-play-cut').onclick = () => {
  const cut = currentCut();
  if (!cutVideo.paused) { cutVideo.pause(); return; }
  if (cutVideo.currentTime < cut.in_ms / 1000 || cutVideo.currentTime >= cut.out_ms / 1000 - 0.025) {
    cutVideo.currentTime = cut.in_ms / 1000;
  }
  cutVideo.play().catch(() => editMessage('无法播放此素材，请确认浏览器可读取视频。'));
};
cutSeek.oninput = () => {
  cutVideo.pause();
  if (cutVideo.readyState) cutVideo.currentTime = Number(cutSeek.value) / 1000;
};
cutVideo.onloadedmetadata = () => {
  const cut = currentCut();
  if (!cut) return;
  cutVideo.currentTime = cut.in_ms / 1000;
  cutVideo.playbackRate = cut.speed;
};
cutVideo.ontimeupdate = () => {
  const cut = currentCut();
  if (!cut) return;
  const position = Math.round(cutVideo.currentTime * 1000);
  cutSeek.value = position;
  $('mi-source-position').textContent = '素材 ' + (position / 1000).toFixed(3) + ' 秒';
  if (position >= cut.out_ms) cutVideo.pause();
  const shot = trackShots[editor.selected];
  if (shot) updateTrackPosition(shot.start_ms +
    (shot.end_ms - shot.start_ms) * Math.max(0, Math.min(1, (position - cut.in_ms) / (cut.out_ms - cut.in_ms))));
};
cutVideo.onplay = () => { $('mi-play-cut').textContent = '暂停'; };
cutVideo.onpause = () => { $('mi-play-cut').textContent = '试看当前镜头'; };
window.addEventListener('beforeunload', event => {
  if (editorDirty()) { event.preventDefault(); event.returnValue = ''; }
});

/* ---------- 封面与剧情模式同款字幕样式 ---------- */
function currentSubStyle() {
  return { ...DEFAULT_SUB_STYLE, ...(state.plan?.subtitle_style || {}) };
}

function applySubtitleStyleToOverlays() {
  const st = currentSubStyle();
  const family = FONT_FAMILIES[st.font] || FONT_FAMILIES.yahei;
  const isWide = state.plan?.aspect_ratio === '16:9';
  const shell = document.querySelector('.mi-player-shell');
  const screenW = shell ? Math.max(180, shell.clientWidth) : 280;
  const screenH = shell ? Math.max(240, shell.clientHeight) : 498;
  const previewScale = Math.min(screenW, screenH) / 1080;
  const px = Math.max(12, Math.round(st.size * previewScale));
  for (const el of [$('mi-player-caption'), $('mi-cut-caption')]) {
    if (!el) continue;
    el.style.fontFamily = family;
    el.style.color = st.color || '#FFFFFF';
    el.style.fontSize = px + 'px';
    el.style.bottom = isWide ? '12%' : '27%';
  }
}

function updateCoverOverlay(ms) {
  const img = $('mi-cover-overlay');
  if (!img || !state.plan || editor) { if (img) img.hidden = true; return; }
  const t = ms / 1000;
  const holdS = 0.45, slideS = 0.35;
  if (t >= holdS + slideS || !img.getAttribute('src')) {
    img.hidden = true;
    img.style.transform = '';
    return;
  }
  img.hidden = false;
  if (t <= holdS) {
    img.style.transform = 'translateY(0%)';
  } else {
    const u = Math.max(0, Math.min(1, (t - holdS) / slideS));
    const smooth = u * u * (3 - 2 * u);
    img.style.transform = `translateY(${(-smooth * 100).toFixed(2)}%)`;
  }
}

function syncCoverAndSubtitleUI(plan) {
  if (!plan) return;
  const t = Date.now();
  const thumb = $('mi-cover-thumb');
  if (thumb) {
    thumb.dataset.coverPid = plan.id;
    thumb.dataset.coverApi = coverApiBase;
    thumb.src = `${coverApiBase}/${encodeURIComponent(plan.id)}/cover?thumb=1&_t=${t}`;
  }
  const coverOverlay = $('mi-cover-overlay');
  if (coverOverlay) {
    coverOverlay.dataset.coverPid = plan.id;
    coverOverlay.dataset.coverApi = coverApiBase;
    coverOverlay.dataset.coverCanvas = '1';
    coverOverlay.dataset.coverFull = '1';
    coverOverlay.src = `${coverApiBase}/${encodeURIComponent(plan.id)}/cover?canvas=1&_t=${t}`;
  }
  const fontSel = $('mi-sub-font');
  if (fontSel && !fontSel.options.length) {
    const fonts = plan.subtitle_fonts || [
      { id: 'yahei', name: '思源黑体 / 微软雅黑' },
      { id: 'heiti', name: '现代黑体' },
      { id: 'songti', name: '优雅宋体' },
      { id: 'kaiti', name: '楷体' },
      { id: 'fangsong', name: '仿宋' },
      { id: 'system', name: '系统默认' },
    ];
    fontSel.replaceChildren(...fonts.map(f => new Option(f.name, f.id)));
  }
  const st = currentSubStyle();
  if (fontSel) fontSel.value = st.font;
  if ($('mi-sub-size')) $('mi-sub-size').value = String(st.size);
  if ($('mi-sub-size-val')) $('mi-sub-size-val').textContent = String(st.size);
  if ($('mi-sub-color')) $('mi-sub-color').value = st.color;
  applySubtitleStyleToOverlays();
}

let subSaveTimer = null;
function scheduleSaveSubtitleStyle() {
  if (!state.plan) return;
  const next = {
    font: $('mi-sub-font')?.value || 'yahei',
    size: Number($('mi-sub-size')?.value || 72),
    color: ($('mi-sub-color')?.value || '#FFFFFF').toUpperCase(),
  };
  state.plan.subtitle_style = next;
  if ($('mi-sub-size-val')) $('mi-sub-size-val').textContent = String(next.size);
  applySubtitleStyleToOverlays();
  clearTimeout(subSaveTimer);
  const pid = state.plan.id;
  subSaveTimer = setTimeout(async () => {
    try {
      await UI.request(`${coverApiBase}/${encodeURIComponent(pid)}/subtitle-style`, { method: 'POST', body: next });
    } catch (e) {
      say('保存字幕样式失败：' + e.message, 'error');
    }
  }, 260);
}

function openCoverModal(pid) {
  const targetId = pid || state.plan?.id;
  if (!targetId) return;
  if (!window.VideoCover) { say('封面组件尚未加载，请刷新页面重试', 'error'); return; }
  window.VideoCover.open(targetId, () => {
    if (state.plan?.id === targetId) syncCoverAndSubtitleUI(state.plan);
  }, coverApiBase);
}

/* ---------- 绑定 ---------- */
$('mi-create').onclick = () => $('mi-setup').hidden ? openSetup() : createPlan();
$('mi-cancel-setup').onclick = () => { $('mi-setup').hidden = true; if ($('mi-list-card')) $('mi-list-card').hidden = false; };
if ($('mi-back-list')) $('mi-back-list').onclick = () => closePlan(false);
window.addEventListener('popstate', () => {
  const pid = new URLSearchParams(location.search).get('id');
  if (pid && /^[0-9a-f]{32}$/.test(pid)) {
    if (!state.plan || state.plan.id !== pid) openPlan(pid);
  } else if (state.plan || !$('mi-plan').hidden) {
    closePlan(true);
  }
});
$('mi-refresh').onclick = () => { list(); if (state.plan) openPlan(state.plan.id); };
$('mi-export').onclick = exportPlan;
$('mi-save-speed').onclick = saveSpeed;
if ($('mi-cover-btn')) $('mi-cover-btn').onclick = () => openCoverModal();
if ($('mi-cover-thumb-btn')) $('mi-cover-thumb-btn').onclick = () => openCoverModal();
if ($('mi-sub-font')) $('mi-sub-font').onchange = scheduleSaveSubtitleStyle;
if ($('mi-sub-size')) $('mi-sub-size').oninput = scheduleSaveSubtitleStyle;
if ($('mi-sub-color')) $('mi-sub-color').oninput = scheduleSaveSubtitleStyle;
window.addEventListener('resize', () => { if (state.plan) applySubtitleStyleToOverlays(); });
$('mi-captions').onclick = () => {
  captionsVisible = !captionsVisible;
  captionTrack.mode = 'hidden';
  $('mi-captions').setAttribute('aria-pressed', String(captionsVisible));
  updateTrackPosition(timelinePosition);
  if (captionsVisible && state.plan && $('mi-caption-state').textContent) loadCaptions(state.plan.id);
};
$('mi-play-all').onclick = () => {
  if (!state.plan) return;
  const player = $('mi-player');
  $('mi-play-state').textContent = '';
  select(0);
  player.play().catch(e => { $('mi-play-state').textContent = '浏览器阻止了自动播放：' + e.message; });
};
watchTime();
list();
const openedPlan = new URLSearchParams(location.search).get('id');
if (openedPlan && /^[0-9a-f]{32}$/.test(openedPlan)) openPlan(openedPlan);

async function openStyleTemplatesDrawer() {
  const root = E('div', null, 'mi-style-drawer');
  root.append(E('p', '正在读取对标账号剪辑风格模板…', 'muted'));
  UI.openDrawer('对标账号剪辑风格模板', root, [{ label: '关闭', onclick: UI.closeDrawer }]);

  const render = async () => {
    const data = await UI.request(api + '/style-templates', { cache: 'no-store' });
    root.replaceChildren();

    // Learn / refresh bar for any benchmark account
    const bar = E('div', null, 'mi-style-learn-bar');
    const accSel = E('select');
    accSel.setAttribute('aria-label', '选择对标账号');
    for (const acc of (data.learnable_accounts || [])) {
      accSel.append(new Option(`${acc.account_name}（${acc.video_count} 条已采视频）`, acc.account_id));
    }
    const laisenOpt = [...accSel.options].find(o => o.textContent.includes('Laisen'));
    if (laisenOpt) accSel.value = laisenOpt.value;
    const learnBtn = button('学习 / 更新该账号剪辑逻辑', async () => {
      if (!accSel.value || learnBtn.disabled) return;
      learnBtn.disabled = true;
      learnBtn.textContent = '正在提炼剪辑规律…';
      try {
        const res = await UI.request(api + '/style-templates/learn', {
          method: 'POST',
          body: { account_id: accSel.value },
        });
        UI.toast(`已更新「${res.account_name}」剪辑风格模板（分析 ${res.rhythm?.observed_shots || 0} 个镜头）`);
        await render();
      } catch (e) {
        UI.toast(e.message, true);
      } finally {
        learnBtn.disabled = false;
        learnBtn.textContent = '学习 / 更新该账号剪辑逻辑';
      }
    }, 'primary');
    bar.append(accSel, learnBtn);
    root.append(bar);

    if (!(data.items || []).length) {
      root.append(E('p', '暂未沉淀对标剪辑风格模板，请在上方选择账号并点击学习。', 'muted'));
      return;
    }
    for (const t of data.items) {
      const card = E('div', null, 'mi-style-card');
      const head = E('div', null, 'mi-style-head');
      head.append(
        E('b', `${t.account_name} · 剪辑风格模板`),
        UI.pill(`已预处理 ${t.sample_video_count} 条 · 深度音画学习 ${t.learned_video_count} 条`, 'good')
      );
      const r = t.rhythm || {};
      const metrics = E('div', null, 'mi-style-metrics');
      metrics.append(
        UI.pill(`实测 ${r.observed_shots || 0} 镜`, 'blue'),
        UI.pill(`中位镜长 ${((r.median_shot_ms || 2800)/1000).toFixed(1)}s`),
        UI.pill(`配货目标 ${((r.pick_target_ms || 2800)/1000).toFixed(1)}s`),
        UI.pill(`整理目标 ${((r.fold_target_ms || 7500)/1000).toFixed(1)}s`),
        UI.pill(`打包目标 ${((r.pack_target_ms || 3800)/1000).toFixed(1)}s`)
      );
      card.append(head, metrics);
      if (t.summary) card.append(E('p', t.summary, 'subtle'));
      if ((t.patterns || []).length) {
        const ul = E('ul', null, 'mi-style-rules');
        for (const pt of t.patterns.slice(0, 6)) {
          const li = E('li');
          li.append(E('b', `[${pt.category}] `), document.createTextNode(pt.rule));
          ul.append(li);
        }
        card.append(ul);
      }
      root.append(card);
    }
  };
  try { await render(); } catch (e) { root.replaceChildren(E('p', '读取失败：' + e.message, 'danger-text')); }
}
if ($('mi-styles-btn')) $('mi-styles-btn').onclick = openStyleTemplatesDrawer;

})();
