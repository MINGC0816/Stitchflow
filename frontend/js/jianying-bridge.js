/* Universal one-click Jianying Pro export modal (Bridge + Portable ZIP) for all Stitchflow modes. */
(function (global) {
  'use strict';

  function el(tag, text, cls) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  async function detectAgent() {
    for (const port of [8799, 8798, 8800]) {
      try {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 1200);
        const res = await fetch('http://127.0.0.1:' + port + '/health', {
          signal: controller.signal,
          cache: 'no-store',
        });
        clearTimeout(timer);
        if (!res.ok) continue;
        const info = await res.json();
        if (info && info.agent === 'jianying-bridge') return { port, info };
      } catch (_) {}
    }
    return null;
  }

  function formatSize(bytes) {
    const n = Number(bytes) || 0;
    if (n >= 1073741824) return (n / 1073741824).toFixed(2) + ' GB';
    if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MB';
    if (n >= 1024) return (n / 1024).toFixed(0) + ' KB';
    return n + ' B';
  }

  async function open(opts) {
    const baseUrl = String(opts?.baseUrl || '').replace(/\/+$/, '');
    if (!baseUrl) {
      if (global.UI?.toast) UI.toast('请先选择或保存当前方案', true);
      return;
    }
    const modeDesc =
      opts?.description ||
      '导出为可编辑剪映草稿：每个镜头是可拖动修改的视频片段，原声/配音、背景音乐为独立音轨，字幕为可直接修改的文本轨，不改变当前成片效果。';

    const root = el('div');
    root.style.cssText = 'display:grid;gap:12px;font-size:13.5px;color:#18181b;line-height:1.55';

    const intro = el('p', modeDesc);
    intro.style.cssText = 'margin:0;color:#475569;font-size:13px';

    const cardStyle =
      'border:1px solid #e6e4df;border-radius:10px;padding:10px 12px;background:#faf9f6;display:grid;gap:6px';
    const rowStyle =
      'display:flex;align-items:flex-start;gap:8px;font-size:13px;line-height:1.5;cursor:pointer;width:100%';

    const makeRadio = (name, value, title, hint) => {
      const label = document.createElement('label');
      label.style.cssText = rowStyle;
      const input = document.createElement('input');
      input.type = 'radio';
      input.name = name;
      input.value = value;
      input.style.cssText = 'flex:0 0 auto;margin:3px 0 0;width:auto;accent-color:#18181b';
      const wrap = el('div');
      wrap.style.cssText = 'display:grid;gap:2px;flex:1';
      const t = el('span', title);
      t.style.cssText = 'font-weight:600;color:#18181b';
      wrap.append(t);
      if (hint) {
        const h = el('span', hint);
        h.style.cssText = 'font-size:12px;color:#64748b';
        wrap.append(h);
      }
      label.append(input, wrap);
      return { label, input, hintEl: hint ? wrap.lastChild : null };
    };

    const modeBox = el('div');
    modeBox.style.cssText = cardStyle;
    const modeTitle = el('div', '导入方式');
    modeTitle.style.cssText = 'font-size:12px;font-weight:600;color:#52525b';
    const bridgeOpt = makeRadio(
      'jy-uni-mode',
      'bridge',
      '通过本机剪映助手，一键导入并打开剪映（推荐）',
      '正在探测本机剪映助手…'
    );
    const packOpt = makeRadio(
      'jy-uni-mode',
      'package',
      '生成剪映工程包（.zip 下载后双击 install.cmd 安装）',
      '未运行本机助手或需发给同事电脑编辑时使用'
    );
    packOpt.input.checked = true;
    modeBox.append(modeTitle, bridgeOpt.label, packOpt.label);

    const qualBox = el('div');
    qualBox.style.cssText = cardStyle;
    const qualTitle = el('div', '素材画质');
    qualTitle.style.cssText = 'font-size:12px;font-weight:600;color:#52525b';
    const origOpt = makeRadio(
      'jy-uni-qual',
      'original',
      '原始画质（推荐二次精剪）',
      '保留原片清晰度，同素材自动去重，导出后可直接二次剪辑出片'
    );
    const fastOpt = makeRadio(
      'jy-uni-qual',
      'preview',
      '轻量预览画质（体积小、传输快）',
      '适合先快速调整节奏/字幕或网络较慢时使用'
    );
    origOpt.input.checked = true;
    qualBox.append(qualTitle, origOpt.label, fastOpt.label);

    const statusBox = el('div');
    statusBox.style.cssText =
      'border:1px solid #e6e4df;border-radius:10px;padding:10px 12px;background:#fff;display:grid;gap:6px';
    statusBox.hidden = true;

    const msg = el('div');
    msg.style.cssText = 'font-size:12.5px;color:#475569;min-height:18px';

    const btnBar = el('div');
    btnBar.style.cssText = 'display:flex;gap:8px;align-items:center;flex-wrap:wrap';
    const goBtn = el('button', '生成剪映工程包');
    goBtn.type = 'button';
    goBtn.style.cssText =
      'height:36px;padding:0 16px;border-radius:8px;border:1px solid #18181b;background:#18181b;color:#fff;font-size:13px;font-weight:600;cursor:pointer';
    const retryBtn = el('button', '再导出一份');
    retryBtn.type = 'button';
    retryBtn.hidden = true;
    retryBtn.style.cssText =
      'height:36px;padding:0 14px;border-radius:8px;border:1px solid #d6d3cd;background:#f4f3ef;color:#18181b;font-size:13px;cursor:pointer';
    btnBar.append(goBtn, retryBtn);

    root.append(intro, modeBox, qualBox, statusBox, msg, btnBar);

    let agent = null;
    let pollTimer = null;
    let busy = false;

    const stopPoll = () => {
      if (pollTimer) {
        clearTimeout(pollTimer);
        pollTimer = null;
      }
    };

    const syncBtnText = () => {
      goBtn.textContent = bridgeOpt.input.checked ? '一键导入到我的剪映' : '生成剪映工程包';
      retryBtn.textContent = bridgeOpt.input.checked ? '再导入一份' : '再生成一份';
    };
    bridgeOpt.input.onchange = syncBtnText;
    packOpt.input.onchange = syncBtnText;

    const setBusy = (v) => {
      busy = v;
      goBtn.disabled = v;
      retryBtn.disabled = v;
      goBtn.style.opacity = v ? '0.6' : '1';
    };

    const appendDownloadLink = (parent, url, label) => {
      const a = el('a', label);
      a.href = url;
      a.download = '';
      a.style.cssText =
        'display:inline-flex;align-items:center;justify-content:center;height:34px;padding:0 14px;border-radius:8px;background:#18181b;color:#fff;text-decoration:none;font-size:13px;font-weight:600;width:fit-content';
      parent.append(a);
    };

    const renderJob = (job) => {
      statusBox.hidden = false;
      statusBox.replaceChildren();
      const head = el(
        'strong',
        (job.status === 'done' ? '已完成' : job.status === 'failed' ? '失败' : '进行中') +
          ' · ' +
          (job.stage || '')
      );
      head.style.cssText =
        'font-size:13.5px;color:' +
        (job.status === 'failed' ? '#b42318' : job.status === 'done' ? '#157347' : '#18181b');
      statusBox.append(head);

      if (job.status === 'done') {
        const parts = [];
        if (job.draft_name) parts.push('草稿「' + job.draft_name + '」');
        if (job.shots) parts.push(job.shots + ' 个镜头');
        if (job.duration_ms) parts.push((job.duration_ms / 1000).toFixed(1) + 's');
        if (job.narration) parts.push('含配音轨');
        if (job.music) parts.push('含 BGM 轨');
        if (job.subtitles) parts.push(job.subtitles + ' 条可编辑字幕');
        if (job.size) parts.push(formatSize(job.size));
        if (parts.length) {
          const meta = el('div', parts.join(' · '));
          meta.style.cssText = 'font-size:12.5px;color:#3f3f46';
          statusBox.append(meta);
        }
        if (job.download && !bridgeOpt.input.checked) {
          appendDownloadLink(statusBox, job.download, '下载剪映工程包（.zip）');
          const tip = el(
            'div',
            '解压后双击 install.cmd 即可自动写入剪映；首次运行包内「剪映助手-启动.cmd」后，下次即可直接网页一键导入。'
          );
          tip.style.cssText = 'font-size:12px;color:#64748b';
          statusBox.append(tip);
        }
      } else if (job.status === 'failed') {
        const err = el('div', job.error || '打包剪映草稿失败');
        err.style.cssText = 'font-size:12.5px;color:#b42318';
        statusBox.append(err);
      }
    };

    const handoffToBridge = async (job) => {
      msg.textContent = '正在推送给本机剪映助手并写入剪映草稿库…';
      const absoluteUrl = new URL(job.download, location.origin).href;
      try {
        const res = await fetch('http://127.0.0.1:' + agent.port + '/import', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ url: absoluteUrl, name: job.draft_name }),
        });
        const result = await res.json();
        if (!res.ok || !result.ok) throw new Error(result.error || '本机剪映助手导入失败');
        statusBox.hidden = false;
        statusBox.replaceChildren();
        const okHead = el('strong', '已导入到你这台电脑的剪映');
        okHead.style.cssText = 'font-size:14px;color:#157347';
        const info = el(
          'div',
          '草稿「' +
            (result.draft_name || job.draft_name) +
            '」 · ' +
            formatSize(result.size || job.size) +
            (result.launched ? ' · 剪映已自动启动' : '')
        );
        info.style.cssText = 'font-size:12.5px;color:#3f3f46';
        const tip = el('div', '在剪映首页「本地草稿」中双击该草稿即可进行二次剪辑加工。');
        tip.style.cssText = 'font-size:12px;color:#64748b';
        statusBox.append(okHead, info, tip);
        msg.textContent = '';
      } catch (err) {
        msg.textContent = '本机助手导入失败：' + err.message;
        if (job.download) {
          appendDownloadLink(statusBox, job.download, '改为手动下载工程包（.zip）');
          const tip = el('div', '下载解压后双击 install.cmd 同样可自动装入剪映。');
          tip.style.cssText = 'font-size:12px;color:#64748b';
          statusBox.append(tip);
        }
      } finally {
        setBusy(false);
        goBtn.hidden = true;
        retryBtn.hidden = false;
      }
    };

    const poll = async (jid, useBridge) => {
      stopPoll();
      try {
        const job = await UI.request(baseUrl + '/jianying-drafts/' + encodeURIComponent(jid), {
          cache: 'no-store',
        });
        if (!root.isConnected) {
          stopPoll();
          return;
        }
        renderJob(job);
        if (job.status === 'queued' || job.status === 'running') {
          msg.textContent = '正在整理分镜素材、音轨与可编辑字幕，请稍候…';
          pollTimer = setTimeout(() => poll(jid, useBridge), 1200);
          return;
        }
        if (job.status === 'done' && useBridge && job.download && agent) {
          await handoffToBridge(job);
          return;
        }
        msg.textContent = '';
        setBusy(false);
        goBtn.hidden = job.status === 'done';
        retryBtn.hidden = job.status !== 'done';
      } catch (err) {
        msg.textContent = '获取打包进度失败，正在重试：' + err.message;
        pollTimer = setTimeout(() => poll(jid, useBridge), 2500);
      }
    };

    const submit = async () => {
      if (busy) return;
      stopPoll();
      setBusy(true);
      goBtn.hidden = false;
      retryBtn.hidden = true;
      statusBox.hidden = true;
      msg.textContent = '正在提交剪映打包任务…';
      const useBridge = bridgeOpt.input.checked;
      const quality = fastOpt.input.checked ? 'preview' : 'original';

      try {
        if (useBridge) {
          agent = await detectAgent();
          if (!agent) {
            msg.textContent =
              '未检测到本机剪映助手：请先在电脑上启动「剪映助手-启动.cmd」，或切换到「生成剪映工程包」下载。';
            setBusy(false);
            return;
          }
          if (bridgeOpt.hintEl) {
            bridgeOpt.hintEl.textContent =
              '已连接：' +
              agent.info.machine +
              (agent.info.jianying ? '（已安装剪映）' : '（未检测到剪映，请先安装）');
          }
        }
        const job = await UI.request(baseUrl + '/jianying-drafts', {
          method: 'POST',
          body: { quality, name: opts?.draftName || '' },
        });
        renderJob(job);
        poll(job.id, useBridge);
      } catch (err) {
        msg.textContent = '提交失败：' + err.message;
        setBusy(false);
      }
    };

    goBtn.onclick = submit;
    retryBtn.onclick = submit;

    UI.openDrawer('导出到剪映' + (opts?.title ? ' · ' + opts.title : ''), root, [
      {
        label: '关闭',
        onclick: () => {
          stopPoll();
          UI.closeDrawer();
        },
      },
    ]);

    detectAgent().then((found) => {
      if (!root.isConnected) return;
      agent = found;
      if (found) {
        bridgeOpt.input.checked = true;
        if (bridgeOpt.hintEl) {
          bridgeOpt.hintEl.textContent =
            '已连接：' +
            found.info.machine +
            (found.info.jianying ? '（已安装剪映，可直接一键打开）' : '（未检测到剪映）');
          bridgeOpt.hintEl.style.color = '#157347';
        }
      } else {
        packOpt.input.checked = true;
        if (bridgeOpt.hintEl) {
          bridgeOpt.hintEl.textContent =
            '当前电脑未运行剪映助手（可先用下方下载工程包，运行包内「剪映助手-启动.cmd」即可启用一键直连）';
        }
      }
      syncBtnText();
    });
  }

  global.JianyingBridge = { open, detectAgent };
})(window);
