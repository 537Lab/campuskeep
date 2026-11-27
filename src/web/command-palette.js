'use strict';
/* CampusKeep 6.0 · Raycast 风格全局命令面板 (⌘K / Ctrl+K)
 * 严格零内联样式，所有事件通过授权回调与 DOM API 绑定。 */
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

  function collectCommands(queryText) {
    const q = String(queryText || '').trim().toLowerCase();
    const state = window.CK?.state?.();
    const items = [];

    const actions = [
      { id: 'act:new-task', group: '快捷动作', title: '新建个人学习待办', meta: '仅写入本机个人计划，不影响 Canvas', kbd: 'N', run: () => window.CK.openNewTask() },
      { id: 'act:board', group: '快捷动作', title: '切换到四列进度看板视图', meta: '待处理 / 进行中 / 待核对 / 个人完成 一目了然', kbd: 'B', run: () => window.CK.openTasksBoard() },
      { id: 'act:ics', group: '快捷动作', title: '导出标准学术日历 (.ics)', meta: '支持 Apple 日历 / Outlook / Google Calendar', kbd: 'I', run: () => window.CK.downloadCalendar('both') },
      { id: 'act:theme', group: '快捷动作', title: document.documentElement.dataset.theme === 'dark' ? '切换为 Studio Frost 浅色画室' : '切换为 Midnight Obsidian 深色模式', meta: '即时切换并保存到本机偏好', kbd: 'T', run: () => window.CK.toggleTheme() },
      { id: 'act:archive', group: '快捷动作', title: '打包并导出离线学期档案', meta: '生成 SHA-256 校验包 + 零外链静态网页 + ZIP', kbd: 'E', run: () => { location.hash = 'settings?section=archive'; } },
      { id: 'act:overview', group: '页面跳转', title: '今天指挥台', meta: 'DDL 脉搏 · 今日安排 · 课程动态', kbd: '1', run: () => { location.hash = 'overview'; } },
      { id: 'act:tasks', group: '页面跳转', title: '任务与个人计划（清单 / 看板）', meta: '查看来源义务、个人进度与待核对记录', kbd: '2', run: () => { location.hash = 'tasks'; } },
      { id: 'act:news', group: '页面跳转', title: '变更与公告动态', meta: '追踪 DDL 日期前后变化与课程公告', kbd: '3', run: () => { location.hash = 'news'; } },
      { id: 'act:files', group: '页面跳转', title: '课程资料库', meta: '搜索已缓存课件、讲义与原件', kbd: '4', run: () => { location.hash = 'files'; } },
      { id: 'act:settings', group: '页面跳转', title: '设置与离线学期档案', meta: '外观、Canvas 连接与本地目录', kbd: '5', run: () => { location.hash = 'settings'; } },
    ];
    for (const a of actions) items.push(a);

    if (state) {
      for (const c of state.courses || []) {
        const sc = c.scope || '';
        items.push({
          id: 'course:' + sc,
          group: '课程空间',
          title: c.course_name || c.name || c.code || sc,
          meta: (c.code || '') + (c.term?.name ? ' · ' + c.term.name : ''),
          kbd: '课程',
          run: () => { location.hash = 'course?id=' + encodeURIComponent(sc); },
        });
      }

      for (const t of state.tasks || []) {
        const v = t.task_view || {};
        items.push({
          id: 'task:' + t.key,
          group: '作业与待办',
          title: t.title || '未命名任务',
          meta: `${t.course || '个人'} · ${t.kind === 'manual' ? '个人待办' : (v.canvas_label || 'Canvas 记录')}`,
          kbd: '打开',
          run: () => window.CK.openTask(t.key),
        });
      }

      const seenFiles = new Set();
      for (const f of (state.local_files?.entries || []).slice(0, 60)) {
        if (!f.key || seenFiles.has(f.key)) continue;
        seenFiles.add(f.key);
        items.push({
          id: 'file:' + f.key,
          group: '本机课件原件',
          title: f.name || f.filename || '课程文件',
          meta: `${f.course || ''} · ${f.status === 'AVAILABLE' ? '本机已缓存，可直接打开' : '元数据记录'}`,
          kbd: f.status === 'AVAILABLE' ? '打开' : '查看',
          run: () => window.CK.openFile(f.key),
        });
      }

      for (const n of (state.activities || state.news || []).slice(0, 30)) {
        items.push({
          id: 'news:' + n.key,
          group: '公告与变更',
          title: n.title || '课程动态',
          meta: `${n.course || ''} · ${n.read ? '已读' : '未读'}`,
          kbd: '阅读',
          run: () => window.CK.openNews(n.key),
        });
      }
    }

    if (!q) return items.slice(0, 18);
    const terms = q.split(/\s+/).filter(Boolean);
    return items.filter((item) => {
      const hay = `${item.group} ${item.title} ${item.meta}`.toLowerCase();
      return terms.every((w) => hay.includes(w));
    }).slice(0, 20);
  }

  function renderPaletteList(dialog) {
    const listEl = dialog.querySelector('#cmdk-list');
    const inputEl = dialog.querySelector('#cmdk-input');
    currentItems = collectCommands(inputEl?.value || '');
    if (activeIndex >= currentItems.length) activeIndex = Math.max(0, currentItems.length - 1);

    if (!currentItems.length) {
      listEl.innerHTML = '<div class="cmdk-empty">没有找到匹配的任务、课程或本机课件。</div>';
      return;
    }

    let html = '';
    let lastGroup = '';
    currentItems.forEach((item, idx) => {
      if (item.group !== lastGroup) {
        lastGroup = item.group;
        html += `<div class="cmdk-group-title">${esc(lastGroup)}</div>`;
      }
      html += `<button type="button" class="cmdk-item${idx === activeIndex ? ' active' : ''}" data-cmdk-idx="${idx}" role="option" aria-selected="${idx === activeIndex}">
        <span class="cmdk-item-main">
          <strong>${esc(item.title)}</strong>
          <small>${esc(item.meta)}</small>
        </span>
        <kbd>${esc(item.kbd)}</kbd>
      </button>`;
    });
    listEl.innerHTML = html;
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
          <input id="cmdk-input" type="search" placeholder="搜作业、课程、课件原件，或输入「深色」「导出」「新建」…" autocomplete="off" spellcheck="false">
          <kbd class="cmdk-esc">ESC</kbd>
        </div>
        <div id="cmdk-list" class="cmdk-list" role="listbox"></div>
        <div class="cmdk-foot">
          <span>↑↓ 移动选择</span>
          <span>Enter 立即执行</span>
          <span>${esc(shortcutLabel())} 随时呼出</span>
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
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (currentItems.length) {
        activeIndex = (activeIndex + 1) % currentItems.length;
        renderPaletteList(dialog);
        dialog.querySelector('.cmdk-item.active')?.scrollIntoView({ block: 'nearest' });
      }
      return;
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (currentItems.length) {
        activeIndex = (activeIndex - 1 + currentItems.length) % currentItems.length;
        renderPaletteList(dialog);
        dialog.querySelector('.cmdk-item.active')?.scrollIntoView({ block: 'nearest' });
      }
      return;
    }
    if (e.key === 'Enter') {
      e.preventDefault();
      executeIndex(activeIndex);
    }
  });

  window.CKCommandPalette = { open: openPalette, close: closePalette, shortcutLabel };
})();
