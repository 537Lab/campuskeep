'use strict';
/* CampusKeep 6.4 · 全局快速搜索面板 (⌘K / Ctrl+K)
 * 严守零内联样式，直接定位课件、待交作业、动态与快捷动作。 */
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

  function collectCommands(queryText) {
    const q = String(queryText || '').trim().toLowerCase();
    const state = window.CK?.state?.();
    const items = [];

    const actions = [
      { id: 'act:due', group: '页面', title: '待交作业', meta: '即将截止与漏交清单', kbd: '1', run: () => { location.hash = 'due'; } },
      { id: 'act:files', group: '页面', title: '本地资料库', meta: '按课程文件夹与分类快速打开课件', kbd: '2', run: () => { location.hash = 'files'; } },
      { id: 'act:news', group: '页面', title: '课程动态', meta: '关键信息提炼与 AI 中文总结', kbd: '3', run: () => { location.hash = 'news'; } },
      { id: 'act:settings', group: '页面', title: '设置（AI 总结 / 本地目录 / 云盘导出）', meta: '配置翻译模型与离线档案', kbd: '4', run: () => { location.hash = 'settings'; } },
      { id: 'act:open-dir', group: '快捷动作', title: '打开本地课程文件夹', meta: '在系统文件管理器中查看全部已同步课件', kbd: 'F', run: () => window.CK.openCoursesFolder() },
      { id: 'act:new-task', group: '快捷动作', title: '新建个人待办', meta: '仅保存在本机', kbd: 'N', run: () => window.CK.openNewTask() },
      { id: 'act:ics', group: '快捷动作', title: '导出日历 (.ics)', meta: '导入 Apple 日历 / Google Calendar / Outlook', kbd: 'I', run: () => window.CK.downloadCalendar('both') },
      { id: 'act:theme', group: '快捷动作', title: document.documentElement.dataset.theme === 'dark' ? '切换浅色外观' : '切换深色外观', meta: '即时切换并保存', kbd: 'T', run: () => window.CK.toggleTheme() },
    ];
    for (const a of actions) items.push(a);

    if (state) {
      for (const c of state.courses || []) {
        const sc = c.scope || '';
        const code = cleanCode(c.course_code || c.code || sc);
        items.push({
          id: 'course:' + sc,
          group: '课程',
          title: `${code} · ${c.course_name || c.name || code}`,
          meta: c.term?.name || '',
          kbd: '进入',
          run: () => { location.hash = 'course?id=' + encodeURIComponent(sc); },
        });
      }

      for (const t of state.tasks || []) {
        const st = t.canvas_status?.state || '';
        const label = t.kind === 'manual' ? '个人' : (['submitted', 'graded', 'excused'].includes(st) ? '已提交' : '未提交');
        items.push({
          id: 'task:' + t.key,
          group: '作业',
          title: t.title || '未命名作业',
          meta: `${cleanCode(t.course || '个人')} · ${label}`,
          kbd: '打开',
          run: () => window.CK.openTask(t.key),
        });
      }

      const seenFiles = new Set();
      for (const f of (state.local_files?.entries || [])) {
        if (!f.key || seenFiles.has(f.key)) continue;
        seenFiles.add(f.key);
        const name = f.name || f.filename || '课件';
        const meta = `${cleanCode(f.course || '')}${f.folder_path ? ' · ' + f.folder_path : ''} · ${f.status === 'AVAILABLE' ? '本机' : '未下载'}`;
        if (!q && seenFiles.size > 40) continue;
        items.push({
          id: 'file:' + f.key,
          group: '课件',
          title: name,
          meta,
          kbd: f.status === 'AVAILABLE' ? '打开' : '获取',
          run: () => window.CK.openFile(f.key),
        });
      }

      for (const n of (state.activities || state.news || []).slice(0, 40)) {
        items.push({
          id: 'news:' + n.key,
          group: '动态',
          title: n.title || '课程动态',
          meta: `${cleanCode(n.course || '')} · ${n.read ? '已读' : '未读'}`,
          kbd: '阅读',
          run: () => window.CK.openNews(n.key),
        });
      }
    }

    if (!q) return items.slice(0, 16);
    const terms = q.split(/\s+/).filter(Boolean);
    return items.filter((item) => {
      const hay = `${item.group} ${item.title} ${item.meta}`.toLowerCase();
      return terms.every((w) => hay.includes(w));
    }).slice(0, 24);
  }

  function renderPaletteList(dialog) {
    const listEl = dialog.querySelector('#cmdk-list');
    const inputEl = dialog.querySelector('#cmdk-input');
    currentItems = collectCommands(inputEl?.value || '');
    if (activeIndex >= currentItems.length) activeIndex = Math.max(0, currentItems.length - 1);

    if (!currentItems.length) {
      listEl.innerHTML = '<div class="cmdk-empty">没有匹配结果</div>';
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
          ${item.meta ? `<small>${esc(item.meta)}</small>` : ''}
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
          <input id="cmdk-input" type="search" placeholder="搜索课件文件名、作业、课程或动态…" autocomplete="off" spellcheck="false">
          <kbd class="cmdk-esc">ESC</kbd>
        </div>
        <div id="cmdk-list" class="cmdk-list" role="listbox"></div>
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
