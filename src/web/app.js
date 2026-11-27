'use strict';
/* CampusKeep 6.0 · Atelier 统一应用核心
 * 架构原则：零补丁叠加、严守来源事实与个人计划分离、CSP 零内联脚本/样式。 */
(function () {
  let S = null;
  let routeState = { page: 'overview', q: new URLSearchParams() };
  let taskViewTab = 'pending';
  let taskSearch = '';
  let taskCourseFilter = '';
  let taskSourceFilter = 'all';
  let taskPersonalFilter = 'all';
  let taskSort = 'personal';
  let batchMode = false;
  let selectedTaskKeys = new Set();

  let newsFilter = 'all';
  let fileSearch = '';
  let fileCourseFilter = '';
  let fileOnlyAvail = false;

  let drawer = null; // { kind: 'task'|'news', key }
  let drawerTab = 'read';
  let draftState = null; // { key, dirty, baselineRevision, timer }
  const workspaceScroll = new Map();

  let archivePreviewData = null;
  let archivePreviewLoading = false;
  let archiveExportBusy = false;
  let archiveLastResult = null;
  let archiveSelectedScopes = null;
  let archiveIncludeFiles = true;
  let archiveIncludeNotes = true;
  let archiveCreateZip = true;

  let loading = false;
  let refreshPromise = null;
  let stateRequestSequence = 0;
  let stateObservationWatermark = 0;
  let startupRenderFailed = false;
  let toastTimer = null;
  let localThemeOverride = null;
  let lastSingleUndo = null;
  let selectedPulseDate = '';
  let expandTodayPlans = false;
  let taskLayoutMode = 'list'; // 'list' | 'board'
  let focusSession = null; // { key, title, course, tone, minutes, remainingSec, running, timer }
  let syncPollTimer = null;

  const ERROR_LABELS = {
    sync_mode_invalid: '请先在同步中心选择课程与同步范围',
    sync_consent_required: '本次联网同步需要你的明确确认',
    sync_scope_invalid: '请先在课程管理中勾选至少一门课程',
    sync_already_running: '当前已有同步任务在进行，请稍候',
    desktop_sync_unavailable: '请先配置学校 Canvas 域名并关联凭据',
    canvas_setup_consent_required: '保存 Canvas 域名需要确认',
    canvas_origin_invalid: '请输入有效的 HTTPS 学校 Canvas 域名',
    canvas_existing_workspace_origin_locked: '当前工作区已绑定既定 Canvas 域名',
    existing_canvas_connection_unavailable: '本机钥匙串暂未找到可复用的旧版凭据',
    credential_authorization_required: '需要在系统钥匙串弹窗中允许读取凭据',
    credential_access_denied: '未授予钥匙串读取权限',
    credential_access_cancelled: '已取消钥匙串授权',
    credential_missing: '请先配置 Canvas Access Token',
    credential_unavailable: '当前凭据暂不可用，请重新填写或授权',
    file_consent_required: '更新目录需先选择课程并确认',
    download_consent_required: '请先勾选确认获取该课件',
    download_file_unavailable: '该课件不在当前已选课程范围内或不可获取',
    demo_external_capability_disabled: '演示模式不连接外部网络',
    missing_workbench_token: '本机服务尚未就绪，请重连后再试',
  };

  function humanError(err) {
    const code = typeof err === 'string' ? err : (err?.message || '操作未完成');
    return ERROR_LABELS[code] || code;
  }

  const $ = (s) => document.querySelector(s);
  const E = (x) => String(x ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));

  const TASK_STATUS_LABELS = {
    todo: '待处理',
    doing: '进行中',
    waiting: '等待核对',
    done: '个人已完成',
    archived: '已归档',
  };

  function isWindowsPlatform() {
    const plat = String(S?.application?.platform || S?.runtime?.platform || '').toLowerCase();
    return plat === 'windows' || plat === 'win32' || navigator.platform?.toLowerCase().includes('win');
  }

  function revealAppName() {
    return isWindowsPlatform() ? '资源管理器' : 'Finder';
  }

  function toast(text) {
    const el = $('#toast');
    if (!el) return;
    el.textContent = text;
    el.classList.add('is-visible');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.classList.remove('is-visible'); }, 3800);
  }

  function ts(v) {
    if (v === null || v === undefined || v === '') return null;
    const n = typeof v === 'number' ? v * 1000 : Date.parse(v);
    return Number.isFinite(n) ? n : null;
  }

  function fmtDate(v, withTime = true) {
    const n = ts(v);
    if (n === null) return '未提供';
    return new Date(n).toLocaleString('zh-CN', withTime
      ? { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }
      : { month: 'numeric', day: 'numeric' });
  }

  function fmtFullDate(v) {
    const n = ts(v);
    if (n === null) return '未提供';
    return new Date(n).toLocaleString('zh-CN', {
      year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
    });
  }

  function fmtDateInputValue(epochMs) {
    if (epochMs === null || epochMs === undefined) return '';
    const d = new Date(epochMs);
    const pad = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function fmtSize(bytes) {
    if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) return '—';
    if (bytes >= 1048576) return `${(bytes / 1048576).toFixed(1)} MB`;
    return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  }

  function safeUrl(url) {
    const raw = String(url || '').trim();
    if (!/^https?:\/\//i.test(raw)) return '';
    return raw;
  }

  function safeLink(url, label) {
    const href = safeUrl(url);
    if (!href) return '';
    return `<a class="btn btn-sm btn-soft" href="${E(href)}" target="_blank" rel="noopener noreferrer">${E(label)}</a>`;
  }

  // ==================== Data Accessors ====================
  const courses = () => S?.courses || [];
  const tasks = () => S?.tasks || [];
  const activities = () => S?.activities || S?.news || S?.news_timeline || [];
  const fileEntries = () => S?.local_files?.entries || [];

  function scopeOf(item) {
    return item?.scope || item?.course_scope || (item?.kind === 'manual' ? '' : String(item?.source_key || item?.key || '').replace(/^notice\//, '').split('/')[0]);
  }

  function courseRecord(item) {
    const sc = scopeOf(item);
    return courses().find((c) => scopeOf(c) === sc) || item;
  }

  function courseToneMap() {
    const map = new Map();
    courses().forEach((c, idx) => map.set(scopeOf(c), String(idx % 6)));
    return map;
  }

  function toneFor(item) {
    const map = courseToneMap();
    const sc = scopeOf(item);
    return map.get(sc) || '4';
  }

  function courseCode(item) {
    const c = courseRecord(item);
    return String(c?.course_code || c?.code || c?.course || item?.course || '个人');
  }

  function courseFullTitle(item) {
    const c = courseRecord(item);
    return String(c?.course_name || c?.name || courseCode(c));
  }

  function taskView(t) {
    return t?.task_view || {};
  }

  function taskTarget(t) {
    if (t?.personal_due !== null && t?.personal_due !== undefined) return t.personal_due;
    if (t?.personal_due_override) return t.personal_due_override;
    if (t?.kind === 'manual' && t?.due_epoch) return t.due_epoch;
    return null;
  }

  function hasPersonalPlan(t) {
    const v = taskView(t);
    return Boolean(v.personal_remaining) && (t.kind === 'manual' || taskTarget(t) !== null || ['doing', 'waiting'].includes(t.status) || t.personal_progress_explicit === true);
  }

  function sourceClaimCurrent(t) {
    const c = t?.canvas_status || {};
    const at = ts(c.observed_at);
    return Boolean(c.current && at !== null && Date.now() - at >= -300000 && Date.now() - at <= 21600000);
  }

  function canvasStatusPill(t) {
    if (t.kind === 'manual') return { text: '个人任务', cls: 'is-plan' };
    const c = t.canvas_status || {};
    const v = taskView(t);
    const fresh = sourceClaimCurrent(t);
    let text = v.canvas_label || c.label || '状态待核对';
    let needsVerify = Boolean(v.needs_verification);
    if (c.current && !fresh) {
      needsVerify = true;
      if (c.state === 'unsubmitted') text = '待核对 · 上次未提交';
      else if (c.needs_resubmission) text = '待核对 · 曾要求重交';
      else if (['submitted', 'graded', 'excused'].includes(c.state)) text = '待核对 · 历史回执';
    }
    let cls = '';
    if (needsVerify) cls = 'is-warn';
    else if (v.received || ['graded', 'excused', 'submitted'].includes(c.state)) cls = 'is-good';
    else if (v.source_obligation || c.state === 'unsubmitted') cls = 'is-danger';
    return { text, cls };
  }

  function canvasDueText(t, full = false) {
    if (t.kind === 'manual') return { label: '个人待办', text: '无官方截止', isDueHot: false };
    const proven = t.deadline_authoritative === true;
    const rawDue = t.source_due_at || t.recorded_source_due_at || t.source_due;
    const n = ts(rawDue);
    const fmt = full ? fmtFullDate : fmtDate;
    if (proven && n !== null) {
      const diffHours = (n - Date.now()) / 3600000;
      return { label: 'Canvas 正式截止', text: fmt(rawDue), isDueHot: diffHours <= 48 && !taskView(t).received };
    }
    if (n !== null) {
      return { label: t.demo ? '演示截止参考' : '上次记录截止', text: fmt(rawDue), isDueHot: false };
    }
    return { label: '正式截止', text: t.canvas_due_state === 'none' ? '未设截止' : '日期待核实', isDueHot: false };
  }

  function primaryFileFor(t) {
    const list = (t?.local_files?.entries || []).filter((f) => f.key && !['AMBIGUOUS', 'UNSAFE_PATH'].includes(f.status));
    return list.find((f) => f.status === 'AVAILABLE' && /\.pdf$/i.test(f.name || ''))
      || list.find((f) => f.status === 'AVAILABLE')
      || list[0]
      || null;
  }

  function dueDaysText(t) {
    const raw = t.kind === 'manual' ? taskTarget(t) : (t.source_due_at || t.recorded_source_due_at || t.source_due);
    const n = ts(raw);
    if (n === null) return '';
    const diffHours = Math.round((n - Date.now()) / 3600000);
    if (diffHours < 0) return `已过 ${Math.abs(Math.round(diffHours / 24))} 天`;
    if (diffHours < 24) return `${Math.max(1, diffHours)} 小时内`;
    return `${Math.round(diffHours / 24)} 天后`;
  }

  // ==================== Theme Engine ====================
  function currentThemeChoice() {
    return localThemeOverride || S?.workspace_preferences?.theme || S?.ui_preferences?.appearance || 'light';
  }

  function resolveTheme(choice) {
    if (choice === 'dark') return 'dark';
    if (choice === 'system' && window.matchMedia?.('(prefers-color-scheme: dark)').matches) return 'dark';
    return 'light';
  }

  function applyTheme(choice = currentThemeChoice()) {
    const resolved = resolveTheme(choice);
    document.documentElement.dataset.theme = resolved === 'dark' ? 'dark' : 'light';
    const btn = $('#theme-toggle');
    if (btn) {
      btn.title = resolved === 'dark' ? '当前 Midnight 深色 · 点击切回 Studio 浅色' : '当前 Studio 浅色 · 点击切换 Midnight 深色';
      btn.innerHTML = resolved === 'dark'
        ? '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/></svg>'
        : '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>';
    }
  }

  async function toggleTheme() {
    const resolved = document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
    const next = resolved === 'dark' ? 'light' : 'dark';
    localThemeOverride = next;
    applyTheme(next);
    try {
      await api({ action: 'workspace_preferences', theme: next });
      await refresh();
      toast(next === 'dark' ? '已切换为 Midnight Obsidian 深色主题' : '已切换为 Studio Frost 浅色画室');
    } catch {
      toast(next === 'dark' ? '已切换为深色预览' : '已切换为浅色预览');
    }
  }

  // ==================== Networking & State Concurrency ====================
  async function confirmLocalMutation() {
    stateObservationWatermark = ++stateRequestSequence;
    if (refreshPromise) await refreshPromise;
  }

  async function localJSON(url, options = {}) {
    const { timeoutMs = 15000, ...rest } = options;
    const seq = url === '/api/state' ? ++stateRequestSequence : 0;
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    try {
      const response = await fetch(url, { cache: 'no-store', signal: ctrl.signal, ...rest });
      const value = await response.json();
      if (seq && response.ok) {
        if (seq < stateObservationWatermark) throw Error('superseded_local_state');
        stateObservationWatermark = seq;
      }
      return { response, value };
    } finally {
      clearTimeout(timer);
    }
  }

  async function api(body) {
    if (!S?.token) throw Error('missing_workbench_token');
    const timeoutMs = body.action === 'authorize_canvas_access' ? 120000 : 20000;
    const { response, value } = await localJSON('/api/action', {
      timeoutMs,
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Canvas-Study-Token': S.token,
      },
      body: JSON.stringify(body),
    });
    if (!response.ok) throw Error(value?.error || 'action_failed');
    return value;
  }

  function pageDidRender() {
    if (window.campuskeepPageReady) return;
    window.campuskeepPageReady = true;
    window.webkit?.messageHandlers?.campuskeepPage?.postMessage('ready');
  }

  async function refresh() {
    if (refreshPromise) return refreshPromise;
    loading = true;
    refreshPromise = (async () => {
      try {
        const { response, value } = await localJSON('/api/state');
        if (!response.ok) throw Error(value?.error || 'state_failed');
        S = value;
        startupRenderFailed = false;
        applyTheme();
        renderAll();
        pageDidRender();
      } catch (err) {
        if (err?.message === 'superseded_local_state') return;
        startupRenderFailed = !S;
        const banner = $('#banner');
        if (banner) {
          banner.innerHTML = `<div class="notice-banner is-warn"><span>本机服务暂时未响应，你的笔记与本地资料安全保存在本机。</span><button type="button" id="refresh" class="btn btn-sm btn-soft">重新连接</button></div>`;
        }
      } finally {
        loading = false;
        refreshPromise = null;
      }
    })();
    return refreshPromise;
  }

  // ==================== Navigation & Topbar Helpers ====================
  function parseRoute() {
    const hash = location.hash.slice(1) || 'overview';
    const [page, qs] = hash.split('?');
    return { page: page || 'overview', q: new URLSearchParams(qs || '') };
  }

  function renderSidebar() {
    const kbd = $('#cmdk-kbd');
    if (kbd) kbd.textContent = isWindowsPlatform() ? 'Ctrl+K' : '⌘K';

    const r = parseRoute();
    document.querySelectorAll('.main-nav a, .settings-link, [data-page]').forEach((a) => {
      const target = a.dataset.page;
      if (target) a.classList.toggle('active', r.page === target);
    });

    const pendingCount = tasks().filter((t) => taskView(t).pending).length;
    const unreadNewsCount = activities().filter((n) => !n.read).length;
    const badgeMap = { tasks: pendingCount, news: unreadNewsCount };
    for (const [k, count] of Object.entries(badgeMap)) {
      const pill = document.querySelector(`[data-nav-badge="${k}"]`);
      if (pill) {
        pill.hidden = count <= 0;
        pill.textContent = String(count);
      }
    }

    const courseNav = $('#course-nav');
    if (r.page === 'overview') document.querySelector('.main-nav a[data-page="overview"]')?.classList.add('active');
    const cFilter = ($('#course-search')?.value || '').trim().toLowerCase();
    const filterInput = $('#course-search');
    if (filterInput) filterInput.hidden = courses().length < 5;

    if (courseNav) {
      const activeCourseId = r.page === 'course' ? r.q.get('id') : '';
      const toneMap = courseToneMap();
      courseNav.innerHTML = courses()
        .filter((c) => !cFilter || `${courseCode(c)} ${courseFullTitle(c)}`.toLowerCase().includes(cFilter))
        .map((c) => {
          const sc = scopeOf(c);
          const tone = toneMap.get(sc) || '0';
          const isAct = activeCourseId === sc;
          return `<a href="#course?id=${E(encodeURIComponent(sc))}" data-tone="${tone}" class="${isAct ? 'active' : ''}" title="${E(courseFullTitle(c))}">
            <span class="course-dot" aria-hidden="true"></span>
            <span class="course-nav-text">
              <span class="course-nav-code">${E(courseCode(c))}</span>
              <span class="course-nav-name">${E(courseFullTitle(c).replace(courseCode(c) + ' · ', ''))}</span>
            </span>
          </a>`;
        }).join('') || '<p class="meta">暂无已选课程</p>';
    }

    const syncCard = $('#sync-status');
    if (syncCard && S) {
      const ds = S.desktop_sync || {};
      const fs = S.file_sync || {};
      const isDemo = Boolean(S.demo_semester);
      const isRunning = ds.status === 'running' || fs.status === 'running';
      const isSaved = ds.connection?.status === 'saved' || ds.connection?.status === 'legacy';
      syncCard.dataset.health = isDemo ? 'demo' : (ds.available && isSaved ? 'ok' : 'warn');
      const strong = syncCard.querySelector('strong');
      const small = syncCard.querySelector('small');
      let originHost = '';
      try { if (ds.origin && !ds.origin.includes('.invalid')) originHost = new URL(ds.origin).host; } catch {}
      if (isDemo) {
        strong.textContent = '演示模式';
        small.textContent = `${courses().length} 门课程`;
      } else if (isRunning) {
        strong.textContent = '同步中…';
        small.textContent = ds.status === 'running' ? (ds.message || '正在更新课程') : (fs.message || '正在更新目录');
      } else if (ds.available && isSaved) {
        strong.textContent = originHost || 'Canvas 已连接';
        small.textContent = ds.last_success_at ? fmtDate(ds.last_success_at) : `${courses().length} 门课程`;
      } else if (ds.available) {
        strong.textContent = originHost || '需关联凭据';
        small.textContent = '点击连接凭据';
      } else {
        strong.textContent = '未连接 Canvas';
        small.textContent = '点击配置';
      }
      small.hidden = !small.textContent;
    }

    scheduleSyncPoll();
  }

  function scheduleSyncPoll() {
    const busy = S?.desktop_sync?.status === 'running'
      || S?.file_sync?.status === 'running'
      || S?.file_download?.status === 'running';
    if (busy && !syncPollTimer) {
      syncPollTimer = setInterval(async () => {
        await refresh();
        if ($('#modal')?.open && $('#sync-modal-body')) {
          renderSyncModalInner();
        }
      }, 1500);
    } else if (!busy && syncPollTimer) {
      clearInterval(syncPollTimer);
      syncPollTimer = null;
      if ($('#modal')?.open && $('#sync-modal-body')) {
        renderSyncModalInner();
      }
    }
  }

  function renderUndoBanner() {
    const batch = S?.undo_batch;
    if (batch?.id) {
      return `<div class="undo-bar" role="status">
        <div><strong>批量计划已更新</strong> · 已保留先前状态，可随时一步撤销</div>
        <button type="button" id="undo-action" class="btn btn-sm btn-plan" data-undo-id="${E(batch.id)}">撤销刚才的调整</button>
      </div>`;
    }
    if (lastSingleUndo) {
      return `<div class="undo-bar" role="status">
        <div><strong>已更新「${E(lastSingleUndo.title)}」</strong> · Canvas 记录未受影响，可恢复原状态</div>
        <button type="button" id="undo-action" class="btn btn-sm btn-plan" data-single-undo="true">撤销</button>
      </div>`;
    }
    return '';
  }

  function dayKeyLocal(epochMs) {
    if (epochMs === null || epochMs === undefined) return '';
    const d = new Date(epochMs);
    const pad = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  }

  function renderPulseStrip(allTasks) {
    const base = new Date();
    base.setHours(0, 0, 0, 0);
    const weekNames = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
    const days = [];
    for (let i = 0; i < 7; i += 1) {
      const d = new Date(base.getTime() + i * 86400000);
      const dk = dayKeyLocal(d.getTime());
      const officialCount = allTasks.filter((t) => {
        if (t.kind === 'manual' || taskView(t).received || t.status === 'archived') return false;
        const raw = t.source_due_at || t.recorded_source_due_at || t.source_due;
        return dayKeyLocal(ts(raw)) === dk;
      }).length;
      const planCount = allTasks.filter((t) => {
        if (['done', 'archived'].includes(t.status)) return false;
        const target = taskTarget(t);
        return target !== null && dayKeyLocal(ts(target)) === dk;
      }).length;
      const total = officialCount + planCount;
      days.push({
        key: dk,
        isToday: i === 0,
        label: i === 0 ? '今天' : i === 1 ? '明天' : weekNames[d.getDay()],
        dateStr: `${d.getMonth() + 1}/${d.getDate()}`,
        officialCount,
        planCount,
        total,
      });
    }

    return `<section class="pulse-card" aria-label="未来 7 天">
      <div class="section-head">
        <div class="section-title-wrap">
          <h2>未来 7 天</h2>
          ${selectedPulseDate ? `<button type="button" id="pulse-clear" class="btn btn-xs btn-plan">清除 ${E(selectedPulseDate)}</button>` : ''}
        </div>
        <button type="button" class="btn btn-xs btn-soft" data-download-ics="both">导出 .ics</button>
      </div>
      <div class="pulse-strip">
        ${days.map((day) => `
          <button type="button" class="pulse-day${day.isToday ? ' is-today' : ''}${selectedPulseDate === day.key ? ' is-selected' : ''}${day.officialCount >= 2 ? ' is-busy' : ''}" data-pulse-day="${E(day.key)}">
            <div class="pulse-day-head">
              <strong>${E(day.label)}</strong>
              <span>${E(day.dateStr)}</span>
            </div>
            <div class="pulse-bars">
              ${day.officialCount ? `<div class="pulse-bar-row"><span class="pulse-dot is-official"></span><span>${day.officialCount} 截止</span></div>` : ''}
              ${day.planCount ? `<div class="pulse-bar-row"><span class="pulse-dot is-plan"></span><span>${day.planCount} 计划</span></div>` : ''}
            </div>
            <div class="pulse-heat-track" aria-hidden="true">
              ${day.officialCount ? `<span class="pulse-seg is-official w-${Math.min(3, day.officialCount)}"></span>` : ''}
              ${day.planCount ? `<span class="pulse-seg is-plan w-${Math.min(3, day.planCount)}"></span>` : ''}
            </div>
          </button>
        `).join('')}
      </div>
    </section>`;
  }

  // ==================== Page 1: Today Command Deck ====================
  function renderOverviewPage() {
    const now = Date.now();
    const hour = new Date(now).getHours();
    const greeting = hour < 11 ? '早安' : hour < 14 ? '午安' : hour < 19 ? '下午好' : '晚上好';
    const dayLabel = new Date(now).toLocaleDateString('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' });

    const allTasks = tasks();
    const homeTasks = allTasks.filter((t) => t.home_preference !== 'hidden');

    const upcomingOfficial = homeTasks
      .filter((t) => t.kind === 'canvas' && !taskView(t).received && t.status !== 'archived' && (t.source_due_at || t.recorded_source_due_at || t.source_due))
      .filter((t) => {
        const d = ts(t.source_due_at || t.recorded_source_due_at || t.source_due);
        if (d === null || d > now + 7 * 86400000) return false;
        if (selectedPulseDate && dayKeyLocal(d) !== selectedPulseDate) return false;
        return true;
      })
      .sort((a, b) => (ts(a.source_due_at || a.source_due) ?? Infinity) - (ts(b.source_due_at || b.source_due) ?? Infinity));

    const endOfToday = new Date(now);
    endOfToday.setHours(23, 59, 59, 999);
    const personalPlansAll = homeTasks.filter((t) => {
      if (!taskView(t).personal_remaining) return false;
      const target = taskTarget(t);
      if (selectedPulseDate) return target !== null && dayKeyLocal(ts(target)) === selectedPulseDate;
      return hasPersonalPlan(t) || t.status === 'doing' || (target !== null && ts(target) <= endOfToday.getTime());
    });
    const visiblePlans = expandTodayPlans ? personalPlansAll : personalPlansAll.slice(0, 4);

    const verifyList = allTasks.filter((t) => taskView(t).needs_verification && !taskView(t).history);
    const importantNews = activities().filter((n) => n.source_changes?.length || n.priority?.important || !n.read).slice(0, 4);
    const unreadNewsCount = activities().filter((n) => !n.read).length;

    const metricsHtml = `<section class="bento-metrics" aria-label="关键指标">
      <button type="button" class="metric-card${upcomingOfficial.length ? ' is-hot' : ''}" data-kind="deadline" data-go="tasks?view=pending">
        <div class="metric-top">
          <span class="metric-label">7 日截止</span>
          <span class="metric-icon"><svg class="ico" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg></span>
        </div>
        <div class="metric-value-row">
          <strong class="metric-value">${upcomingOfficial.length}</strong>
        </div>
      </button>
      <button type="button" class="metric-card" data-kind="plan" data-go="tasks?view=all">
        <div class="metric-top">
          <span class="metric-label">近期安排</span>
          <span class="metric-icon"><svg class="ico" viewBox="0 0 24 24"><path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/></svg></span>
        </div>
        <div class="metric-value-row">
          <strong class="metric-value">${personalPlansAll.length}</strong>
        </div>
      </button>
      <button type="button" class="metric-card" data-kind="changes" data-go="news">
        <div class="metric-top">
          <span class="metric-label">未读动态</span>
          <span class="metric-icon"><svg class="ico" viewBox="0 0 24 24"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg></span>
        </div>
        <div class="metric-value-row">
          <strong class="metric-value">${unreadNewsCount}</strong>
        </div>
      </button>
      <button type="button" class="metric-card" data-kind="verify" data-go="tasks?view=verify">
        <div class="metric-top">
          <span class="metric-label">待核对</span>
          <span class="metric-icon"><svg class="ico" viewBox="0 0 24 24"><path d="M12 9v4"/><path d="M12 17h.01"/><path d="M10.3 3.6 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.6a2 2 0 0 0-3.4 0Z"/></svg></span>
        </div>
        <div class="metric-value-row">
          <strong class="metric-value">${verifyList.length}</strong>
        </div>
      </button>
    </section>`;

    const plansHtml = visiblePlans.length
      ? `<div class="stack-list">${visiblePlans.map((t) => {
          const v = taskView(t);
          const pFile = primaryFileFor(t);
          const target = taskTarget(t);
          const tone = toneFor(t);
          return `<div class="agenda-card" data-tone="${tone}">
            <button type="button" class="check-circle${t.status === 'done' ? ' checked' : ''}" data-complete="${E(t.key)}" aria-label="标记完成 ${E(t.title)}"></button>
            <button type="button" class="agenda-main" data-task="${E(t.key)}">
              <strong>${E(t.title)}</strong>
              <span class="agenda-meta">
                <span class="course-badge" data-tone="${tone}">${E(courseCode(t))}</span>
                ${v.received ? '<span class="pill is-good">已提交</span>' : ''}
                ${target ? `<span class="pill is-plan">${fmtDate(target)}</span>` : '<span class="pill is-plan">进行中</span>'}
              </span>
            </button>
            <div class="row-actions">
              <button type="button" class="btn btn-xs btn-soft" data-focus-task="${E(t.key)}">专注</button>
              ${pFile ? `<button type="button" class="btn btn-xs btn-soft" data-file="${E(pFile.key)}">原件</button>` : ''}
              ${(t.kind === 'manual' || target !== null) ? `<button type="button" class="btn btn-xs btn-plan" data-postpone-tomorrow="${E(t.key)}">明天</button>` : ''}
            </div>
          </div>`;
        }).join('')}</div>${personalPlansAll.length > 4 ? `<div class="row-actions"><button type="button" id="toggle-expand-plans" class="btn btn-xs btn-ghost">${expandTodayPlans ? '收起' : `展开其余 ${personalPlansAll.length - 4} 项 →`}</button></div>` : ''}`
      : `<div class="empty-card">
          <strong>${selectedPulseDate ? `${E(selectedPulseDate)} 暂无个人安排` : '今日暂无个人安排'}</strong>
          <button type="button" class="btn btn-sm btn-plan" data-new-task>+ 新建待办</button>
        </div>`;

    const dueHtml = upcomingOfficial.length
      ? `<div class="stack-list">${upcomingOfficial.slice(0, 4).map((t) => {
          const pill = canvasStatusPill(t);
          const due = canvasDueText(t);
          const pFile = primaryFileFor(t);
          const tone = toneFor(t);
          return `<div class="agenda-card" data-tone="${tone}">
            <button type="button" class="agenda-main" data-task="${E(t.key)}">
              <strong>${E(t.title)}</strong>
              <span class="agenda-meta">
                <span class="course-badge" data-tone="${tone}">${E(courseCode(t))}</span>
                <span class="pill ${pill.cls}">${E(pill.text)}</span>
                <span class="due-text ${due.isDueHot ? 'is-hot' : ''}">${E(due.text)}</span>
              </span>
            </button>
            <div class="row-actions">
              ${pFile ? `<button type="button" class="btn btn-xs btn-soft" data-file="${E(pFile.key)}">原件</button>` : ''}
              <button type="button" class="btn btn-xs btn-soft" data-task="${E(t.key)}">详情</button>
            </div>
          </div>`;
        }).join('')}</div>`
      : `<div class="empty-card">
          <strong>${selectedPulseDate ? `${E(selectedPulseDate)} 暂无截止` : '未来 7 天暂无未交截止'}</strong>
          ${verifyList.length ? `<button type="button" class="btn btn-sm btn-soft" data-go="tasks?view=verify">${verifyList.length} 项待核对 →</button>` : ''}
        </div>`;

    const coursesHtml = courses().length
      ? `<section class="section-card">
          <div class="section-head">
            <div class="section-title-wrap">
              <h2>课程</h2>
              <span class="section-count">${courses().length}</span>
            </div>
            <button type="button" class="btn btn-xs btn-soft" data-open-course-manager>管理</button>
          </div>
          <div class="course-grid">
            ${courses().map((c) => {
              const sc = scopeOf(c);
              const tone = toneFor(c);
              const cTasks = allTasks.filter((t) => scopeOf(t) === sc);
              const pending = cTasks.filter((t) => taskView(t).pending || taskView(t).needs_verification).length;
              const availFiles = fileEntries().filter((f) => scopeOf(f) === sc && f.status === 'AVAILABLE').length;
              return `<a class="course-card" href="#course?id=${E(encodeURIComponent(sc))}" data-tone="${tone}">
                <div class="course-card-head">
                  <span class="course-badge" data-tone="${tone}">${E(courseCode(c))}</span>
                  <span class="meta">↗</span>
                </div>
                <div class="course-card-name">${E(courseFullTitle(c))}</div>
                <div class="course-card-foot">
                  <span>${pending} 待办</span>
                  <span>${availFiles} 资料</span>
                </div>
              </a>`;
            }).join('')}
          </div>
        </section>`
      : `<section class="section-card">
          <div class="empty-card">
            <strong>尚未选择课程</strong>
            <div class="row-actions">
              <button type="button" class="btn btn-sm btn-primary" data-open-sync-modal>连接并同步课程</button>
              <button type="button" class="btn btn-sm btn-soft" data-open-course-manager>管理课程</button>
            </div>
          </div>
        </section>`;

    const updatesHtml = importantNews.length
      ? `<div class="stack-list">${importantNews.map((n) => {
          const dueChange = (n.source_changes || []).find((c) => c.changed_fields?.includes('due_at'));
          const tone = toneFor(n);
          return `<div class="update-item${n.read ? '' : ' unread'}">
            <button type="button" class="update-item-btn" data-news="${E(n.key)}">
              <strong>${E(n.title)}</strong>
              <span class="update-meta">
                <span class="course-badge" data-tone="${tone}">${E(courseCode(n))}</span>
                <span>${fmtDate(n.activity_time || n.published_at)}</span>
                ${dueChange ? `<span class="diff-chip"><s>${fmtDate(dueChange.date_before)}</s> → ${fmtDate(dueChange.date_after)}</span>` : ''}
              </span>
            </button>
            ${!n.read ? `<button type="button" class="btn btn-xs btn-soft" data-read="${E(n.key)}">已读</button>` : ''}
          </div>`;
        }).join('')}</div>`
      : '<p class="meta">暂无新动态</p>';

    const asideHtml = `<aside class="today-aside">
      <div class="spotlight-archive-card">
        <h3>离线学期档案</h3>
        <p>课件、作业与笔记一键打包</p>
        <div class="spotlight-actions">
          <button type="button" class="spotlight-btn primary" data-go="settings?section=archive">导出档案 →</button>
        </div>
      </div>

      <section class="section-card">
        <div class="section-head">
          <div class="section-title-wrap">
            <h2>近期动态</h2>
            ${unreadNewsCount ? `<span class="section-count">${unreadNewsCount}</span>` : ''}
          </div>
          <a href="#news" class="btn btn-xs btn-ghost">全部 →</a>
        </div>
        ${updatesHtml}
      </section>
    </aside>`;

    return {
      eyebrow: dayLabel,
      title: greeting,
      contextBadge: S.demo_semester ? { text: '演示模式', cls: '' } : null,
      actionsHtml: `<button type="button" class="btn btn-soft" data-go="tasks">所有任务</button><button type="button" class="btn btn-primary" data-new-task>+ 新建待办</button>`,
      html: `
        ${renderUndoBanner()}
        ${metricsHtml}
        ${renderPulseStrip(allTasks)}
        <div class="today-grid">
          <div class="today-main">
            <section class="section-card">
              <div class="section-head">
                <div class="section-title-wrap">
                  <h2>今日安排</h2>
                  <span class="section-count is-plan">${personalPlansAll.length}</span>
                </div>
              </div>
              ${plansHtml}
            </section>

            <section class="section-card">
              <div class="section-head">
                <div class="section-title-wrap">
                  <h2>近期截止</h2>
                  <span class="section-count is-danger">${upcomingOfficial.length}</span>
                </div>
                <a href="#tasks" class="btn btn-xs btn-ghost">全部 →</a>
              </div>
              ${dueHtml}
            </section>

            ${coursesHtml}
          </div>
          ${asideHtml}
        </div>
      `,
    };
  }

  // ==================== Page 2: Tasks Dual-Track Workspace ====================
  function filterTask(t) {
    const v = taskView(t);
    const q = taskSearch.trim().toLowerCase();
    if (q) {
      const hay = `${t.title || ''} ${courseCode(t)} ${courseFullTitle(t)} ${t.text || ''} ${t.note || ''}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    if (taskCourseFilter && scopeOf(t) !== taskCourseFilter) return false;
    if (taskSourceFilter === 'received' && !v.received) return false;
    if (taskSourceFilter === 'obligation' && !v.source_obligation) return false;
    if (taskSourceFilter === 'verify' && !v.needs_verification) return false;
    if (taskPersonalFilter === 'planned' && !hasPersonalPlan(t)) return false;
    if (taskPersonalFilter !== 'all' && taskPersonalFilter !== 'planned' && t.status !== taskPersonalFilter) return false;
    return true;
  }

  function inTaskTab(t, tab = taskViewTab) {
    const v = taskView(t);
    if (tab === 'all') return true;
    if (tab === 'pending') return Boolean(v.pending);
    if (tab === 'verify') return Boolean(v.needs_verification && !v.history);
    if (tab === 'history') return Boolean(v.history);
    return true;
  }

  function renderTaskRowHtml(t) {
    const v = taskView(t);
    const pill = canvasStatusPill(t);
    const due = canvasDueText(t);
    const pFile = primaryFileFor(t);
    const target = taskTarget(t);
    const tone = toneFor(t);
    const isSel = drawer?.kind === 'task' && drawer.key === t.key;
    const isChecked = selectedTaskKeys.has(t.key);
    const showSub = Boolean((v.received && t.status !== 'done') || t.note);
    const showPersonalStatus = t.status && t.status !== 'todo';

    return `<div class="task-row${isSel ? ' selected' : ''}${v.strike_title ? ' is-struck' : ''}" data-tone="${tone}">
      ${batchMode
        ? `<input type="checkbox" class="batch-check" data-select-task="${E(t.key)}" aria-label="选择 ${E(t.title)}" ${isChecked ? 'checked' : ''}>`
        : `<button type="button" class="check-circle${t.status === 'done' ? ' checked' : ''}" data-complete="${E(t.key)}" aria-label="标记完成 ${E(t.title)}"></button>`}
      <button type="button" class="task-row-main" data-task="${E(t.key)}">
        <span class="row-copy">
          <span class="row-title-line">
            <span class="course-badge" data-tone="${tone}">${E(courseCode(t))}</span>
            <span class="row-title">${E(t.title)}</span>
          </span>
          ${showSub ? `<span class="row-sub">
            ${v.received && t.status !== 'done' ? '<span class="pill is-good">已交 · 待复盘</span>' : ''}
            ${t.note ? `<span>${E(t.note.slice(0, 44))}</span>` : ''}
          </span>` : ''}
        </span>
        <span class="track-facts">
          <span class="pill ${pill.cls}">${E(pill.text)}</span>
          <span class="due-text ${due.isDueHot ? 'is-hot' : ''}">${E(due.text)}</span>
        </span>
        <span class="track-personal">
          ${showPersonalStatus ? `<span class="pill is-plan">${E(TASK_STATUS_LABELS[t.status] || '进行中')}</span>` : ''}
          ${target ? `<span class="plan-subtext">${fmtDate(target)}</span>` : ''}
        </span>
      </button>
      <div class="row-actions">
        ${pFile ? `<button type="button" class="btn btn-xs btn-soft" data-file="${E(pFile.key)}">原件</button>` : ''}
      </div>
    </div>`;
  }

  function renderKanbanBoard(base) {
    const columns = [
      { id: 'todo', title: '待处理', countCls: '', list: base.filter((t) => (t.status || 'todo') === 'todo' && !taskView(t).needs_verification && !taskView(t).history) },
      { id: 'doing', title: '进行中', countCls: 'is-plan', list: base.filter((t) => t.status === 'doing' && !taskView(t).history) },
      { id: 'verify', title: '待核对', countCls: 'is-danger', list: base.filter((t) => taskView(t).needs_verification && !taskView(t).history && t.status !== 'doing') },
      { id: 'done', title: '已完成', countCls: '', list: base.filter((t) => t.status === 'done') },
    ];
    return `<div class="kanban-board">
      ${columns.map((col) => `
        <section class="kanban-col" data-kanban-col="${col.id}">
          <div class="kanban-col-head">
            <h3>${col.title}</h3>
            <span class="section-count ${col.countCls}">${col.list.length}</span>
          </div>
          ${col.list.slice(0, 12).map((t) => {
            const tone = toneFor(t);
            const pill = canvasStatusPill(t);
            const due = canvasDueText(t);
            const target = taskTarget(t);
            const nextMove = t.status === 'done'
              ? { status: 'todo', label: '恢复' }
              : t.status === 'doing'
                ? { status: 'done', label: '完成 ✓' }
                : { status: 'doing', label: '开始 →' };
            return `<article class="kanban-card" data-tone="${tone}">
              <button type="button" class="kanban-card-title" data-task="${E(t.key)}">${E(t.title)}</button>
              <div class="kanban-card-meta">
                <span class="course-badge" data-tone="${tone}">${E(courseCode(t))}</span>
                <span class="pill ${pill.cls}">${E(pill.text)}</span>
              </div>
              <div class="kanban-card-meta">
                <span>${E(due.text)}</span>
                ${target ? `<span class="plan-subtext">${fmtDate(target)}</span>` : ''}
              </div>
              <div class="kanban-card-foot">
                <button type="button" class="btn btn-xs btn-soft" data-focus-task="${E(t.key)}">专注</button>
                <button type="button" class="btn btn-xs btn-plan" data-move-task="${E(t.key)}" data-next-status="${nextMove.status}">${nextMove.label}</button>
              </div>
            </article>`;
          }).join('')}
        </section>
      `).join('')}
    </div>`;
  }

  function renderTasksListInner(base, rows) {
    return `${batchMode && taskLayoutMode === 'list' ? `<div class="batch-bar">
      <div class="batch-left">
        <label><input type="checkbox" id="batch-select-all" ${rows.length && rows.every((t) => selectedTaskKeys.has(t.key)) ? 'checked' : ''}> 全选 ${rows.length} 项</label>
        <span>已选 ${selectedTaskKeys.size}</span>
      </div>
      <div class="batch-right">
        <button type="button" class="btn btn-xs btn-plan" data-bulk-status="doing" ${selectedTaskKeys.size ? '' : 'disabled'}>进行中</button>
        <button type="button" class="btn btn-xs btn-plan" data-bulk-status="done" ${selectedTaskKeys.size ? '' : 'disabled'}>个人完成</button>
        <button type="button" class="btn btn-xs btn-soft" data-bulk-status="archived" ${selectedTaskKeys.size ? '' : 'disabled'}>归档</button>
        <button type="button" class="btn btn-xs btn-soft" data-bulk-status="todo" ${selectedTaskKeys.size ? '' : 'disabled'}>恢复</button>
      </div>
    </div>` : ''}
    ${taskLayoutMode === 'board'
      ? renderKanbanBoard(base)
      : rows.length
        ? `<div class="stack-list">${rows.map(renderTaskRowHtml).join('')}</div>`
        : `<div class="empty-card">
            <strong>没有匹配任务</strong>
            <button type="button" class="btn btn-sm btn-soft" id="reset-task-filters">查看全部</button>
          </div>`}`;
  }

  function computedTaskRows() {
    const base = tasks().filter(filterTask);
    const sortFn = taskSort === 'title'
      ? (a, b) => (a.title || '').localeCompare(b.title || '')
      : taskSort === 'date'
        ? (a, b) => (ts(a.source_due_at || a.source_due) ?? Infinity) - (ts(b.source_due_at || b.source_due) ?? Infinity)
        : (a, b) => (ts(taskTarget(a)) ?? ts(a.source_due_at || a.source_due) ?? Infinity) - (ts(taskTarget(b)) ?? ts(b.source_due_at || b.source_due) ?? Infinity);
    const rows = base.filter((t) => inTaskTab(t)).sort(sortFn);
    return { base, rows };
  }

  function renderTasksPage() {
    const { base, rows } = computedTaskRows();
    const tabs = [
      ['pending', '待处理'],
      ['verify', '待核对'],
      ['all', '全部'],
      ['history', '历史'],
    ];

    return {
      title: '任务',
      actionsHtml: `<div class="segmented" aria-label="视图模式">
        <button type="button" data-task-layout="list" class="${taskLayoutMode === 'list' ? 'selected' : ''}">清单</button>
        <button type="button" data-task-layout="board" class="${taskLayoutMode === 'board' ? 'selected' : ''}">看板</button>
      </div><button type="button" class="btn btn-soft" data-download-ics="both">导出 .ics</button><button type="button" class="btn btn-soft" id="batch-toggle">${batchMode ? '完成' : '批量'}</button><button type="button" class="btn btn-primary" data-new-task>+ 新建</button>`,
      html: `
        ${renderUndoBanner()}
        <div class="toolbar-wrap">
          <div class="toolbar">
            <div class="search-box">
              <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
              <input type="search" id="task-search" value="${E(taskSearch)}" placeholder="搜索任务或笔记…">
            </div>
            <div class="toolbar-controls">
              <select id="task-source-filter" class="ck-select" aria-label="来源过滤">
                <option value="all"${taskSourceFilter === 'all' ? ' selected' : ''}>全部状态</option>
                <option value="obligation"${taskSourceFilter === 'obligation' ? ' selected' : ''}>待提交</option>
                <option value="verify"${taskSourceFilter === 'verify' ? ' selected' : ''}>待核对</option>
                <option value="received"${taskSourceFilter === 'received' ? ' selected' : ''}>已提交</option>
              </select>
              <select id="task-sort" class="ck-select" aria-label="排序方式">
                <option value="personal"${taskSort === 'personal' ? ' selected' : ''}>个人目标</option>
                <option value="date"${taskSort === 'date' ? ' selected' : ''}>官方截止</option>
                <option value="title"${taskSort === 'title' ? ' selected' : ''}>标题</option>
              </select>
            </div>
          </div>

          <div class="chip-strip">
            <button type="button" class="filter-chip${taskCourseFilter === '' ? ' selected' : ''}" data-task-course="">全部课程</button>
            ${courses().map((c) => {
              const sc = scopeOf(c);
              return `<button type="button" class="filter-chip${taskCourseFilter === sc ? ' selected' : ''}" data-task-course="${E(sc)}">${E(courseCode(c))}</button>`;
            }).join('')}
          </div>

          ${taskLayoutMode === 'list' ? `<div class="segmented" role="tablist" aria-label="任务分栏">
            ${tabs.map(([id, label]) => `<button type="button" data-task-tab="${id}" class="${taskViewTab === id ? 'selected' : ''}">${label} <small>${base.filter((t) => inTaskTab(t, id)).length}</small></button>`).join('')}
          </div>` : ''}
        </div>

        <div id="tasks-list-region">${renderTasksListInner(base, rows)}</div>
      `,
    };
  }

  // ==================== Page 3: Course Workspace ====================
  function renderCoursePage(r) {
    const courseId = r.q.get('id') || '';
    const c = courses().find((x) => scopeOf(x) === courseId) || courses()[0];
    if (!c) {
      return {
        title: '暂无课程',
        actionsHtml: '<button type="button" class="btn btn-primary" data-open-course-manager>选择课程</button>',
        html: '<div class="empty-card"><strong>请先选择课程</strong><button type="button" class="btn btn-sm btn-primary" data-open-sync-modal>同步课程</button></div>',
      };
    }
    const sc = scopeOf(c);
    const tone = toneFor(c);
    const cTasks = tasks().filter((t) => scopeOf(t) === sc);
    const cFiles = fileEntries().filter((f) => scopeOf(f) === sc);
    const cNews = activities().filter((n) => scopeOf(n) === sc);
    const subTab = r.q.get('tab') || 'tasks';

    const bodyHtml = subTab === 'files'
      ? (cFiles.length ? `<div class="files-grid">${cFiles.map(renderFileRowHtml).join('')}</div>` : '<div class="empty-card"><strong>暂无课件记录</strong></div>')
      : subTab === 'news'
        ? (cNews.length ? `<div class="stack-list">${cNews.map(renderNewsRowHtml).join('')}</div>` : '<div class="empty-card"><strong>暂无课程动态</strong></div>')
        : (cTasks.length ? `<div class="stack-list">${cTasks.map(renderTaskRowHtml).join('')}</div>` : '<div class="empty-card"><strong>暂无课程任务</strong></div>');

    return {
      eyebrow: c.term?.name || '',
      title: courseFullTitle(c),
      contextBadge: { text: courseCode(c), cls: '' },
      actionsHtml: `<a href="#files" class="btn btn-soft">资料</a><button type="button" class="btn btn-primary" data-new-task="${E(sc)}">+ 新建</button>`,
      html: `
        <section class="course-hero" data-tone="${tone}">
          <div class="meta">${cTasks.length} 任务 · ${cFiles.filter((f) => f.status === 'AVAILABLE').length}/${cFiles.length} 资料 · ${cNews.length} 动态</div>
          <div class="segmented">
            <a class="btn btn-xs${subTab === 'tasks' ? ' btn-primary' : ' btn-ghost'}" href="#course?id=${E(encodeURIComponent(sc))}&tab=tasks">任务 (${cTasks.length})</a>
            <a class="btn btn-xs${subTab === 'files' ? ' btn-primary' : ' btn-ghost'}" href="#course?id=${E(encodeURIComponent(sc))}&tab=files">资料 (${cFiles.length})</a>
            <a class="btn btn-xs${subTab === 'news' ? ' btn-primary' : ' btn-ghost'}" href="#course?id=${E(encodeURIComponent(sc))}&tab=news">动态 (${cNews.length})</a>
          </div>
        </section>
        ${bodyHtml}
      `,
    };
  }

  // ==================== Page 4: News & Source Changes ====================
  function renderNewsRowHtml(n) {
    const dueChange = (n.source_changes || []).find((c) => c.changed_fields?.includes('due_at'));
    const tone = toneFor(n);
    const hasImportant = Boolean(n.source_changes?.length || n.priority?.important);
    return `<div class="update-item${n.read ? '' : ' unread'}" data-tone="${tone}">
      <button type="button" class="update-item-btn" data-news="${E(n.key)}">
        <strong>${E(n.title)}</strong>
        <span class="update-meta">
          <span class="course-badge" data-tone="${tone}">${E(courseCode(n))}</span>
          <span>${fmtDate(n.activity_time || n.published_at)}</span>
          ${dueChange ? `<span class="diff-chip"><s>${fmtDate(dueChange.date_before)}</s> → ${fmtDate(dueChange.date_after)}</span>` : ''}
          ${n.change_labels?.length && !dueChange ? `<span class="pill is-warn">${E(n.change_labels[0])}</span>` : ''}
          ${hasImportant && !n.change_labels?.length ? '<span class="pill is-primary">重要</span>' : ''}
        </span>
      </button>
      <div class="row-actions">
        <button type="button" class="btn btn-xs btn-soft" data-read="${E(n.key)}">${n.read ? '标未读' : '已读'}</button>
      </div>
    </div>`;
  }

  function renderNewsPage() {
    const all = activities();
    const list = all.filter((n) => {
      if (newsFilter === 'unread') return !n.read;
      if (newsFilter === 'important') return Boolean(n.source_changes?.length || n.priority?.important);
      return true;
    });
    const unreadKeys = all.filter((n) => !n.read).map((n) => n.key);

    return {
      title: '动态',
      actionsHtml: unreadKeys.length
        ? `<button type="button" class="btn btn-soft" id="read-all-news">全部已读 (${unreadKeys.length})</button>`
        : '',
      html: `
        <div class="segmented">
          <button type="button" data-news-filter="all" class="${newsFilter === 'all' ? 'selected' : ''}">全部 <small>${all.length}</small></button>
          <button type="button" data-news-filter="important" class="${newsFilter === 'important' ? 'selected' : ''}">重要变更 <small>${all.filter((n) => n.source_changes?.length || n.priority?.important).length}</small></button>
          <button type="button" data-news-filter="unread" class="${newsFilter === 'unread' ? 'selected' : ''}">未读 <small>${unreadKeys.length}</small></button>
        </div>
        ${list.length
          ? `<div class="stack-list">${list.map(renderNewsRowHtml).join('')}</div>`
          : '<div class="empty-card"><strong>暂无动态</strong></div>'}
      `,
    };
  }

  // ==================== Page 5: Local Course Files Library ====================
  function extClass(name) {
    const ext = String(name || '').split('.').pop().toLowerCase();
    if (ext === 'pdf') return { label: 'PDF', cls: 'is-pdf' };
    if (['md', 'txt', 'rtf'].includes(ext)) return { label: ext.toUpperCase(), cls: 'is-md' };
    if (['py', 'ipynb', 'js', 'json', 'sql', 'zip'].includes(ext)) return { label: ext.toUpperCase(), cls: 'is-code' };
    return { label: (ext || 'FILE').slice(0, 4).toUpperCase(), cls: '' };
  }

  function renderFileRowHtml(f) {
    const ext = extClass(f.name || f.filename);
    const tone = toneFor(f);
    const avail = f.status === 'AVAILABLE';
    const folder = f.folder_path && f.folder_path !== '课程文件' ? f.folder_path : '';
    return `<div class="file-row" data-tone="${tone}">
      <div class="file-left">
        <span class="file-ext-badge ${ext.cls}">${E(ext.label)}</span>
        <div class="file-info">
          <strong>${E(f.name || f.filename || '课程文件')}</strong>
          <div class="file-meta">
            <span class="course-badge" data-tone="${tone}">${E(courseCode(f))}</span>
            <span>${fmtSize(f.size)}</span>
            ${folder ? `<span>${E(folder)}</span>` : ''}
            <span class="pill ${avail ? 'is-good' : 'is-warn'}">${avail ? '本机' : '未下载'}</span>
          </div>
        </div>
      </div>
      <div class="row-actions">
        ${avail
          ? `<button type="button" class="btn btn-xs btn-primary" data-file="${E(f.key)}">打开</button><button type="button" class="btn btn-xs btn-soft" data-reveal="${E(f.key)}" title="在 ${revealAppName()} 中显示">定位</button>`
          : `<button type="button" class="btn btn-xs btn-soft" data-download="${E(f.key)}">获取</button>`}
      </div>
    </div>`;
  }

  function filteredFilesList() {
    const entries = fileEntries();
    const q = fileSearch.trim().toLowerCase();
    return entries.filter((f) => {
      if (fileCourseFilter && scopeOf(f) !== fileCourseFilter) return false;
      if (fileOnlyAvail && f.status !== 'AVAILABLE') return false;
      if (q) {
        const hay = `${f.name || ''} ${courseCode(f)} ${courseFullTitle(f)} ${f.folder_path || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function renderFilesListInner(filtered) {
    return filtered.length
      ? `<div class="files-grid">${filtered.map(renderFileRowHtml).join('')}</div>`
      : '<div class="empty-card"><strong>暂无匹配课件</strong></div>';
  }

  function renderFilesPage() {
    const entries = fileEntries();
    const filtered = filteredFilesList();

    return {
      title: '资料',
      actionsHtml: `<button type="button" class="btn btn-soft" id="refresh-files-catalog">更新目录</button>`,
      html: `
        <div class="toolbar-wrap">
          <div class="toolbar">
            <div class="search-box">
              <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
              <input type="search" id="file-search" value="${E(fileSearch)}" placeholder="搜索资料…">
            </div>
            <label class="filter-chip${fileOnlyAvail ? ' selected' : ''}">
              <input type="checkbox" id="file-only-avail" ${fileOnlyAvail ? 'checked' : ''} hidden>
              ${fileOnlyAvail ? '✓ 仅本地可用' : '仅本地可用'}
            </label>
          </div>
          <div class="chip-strip">
            <button type="button" class="filter-chip${fileCourseFilter === '' ? ' selected' : ''}" data-file-course="">全部 (${entries.length})</button>
            ${courses().map((c) => {
              const sc = scopeOf(c);
              return `<button type="button" class="filter-chip${fileCourseFilter === sc ? ' selected' : ''}" data-file-course="${E(sc)}">${E(courseCode(c))}</button>`;
            }).join('')}
          </div>
        </div>
        <div id="files-list-region">${renderFilesListInner(filtered)}</div>
      `,
    };
  }

  // ==================== Page 6: Settings & Semester Archive Export ====================
  async function loadArchivePreview(force = false) {
    if (archivePreviewLoading || (archivePreviewData && !force)) return;
    archivePreviewLoading = true;
    try {
      const res = await api({ action: 'semester_archive_preview' });
      archivePreviewData = res.preview || res;
      if (!archiveSelectedScopes) {
        archiveSelectedScopes = new Set((archivePreviewData.courses || []).map((c) => c.scope).filter(Boolean));
      }
      renderAll();
    } catch (err) {
      toast(`预览加载失败：${humanError(err)}`);
    } finally {
      archivePreviewLoading = false;
    }
  }

  function renderSettingsPage() {
    if (!archivePreviewData && !archivePreviewLoading) {
      setTimeout(() => loadArchivePreview(false), 10);
    }
    const p = archivePreviewData;
    const stats = p?.summary || p || {};
    const themeChoice = currentThemeChoice();
    const appInfo = S?.application || {};

    return {
      title: '设置',
      html: `
        <div class="settings-stack">
          <section class="archive-hero-card" id="archive-section">
            <div class="section-head">
              <h2>离线学期档案</h2>
              <button type="button" id="archive-refresh-preview" class="btn btn-xs btn-soft" ${archivePreviewLoading ? 'disabled' : ''}>刷新</button>
            </div>

            <div class="archive-stats-grid">
              <div class="archive-stat"><span>课程</span><strong>${stats.courses_count ?? courses().length}</strong></div>
              <div class="archive-stat"><span>已缓存</span><strong>${stats.files_available_count ?? fileEntries().filter((f) => f.status === 'AVAILABLE').length}</strong></div>
              <div class="archive-stat"><span>未下载</span><strong>${stats.gaps_count ?? fileEntries().filter((f) => f.status !== 'AVAILABLE').length}</strong></div>
              <div class="archive-stat"><span>体积</span><strong>${fmtSize(stats.files_available_bytes ?? 0)}</strong></div>
            </div>

            <div class="chip-strip">
              ${(p?.courses || courses()).map((c) => {
                const sc = c.scope || scopeOf(c);
                const checked = !archiveSelectedScopes || archiveSelectedScopes.has(sc);
                return `<label class="filter-chip${checked ? ' selected' : ''}">
                  <input type="checkbox" data-archive-scope="${E(sc)}" ${checked ? 'checked' : ''} hidden>
                  ${checked ? '✓ ' : ''}${E(c.code || c.course_code || courseCode(c))}
                </label>`;
              }).join('')}
            </div>

            <div class="chip-strip">
              <label class="filter-chip${archiveIncludeFiles ? ' selected' : ''}">
                <input type="checkbox" id="archive-opt-files" ${archiveIncludeFiles ? 'checked' : ''} hidden>
                ${archiveIncludeFiles ? '✓ ' : ''}课程原件
              </label>
              <label class="filter-chip${archiveIncludeNotes ? ' selected' : ''}">
                <input type="checkbox" id="archive-opt-notes" ${archiveIncludeNotes ? 'checked' : ''} hidden>
                ${archiveIncludeNotes ? '✓ ' : ''}个人笔记
              </label>
              <label class="filter-chip${archiveCreateZip ? ' selected' : ''}">
                <input type="checkbox" id="archive-opt-zip" ${archiveCreateZip ? 'checked' : ''} hidden>
                ${archiveCreateZip ? '✓ ' : ''}ZIP 归档
              </label>
            </div>

            <div class="row-actions">
              <button type="button" id="archive-export-btn" class="btn btn-primary" ${archiveExportBusy ? 'disabled' : ''}>
                ${archiveExportBusy ? '打包中…' : '生成离线档案'}
              </button>
              ${archiveLastResult?.archive_id ? `<button type="button" class="btn btn-soft" data-reveal-archive="${E(archiveLastResult.archive_id)}">在 ${revealAppName()} 中打开</button>` : ''}
            </div>

            ${archiveLastResult ? `<div class="notice-banner is-plan">
              <div>
                <strong>已生成 ${E(archiveLastResult.archive_id)}</strong>
                <div class="meta">已打包 ${archiveLastResult.files_copied ?? 0} 份原件，缺口 ${archiveLastResult.gaps_count ?? 0} 处</div>
              </div>
            </div>` : ''}
          </section>

          <section class="section-card">
            <div class="section-head">
              <h2>外观</h2>
            </div>
            <div class="theme-cards">
              <button type="button" class="theme-card${themeChoice === 'light' ? ' selected' : ''}" data-set-theme="light">
                <strong>浅色</strong>
              </button>
              <button type="button" class="theme-card${themeChoice === 'dark' ? ' selected' : ''}" data-set-theme="dark">
                <strong>深色</strong>
              </button>
              <button type="button" class="theme-card${themeChoice === 'system' ? ' selected' : ''}" data-set-theme="system">
                <strong>跟随系统</strong>
              </button>
            </div>
          </section>

          <section class="section-card">
            <div class="section-head">
              <h2>同步与导出</h2>
              <span class="meta">${E(appInfo.platform || 'macos')} · v${E(appInfo.version || '6.3.0')} · ${E(appInfo.channel || 'source')}</span>
            </div>
            <div class="row-actions">
              <button type="button" class="btn btn-soft" data-open-course-manager>管理课程</button>
              <button type="button" class="btn btn-soft" id="open-canvas-setup">配置 Canvas</button>
              <button type="button" class="btn btn-soft" id="trigger-manual-sync-modal">同步中心</button>
              <button type="button" class="btn btn-soft" data-download-ics="both">导出全部 .ics</button>
              <button type="button" class="btn btn-soft" data-download-ics="official">仅 Canvas .ics</button>
            </div>
          </section>

          <p class="settings-footnote">CampusKeep 独立本地工作台（非 Canvas 或高校官方出品）；官方截止与要求以 Canvas 原页为准。</p>
        </div>
      `,
    };
  }

  // ==================== Immersive Right Drawer ====================
  function renderDrawer() {
    const layer = $('#drawer-layer');
    if (!layer) return;
    if (!drawer) {
      layer.innerHTML = '';
      return;
    }

    if (drawer.kind === 'task') {
      const t = tasks().find((x) => x.key === drawer.key);
      if (!t) {
        drawer = null;
        layer.innerHTML = '';
        return;
      }
      const v = taskView(t);
      const pill = canvasStatusPill(t);
      const due = canvasDueText(t, true);
      const tone = toneFor(t);
      const targetVal = taskTarget(t);
      const isDirty = draftState?.key === t.key && draftState.dirty;
      const attachments = (t.local_files?.entries || []).filter((f) => f.key && !['AMBIGUOUS', 'UNSAFE_PATH'].includes(f.status));
      const c = t.canvas_status || {};
      const gradeRaw = c.raw;
      const hasVisibleGrade = t.source_verified === true && c.state === 'graded' && c.grade_visibility === 'visible' && gradeRaw;

      layer.innerHTML = `<div class="drawer" role="dialog" aria-modal="true" aria-label="${E(t.title)}" data-tone="${tone}">
        <div class="drawer-top">
          <button type="button" class="btn btn-sm btn-soft" data-close-drawer>← 返回</button>
          <div class="row-actions">
            <button type="button" class="btn btn-xs btn-plan" data-focus-task="${E(t.key)}">专注</button>
            <span class="course-badge" data-tone="${tone}">${E(courseCode(t))}</span>
          </div>
        </div>

        <div class="drawer-header-block">
          <h2>${E(t.title)}</h2>
          <div class="agenda-meta">
            <span class="pill ${pill.cls}">${E(pill.text)}</span>
            ${t.status && t.status !== 'todo' ? `<span class="pill is-plan">${E(TASK_STATUS_LABELS[t.status] || t.status)}</span>` : ''}
          </div>
        </div>

        <div class="workspace-tabs" role="tablist">
          <button type="button" role="tab" data-drawer-tab="read" aria-selected="${drawerTab === 'read'}">要求</button>
          <button type="button" role="tab" data-drawer-tab="plan" aria-selected="${drawerTab === 'plan'}">计划</button>
          <button type="button" role="tab" data-drawer-tab="record" aria-selected="${drawerTab === 'record'}">记录</button>
        </div>

        <div class="drawer-body">
          ${drawerTab === 'read' ? `
            <div class="facts-grid">
              <div class="fact-box">
                <span>${E(due.label)}</span>
                <strong>${E(due.text)}</strong>
              </div>
              <div class="fact-box">
                <span>提交状态</span>
                <strong>${E(pill.text)}</strong>
              </div>
            </div>
            <div class="row-actions">
              ${safeLink(t.source, 'Canvas 原文')}
              <button type="button" class="btn btn-sm btn-plan" data-drawer-tab="plan">编辑计划 →</button>
            </div>
            ${attachments.length ? `<div>
              <h3>关联资料 (${attachments.length})</h3>
              <div class="files-grid">${attachments.map(renderFileRowHtml).join('')}</div>
            </div>` : ''}
            <div>
              <h3>作业要求</h3>
              <div class="requirement-box">${E((t.work_entry?.original_text || t.text || '').trim() || '暂无要求正文。')}</div>
            </div>
          ` : ''}

          ${drawerTab === 'plan' ? `
            <form id="task-edit" class="plan-form" data-key="${E(t.key)}" data-dirty="${isDirty ? 'true' : 'false'}">
              <div class="section-head">
                <strong>状态</strong>
                <span id="save-state" class="save-badge${isDirty ? ' is-dirty' : ''}">${isDirty ? '未保存' : '已与本机同步'}</span>
              </div>
              <input type="hidden" name="status" value="${E(t.status || 'todo')}">
              <div class="plan-status-seg" role="group" aria-label="选择个人进度">
                ${[['todo', '待处理'], ['doing', '进行中'], ['waiting', '待核对'], ['done', '完成']].map(([val, lbl]) => `
                  <button type="button" data-plan-status="${val}" class="${(t.status || 'todo') === val ? 'selected' : ''}">${lbl}</button>
                `).join('')}
              </div>

              <div class="field-group">
                <label for="personal-due-input">目标时间</label>
                <input id="personal-due-input" class="field-input" type="datetime-local" name="personal_due" value="${E(fmtDateInputValue(ts(targetVal)))}">
                <div class="chip-strip">
                  <button type="button" class="filter-chip" data-target-preset="today">今天 18:00</button>
                  <button type="button" class="filter-chip" data-target-preset="tomorrow">明天 18:00</button>
                  <button type="button" class="filter-chip" data-target-preset="sunday">本周日 18:00</button>
                  <button type="button" class="filter-chip" data-target-preset="clear">清除</button>
                </div>
              </div>

              <div class="field-group">
                <label for="personal-note-input">笔记</label>
                <textarea id="personal-note-input" class="field-textarea" name="note" placeholder="记录思路或待问问题…">${E(t.note || '')}</textarea>
              </div>

              <div class="row-actions">
                <button type="submit" class="btn btn-primary">保存</button>
                <button type="button" class="btn btn-soft" data-archive-task="${E(t.key)}">${t.status === 'archived' ? '取消归档' : '归档'}</button>
              </div>
            </form>

            <div class="field-group">
              <label for="task-home-priority">首页显示</label>
              <select id="task-home-priority" class="ck-select">
                <option value="normal"${(t.home_preference || 'auto') === 'auto' || t.home_preference === 'normal' ? ' selected' : ''}>自动</option>
                <option value="high"${t.home_preference === 'high' ? ' selected' : ''}>置顶关注</option>
                <option value="hidden"${t.home_preference === 'hidden' ? ' selected' : ''}>不在首页显示</option>
              </select>
            </div>
          ` : ''}

          ${drawerTab === 'record' ? `
            ${hasVisibleGrade ? `<div class="facts-grid">
              ${typeof gradeRaw.score === 'number' ? `<div class="fact-box"><span>得分</span><strong>${E(gradeRaw.score)}</strong></div>` : ''}
              ${gradeRaw.grade ? `<div class="fact-box"><span>等级</span><strong>${E(gradeRaw.grade)}</strong></div>` : ''}
            </div>` : '<div class="empty-card"><strong>暂无评分记录</strong></div>'}
            <div class="fact-box">
              <span>观察时间</span>
              <strong>${E(fmtFullDate(c.observed_at || t.observed_at))}${sourceClaimCurrent(t) ? ' · 当前' : ' · 离线'}</strong>
            </div>
          ` : ''}
        </div>
      </div>`;
    } else if (drawer.kind === 'news') {
      const n = activities().find((x) => x.key === drawer.key);
      if (!n) {
        drawer = null;
        layer.innerHTML = '';
        return;
      }
      const tone = toneFor(n);
      const dueChange = (n.source_changes || []).find((c) => c.changed_fields?.includes('due_at'));
      layer.innerHTML = `<div class="drawer" role="dialog" aria-modal="true" aria-label="${E(n.title)}" data-tone="${tone}">
        <div class="drawer-top">
          <button type="button" class="btn btn-sm btn-soft" data-close-drawer>← 返回</button>
          <span class="course-badge" data-tone="${tone}">${E(courseCode(n))}</span>
        </div>
        <div class="drawer-header-block">
          <h2>${E(n.title)}</h2>
          <div class="agenda-meta">
            <span>${fmtFullDate(n.activity_time || n.published_at)}</span>
            ${dueChange ? `<span class="diff-chip"><s>${fmtFullDate(dueChange.date_before)}</s> → ${fmtFullDate(dueChange.date_after)}</span>` : ''}
          </div>
        </div>
        <div class="drawer-body">
          <div class="row-actions">
            ${safeLink(n.source, 'Canvas 原文')}
            <button type="button" class="btn btn-sm btn-soft" data-read="${E(n.key)}">${n.read ? '标未读' : '已读'}</button>
          </div>
          <div class="requirement-box">${E((n.text || n.work_entry?.original_text || '').trim() || '暂无正文。')}</div>
        </div>
      </div>`;
    }
  }

  function renderAll() {
    if (!S) return;
    routeState = parseRoute();
    renderSidebar();

    let view;
    if (routeState.page === 'tasks') {
      const urlView = routeState.q.get('view');
      if (urlView && ['pending', 'verify', 'all', 'history'].includes(urlView)) taskViewTab = urlView;
      view = renderTasksPage();
    } else if (routeState.page === 'course') {
      view = renderCoursePage(routeState);
    } else if (routeState.page === 'news') {
      view = renderNewsPage();
    } else if (routeState.page === 'files') {
      view = renderFilesPage();
    } else if (routeState.page === 'settings') {
      view = renderSettingsPage();
    } else {
      view = renderOverviewPage();
    }

    const eyebrow = $('#eyebrow');
    const title = $('#title');
    const subtitle = $('#subtitle');
    const badge = $('#context-badge');
    const headerActions = $('#header-actions');
    const banner = $('#banner');
    const content = $('#content');

    if (eyebrow) {
      eyebrow.hidden = !view.eyebrow;
      eyebrow.textContent = view.eyebrow || '';
    }
    if (title) title.textContent = view.title || 'CampusKeep';
    if (subtitle) {
      subtitle.hidden = !view.subtitle;
      subtitle.textContent = view.subtitle || '';
    }
    if (badge) {
      if (view.contextBadge?.text) {
        badge.hidden = false;
        badge.className = `context-pill ${view.contextBadge.cls || ''}`;
        badge.textContent = view.contextBadge.text;
      } else {
        badge.hidden = true;
      }
    }
    if (headerActions) headerActions.innerHTML = view.actionsHtml || '';
    if (banner && !startupRenderFailed) banner.innerHTML = '';
    if (content) content.innerHTML = `<div class="page">${view.html}</div>`;

    renderDrawer();
  }

  // ==================== Modals & User Mutations ====================
  function showModalHtml(html) {
    const m = $('#modal');
    if (!m) return null;
    m.innerHTML = html;
    if (!m.open) m.showModal();
    return m;
  }

  function closeModal() {
    const m = $('#modal');
    if (m?.open) m.close();
  }

  function openNewTaskModal(defaultCourseScope = '') {
    showModalHtml(`
      <h2>新建待办</h2>
      <form id="new-task-form" class="settings-stack">
        <div class="field-group">
          <label for="new-task-title">标题</label>
          <input id="new-task-title" class="field-input" name="title" required placeholder="输入待办事项…">
        </div>
        <div class="field-group">
          <label for="new-task-course">课程</label>
          <select id="new-task-course" class="field-input" name="course_scope">
            <option value="">个人</option>
            ${courses().map((c) => {
              const sc = scopeOf(c);
              return `<option value="${E(sc)}"${defaultCourseScope === sc ? ' selected' : ''}>${E(courseCode(c))} · ${E(courseFullTitle(c))}</option>`;
            }).join('')}
          </select>
        </div>
        <div class="field-group">
          <label for="new-task-due">目标时间</label>
          <input id="new-task-due" class="field-input" type="datetime-local" name="personal_due" value="${E(fmtDateInputValue(new Date().setHours(18, 0, 0, 0)))}">
        </div>
        <div class="field-group">
          <label for="new-task-note">笔记</label>
          <textarea id="new-task-note" class="field-textarea" name="note" placeholder="补充记录…"></textarea>
        </div>
        <div class="row-actions">
          <button type="submit" class="btn btn-primary">创建</button>
          <button type="button" class="btn btn-soft" data-close-modal>取消</button>
        </div>
      </form>
    `);
  }

  function openCourseManagerModal() {
    const catalog = S?.desktop_sync?.course_catalog || [];
    const selectedIds = new Set(S?.desktop_sync?.course_scope || courses().map((c) => Number(c.course_id)).filter(Boolean));
    showModalHtml(`
      <div class="section-head">
        <h2>管理课程</h2>
        ${S?.demo_semester ? '' : '<button type="button" class="btn btn-xs btn-soft" id="discover-courses-btn">发现 Canvas 课程</button>'}
      </div>
      <form id="course-select-form" class="settings-stack">
        <div class="stack-list">
          ${(catalog.length ? catalog : courses()).map((c) => {
            const id = c.id || c.course_id;
            const checked = selectedIds.size ? selectedIds.has(Number(id)) : true;
            return `<label class="agenda-card"><input type="checkbox" name="selected_course" value="${E(id)}" ${checked ? 'checked' : ''}> <strong>${E(c.name || c.course_name || c.code)}</strong></label>`;
          }).join('') || '<p class="meta">暂无课程清单，请先配置或点击发现课程。</p>'}
        </div>
        <div class="row-actions">
          <button type="submit" class="btn btn-primary" ${(catalog.length || courses().length) ? '' : 'disabled'}>保存</button>
          <button type="button" class="btn btn-soft" data-close-modal>关闭</button>
        </div>
      </form>
    `);
  }

  function openCanvasSetupModal() {
    const ds = S?.desktop_sync || {};
    const currentOrigin = ds.origin && !ds.origin.includes('.invalid') ? ds.origin : '';
    const originLocked = Boolean(ds.available && currentOrigin);
    showModalHtml(`
      <h2>配置 Canvas 连接</h2>
      <form id="canvas-setup-form" class="settings-stack">
        <div class="field-group">
          <label for="canvas-origin-input">Canvas 域名</label>
          <input id="canvas-origin-input" class="field-input" name="origin" type="url" required placeholder="https://canvas.example.edu" value="${E(currentOrigin)}" ${originLocked ? 'readonly' : ''}>
        </div>
        <div class="field-group">
          <label for="canvas-token-input">Access Token</label>
          <input id="canvas-token-input" class="field-input" name="token" type="password" autocomplete="off" placeholder="留空表示保留现存或复用本机凭据">
        </div>
        <div class="row-actions">
          <button type="submit" class="btn btn-primary">保存</button>
          <button type="button" class="btn btn-soft" id="reuse-canvas-btn">复用已有凭据</button>
          <button type="button" class="btn btn-soft" data-close-modal>关闭</button>
        </div>
      </form>
    `);
  }

  function syncModalBodyHtml() {
    const ds = S?.desktop_sync || {};
    const fs = S?.file_sync || {};
    const fd = S?.file_download || {};
    const conn = ds.connection || {};
    const connSaved = conn.status === 'saved' || conn.status === 'legacy';
    const isRunning = ds.status === 'running' || fs.status === 'running' || fd.status === 'running';
    const selectedCount = (ds.course_scope || []).length;
    const isDemo = Boolean(S?.demo_semester);
    const originDisplay = ds.origin && !ds.origin.includes('.invalid') ? ds.origin : '未配置域名';

    return `
      <div class="sync-panel-box">
        ${isDemo ? `
          <div class="sync-status-row">
            <span>工作区模式</span>
            <strong>离线演示</strong>
          </div>
          <div class="sync-status-row">
            <span>演示课程</span>
            <strong>${courses().length} 门</strong>
          </div>
        ` : `
          <div class="sync-status-row">
            <span>Canvas 域名</span>
            <strong>${E(originDisplay)}</strong>
          </div>
          <div class="sync-status-row">
            <span>本机凭据</span>
            <span class="pill ${connSaved ? 'is-good' : 'is-warn'}">${connSaved ? '已关联' : '未关联'}</span>
          </div>
          <div class="sync-status-row">
            <span>已选课程</span>
            <strong>${selectedCount} 门</strong>
          </div>
          ${ds.last_success_at ? `<div class="sync-status-row"><span>最近同步</span><strong>${E(fmtFullDate(ds.last_success_at))}</strong></div>` : ''}
          ${(ds.message || fs.message) ? `<div class="sync-message-bar">${E(fs.status === 'running' ? fs.message : (ds.message || fs.message))}</div>` : ''}
        `}
      </div>

      ${isDemo ? `<div class="notice-banner is-plan"><span>当前为离线演示模式</span></div>` : `
        <div class="row-actions">
          <button type="button" class="btn btn-primary" id="sync-run-live" ${isRunning ? 'disabled' : ''}>${ds.status === 'running' ? '正在同步作业…' : '同步作业与公告'}</button>
          <button type="button" class="btn btn-soft" id="sync-run-files" ${isRunning ? 'disabled' : ''}>${fs.status === 'running' ? '正在更新目录…' : '更新课件目录'}</button>
          <button type="button" class="btn btn-soft" id="discover-courses-btn" ${isRunning ? 'disabled' : ''}>发现课程</button>
        </div>
        <div class="row-actions">
          <button type="button" class="btn btn-sm btn-soft" data-open-course-manager>管理课程</button>
          <button type="button" class="btn btn-sm btn-soft" id="open-canvas-setup">配置凭据</button>
          ${!connSaved ? '<button type="button" class="btn btn-sm btn-soft" id="reuse-canvas-btn">复用本机凭据</button>' : ''}
          ${conn.access?.status === 'authorization_required' ? '<button type="button" class="btn btn-sm btn-soft" id="authorize-canvas-btn">授权钥匙串</button>' : ''}
        </div>
      `}
      <div class="row-actions">
        <button type="button" class="btn btn-soft" data-close-modal>关闭</button>
      </div>
    `;
  }

  function renderSyncModalInner() {
    const box = $('#sync-modal-body');
    if (box) box.innerHTML = syncModalBodyHtml();
  }

  function openSyncModal() {
    showModalHtml(`
      <h2>同步中心</h2>
      <div id="sync-modal-body" class="settings-stack">${syncModalBodyHtml()}</div>
    `);
  }

  function openDownloadConsentModal(fileKey) {
    const f = fileEntries().find((x) => x.key === fileKey);
    if (!f) {
      toast('找不到该文件记录');
      return;
    }
    showModalHtml(`
      <h2>获取原件</h2>
      <p><strong>${E(f.name || f.filename)}</strong></p>
      <p class="meta">${E(courseCode(f))} · ${fmtSize(f.size)}</p>
      <form id="download-consent-form" data-key="${E(fileKey)}" class="settings-stack">
        <label class="agenda-card"><input type="checkbox" name="consent" required> 确认联网获取该课件原件</label>
        <div class="row-actions">
          <button type="submit" class="btn btn-primary">获取</button>
          ${safeLink(f.source, 'Canvas 原页')}
          <button type="button" class="btn btn-soft" data-close-modal>取消</button>
        </div>
      </form>
    `);
  }

  function guardDirtyAndRun(fn) {
    if (draftState?.dirty) {
      showModalHtml(`
        <h2>放弃尚未保存的个人笔记修改？</h2>
        <p class="meta">你在当前作业的「我的计划」里仍有未保存更改。</p>
        <div class="row-actions">
          <button type="button" class="btn btn-danger" id="discard-draft-confirm">放弃并继续</button>
          <button type="button" class="btn btn-primary" data-close-modal>留下继续编辑</button>
        </div>
      `);
      $('#discard-draft-confirm').addEventListener('click', () => {
        draftState = null;
        closeModal();
        fn();
      }, { once: true });
      return;
    }
    fn();
  }

  function openTask(key) {
    guardDirtyAndRun(() => {
      drawer = { kind: 'task', key };
      drawerTab = 'read';
      draftState = { key, dirty: false };
      renderAll();
    });
  }

  function openNews(key) {
    guardDirtyAndRun(async () => {
      drawer = { kind: 'news', key };
      renderAll();
      const item = activities().find((n) => n.key === key);
      if (item && item.read !== true) {
        try {
          await api({ action: 'activity_read', key, read: true });
          await confirmLocalMutation();
          await refresh();
        } catch {
          // Non-blocking
        }
      }
    });
  }

  async function openFile(key) {
    const f = fileEntries().find((x) => x.key === key);
    if (!f || f.status !== 'AVAILABLE') {
      openDownloadConsentModal(key);
      return;
    }
    try {
      await api({ action: 'open_local_file', key });
      toast(`正在请求系统打开 ${f.name || '本地文件'}`);
    } catch (err) {
      toast(`打开文件失败：${err.message}`);
    }
  }

  function genOperationId() {
    if (window.crypto?.randomUUID) return window.crypto.randomUUID().replace(/-/g, '').toLowerCase();
    let out = '';
    while (out.length < 32) out += Math.floor(Math.random() * 16).toString(16);
    return out.slice(0, 32);
  }

  async function saveTaskPatch(key, patch) {
    const t = tasks().find((x) => x.key === key);
    const body = { action: 'task', key, operation_id: genOperationId(), patch };
    if (typeof t?.personal_revision === 'string' && /^[0-9a-f]{64}$/.test(t.personal_revision)) {
      body.expected_revision = t.personal_revision;
    }
    return api(body);
  }

  async function togglePersonalComplete(key) {
    const t = tasks().find((x) => x.key === key);
    if (!t) return;
    const prevStatus = t.status || 'todo';
    const nextStatus = prevStatus === 'done' ? 'todo' : 'done';
    try {
      await saveTaskPatch(key, { status: nextStatus });
      lastSingleUndo = { key, title: t.title, patch: { status: prevStatus } };
      await confirmLocalMutation();
      await refresh();
      toast(nextStatus === 'done' ? '已标记个人计划完成（Canvas 记录不受影响）' : '已恢复为待处理');
    } catch (err) {
      toast(`更新失败：${err.message}`);
    }
  }

  async function postponeTomorrow(key) {
    const t = tasks().find((x) => x.key === key);
    if (!t) return;
    const tomorrow = new Date();
    tomorrow.setDate(tomorrow.getDate() + 1);
    tomorrow.setHours(18, 0, 0, 0);
    const dueSec = Math.floor(tomorrow.getTime() / 1000);
    try {
      await saveTaskPatch(key, { personal_due: dueSec });
      await confirmLocalMutation();
      await refresh();
      toast('已将个人目标顺延到明天 18:00（Canvas 官方截止保持不变）');
    } catch (err) {
      toast(`未能顺延：${err.message}`);
    }
  }

  function applyPresetTarget(preset) {
    const input = $('#personal-due-input');
    if (!input) return;
    if (preset === 'clear') {
      input.value = '';
    } else {
      const d = new Date();
      if (preset === 'tomorrow') d.setDate(d.getDate() + 1);
      else if (preset === 'sunday') d.setDate(d.getDate() + ((7 - d.getDay()) % 7 || 7));
      d.setHours(18, 0, 0, 0);
      input.value = fmtDateInputValue(d.getTime());
    }
    markFormDirty();
  }

  function markFormDirty() {
    const form = $('#task-edit');
    if (!form) return;
    form.dataset.dirty = 'true';
    draftState = { key: form.dataset.key, dirty: true };
    const badge = $('#save-state');
    if (badge) {
      badge.className = 'save-badge is-dirty';
      badge.textContent = '有未保存的编辑';
    }
  }

  // ==================== Event Delegation ====================
  document.addEventListener('click', async (e) => {
    const el = e.target;

    if (el.closest('#theme-toggle')) {
      toggleTheme();
      return;
    }

    const setThemeBtn = el.closest('[data-set-theme]');
    if (setThemeBtn) {
      const theme = setThemeBtn.dataset.setTheme;
      localThemeOverride = theme;
      applyTheme(theme);
      try {
        await api({ action: 'workspace_preferences', theme });
        await confirmLocalMutation();
        await refresh();
        toast('外观偏好已保存');
      } catch {
        toast('已应用当前外观');
      }
      return;
    }

    if (el.closest('#refresh')) {
      refresh();
      return;
    }

    const goBtn = el.closest('[data-go]');
    if (goBtn) {
      location.hash = goBtn.dataset.go;
      return;
    }

    if (el.closest('[data-close-modal]')) {
      closeModal();
      return;
    }

    if (el.closest('[data-close-drawer]') || el.id === 'drawer-layer') {
      guardDirtyAndRun(() => {
        drawer = null;
        draftState = null;
        renderDrawer();
      });
      return;
    }

    const taskTrigger = el.closest('[data-task]');
    if (taskTrigger) {
      openTask(taskTrigger.dataset.task);
      return;
    }

    const newsTrigger = el.closest('[data-news]');
    if (newsTrigger) {
      openNews(newsTrigger.dataset.news);
      return;
    }

    const completeBtn = el.closest('[data-complete]');
    if (completeBtn) {
      completeBtn.disabled = true;
      await togglePersonalComplete(completeBtn.dataset.complete);
      if (completeBtn.isConnected) completeBtn.disabled = false;
      return;
    }

    const postponeBtn = el.closest('[data-postpone-tomorrow]');
    if (postponeBtn) {
      await postponeTomorrow(postponeBtn.dataset.postponeTomorrow);
      return;
    }

    const fileBtn = el.closest('[data-file],[data-download]');
    if (fileBtn) {
      await openFile(fileBtn.dataset.file || fileBtn.dataset.download);
      return;
    }

    const revealBtn = el.closest('[data-reveal]');
    if (revealBtn) {
      try {
        await api({ action: 'reveal_local_file', key: revealBtn.dataset.reveal });
        toast(`已在 ${revealAppName()} 中定位文件`);
      } catch (err) {
        toast(`未能打开文件位置：${err.message}`);
      }
      return;
    }

    const readBtn = el.closest('[data-read]');
    if (readBtn) {
      const k = readBtn.dataset.read;
      const item = activities().find((n) => n.key === k);
      try {
        await api({ action: 'activity_read', key: k, read: item?.read !== true });
        await confirmLocalMutation();
        await refresh();
      } catch (err) {
        toast(`更新已读状态失败：${err.message}`);
      }
      return;
    }

    if (el.closest('#read-all-news')) {
      const btn = el.closest('#read-all-news');
      const keys = activities().filter((n) => !n.read).map((n) => n.key);
      if (btn) btn.disabled = true;
      try {
        await Promise.all(keys.map((k) => api({ action: 'activity_read', key: k, read: true })));
        await confirmLocalMutation();
        await refresh();
        toast(`已将 ${keys.length} 条动态标为已读`);
      } catch (err) {
        toast(`批量标为已读失败：${err.message}`);
      } finally {
        if (btn?.isConnected) btn.disabled = false;
      }
      return;
    }

    const undoBtn = el.closest('#undo-action');
    if (undoBtn) {
      try {
        if (undoBtn.dataset.singleUndo && lastSingleUndo) {
          const item = lastSingleUndo;
          lastSingleUndo = null;
          await saveTaskPatch(item.key, item.patch);
        } else {
          await api({ action: 'undo_tasks', id: undoBtn.dataset.undoId });
        }
        await confirmLocalMutation();
        await refresh();
        toast('已撤销刚才的个人调整');
      } catch (err) {
        toast(`无法撤销：${err.message}`);
      }
      return;
    }

    const newTaskTrigger = el.closest('[data-new-task]');
    if (newTaskTrigger) {
      openNewTaskModal(newTaskTrigger.dataset.newTask || '');
      return;
    }

    if (el.closest('#manage-courses,[data-open-course-manager]')) {
      openCourseManagerModal();
      return;
    }

    if (el.closest('#open-canvas-setup')) {
      openCanvasSetupModal();
      return;
    }

    if (el.closest('#sync-open,#trigger-manual-sync-modal,[data-open-sync-modal]')) {
      openSyncModal();
      return;
    }

    if (el.closest('#sync-run-live')) {
      const selected = (S?.desktop_sync?.course_scope || []).map(Number).filter(Boolean);
      if (!selected.length) {
        toast('请先在管理课程中勾选至少一门课程');
        return;
      }
      try {
        await api({ action: 'manual_sync', mode: 'live', consent: true, courses: selected });
        await refresh();
        renderSyncModalInner();
        toast('已启动作业与公告同步');
      } catch (err) {
        toast(humanError(err));
      }
      return;
    }

    if (el.closest('#sync-run-files,#refresh-files-catalog')) {
      if (S?.demo_semester) {
        toast('演示模式不支持联网更新目录');
        return;
      }
      const selected = (S?.desktop_sync?.course_scope || []).map(Number).filter(Boolean);
      if (!selected.length) {
        toast('请先在管理课程中勾选至少一门课程');
        return;
      }
      try {
        await api({ action: 'sync_files', consent: true, courses: selected });
        await refresh();
        renderSyncModalInner();
        toast('已启动课件目录更新');
      } catch (err) {
        toast(humanError(err));
      }
      return;
    }

    if (el.closest('#discover-courses-btn')) {
      try {
        await api({ action: 'discover_courses', consent: true });
        await refresh();
        renderSyncModalInner();
        toast('正在拉取 Canvas 课程清单…');
      } catch (err) {
        toast(humanError(err));
      }
      return;
    }

    if (el.closest('#reuse-canvas-btn')) {
      try {
        await api({ action: 'reuse_canvas_connection', confirm: true });
        await refresh();
        if ($('#sync-modal-body')) renderSyncModalInner();
        toast('已关联本机已有 Canvas 凭据');
      } catch (err) {
        toast(humanError(err));
      }
      return;
    }

    if (el.closest('#authorize-canvas-btn')) {
      try {
        await api({ action: 'authorize_canvas_access', confirm: true });
        await refresh();
        if ($('#sync-modal-body')) renderSyncModalInner();
        toast('已获得钥匙串凭据读取授权');
      } catch (err) {
        toast(humanError(err));
      }
      return;
    }

    const tTabBtn = el.closest('[data-task-tab]');
    if (tTabBtn) {
      taskViewTab = tTabBtn.dataset.taskTab;
      renderAll();
      return;
    }

    const tcChip = el.closest('[data-task-course]');
    if (tcChip) {
      taskCourseFilter = tcChip.dataset.taskCourse;
      renderAll();
      return;
    }

    if (el.closest('#batch-toggle')) {
      batchMode = !batchMode;
      selectedTaskKeys.clear();
      renderAll();
      return;
    }

    const bulkBtn = el.closest('[data-bulk-status]');
    if (bulkBtn && selectedTaskKeys.size) {
      try {
        await api({ action: 'bulk_tasks', keys: [...selectedTaskKeys], status: bulkBtn.dataset.bulkStatus });
        selectedTaskKeys.clear();
        batchMode = false;
        await confirmLocalMutation();
        await refresh();
        toast('批量更新已生效，可随时撤销');
      } catch (err) {
        toast(`批量操作失败：${err.message}`);
      }
      return;
    }

    if (el.closest('#reset-task-filters')) {
      taskSearch = '';
      taskCourseFilter = '';
      taskSourceFilter = 'all';
      taskPersonalFilter = 'all';
      taskViewTab = 'all';
      renderAll();
      return;
    }

    const nfBtn = el.closest('[data-news-filter]');
    if (nfBtn) {
      newsFilter = nfBtn.dataset.newsFilter;
      renderAll();
      return;
    }

    const fcBtn = el.closest('[data-file-course]');
    if (fcBtn) {
      fileCourseFilter = fcBtn.dataset.fileCourse;
      renderAll();
      return;
    }

    const dTab = el.closest('[data-drawer-tab]');
    if (dTab) {
      const next = dTab.dataset.drawerTab;
      if (drawerTab !== next) {
        drawerTab = next;
        renderDrawer();
      }
      return;
    }

    const psBtn = el.closest('[data-plan-status]');
    if (psBtn) {
      const form = $('#task-edit');
      if (form) {
        form.elements.status.value = psBtn.dataset.planStatus;
        form.querySelectorAll('[data-plan-status]').forEach((b) => b.classList.toggle('selected', b === psBtn));
        markFormDirty();
      }
      return;
    }

    const presetBtn = el.closest('[data-target-preset]');
    if (presetBtn) {
      applyPresetTarget(presetBtn.dataset.targetPreset);
      return;
    }

    const archBtn = el.closest('[data-archive-task]');
    if (archBtn) {
      const k = archBtn.dataset.archiveTask;
      const t = tasks().find((x) => x.key === k);
      if (t) {
        try {
          await saveTaskPatch(k, { status: t.status === 'archived' ? 'todo' : 'archived' });
          draftState = null;
          await confirmLocalMutation();
          await refresh();
          toast(t.status === 'archived' ? '已从归档恢复' : '已移至个人历史归档');
        } catch (err) {
          toast(`操作失败：${err.message}`);
        }
      }
      return;
    }

    if (el.closest('#archive-refresh-preview')) {
      await loadArchivePreview(true);
      toast('档案预览统计已刷新');
      return;
    }

    if (el.closest('#archive-export-btn')) {
      archiveExportBusy = true;
      renderAll();
      try {
        const scopes = archiveSelectedScopes ? [...archiveSelectedScopes] : undefined;
        const res = await api({
          action: 'semester_archive_export',
          scopes,
          include_files: archiveIncludeFiles,
          include_notes: archiveIncludeNotes,
          create_zip: archiveCreateZip,
        });
        archiveLastResult = res.archive || res.result || res;
        toast(`离线学期档案已导出：${archiveLastResult.archive_id || ''}`);
      } catch (err) {
        toast(`导出失败：${err.message}`);
      } finally {
        archiveExportBusy = false;
        renderAll();
      }
      return;
    }

    const revArchBtn = el.closest('[data-reveal-archive]');
    if (revArchBtn) {
      try {
        await api({ action: 'reveal_archive_export', archive_id: revArchBtn.dataset.revealArchive });
        toast(`已在 ${revealAppName()} 中打开离线档案目录`);
      } catch (err) {
        toast(`未能打开目录：${err.message}`);
      }
      return;
    }

    const pulseBtn = el.closest('[data-pulse-day]');
    if (pulseBtn) {
      const dk = pulseBtn.dataset.pulseDay;
      selectedPulseDate = selectedPulseDate === dk ? '' : dk;
      renderAll();
      return;
    }

    if (el.closest('#pulse-clear')) {
      selectedPulseDate = '';
      renderAll();
      return;
    }

    if (el.closest('#toggle-expand-plans')) {
      expandTodayPlans = !expandTodayPlans;
      renderAll();
      return;
    }

    const layoutBtn = el.closest('[data-task-layout]');
    if (layoutBtn) {
      taskLayoutMode = layoutBtn.dataset.taskLayout;
      renderAll();
      return;
    }

    const moveBtn = el.closest('[data-move-task]');
    if (moveBtn) {
      const k = moveBtn.dataset.moveTask;
      const nextSt = moveBtn.dataset.nextStatus;
      try {
        await saveTaskPatch(k, { status: nextSt });
        await confirmLocalMutation();
        await refresh();
        toast(`已将个人进度流转至「${TASK_STATUS_LABELS[nextSt] || nextSt}」`);
      } catch (err) {
        toast(`流转失败：${err.message}`);
      }
      return;
    }

    const focusBtn = el.closest('[data-focus-task]');
    if (focusBtn) {
      startFocus(focusBtn.dataset.focusTask, 25);
      return;
    }

    const presetFocusBtn = el.closest('[data-focus-min]');
    if (presetFocusBtn) {
      setFocusMinutes(Number(presetFocusBtn.dataset.focusMin));
      return;
    }

    if (el.closest('#focus-toggle-run')) {
      toggleFocusPause();
      return;
    }

    if (el.closest('#focus-stop')) {
      stopFocus();
      return;
    }

    const icsBtn = el.closest('[data-download-ics]');
    if (icsBtn) {
      downloadCalendar(icsBtn.dataset.downloadIcs || 'both');
      return;
    }
  });

  document.addEventListener('input', (e) => {
    const t = e.target;
    if (t.id === 'course-search') { renderSidebar(); return; }
    if (t.id === 'task-search') {
      taskSearch = t.value;
      const reg = $('#tasks-list-region');
      if (reg) {
        const { base, rows } = computedTaskRows();
        reg.innerHTML = renderTasksListInner(base, rows);
      }
      return;
    }
    if (t.id === 'file-search') {
      fileSearch = t.value;
      const reg = $('#files-list-region');
      if (reg) reg.innerHTML = renderFilesListInner(filteredFilesList());
      return;
    }
    if (t.closest('#task-edit')) { markFormDirty(); }
  });

  document.addEventListener('change', async (e) => {
    const t = e.target;
    if (t.id === 'task-source-filter') { taskSourceFilter = t.value; renderAll(); return; }
    if (t.id === 'task-sort') { taskSort = t.value; renderAll(); return; }
    if (t.id === 'file-only-avail') { fileOnlyAvail = t.checked; renderAll(); return; }
    if (t.id === 'batch-select-all') {
      document.querySelectorAll('[data-select-task]').forEach((box) => {
        if (t.checked) selectedTaskKeys.add(box.dataset.selectTask);
        else selectedTaskKeys.delete(box.dataset.selectTask);
      });
      renderAll();
      return;
    }
    if (t.dataset.selectTask) {
      if (t.checked) selectedTaskKeys.add(t.dataset.selectTask);
      else selectedTaskKeys.delete(t.dataset.selectTask);
      renderAll();
      return;
    }
    if (t.dataset.archiveScope) {
      if (!archiveSelectedScopes) archiveSelectedScopes = new Set(courses().map((c) => scopeOf(c)));
      if (t.checked) archiveSelectedScopes.add(t.dataset.archiveScope);
      else archiveSelectedScopes.delete(t.dataset.archiveScope);
      renderAll();
      return;
    }
    if (t.id === 'archive-opt-files') { archiveIncludeFiles = t.checked; renderAll(); return; }
    if (t.id === 'archive-opt-notes') { archiveIncludeNotes = t.checked; renderAll(); return; }
    if (t.id === 'archive-opt-zip') { archiveCreateZip = t.checked; renderAll(); return; }
    if (t.id === 'task-home-priority' && drawer?.kind === 'task') {
      try {
        await api({ action: 'task_home_priority', key: drawer.key, value: t.value });
        await confirmLocalMutation();
        await refresh();
        toast('首页展示偏好已保存');
      } catch (err) {
        toast(`保存偏好失败：${err.message}`);
      }
    }
  });

  document.addEventListener('submit', async (e) => {
    const f = e.target;
    if (f.id === 'task-edit') {
      e.preventDefault();
      const key = f.dataset.key;
      const dueStr = f.elements.personal_due.value;
      const parsedMs = dueStr ? Date.parse(dueStr) : null;
      if (dueStr && !Number.isFinite(parsedMs)) {
        toast('请填写有效的个人目标日期');
        return;
      }
      const dueSec = parsedMs ? Math.floor(parsedMs / 1000) : null;
      const patch = {
        status: f.elements.status.value,
        personal_due: dueSec,
        note: f.elements.note.value,
      };
      try {
        await saveTaskPatch(key, patch);
        draftState = null;
        await confirmLocalMutation();
        await refresh();
        toast('个人计划已保存到本机');
      } catch (err) {
        toast(`保存失败：${err.message}`);
      }
      return;
    }

    if (f.id === 'new-task-form') {
      e.preventDefault();
      const fd = new FormData(f);
      const dueVal = fd.get('personal_due');
      const sc = String(fd.get('course_scope') || '');
      const courseRec = courses().find((c) => scopeOf(c) === sc);
      try {
        await api({
          action: 'add_task',
          title: String(fd.get('title') || '').trim(),
          course: courseRec ? courseCode(courseRec) : '个人',
          course_scope: sc,
          scope: sc,
          due_at: dueVal ? new Date(String(dueVal)).toISOString() : null,
          note: String(fd.get('note') || ''),
        });
        closeModal();
        await confirmLocalMutation();
        await refresh();
        toast('个人待办已创建');
      } catch (err) {
        toast(`创建失败：${err.message}`);
      }
      return;
    }

    if (f.id === 'course-select-form') {
      e.preventDefault();
      const selected = new FormData(f).getAll('selected_course').map(Number);
      try {
        await api({ action: 'select_courses', courses: selected });
        closeModal();
        await confirmLocalMutation();
        await refresh();
        toast('课程勾选已更新');
      } catch (err) {
        toast(`更新失败：${err.message}`);
      }
      return;
    }

    if (f.id === 'canvas-setup-form') {
      e.preventDefault();
      const fd = new FormData(f);
      const origin = String(fd.get('origin') || '').trim();
      const token = String(fd.get('token') || '').trim();
      const existingOrigin = S?.desktop_sync?.origin || '';
      try {
        if (origin && !(S?.desktop_sync?.available && existingOrigin === origin)) {
          await api({ action: 'setup_canvas', origin, confirm: true });
        }
        if (token) await api({ action: 'canvas_credential', token });
        closeModal();
        await refresh();
        toast('Canvas 配置已保存');
      } catch (err) {
        toast(`配置保存失败：${humanError(err)}`);
      }
      return;
    }

    if (f.id === 'download-consent-form') {
      e.preventDefault();
      const key = f.dataset.key;
      try {
        await api({ action: 'download_file', key, consent: true });
        closeModal();
        await refresh();
        toast('已开始下载');
      } catch (err) {
        toast(`获取文件失败：${humanError(err)}`);
      }
    }
  });

  window.addEventListener('hashchange', () => {
    if (drawer) {
      guardDirtyAndRun(() => {
        drawer = null;
        draftState = null;
        renderAll();
      });
    } else {
      renderAll();
    }
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && drawer && !$('#modal')?.open && !$('#cmdk-dialog')?.open) {
      guardDirtyAndRun(() => {
        drawer = null;
        draftState = null;
        renderDrawer();
      });
    }
  });

  // ==================== Focus Pomodoro & ICS Export ====================
  function fmtClock(sec) {
    const s = Math.max(0, Math.floor(sec));
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
  }

  function renderFocusDock() {
    const dock = $('#focus-dock');
    if (!dock) return;
    if (!focusSession) {
      dock.hidden = true;
      dock.innerHTML = '';
      return;
    }
    dock.hidden = false;
    dock.innerHTML = `
      <div class="focus-dock-top">
        <span class="focus-dock-label">专注 · ${E(focusSession.course)}</span>
        <button type="button" id="focus-stop" class="focus-dock-close" aria-label="关闭专注时钟">✕</button>
      </div>
      <button type="button" class="focus-dock-task" data-task="${E(focusSession.key)}">${E(focusSession.title)}</button>
      <div class="focus-dock-timer-row">
        <strong id="focus-clock-val" class="focus-clock">${fmtClock(focusSession.remainingSec)}</strong>
        <div class="focus-presets">
          ${[15, 25, 45].map((m) => `<button type="button" class="focus-preset-btn${focusSession.minutes === m ? ' selected' : ''}" data-focus-min="${m}">${m}m</button>`).join('')}
        </div>
      </div>
      <div class="focus-dock-actions">
        <button type="button" id="focus-toggle-run" class="focus-act-btn primary">${focusSession.running ? '暂停' : '继续'}</button>
        <button type="button" class="focus-act-btn" data-task="${E(focusSession.key)}">要求</button>
      </div>
    `;
  }

  function startFocus(key, minutes = 25) {
    const t = tasks().find((x) => x.key === key);
    if (!t) return;
    if (focusSession?.timer) clearInterval(focusSession.timer);
    focusSession = {
      key: t.key,
      title: t.title || '专注任务',
      course: courseCode(t),
      minutes,
      remainingSec: minutes * 60,
      endAt: Date.now() + minutes * 60 * 1000,
      running: true,
      timer: null,
    };
    focusSession.timer = setInterval(() => {
      if (!focusSession || !focusSession.running) return;
      focusSession.remainingSec = Math.max(0, Math.round((focusSession.endAt - Date.now()) / 1000));
      const clockEl = $('#focus-clock-val');
      if (clockEl) clockEl.textContent = fmtClock(focusSession.remainingSec);
      if (focusSession.remainingSec === 0) {
        clearInterval(focusSession.timer);
        focusSession.timer = null;
        focusSession.running = false;
        toast(`「${focusSession.title}」本轮专注完成！`);
        renderFocusDock();
      }
    }, 500);
    renderFocusDock();
    toast(`已启动 ${minutes} 分钟沉浸专注：${focusSession.title}`);
  }

  function toggleFocusPause() {
    if (!focusSession) return;
    focusSession.running = !focusSession.running;
    if (focusSession.running) {
      focusSession.endAt = Date.now() + focusSession.remainingSec * 1000;
    }
    renderFocusDock();
  }

  function setFocusMinutes(minutes) {
    if (!focusSession) return;
    startFocus(focusSession.key, minutes);
  }

  function stopFocus() {
    if (focusSession?.timer) clearInterval(focusSession.timer);
    focusSession = null;
    renderFocusDock();
  }

  async function downloadCalendar(mode = 'both') {
    try {
      const resp = await fetch(`/api/calendar.ics?mode=${encodeURIComponent(mode)}`, { cache: 'no-store' });
      if (!resp.ok) throw Error('ics_export_failed');
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `campuskeep-${mode}.ics`;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast('已生成标准 .ics 日历文件，可直接导入 Apple/Google 日历');
    } catch (err) {
      toast(`日历导出失败：${err.message}`);
    }
  }

  window.CK = {
    state: () => S,
    isWindowsPlatform,
    refresh,
    openTask,
    openNews,
    openFile,
    openNewTask: () => openNewTaskModal(),
    openTasksBoard: () => { taskLayoutMode = 'board'; location.hash = 'tasks'; renderAll(); },
    startFocus,
    downloadCalendar,
    toggleTheme,
  };

  refresh();
})();
