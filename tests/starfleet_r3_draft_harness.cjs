'use strict';
// 复用上一轮真实产品 VM 宿主；此适配不复制产品事件处理器。
const assert = require('node:assert/strict');
const {Host, Event, Element, fixture, base, scope, key, draft} = require('./starfleet_frontend_harness.cjs');

const asyncErrors = [];
const onUnhandled = error => asyncErrors.push(error);

function focusable(node, sequential = true) {
  if (!(node instanceof Element) || !node.isConnected) return false;
  for (let p = node; p instanceof Element; p = p.parentElement) {
    if (p.hasAttribute('hidden') || p.hasAttribute('inert') || p.hasAttribute('disabled')) return false;
    if (p.tagName === 'DETAILS' && !p.open && node !== p.querySelector('summary') && p.contains(node)) return false;
  }
  const raw = node.getAttribute('tabindex');
  if (raw !== null) return sequential ? Number(raw) >= 0 : true;
  if (node.tagName === 'INPUT' && node.getAttribute('type') === 'hidden') return false;
  return ['BUTTON', 'INPUT', 'SELECT', 'TEXTAREA', 'SUMMARY'].includes(node.tagName)
    || (node.tagName === 'A' && node.hasAttribute('href'));
}
const originalFocus = Element.prototype.focus;

function tabbables(host, container = host.document.body) {
  return container.querySelectorAll('*').filter(node => focusable(node, true));
}
function simulatedTab(host, reverse = false) {
  const active = host.document.activeElement;
  const event = new Event('keydown', {bubbles: true, key: 'Tab', shiftKey: reverse});
  active.dispatchEvent(event);
  if (event.defaultPrevented) return;
  const stops = tabbables(host);
  assert.ok(stops.length, '模拟键盘默认行为要求存在可聚焦元素');
  const at = stops.indexOf(active);
  const next = at < 0 ? (reverse ? stops.length - 1 : 0)
    : (at + (reverse ? -1 : 1) + stops.length) % stops.length;
  stops[next].focus();
}
function check(checks, name, pass, details = '') {
  checks.push({name, pass: Boolean(pass), ...(details ? {details} : {})});
}
async function turn(host) {
  await host.micro();
  if (asyncErrors.length) throw asyncErrors.shift();
}
async function waitFor(predicate, host, label) {
  for (let i = 0; i < 100; i++) {
    await turn(host);
    if (predicate()) return;
  }
  throw Error('等待条件超时：' + label);
}
function gateRecord() {
  let resolveStarted; let resolveGate; let rejectGate;
  const started = new Promise(resolve => { resolveStarted = resolve; });
  const waiting = new Promise((resolve, reject) => { resolveGate = resolve; rejectGate = reject; });
  return {started, waiting, resolveStarted, release: () => resolveGate(), fail: error => rejectGate(error || Error('synthetic_save_failed'))};
}
class ControlledTransport {
  constructor(initialState) {
    this.saved = structuredClone(initialState); this.posts = []; this.gets = [];
    this.gates = [];
  }
  holdNext(method, selector) {
    const gate = gateRecord(); this.gates.push({method, selector, gate}); return gate;
  }
  async fetch(url, options = {}, host) {
    const u = new URL(url, base); const method = options.method || 'GET';
    const gateIndex = this.gates.findIndex(x => x.method === method && (!x.selector || x.selector(u, options)));
    const held = gateIndex < 0 ? null : this.gates.splice(gateIndex, 1)[0].gate;
    if (method === 'GET' && ['/api/state', '/api/live-status', '/api/ping'].includes(u.pathname)) {
      const snapshot = structuredClone(u.pathname === '/api/ping' ? {ok: true} : this.saved);
      const record = {url: u.href, snapshot: structuredClone(snapshot), delivered: false}; this.gets.push(record);
      if (held) { held.resolveStarted(structuredClone(snapshot)); await held.waiting; }
      record.delivered = true; record.deliveredState = structuredClone(snapshot);
      return {ok: true, json: async () => structuredClone(snapshot)};
    }
    if (method === 'POST' && u.pathname === '/api/action') {
      let body;
      try { body = JSON.parse(options.body || '{}'); } catch { throw Error('invalid_synthetic_json'); }
      const allowed = new Set(['task', 'ai_settings', 'cloud_sync_settings']);
      if (!allowed.has(body.action)) {
        host.forbidden.push({url: u.href, method, action: body.action});
        throw Error('未声明 POST action：' + String(body.action));
      }
      const record = {url: u.href, action: body.action, body: structuredClone(body), completed: false};
      this.posts.push(record);
      if (held) { held.resolveStarted(structuredClone(body));
        try { await held.waiting; } catch (error) { record.failed = true; return {ok: false, json: async () => ({error: error.message})}; }
      }
      if (body.action === 'task') {
        const task = this.saved.tasks.find(item => item.key === body.key);
        if (!task || !body.patch) throw Error('invalid_task_patch');
        Object.assign(task, body.patch, {personal_revision: '1'.repeat(64)});
      } else if (body.action === 'ai_settings') {
        const {api_key, ...safeSettings} = body;
        this.saved.ai_settings = {...(this.saved.ai_settings || {}), ...safeSettings,
          credential_status: api_key ? 'present' : (this.saved.ai_settings?.credential_status || 'missing')};
        delete this.saved.ai_settings.api_key;
      } else {
        this.saved.cloud_sync = {...(this.saved.cloud_sync || {}), ...body};
        delete this.saved.cloud_sync.action;
      }
      record.completed = true;
      return {ok: true, json: async () => body.action === 'task'
        ? {ok: true, personal_revision: '1'.repeat(64)} : {ok: true}};
    }
    host.forbidden.push({url: u.href, method});
    throw Error('未声明请求 ' + method + ' ' + u.href);
  }
}
function syntheticState() {
  const state = structuredClone(fixture);
  state.tasks[0].note = '已保存笔记';
  state.tasks[0].personal_revision = '0'.repeat(64);
  state.tasks[0].personal_due = '';
  state.ai_settings = {enabled: true, provider: 'compatible', model: 'offline-model',
    base_url: 'https://api.openai.com/v1', summary_mode: 'manual_single',
    enable_summary: true, enable_translate: true, reasoning_effort: 'auto', service_tier: 'default'};
  state.auto_sync = {mode: 'manual', courses: [], interval: 120};
  return state;
}
async function makeHost() {
  const state = syntheticState(); const transport = new ControlledTransport(state);
  const host = new Host({state, fetch: transport.fetch.bind(transport)});
  host.transport = transport;
  await host.settle();
  return host;
}
function installStateGate(host) {
  let gate;
  return {holdNext() { gate = host.transport.holdNext('GET', u => u.pathname === '/api/state'); },
    get started() { return gate.started; }, release() { gate.release(); }};
}

