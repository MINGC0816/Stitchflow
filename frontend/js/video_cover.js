/* Video Project Cover Studio: auto-generated & customizable 9:16 / 3:4 covers. */
(() => {
'use strict';
const E = UI.el;
const API = '/api/video-projects';

let dialogEl = null;

function ensureDialog() {
  if (dialogEl) return dialogEl;
  const dlg = document.createElement('dialog');
  dlg.className = 'vp-cover-dialog';
  dlg.id = 'vp-cover-dialog';
  dlg.addEventListener('click', e => { if (e.target === dlg) dlg.close(); });
  document.body.append(dlg);
  dialogEl = dlg;
  return dlg;
}

function bustUrl(url) {
  return url + (url.includes('?') ? '&' : '?') + '_t=' + Date.now();
}

function refreshThumbs(pid, apiBase) {
  const t = Date.now();
  const fallbackBase = apiBase || API;
  document.querySelectorAll(`img[data-cover-pid="${pid}"]`).forEach(img => {
    const base = img.dataset.coverApi || fallbackBase;
    const params = [];
    if (img.dataset.coverCanvas === '1') params.push('canvas=1');
    if (img.dataset.coverFull !== '1') params.push('thumb=1');
    params.push('_t=' + t);
    img.src = `${base}/${encodeURIComponent(pid)}/cover?${params.join('&')}`;
  });
}

async function open(pid, onUpdated, apiBase) {
  const base = apiBase || API;
  const dlg = ensureDialog();
  dlg.replaceChildren(E('div', '正在加载封面设置…', 'vp-cover-loading'));
  if (!dlg.open) dlg.showModal();

  let data;
  try {
    data = await UI.request(`${base}/${encodeURIComponent(pid)}/cover-config`, { cache: 'no-store' });
  } catch (e) {
    dlg.replaceChildren(
      E('div', '加载封面失败：' + e.message, 'vp-cover-loading'),
      (() => { const b = E('button', '关闭'); b.type = 'button'; b.onclick = () => dlg.close(); return b; })()
    );
    return;
  }

  let cfg = { ...data.config };
  let busy = false;

  const head = E('div', null, 'vp-cover-head');
  const titleWrap = E('div', null, 'vp-cover-head-title');
  titleWrap.append(E('h2', '视频封面设置'), E('p', data.project_name || '', 'subtle'));
  const closeBtn = E('button', '×', 'vp-cover-close');
  closeBtn.type = 'button';
  closeBtn.setAttribute('aria-label', '关闭');
  closeBtn.onclick = () => dlg.close();
  head.append(titleWrap, closeBtn);

  const body = E('div', null, 'vp-cover-body');

  // ---- Left: Live preview + download/reset ----
  const left = E('div', null, 'vp-cover-preview-col');
  const stage = E('div', null, 'vp-cover-stage');
  const img = E('img', null, 'vp-cover-img');
  img.alt = '视频封面预览';
  const badgeOverlay = E('div', '渲染中…', 'vp-cover-spinner');
  badgeOverlay.hidden = true;
  stage.append(img, badgeOverlay);

  const statusLine = E('p', '', 'vp-cover-status');
  const previewActions = E('div', null, 'vp-cover-preview-actions');
  const dlLink = E('a', '下载高清封面', 'vp-cover-btn primary');
  dlLink.href = bustUrl(data.download_url);
  dlLink.setAttribute('download', '');
  const resetBtn = E('button', '恢复默认', 'vp-cover-btn');
  resetBtn.type = 'button';
  previewActions.append(dlLink, resetBtn);
  left.append(stage, previewActions, statusLine);

  // ---- Right: Controls ----
  const right = E('div', null, 'vp-cover-form');

  // 1. Templates
  const tplGroup = E('div', null, 'vp-cover-group');
  tplGroup.append(E('div', '排版模板', 'vp-cover-label'));
  const tplGrid = E('div', null, 'vp-cover-choices');
  const tplButtons = new Map();
  for (const t of data.templates) {
    const b = E('button', null, 'vp-cover-chip');
    b.type = 'button';
    b.append(E('strong', t.name), E('small', t.desc));
    b.onclick = () => { cfg.template = t.id; syncControls(); saveAndPreview(); };
    tplButtons.set(t.id, b);
    tplGrid.append(b);
  }
  tplGroup.append(tplGrid);

  // 2. Ratio
  const ratioGroup = E('div', null, 'vp-cover-group');
  ratioGroup.append(E('div', '封面比例', 'vp-cover-label'));
  const ratioRow = E('div', null, 'vp-cover-inline');
  const ratioButtons = new Map();
  for (const r of data.ratios) {
    const b = E('button', r.name, 'vp-cover-pill-btn');
    b.type = 'button';
    b.onclick = () => { cfg.ratio = r.id; syncControls(); saveAndPreview(); };
    ratioButtons.set(r.id, b);
    ratioRow.append(b);
  }
  ratioGroup.append(ratioRow);

  // 3. Editorial copy + AI polish suggestions
  const textGroup = E('div', null, 'vp-cover-group');
  const textHead = E('div', null, 'vp-cover-label-row');
  textHead.append(E('div', '封面文案', 'vp-cover-label'));
  const aiBtn = E('button', '✨ AI 润色高级文案', 'vp-cover-ai-btn');
  aiBtn.type = 'button';
  textHead.append(aiBtn);
  textGroup.append(textHead);

  const suggestList = E('div', null, 'vp-cover-suggests');
  function renderSuggestions(items, tagNote) {
    suggestList.replaceChildren();
    if (!items || !items.length) return;
    for (const item of items) {
      const card = E('button', null, 'vp-cover-suggest-card');
      card.type = 'button';
      const top = E('div', null, 'vp-cover-suggest-top');
      top.append(E('span', item.style || '推荐', 'vp-cover-suggest-tag'), E('strong', item.title || ''));
      const sub = E('small', `${item.title2 || ''}${item.subtitle ? ' · ' + item.subtitle : ''}`);
      card.append(top, sub);
      card.onclick = () => {
        cfg.title = item.title || '';
        cfg.title2 = item.title2 || '';
        cfg.subtitle = item.subtitle || '';
        if (item.badge) cfg.badge = item.badge;
        syncControls();
        saveAndPreview();
      };
      suggestList.append(card);
    }
    if (tagNote) statusLine.textContent = tagNote;
  }
  renderSuggestions(data.presets || []);
  aiBtn.onclick = async () => {
    if (busy) return;
    aiBtn.disabled = true;
    const orig = aiBtn.textContent;
    aiBtn.textContent = '✨ AI 正在润色文案…';
    statusLine.textContent = '正在结合口播内容创作 3 组高级感封面文案…';
    try {
      const res = await UI.request(`${base}/${encodeURIComponent(pid)}/cover-suggest`, { method: 'POST', body: {} });
      renderSuggestions(res.items || [], res.source === 'llm' ? '已生成 3 组 AI 润色文案，点击即可套用' : '已切换 3 组精选高级文案，点击即可套用');
    } catch (e) {
      statusLine.textContent = '润色失败：' + e.message;
    } finally {
      aiBtn.disabled = false;
      aiBtn.textContent = orig;
    }
  };
  textGroup.append(suggestList);

  const mkInput = (label, key, placeholder, maxLen) => {
    const row = E('label', null, 'vp-cover-field');
    row.append(E('span', label));
    const inp = E('input');
    inp.type = 'text';
    inp.maxLength = maxLen;
    inp.placeholder = placeholder;
    inp.value = cfg[key] || '';
    inp.oninput = () => { cfg[key] = inp.value; };
    row.append(inp);
    return { row, inp };
  };
  const fTitle = mkInput('主标题（第一行）', 'title', '例如：律政女孩的松弛通勤', 24);
  const fTitle2 = mkInput('高亮副标（第二行）', 'title2', '例如：利落得体，绝不显老', 24);
  const fSub = mkInput('底部氛围说明', 'subtitle', '例如：少买精搭有质感 · 见客户日常都从容', 36);
  const fBadge = mkInput('顶部门店角标', 'badge', '例如：高新店 · 2套穿搭实拍', 26);
  textGroup.append(fTitle.row, fTitle2.row, fSub.row, fBadge.row);

  // 4. Source mode
  const srcGroup = E('div', null, 'vp-cover-group');
  srcGroup.append(E('div', '封面底图', 'vp-cover-label'));
  const srcRow = E('div', null, 'vp-cover-inline');
  const srcButtons = new Map();
  for (const [id, label] of [['auto', '智能优选穿搭帧'], ['shot', '指定镜头抽帧'], ['upload', '上传实拍图片']]) {
    const b = E('button', label, 'vp-cover-pill-btn');
    b.type = 'button';
    b.onclick = () => {
      if (id === 'upload' && !data.has_upload) { uploadInput.click(); return; }
      cfg.source_mode = id;
      syncControls();
      saveAndPreview();
    };
    srcButtons.set(id, b);
    srcRow.append(b);
  }
  srcGroup.append(srcRow);

  const shotBox = E('div', null, 'vp-cover-subbox');
  const shotSel = E('select');
  for (const s of data.shots) {
    const opt = new Option(`镜头 ${s.index + 1} · ${s.label} (${(s.span_ms / 1000).toFixed(1)}s)`, String(s.index));
    shotSel.add(opt);
  }
  const offsetLabel = E('span', '抽帧位置：0.0 秒', 'subtle');
  const offsetRange = E('input');
  offsetRange.type = 'range';
  offsetRange.min = '0';
  offsetRange.step = '100';
  const syncRangeBounds = () => {
    const curShot = data.shots.find(s => s.index === Number(cfg.shot_index)) || data.shots[0];
    if (!curShot) { offsetRange.max = '0'; offsetRange.value = '0'; offsetLabel.textContent = '暂无可用镜头'; return; }
    cfg.shot_index = curShot.index;
    shotSel.value = String(curShot.index);
    const maxOff = Math.max(0, curShot.span_ms - 50);
    offsetRange.max = String(maxOff);
    cfg.offset_ms = Math.min(maxOff, Math.max(0, Number(cfg.offset_ms || 0)));
    offsetRange.value = String(cfg.offset_ms);
    offsetLabel.textContent = `镜头内位置：${(cfg.offset_ms / 1000).toFixed(1)} / ${(curShot.span_ms / 1000).toFixed(1)} 秒`;
  };
  shotSel.onchange = () => {
    cfg.shot_index = Number(shotSel.value);
    const curShot = data.shots.find(s => s.index === cfg.shot_index);
    cfg.offset_ms = curShot ? Math.round(curShot.span_ms * 0.55) : 0;
    syncRangeBounds();
    saveAndPreview();
  };
  offsetRange.oninput = () => {
    cfg.offset_ms = Number(offsetRange.value);
    const curShot = data.shots.find(s => s.index === Number(cfg.shot_index));
    offsetLabel.textContent = `镜头内位置：${(cfg.offset_ms / 1000).toFixed(1)} / ${curShot ? (curShot.span_ms / 1000).toFixed(1) : '0.0'} 秒`;
  };
  offsetRange.onchange = () => saveAndPreview();
  shotBox.append(shotSel, offsetLabel, offsetRange);

  const uploadBox = E('div', null, 'vp-cover-subbox');
  const uploadInput = E('input');
  uploadInput.type = 'file';
  uploadInput.accept = 'image/jpeg,image/png,image/webp';
  uploadInput.hidden = true;
  const uploadBtn = E('button', '选择本地实拍图（JPG / PNG / WebP）', 'vp-cover-btn');
  uploadBtn.type = 'button';
  uploadBtn.onclick = () => uploadInput.click();
  uploadInput.onchange = async () => {
    const file = uploadInput.files?.[0];
    uploadInput.value = '';
    if (!file) return;
    if (file.size > 15 * 1024 * 1024) { statusLine.textContent = '图片不能超过 15 MB'; return; }
    busy = true;
    badgeOverlay.hidden = false;
    statusLine.textContent = '正在上传自定义底图…';
    try {
      const resp = await fetch(`${base}/${encodeURIComponent(pid)}/cover-upload`, {
        method: 'POST',
        headers: { 'Content-Type': file.type || 'application/octet-stream' },
        body: file,
      });
      const res = await resp.json();
      if (!resp.ok) throw new Error(res.error || '上传失败');
      data = res;
      cfg = { ...res.config };
      syncControls();
      loadPreview();
      refreshThumbs(pid, base);
      statusLine.textContent = '已上传并应用自定义底图';
      if (onUpdated) onUpdated(res);
    } catch (e) {
      statusLine.textContent = e.message;
    } finally {
      busy = false;
    }
  };
  uploadBox.append(uploadBtn, uploadInput);
  srcGroup.append(shotBox, uploadBox);

  const formFooter = E('div', null, 'vp-cover-footer');
  const saveBtn = E('button', '应用文字并刷新预览', 'vp-cover-btn primary');
  saveBtn.type = 'button';
  saveBtn.onclick = () => saveAndPreview();
  formFooter.append(saveBtn);

  right.append(tplGroup, ratioGroup, textGroup, srcGroup, formFooter);
  body.append(left, right);
  dlg.replaceChildren(head, body);

  function syncControls() {
    for (const [id, b] of tplButtons) b.classList.toggle('active', cfg.template === id);
    for (const [id, b] of ratioButtons) b.classList.toggle('active', cfg.ratio === id);
    for (const [id, b] of srcButtons) b.classList.toggle('active', cfg.source_mode === id);
    fTitle.inp.value = cfg.title || '';
    fTitle2.inp.value = cfg.title2 || '';
    fSub.inp.value = cfg.subtitle || '';
    fBadge.inp.value = cfg.badge || '';
    shotBox.hidden = cfg.source_mode !== 'shot' || !data.shots.length;
    uploadBox.hidden = cfg.source_mode !== 'upload' && !data.has_upload;
    stage.dataset.ratio = cfg.ratio;
    syncRangeBounds();
  }

  function loadPreview() {
    badgeOverlay.hidden = false;
    img.onload = () => { badgeOverlay.hidden = true; };
    img.onerror = () => { badgeOverlay.hidden = true; statusLine.textContent = '封面渲染失败，请重试'; };
    img.src = bustUrl(data.cover_url);
    dlLink.href = bustUrl(data.download_url);
  }

  async function saveAndPreview(extra) {
    if (busy) return;
    busy = true;
    badgeOverlay.hidden = false;
    statusLine.textContent = '正在渲染封面…';
    try {
      const payload = extra || {
        template: cfg.template,
        ratio: cfg.ratio,
        title: cfg.title,
        title2: cfg.title2,
        subtitle: cfg.subtitle,
        badge: cfg.badge,
        source_mode: cfg.source_mode,
        shot_index: cfg.shot_index,
        offset_ms: cfg.offset_ms,
      };
      const res = await UI.request(`${base}/${encodeURIComponent(pid)}/cover-config`, { method: 'POST', body: payload });
      data = res;
      cfg = { ...res.config };
      syncControls();
      loadPreview();
      refreshThumbs(pid, base);
      statusLine.textContent = extra?.reset ? '已恢复智能默认封面' : '封面已更新';
      if (onUpdated) onUpdated(res);
    } catch (e) {
      badgeOverlay.hidden = true;
      statusLine.textContent = e.message;
    } finally {
      busy = false;
    }
  }

  resetBtn.onclick = () => saveAndPreview({ reset: true });

  syncControls();
  loadPreview();
}

window.VideoCover = {
  open,
  refreshThumbs,
  thumbUrl: (pid, rev, apiBase) => `${apiBase || API}/${encodeURIComponent(pid)}/cover?thumb=1&v=${encodeURIComponent(rev || 1)}`,
};
})();
