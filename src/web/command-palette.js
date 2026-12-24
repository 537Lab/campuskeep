'use strict';
/* CampusKeep 6.8 · 全局快速检索 (⌘K / Ctrl+K)
 * 聚焦真实学习痛点：秒搜课件 PDF 直开、准确查看作业提交状态与截止倒计时、直达公告与课程。 */
(function () {
  let activeIndex = 0;
  let currentItems = [];

  function isWindowsPlatform() {
    if (typeof window.CK?.isWindowsPlatform === 'function') return window.CK.isWindowsPlatform();
    const plat = String(window.CK?.state?.()?.application?.platform || '').toLowerCase();
    return plat === 'windows' || plat === 'win32' || navigator.platform?.toLowerCase().includes('win');
  }

  function shortcutLabel() {
    return isWindowsPlatform() ? 'Ctrl+K' : '⌘K';
  }

  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function cleanCode(raw) {
    const text = String(raw || '').trim();
    const m = text.match(/^\d{4,6}([A-Za-z]{2,6}\d{3,5}[A-Za-z]?)$/);
    return m ? m[1] : text;
  }

  function courseLabel(c) {
    const code = cleanCode(c.course_code || c.code || c.course || '');
    const rawName = String(c.course_name || c.name || '').replace(/^\d{4,6}([A-Za-z]{2,6}\d{3,5}[A-Za-z]?)\s*[-·:：]?\s*/, '').trim();
    if (code && rawName && rawName.toLowerCase().startsWith(code.toLowerCase())) return rawName;
    return code && rawName ? `${code} · ${rawName}` : (rawName || code || '课程');
  }

  function taskMeta(t, info) {
    const course = cleanCode(t.course || '个人');
    if (info) {
      const dueStr = info.dueMs && typeof window.CK?.fmtDate === 'function' ? ` · ${window.CK.fmtDate(info.dueMs)}` : '';
      return `${course} · ${info.pillText}${info.isSubmitted ? '' : dueStr}`;
    }
    const raw = t.canvas_status?.raw || {};
    const st = (t.canvas_status?.state && t.canvas_status.state !== 'unknown')
      ? t.canvas_status.state
      : String(raw.workflow_state || '').toLowerCase();
    const submitted = ['submitted', 'graded', 'excused'].includes(st) || Boolean(raw.submitted_at) || (typeof raw.attempt === 'number' && raw.attempt > 0);
    return `${course} · ${t.kind === 'manual' ? '个人' : (submitted ? '已提交' : '待交')}`;
  }

  function collectCommands(queryText) {
    const q = String(queryText || '').trim().toLowerCase();
    const state = window.CK?.state?.();

    const quickActions = [
      { id: 'act:new-task', group: '快捷操作', title: '新建个人待办', meta: '', kbd: 'N', run: () => window.CK.openNewTask() },
      { id: 'act:timetable', group: '快捷操作', title: '打开周课表', meta: '', kbd: 'C', run: () => { location.hash = 'timetable'; } },
      { id: 'act:ics', group: '快捷操作', title: '导出到系统日历', meta: '', kbd: 'I', run: () => window.CK.downloadCalendar('both') },
      { id: 'act:theme', group: '快捷操作', title: document.documentElement.dataset.theme === 'dark' ? '切换浅色外观' : '切换深色外观', meta: '', kbd: 'T', run: () => window.CK.toggleTheme() },
      { id: 'act:settings', group: '快捷操作', title: '打开设置', meta: '', kbd: '4', run: () => { location.hash = 'settings'; } },
    ];

    if (!state) return quickActions;

    // 空输入：直接给学生最常用的「即将截止待交作业 + 课程直达 + 快捷操作」
    if (!q) {
      const out = [];
      const pendingTasks = (state.tasks || [])
        .map((t) => ({ t, info: window.CK?.classifyTask?.(t) }))
        .filter((x) => x.info && (x.info.bucket === 'upcoming' || x.info.bucket === 'overdue'))
        .sort((a, b) => (a.info.dueMs ?? Infinity) - (b.info.dueMs ?? Infinity))
        .slice(0, 5);
      for (const { t, info } of pendingTasks) {
        out.push({
          id: 'task:' + t.key,
          group: '近期作业',
          title: t.title || '未命名作业',
          meta: taskMeta(t, info),
          kbd: '打开',
          run: () => window.CK.openTask(t.key),
        });
      }
      for (const c of (state.courses || []).slice(0, 8)) {
        const sc = c.scope || '';
        out.push({
          id: 'course:' + sc,
          group: '课程',
          title: courseLabel(c),
          meta: c.term?.name || '',
          kbd: '进入',
          run: () => { location.hash = 'course?id=' + encodeURIComponent(sc); },
        });
      }
      return [...out, ...quickActions];
    }

    const terms = q.split(/\s+/).filter(Boolean);
    const match = (hay) => terms.every((w) => hay.includes(w));
    const hits = [];

    // 1. 课程
    const labels = new Map();
    for (const c of state.courses || []) {
      const sc = c.scope || '';
      const title = courseLabel(c);
      labels.set(sc, title);
      const hay = `${title} ${c.course_code || ''} ${c.code || ''}`.toLowerCase();
      if (match(hay)) {
        hits.push({
          id: 'course:' + sc,
          group: '课程',
          title,
          meta: c.term?.name || '',
          kbd: '进入',
          score: 100,
          run: () => { location.hash = 'course?id=' + encodeURIComponent(sc); },
        });
      }
    }

    // 2. 课件（优先匹配本地已就绪的 PDF / 讲义，直接回车秒开）
    const seenFiles = new Set();
    const fileHits = [];
    for (const f of (state.local_files?.entries || [])) {
      if (!f.key || seenFiles.has(f.key)) continue;
      seenFiles.add(f.key);
      const name = f.name || f.filename || '课件';
      const code = cleanCode(f.course || '');
      const hay = `${name} ${f.filename || ''} ${code} ${labels.get(f.scope) || ''} ${f.folder_path || ''}`.toLowerCase();
      if (!match(hay)) continue;
      const avail = f.status === 'AVAILABLE';
      const isDoc = /\.(pdf|pptx?|docx?|md|txt|ipynb)$/i.test(name);
      fileHits.push({
        id: 'file:' + f.key,
        group: '课件',
        title: name,
        meta: `${code}${f.folder_path && f.folder_path !== '课程文件' ? ' · ' + f.folder_path : ''} · ${avail ? '本机' : '未下载'}`,
        kbd: avail ? '直开' : '获取',
        score: (avail ? 70 : 40) + (isDoc ? 12 : 0),
        run: () => window.CK.openFile(f.key),
      });
    }
    fileHits.sort((a, b) => b.score - a.score);
    hits.push(...fileHits.slice(0, 14));

    // 3. 作业（待交排在已提交前面，提交状态 100% 准确）
    const taskHits = [];
    for (const t of state.tasks || []) {
      const info = window.CK?.classifyTask?.(t);
      const meta = taskMeta(t, info);
      const hay = `${t.title || ''} ${meta}`.toLowerCase();
      if (!match(hay)) continue;
      const isPending = info && (info.bucket === 'upcoming' || info.bucket === 'overdue');
      taskHits.push({
        id: 'task:' + t.key,
        group: '作业',
        title: t.title || '未命名作业',
        meta,
        kbd: '打开',
        score: isPending ? 90 : 55,
        run: () => window.CK.openTask(t.key),
      });
    }
    taskHits.sort((a, b) => b.score - a.score);
    hits.push(...taskHits.slice(0, 10));

    // 4. 课程公告与动态（支持搜正文关键词）
    let newsCount = 0;
    for (const n of (state.activities || state.news || [])) {
      const code = cleanCode(n.course || '');
      const hay = `${n.title || ''} ${code} ${String(n.text || '')}`.toLowerCase();
      if (!match(hay)) continue;
      hits.push({
        id: 'news:' + n.key,
        group: '动态',
        title: n.title || '课程动态',
        meta: `${code} · ${n.read ? '已读' : '未读'}`,
        kbd: '阅读',
        score: n.read ? 30 : 50,
        run: () => window.CK.openNews(n.key),
      });
      if (++newsCount >= 6) break;
    }

    // 5. 快捷操作
    for (const a of quickActions) {
      if (match(`${a.group} ${a.title}`.toLowerCase())) hits.push({ ...a, score: 20 });
    }

    // 按分组保留整洁顺序：课程 → 作业 → 课件 → 动态 → 快捷操作
    const order = { '课程': 0, '作业': 1, '课件': 2, '动态': 3, '快捷操作': 4 };
    return hits.sort((a, b) => (order[a.group] ?? 9) - (order[b.group] ?? 9) || (b.score || 0) - (a.score || 0)).slice(0, 26);
  }

  function renderPaletteList(dialog) {
    const listEl = dialog.querySelector('#cmdk-list');
    const inputEl = dialog.querySelector('#cmdk-input');
    currentItems = collectCommands(inputEl?.value || '');
    if (activeIndex >= currentItems.length) activeIndex = Math.max(0, currentItems.length - 1);

    inputEl.removeAttribute('aria-activedescendant');
    if (!currentItems.length) {
      listEl.innerHTML = '<div class="cmdk-empty" role="status">没有匹配结果</div>';
      return;
    }

    let html = '';
    let lastGroup = '';
    currentItems.forEach((item, idx) => {
      if (item.group !== lastGroup) {
        lastGroup = item.group;
        html += `<div class="cmdk-group-title">${esc(lastGroup)}</div>`;
      }
      html += `<button type="button" class="cmdk-item${idx === activeIndex ? ' active' : ''}" id="cmdk-option-${idx}" data-cmdk-idx="${idx}" role="option" aria-selected="${idx === activeIndex}">
        <span class="cmdk-item-main">
          <strong>${esc(item.title)}</strong>
          ${item.meta ? `<small>${esc(item.meta)}</small>` : ''}
        </span>
        <kbd>${esc(item.kbd)}</kbd>
      </button>`;
    });
    listEl.innerHTML = html;
    inputEl.setAttribute('aria-activedescendant', 'cmdk-option-' + activeIndex);
  }

  function closePalette() {
    const dialog = document.getElementById('cmdk-dialog');
    if (dialog?.open) dialog.close();
  }

  function executeIndex(idx) {
    const item = currentItems[idx];
    if (!item) return;
    closePalette();
    setTimeout(() => item.run(), 10);
  }

  function openPalette() {
    const dialog = document.getElementById('cmdk-dialog');
    if (!dialog) return;
    activeIndex = 0;
    dialog.innerHTML = `
      <div class="cmdk-box">
        <div class="cmdk-search-row">
          <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
          <input id="cmdk-input" type="search" placeholder="直达课件 PDF、作业、公告或课程…" autocomplete="off" spellcheck="false" role="combobox" aria-label="搜索课件、作业、公告或课程" aria-autocomplete="list" aria-controls="cmdk-list" aria-expanded="true">
          <button type="button" class="modal-close-btn" data-cmdk-close aria-label="关闭搜索" title="关闭搜索（Esc）">×</button>
        </div>
        <div id="cmdk-list" class="cmdk-list" role="listbox" aria-label="搜索结果"></div>
        <div class="cmdk-foot">
          <span>↑↓ 选择</span>
          <span>Enter 打开</span>
          <span>${esc(shortcutLabel())}</span>
        </div>
      </div>
    `;
    if (!dialog.open) dialog.showModal();
    renderPaletteList(dialog);
    const inputEl = dialog.querySelector('#cmdk-input');
    inputEl?.focus();
    inputEl?.addEventListener('input', () => {
      activeIndex = 0;
      renderPaletteList(dialog);
    });
  }

  document.addEventListener('click', (e) => {
    const trigger = e.target.closest('#cmdk-trigger');
    if (trigger) {
      e.preventDefault();
      openPalette();
      return;
    }
    if (e.target.closest('[data-cmdk-close]')) {
      closePalette();
      return;
    }
    const itemBtn = e.target.closest('[data-cmdk-idx]');
    if (itemBtn) {
      executeIndex(Number(itemBtn.dataset.cmdkIdx));
      return;
    }
    const dialog = document.getElementById('cmdk-dialog');
    if (dialog?.open && e.target === dialog) {
      closePalette();
    }
  });

  document.addEventListener('keydown', (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    const dialog = document.getElementById('cmdk-dialog');
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (dialog?.open) closePalette();
      else openPalette();
      return;
    }
    if (!dialog?.open) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      closePalette();
      return;
    }
    if (e.target !== dialog.querySelector('#cmdk-input')) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!currentItems.length) return;
      const previous = dialog.querySelector('#cmdk-option-' + activeIndex);
      previous.classList.remove('active');
      previous.setAttribute('aria-selected', 'false');
      const delta = e.key === 'ArrowDown' ? 1 : -1;
      activeIndex = (activeIndex + delta + currentItems.length) % currentItems.length;
      const next = dialog.querySelector('#cmdk-option-' + activeIndex);
      next.classList.add('active');
      next.setAttribute('aria-selected', 'true');
      e.target.setAttribute('aria-activedescendant', next.id);
      next.scrollIntoView({ block: 'nearest' });
      return;
    }
    if (e.key === 'Enter') {
      e.preventDefault();
      executeIndex(activeIndex);
    }
  });

  window.CKCommandPalette = { open: openPalette, close: closePalette, shortcutLabel };
})();