async function focusScenario() {
  const host = await makeHost();
  const checks = [];
  // 焦点宿主契约仅在本场景生效；导入共享模块不能修改其他场景的宿主。
  Element.prototype.focus = function focusWithHostContract(options) {
    if (!focusable(this, false)) return;
    return originalFocus.call(this, options);
  };
  try {
    await host.click('nav a[data-page=due]');
    const row = host.$('#content [data-task]');
    row.focus();
    row.click();
    await host.settle();
    const drawer = host.$('#drawer-layer .drawer');
    check(checks, '当前产品详情以 modal dialog DOM 打开', drawer.getAttribute('role') === 'dialog' && drawer.getAttribute('aria-modal') === 'true');

    const hidden = host.document.createElement('div'); hidden.setAttribute('hidden', '');
    const hiddenButton = host.document.createElement('button'); hidden.appendChild(hiddenButton); host.document.body.appendChild(hidden);
    const disabled = host.document.createElement('button'); disabled.setAttribute('disabled', ''); host.document.body.appendChild(disabled);
    const live = host.document.createElement('button'); host.document.body.appendChild(live);
    hiddenButton.focus(); disabled.focus();
    check(checks, '宿主排除隐藏/禁用焦点并保留有效焦点目标',
      host.document.activeElement !== hiddenButton && host.document.activeElement !== disabled && focusable(live));
    hidden.remove(); disabled.remove(); live.remove();

    const inside = tabbables(host, drawer);
    assert.ok(inside.length >= 2, '详情抽屉应有多个真实产品 DOM 焦点目标');
    inside[0].focus();
    for (let i = 0; i < inside.length; i++) {
      simulatedTab(host, false);
      assert.equal(host.document.activeElement, inside[(i + 1) % inside.length], '每一步 Tab 必须按顺序留在详情内');
    }
    const forwardWrapped = host.document.activeElement === inside[0];
    check(checks, '详情焦点正向循环边界（模拟键盘默认行为）', forwardWrapped,
      '没有把模拟默认 Tab 当成真实浏览器键盘证据');
    inside[0].focus(); simulatedTab(host, true);
    const reverseBoundary = host.document.activeElement === inside[inside.length - 1];
    check(checks, '详情焦点反向边界（模拟键盘默认行为）', reverseBoundary,
      '旧 Astra 专属焦点循环未按旧实现伪造');

    const note = host.$('#personal-note-input');
    note.focus(); note.value = draft; note.setSelectionRange(2, 7, 'backward');
    note.dispatchEvent(new Event('input', {bubbles: true})); await host.settle();
    note.composing = true; note.dispatchEvent(new Event('compositionstart', {bubbles: true}));
    note.dispatchEvent(new Event('keydown', {bubbles: true, key: 'Escape', isComposing: true}));
    await host.settle();
    check(checks, 'IME 组合期间 Escape 不取消草稿或触发导航',
      host.$('#task-edit') && host.$('#task-edit').dataset.dirty === 'true' && !host.$('#modal').open);
    note.composing = false; note.dispatchEvent(new Event('compositionend', {bubbles: true})); await host.settle();

    note.dispatchEvent(new Event('keydown', {bubbles: true, key: 'Escape'})); await host.settle();
    const keep = host.$('#modal').querySelectorAll('[data-close-modal]').find(n => n.textContent === '留下');
    assert.ok(keep, 'Escape 应出现保留编辑选项'); keep.click(); await host.settle();
    check(checks, 'Escape 取消离开后保留详情草稿与选择区间',
      host.$('#personal-note-input') === note && note.value === draft && note.selectionStart === 2 && note.selectionEnd === 7);

    note.dispatchEvent(new Event('keydown', {bubbles: true, key: 'Escape'})); await host.settle();
    host.$('#discard-draft-confirm').click(); await host.settle();
    check(checks, '放弃草稿后精确回焦触发详情的原任务行',
      host.document.querySelector('#task-edit') === null && host.document.activeElement === row && row.isConnected);

    const historyHost = await makeHost();
    const sequence = [];
    historyHost.window.addEventListener('popstate', () => sequence.push('popstate'));
    historyHost.window.addEventListener('hashchange', () => sequence.push('hashchange'));
    historyHost.location.hash = '#due'; await historyHost.settle();
    sequence.length = 0; historyHost.history.back(); await historyHost.step();
    check(checks, '宿主按 popstate 再 hashchange 顺序派发历史事件',
      JSON.stringify(sequence) === JSON.stringify(['popstate', 'hashchange']), JSON.stringify(sequence));
    historyHost.clock.timers.clear();

    const parent = host.document.createElement('div'); const child = host.document.createElement('button');
    parent.appendChild(child); host.document.body.appendChild(parent);
    const propagation = [];
    child.addEventListener('r3-contract', () => propagation.push('child'));
    parent.addEventListener('r3-contract', e => { propagation.push('parent'); e.stopPropagation(); });
    host.document.body.addEventListener('r3-contract', () => propagation.push('body'));
    child.dispatchEvent(new Event('r3-contract', {bubbles: true}));
    check(checks, '宿主事件冒泡并尊重 stopPropagation', JSON.stringify(propagation) === '["child","parent"]');
    parent.remove();

    let fired = false; const timer = host.clock.set(() => { fired = true; }, 5, 0);
    host.clock.clear(timer); host.clock.advance(10); host.clock.runDue();
    check(checks, '宿主取消的计时器不会执行', fired === false);
    assert.throws(() => host.$('button:unsupported'), /未支持选择器/);
    check(checks, '未支持选择器明确失败而非静默匹配', true);
    check(checks, 'host 对未实现 DOM API 不提供万能空操作', typeof host.document.createRange === 'undefined');
    host.finish();
    return {scenario: 'focus', checks, status: checks.every(x => x.pass) ? 'PASS' : 'FAIL',
      scope: 'Node VM 模拟 DOM 行为证据；非真实浏览器键盘默认、布局、系统焦点或原生双端验收。',
      historical: ['旧 Astra 专属入口不存在于当前 app.js 的 R1 焦点路径；不伪造、不计为通过。'],
      remaining: ['其他 Playwright 文件仍未清零。']};
  } finally {
    Element.prototype.focus = originalFocus;
    host.clock.timers.clear();
  }
}

async function refreshScenario(which) {
  const host = await makeHost();
  const checks = [];
  const gate = installStateGate(host);
  try {
    if (which === 'settings') {
      host.location.hash = '#settings?tab=ai'; await host.settle();
      const form = host.$('#ai-settings-form');
      gate.holdNext();
      const pending = host.window.CK.refresh(); await gate.started;
      const model = form.elements.model; model.focus(); model.value = 'r3-unsaved-model';
      model.setSelectionRange(2, 8, 'forward');
      model.dispatchEvent(new Event('input', {bubbles: true}));
      gate.release(); await pending; await host.settle();
      const after = host.$('#ai-settings-form');
      check(checks, '设置刷新期间保留真实产品表单节点、模型草稿、选区与焦点',
        after === form && after.elements.model.value === 'r3-unsaved-model'
        && after.elements.model.selectionStart === 2 && after.elements.model.selectionEnd === 8
        && host.document.activeElement === model);
    } else {
      host.location.hash = '#due'; await host.settle();
      const row = host.$('#content [data-task]'); row.focus(); row.click(); await host.settle();
      const form = host.$('#task-edit');
      const note = form.elements.note; const due = form.elements.personal_due;
      gate.holdNext();
      const pending = host.window.CK.refresh(); await gate.started;
      note.focus(); note.value = '计划草稿 during refresh'; note.setSelectionRange(3, 9, 'backward');
      note.dispatchEvent(new Event('input', {bubbles: true}));
      due.value = '2099-11-30T11:45'; due.dispatchEvent(new Event('input', {bubbles: true}));
      gate.release(); await pending; await host.settle();
      check(checks, '计划刷新期间保留真实产品表单节点、备注/提醒草稿、选区与焦点',
        host.$('#task-edit') === form && form.elements.note.value === '计划草稿 during refresh'
        && form.elements.personal_due.value === '2099-11-30T11:45'
        && note.selectionStart === 3 && note.selectionEnd === 9
        && host.document.activeElement === note && form.dataset.dirty === 'true');
    }
    check(checks, '目标路径没有对外请求或意外写操作',
      host.forbidden.length === 0 && host.requests.every(request => request.method === 'GET'));
    host.finish();
    return {scenario: which, checks, status: checks.every(x => x.pass) ? 'PASS' : 'FAIL',
      engine: 'node:vm/full-app.js', scope: 'Node VM 模拟 DOM 与受控 state GET；未调用真实 Canvas、模型或系统焦点。',
      remaining: ['其他 Playwright 文件仍未清零。']};
  } finally { host.clock.timers.clear(); }
}

async function saveScenario() {
  const host = await makeHost();
  const checks = [];
  const requests = [];
  // 权威模拟状态与产品 S、宿主初始状态、表单互不共享对象。
  const authority = structuredClone(host.transport.saved);
  const canonical = authority.tasks.find(task => task.key === key);
  const initial = structuredClone(canonical);
  const reads = [];
  const attempts = [gateRecord(), gateRecord()];
  const recovery = {};
  const failedNote = '提交前失败时必须保留的文字';
  const retryNote = failedNote + '\n失败后继续输入中文：重新核对公式，再保存。';
  let freshHost;
  const snapshot = currentHost => {
    const form = currentHost.$('#task-edit');
    const task = currentHost.window.CK.state().tasks.find(item => item.key === key);
    return {key: form.dataset.key, note: form.elements.note.value, dirty: form.dataset.dirty,
      badge: currentHost.$('#save-state').textContent, toast: currentHost.$('#toast').textContent,
      revision: task.personal_revision, canonical: structuredClone(canonical)};
  };
  const unsaved = state => state.dirty === 'true' && !state.badge.includes('已保存') && !state.toast.includes('已保存');
  const fetchAuthority = async (url, options = {}) => {
    const u = new URL(url, base), method = options.method || 'GET';
    if (u.origin !== base) throw Error('外部请求被拒绝');
    if (method === 'GET' && ['/api/state', '/api/live-status', '/api/ping'].includes(u.pathname)) {
      const value = structuredClone(u.pathname === '/api/ping' ? {ok: true} : authority);
      reads.push({url: u.href, method, state: structuredClone(value)});
      return {ok: true, status: 200, json: async () => structuredClone(value)};
    }
    if (method !== 'POST' || u.pathname !== '/api/action') throw Error('未声明请求 ' + method + ' ' + u.pathname);
    const body = JSON.parse(options.body || '{}');
    const record = {url: u.href, method, body: structuredClone(body), completed: false};
    requests.push(record);
    assert.equal(body.action, 'task', '故障注入只准命中实际 task 保存 POST');
    assert.equal(body.key, key, '保存请求必须精确绑定任务 key');
    assert.match(body.operation_id, /^[0-9a-f]{32}$/, '保存请求必须含 operation_id');
    assert.equal(body.expected_revision, canonical.personal_revision, '保存请求必须携带权威 CAS revision');
    const index = requests.length - 1;
    assert.ok(index < attempts.length, '不得发生第三次自动保存或未声明写入');
    assert.equal(body.patch.note, index === 0 ? failedNote : retryNote, 'POST 必须携带本次表单实际输入');
    attempts[index].resolveStarted();
    await attempts[index].waiting;
    record.completed = true;
    if (index === 0) {
      record.status = 503;
      return {ok: false, status: 503, json: async () => ({error: 'synthetic_precommit_failure'})};
    }
    Object.assign(canonical, body.patch, {personal_revision: '1'.repeat(64)});
    record.status = 200;
    return {ok: true, status: 200, json: async () => ({ok: true, personal_revision: canonical.personal_revision})};
  };
  host.fetchImpl = fetchAuthority;
  try {
    await host.click('nav a[data-page=due]');
    await host.click('#content [data-task]');
    const form = host.$('#task-edit'), note = form.elements.note;
    note.focus(); note.value = failedNote; note.setSelectionRange(4, 9, 'backward');
    note.dispatchEvent(new Event('input', {bubbles: true})); await host.settle();
    host.submit(form);
    await waitFor(() => requests.length === 1, host, '首次 task POST');
    recovery.firstPending = snapshot(host);
    check(checks, '首次请求处理中保持未保存且权威状态未变',
      unsaved(recovery.firstPending) && !requests[0].completed
      && JSON.stringify(canonical) === JSON.stringify(initial));
    attempts[0].release(); await host.settle();
    check(checks, '故障注入命中且只命中一次真实 task POST（非 state GET）',
      requests.length === 1 && requests[0].method === 'POST' && requests[0].url.endsWith('/api/action')
      && requests[0].body.action === 'task');
    check(checks, '提交前失败未改变 canonical task 或 revision',
      JSON.stringify(canonical) === JSON.stringify(initial));
    const afterForm = host.$('#task-edit');
    const observed = {sameForm: afterForm === form, note: afterForm.elements.note.value,
      dirty: afterForm.dataset.dirty, focused: host.document.activeElement === afterForm.elements.note,
      selectionStart: afterForm.elements.note.selectionStart, selectionEnd: afterForm.elements.note.selectionEnd,
      badge: host.$('#save-state').textContent, liveRevision: host.window.CK.state().tasks.find(task => task.key === key).personal_revision};
    check(checks, '失败后仍保留当前表单、输入、dirty、焦点与选区且不虚报保存',
      observed.sameForm && observed.note === failedNote
      && observed.dirty === 'true' && observed.focused
      && observed.selectionStart === 4 && observed.selectionEnd === 9
      && !observed.badge.includes('已保存'));
    recovery.failed = snapshot(host);
    check(checks, '503 后产品记录与权威 revision 不变且没有成功提示',
      recovery.failed.revision === initial.personal_revision && unsaved(recovery.failed)
      && requests[0].status === 503 && requests[0].completed);

    // 学生继续输入并显式提交，不把 transport 自动重试冒充恢复。
    note.value = retryNote; note.setSelectionRange(retryNote.length, retryNote.length);
    note.dispatchEvent(new Event('input', {bubbles: true})); await host.settle();
    recovery.edited = snapshot(host);
    check(checks, '失败后中文仍可编辑且输入本身不触发保存',
      host.$('#task-edit') === form && note.isConnected && !note.disabled && !note.hasAttribute('disabled')
      && !note.hasAttribute('readonly') && recovery.edited.note === retryNote
      && unsaved(recovery.edited) && requests.length === 1);
    host.submit(form);
    await waitFor(() => requests.length === 2, host, '学生显式重试 task POST');
    recovery.retryPending = snapshot(host);
    check(checks, '重试处理中不虚报已保存且未提前提交 canonical',
      unsaved(recovery.retryPending) && !requests[1].completed
      && JSON.stringify(canonical) === JSON.stringify(initial));
    attempts[1].release(); await host.settle();
    recovery.saved = snapshot(host);
    check(checks, '第二次实际 POST 成功写入中文新内容并更新 revision',
      requests.length === 2 && requests[1].completed && requests[1].status === 200
      && canonical.note === retryNote && canonical.personal_revision === '1'.repeat(64)
      && canonical.personal_revision !== initial.personal_revision
      && requests.every(request => request.body.key === key && request.body.expected_revision === initial.personal_revision));
    check(checks, '收到成功回执后产品确认新内容与 revision 并清除 dirty',
      recovery.saved.note === retryNote && recovery.saved.revision === canonical.personal_revision
      && recovery.saved.dirty === 'false' && recovery.saved.badge === '已保存'
      && recovery.saved.toast.includes('已保存'));

    await host.click('#drawer-layer [data-close-drawer]');
    check(checks, '成功后正常关闭详情不出现放弃草稿提示',
      host.document.querySelector('#task-edit') === null && !host.$('#modal').open && !form.isConnected);
    await host.click('nav a[data-page=news]');
    const readStart = reads.length;
    await host.window.CK.refresh(); await host.settle();
    await host.click('nav a[data-page=due]');
    await host.click('#content [data-task]');
    recovery.reopened = snapshot(host);
    recovery.readback = reads.slice(readStart).filter(read => new URL(read.url).pathname === '/api/state');
    check(checks, '离开后通过权威 state GET 重开详情读回保存内容',
      recovery.readback.length > 0 && recovery.readback.every(read => read.state.tasks.find(task => task.key === key)?.note === retryNote)
      && host.$('#task-edit') !== form && recovery.reopened.key === key
      && recovery.reopened.note === canonical.note && recovery.reopened.revision === canonical.personal_revision
      && recovery.reopened.dirty === 'false' && recovery.reopened.badge === '已保存');

    // 新 VM 没有旧表单或乐观状态，只能启动 GET 读回权威副本。
    freshHost = new Host({state: syntheticState(), fetch: fetchAuthority});
    await freshHost.settle();
    await freshHost.click('nav a[data-page=due]');
    await freshHost.click('#content [data-task]');
    recovery.fresh = snapshot(freshHost);
    check(checks, '全新产品 VM 也从权威 GET 恢复相同任务内容与 revision',
      recovery.fresh.key === key && recovery.fresh.note === retryNote
      && recovery.fresh.revision === canonical.personal_revision
      && recovery.fresh.dirty === 'false' && recovery.fresh.badge === '已保存');
    check(checks, '整个恢复流程严格只有两次 task POST 且无外部请求',
      requests.length === 2 && requests.map(request => request.status).join(',') === '503,200'
      && host.forbidden.length === 0 && freshHost.forbidden.length === 0);
    freshHost.finish();
    host.clock.timers.clear();
    host.finish();
    return {scenario: 'save', status: checks.every(x => x.pass) ? 'PASS' : 'FAIL', checks,
      engine: 'node:vm/full-app.js', requests, canonical, initial, observed, recovery,
      scope: '当前完整产品脚本 Node VM 模拟 DOM；真实产品表单 submit 与 POST /api/action；权威模拟状态 GET 读回及新 VM 恢复，不证明真实后端事务、原生输入法或双端安装包。',
      historical: ['当前独立 R1 行为：focus/settings/plan 均继续执行。',
        '旧 Astra 浏览器页及旧 Playwright 场景入口已退役：不适用；以当前 src/web/app.js 路由与实际处理器为准，不伪造旧界面。']};
  } finally {
    attempts.forEach(attempt => attempt.release());
    host.clock.timers.clear();
    if (freshHost) freshHost.clock.timers.clear();
  }
}

async function run(scenario = process.argv[2], {emit = true} = {}) {
  assert.ok(['focus', 'settings', 'plan', 'save'].includes(scenario), '未知场景：' + scenario);
  process.on('unhandledRejection', onUnhandled);
  try {
    const receipt = scenario === 'focus' ? await focusScenario() : scenario === 'save' ? await saveScenario() : await refreshScenario(scenario);
    if (asyncErrors.length) throw asyncErrors[0];
    if (emit) {
      console.log(JSON.stringify(receipt));
      if (receipt.status !== 'PASS') process.exitCode = 1;
    }
    return receipt;
  } finally {
    process.removeListener('unhandledRejection', onUnhandled);
  }
}
module.exports = {run, Host, Event, Element, fixture, base, scope, key, draft};
if (require.main === module) run().catch(error => { console.error(error.stack || error); process.exitCode = 1; });
