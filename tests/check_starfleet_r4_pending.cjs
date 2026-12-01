'use strict';
// 固定预期来自产品场景，不复制分类算法；完整 app.js 由公共 Host 执行。
const assert = require('node:assert/strict');
const vm = require('node:vm');
const mutation = process.argv[2] || '';
const mutations = {
  '--mutate-hide-handled': ["const verify = filtered.filter((x) => x.info.bucket === 'verify');",
    "const verify = filtered.filter((x) => x.info.bucket === 'verify' && !x.info.isDismissed);"],
  '--mutate-miss-count': ['upcoming.length + overdue.length + undated.length + verify.length',
    'upcoming.length + overdue.length + undated.length'],
  '--mutate-official-date': ['<span>${dateLabel}</span>',
    "<span>${isManual ? '个人目标时间' : 'Due（官方截止）'}</span>"],
};
assert.ok(!mutation || Object.hasOwn(mutations, mutation), '未知变异必须硬失败');
let mutationApplied = false;
function mutate(source) {
  const [anchor, replacement] = mutations[mutation];
  assert.equal(source.split(anchor).length, 2, '变异锚点必须唯一：' + mutation);
  mutationApplied = true;
  return source.replace(anchor, replacement);
}

const {Host, Event, Element, fixture, base, scope} = require('./starfleet_frontend_harness.cjs');
// 公共宿主的解析子节点也需能读回 innerHTML，产品搜索使用离屏 DOM 片段。
// 仅补 DOM 序列化，不改产品事件、渲染或分类；保留宿主原生 setter。
const htmlProperty = Object.getOwnPropertyDescriptor(Element.prototype, 'innerHTML');
const escapeHtml = text => String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
function serialize(node) {
  if (node.nodeType === 3) return escapeHtml(node.textContent);
  const tag = node.tagName.toLowerCase();
  const attrs = Object.entries(node.attrs).map(([name, value]) => ` ${name}="${escapeHtml(value)}"`).join('');
  return `<${tag}${attrs}>` + (/^(input|br|hr|img|meta|link|source|wbr|area|base|embed|param|col)$/.test(tag)
    ? '' : node.childNodes.map(serialize).join('') + `</${tag}>`);
}
Object.defineProperty(Element.prototype, 'innerHTML', {...htmlProperty,
  get() { return this.childNodes.map(serialize).join(''); }});
const checks = [];
function check(name, fn) {
  try { fn(); checks.push({name, pass: true}); }
  catch (error) { checks.push({name, pass: false}); throw error; }
}
const now = Date.now();
const iso = offset => new Date(now + offset).toISOString();
const day = 86400000;
const source = (id, extra = {}) => ({key: scope + '/assignments/' + id, scope,
  kind: 'canvas', title: '合成 ' + id, status: 'todo', note: '', personal_revision: 'a'.repeat(64),
  source_due_at: iso(day), deadline_authoritative: true,
  canvas_status: {state: 'unsubmitted', current: true, observed_at: iso(0)}, ...extra});
const initialTasks = [
  source('future'), source('past', {source_due_at: iso(-day)}),
  {key: 'manual/undated', kind: 'manual', title: '合成个人无日期', status: 'todo', personal_due: null},
  source('explicit-null', {source_due_at: null, recorded_source_due_at: iso(-day)}),
  source('missing', {source_due_at: undefined}),
  source('invalid', {source_due_at: '不是日期'}),
  source('historical', {source_due_at: iso(-day), deadline_authoritative: false}),
  source('stale', {source_due_at: iso(-day), canvas_status: {state: 'unsubmitted', current: true, observed_at: iso(-day)}}),
  source('unknown', {canvas_status: {state: 'unknown', current: false}}),
  source('submitted', {canvas_status: {state: 'submitted', current: true, observed_at: iso(0), raw: {submitted_at: iso(-day)}}}),
  {key: 'manual/handled', kind: 'manual', title: '合成已处理', status: 'done', personal_due: null},
  source('future-unlock', {source_lock_known: true, source_locked_for_user: true, source_unlock_at: iso(day)}),
  source('past-lock', {source_lock_known: true, source_lock_at: iso(-day), source_locked_for_user: true}),
  source('restricted', {source_lock_known: true, source_locked_for_user: true}),
];
delete initialTasks[4].source_due_at;
const clone = value => JSON.parse(JSON.stringify(value));
// 场景使用深拷贝，不污染公共夹具。
const scenarioFixture = clone(fixture);
scenarioFixture.tasks = clone(initialTasks);
scenarioFixture.workspace_preferences.welcome_dismissed = true;
let host;
const asyncErrors = [];
const onUnhandled = error => asyncErrors.push(error);
process.on('unhandledRejection', onUnhandled);
let saved = null;
const posts = [];
const taskPosts = [];
let state;
const cards = root => root.querySelectorAll('.due-card');
function card(id) { return host.$('#due-list-region [data-task="' + scope + '/assignments/' + id + '"]').closest('article'); }
function section(label, count) {
  const node = host.$('#due-list-region section[aria-label="' + label + '"]');
  assert.equal(cards(node).length, count, label + '卡片数');
  assert.equal(Number(node.querySelector('.section-count').textContent), count, label + '分区数');
  return node;
}
async function input(selector, value) {
  const node = host.$(selector); node.value = value;
  node.dispatchEvent(new Event('input', {bubbles: true})); await host.settle();
}
async function refresh() { await host.window.CK.refresh(); await host.settle(); }
async function run() {
  const runInContext = vm.runInContext;
  try {
    // 仅拦截构造期间的内存源码；即使失败也立即恢复。
    try {
      if (mutation) vm.runInContext = function (source, context, options) {
        if (options?.filename === 'src/web/app.js') source = mutate(source);
        return runInContext.call(this, source, context, options);
      };
      host = new Host({state: scenarioFixture});
    } finally { vm.runInContext = runInContext; }
    await host.settle();
    assert.deepEqual(host.forbidden, [], '启动不得发起违规请求');
    state = clone(host.window.CK.state());
    // 只模拟同源传输；不替换产品分类、渲染、新建或保存处理器。
    host.fetchImpl = async (url, options = {}) => {
      const u = new URL(url, base); const method = options.method || 'GET';
      assert.equal(u.origin, base, '禁止外部请求');
      if (method === 'GET' && ['/api/state', '/api/live-status', '/api/ping'].includes(u.pathname)) {
        const snapshot = clone(u.pathname === '/api/ping' ? {ok: true} : state);
        return {ok: true, json: async () => snapshot};
      }
      assert.equal(method, 'POST'); assert.equal(u.pathname, '/api/action');
      const payload = JSON.parse(options.body);
      assert.equal(options.headers['X-Canvas-Study-Token'], state.token);
      assert.equal(options.headers['Content-Type'], 'application/json');
      if (payload.action === 'task') {
        assert.deepEqual(Object.keys(payload).sort(), ['action', 'expected_revision', 'key', 'operation_id', 'patch']);
        assert.equal(payload.key, scope + '/assignments/unknown');
        assert.deepEqual(payload.patch, {status: 'done'});
        assert.match(payload.operation_id, /^[0-9a-f]{32}$/);
        const task = state.tasks.find(t => t.key === payload.key);
        assert.ok(task, '保存 key 必须命中已有任务');
        assert.equal(payload.expected_revision, task.personal_revision);
        assert.equal(task.status, 'todo');
        taskPosts.push(clone(payload));
        Object.assign(task, payload.patch, {personal_revision: 'b'.repeat(64)});
        return {ok: true, json: async () => ({ok: true, personal_revision: task.personal_revision})};
      }
      assert.equal(payload.action, 'add_task');
      posts.push(payload);
      saved = {key: 'manual/created', kind: 'manual', title: payload.title,
        scope: payload.course, personal_due: payload.due_epoch, note: payload.note, status: 'todo'};
      state.tasks.push(clone(saved));
      return {ok: true, json: async () => ({ok: true, task: clone(saved)})};
    };
    await host.click('nav a[data-page=due]');
    check('固定夹具独立预期：即将截止4、逾期1、未设日期2、待核对5', () => {
      section('即将截止', 4); section('已过截止未提交', 1); section('未设日期', 2); section('待核对', 5);
      assert.equal(cards(host.$('#due-list-region')).length, 12);
      assert.equal(Number(host.$('#content [data-due-tab=pending] small').textContent), 12);
    });
    check('显式 null 不由历史别名复活；缺失和无效日期明确待核对', () => {
      assert.match(card('explicit-null').textContent, /无截止日期/);
      for (const id of ['missing', 'invalid']) {
        assert.match(card(id).textContent, /截止日期待核对/);
        assert.doesNotMatch(card(id).textContent, /无截止日期|未设 Due/);
      }
    });
    check('失去权威和过期日期只作历史，不显示确定倒计时', () => {
      for (const id of ['historical', 'stale']) {
        assert.match(card(id).textContent, /历史截止.*待核对/);
        assert.equal(card(id).querySelector('.countdown-badge').textContent, '日期待核对');
        assert.doesNotMatch(card(id).textContent, /已过 \d+ 天/);
      }
    });
    check('未来开放、明确关闭、未知访问限制互斥且不混称', () => {
      assert.match(card('future-unlock').textContent, /尚未开放/);
      assert.doesNotMatch(card('future-unlock').textContent, /入口已关闭/);
      assert.match(card('past-lock').textContent, /入口已关闭/);
      assert.doesNotMatch(card('past-lock').textContent, /尚未开放/);
      assert.match(card('restricted').textContent, /访问受限.*原因待核对/);
      assert.doesNotMatch(card('restricted').textContent, /入口已关闭|尚未开放/);
    });
    // 用真实卡片打开详情，不直接调用产品内部函数。
    for (const [id, label, value] of [
      ['historical', /历史截止.*待核对/], ['stale', /历史截止.*待核对/],
      ['missing', /截止日期待核对/, /来源未提供截止日期/],
      ['invalid', /截止日期待核对/, /来源截止日期无效/],
      ['explicit-null', /官方截止/, /无截止日期/], ['future', /官方截止/],
    ]) {
      await host.click('#due-list-region [data-task="' + scope + '/assignments/' + id + '"]');
      check('真实详情日期事实：' + id, () => {
        const fact = host.$('#drawer-layer .fact-box');
        assert.match(fact.textContent, label);
        if (value) assert.match(fact.textContent, value);
        if (['historical', 'stale', 'missing', 'invalid'].includes(id)) {
          assert.doesNotMatch(host.$('#drawer-layer').textContent, /官方截止|未设 Due/);
        }
      });
      await host.click('#drawer-layer [data-close-drawer]');
    }
    await host.click('#due-list-region .check-circle[data-complete="' + scope + '/assignments/unknown"]');
    check('真实卡片勾选保存 done 即时保留待核对与已处理勾选', () => {
      section('待核对', 5);
      assert.equal(taskPosts.length, 1);
      assert.ok(card('unknown').querySelector('.check-circle').classList.contains('checked'));
      assert.equal(state.tasks.find(t => t.key === scope + '/assignments/unknown').status, 'done');
    });
    await refresh();
    check('真实卡片勾选保存 done 后来源未知仍在待核对，个人状态不回写 todo', () => {
      assert.equal(taskPosts.length, 1);
      for (const snapshot of [state, host.window.CK.state()]) {
        const task = snapshot.tasks.find(t => t.key === scope + '/assignments/unknown');
        assert.equal(task.status, 'done'); assert.equal(task.canvas_status.state, 'unknown');
        assert.equal(task.personal_revision, 'b'.repeat(64));
      }
      section('待核对', 5);
      assert.ok(card('unknown').querySelector('.check-circle').classList.contains('checked'));
      assert.match(card('unknown').textContent, /需核对来源/);
      assert.equal(cards(host.$('#due-list-region')).length, 12);
      assert.equal(Number(host.$('#content [data-due-tab=pending] small').textContent), 12);
    });
    await host.click('#content [data-due-tab=submitted]');
    check('已提交回归：收件记录不出现在默认待交，独立栏保留', () => {
      assert.equal(cards(host.$('#due-list-region')).length, 1); assert.match(card('submitted').textContent, /已提交/);
    });
    await host.click('#content [data-due-tab=all]');
    check('全部回归：包含已处理且无重复卡片', () => {
      assert.equal(cards(host.$('#due-list-region')).length, 14);
      assert.match(host.$('#due-list-region').textContent, /合成已处理/);
    });
    await host.click('#content [data-due-tab=pending]');
    await input('#due-search', 'historical');
    check('搜索回归：待核对分区及数量随真实输入更新', () => {
      section('待核对', 1); assert.equal(cards(host.$('#due-list-region')).length, 1);
      assert.equal(Number(host.$('#content [data-due-tab=pending] small').textContent), 1);
    });
    await input('#due-search', '');
    await host.click('#content [data-due-course="' + scope + '"]');
    check('课程筛选回归：只排除无课程个人卡，保持分区数量', () => {
      section('未设日期', 1); section('待核对', 5); assert.equal(cards(host.$('#due-list-region')).length, 11);
      assert.equal(Number(host.$('#content [data-due-tab=pending] small').textContent), 11);
    });
    await host.click('#content [data-due-course=""]');
    await host.click('#header-actions [data-new-task]');
    await input('#new-task-title', '合成表单新建无日期');
    await input('#new-task-due', '');
    await input('#new-task-note', '合成无日期保存');
    const form = host.$('#new-task-form');
    form.dispatchEvent(new Event('submit', {bubbles: true, cancelable: true}));
    await host.settle();
    check('实际表单 submit 发送空日期并持久到合成 API 状态', () => {
      assert.equal(posts.length, 1); assert.equal(posts[0].due_epoch, null);
      assert.equal(saved.title, '合成表单新建无日期'); assert.equal(host.$('#modal').open, false);
      assert.ok(host.$('#content .segmented [data-due-tab=pending]').classList.contains('selected'));
    });
    check('保存后默认未设日期分区立即出现且数量一致，无需切换全部', () => {
      assert.match(section('未设日期', 3).textContent, /合成表单新建无日期/);
      assert.equal(Number(host.$('#content [data-due-tab=pending] small').textContent), 13);
    });
    state.tasks = [source('transition')]; await refresh(); section('即将截止', 1);
    state.tasks[0].canvas_status.observed_at = iso(-day); await refresh();
    check('新鲜未交转过期仍在默认待核对，标签包含展示卡片且无全局空态', () => {
      section('待核对', 1); assert.equal(Number(host.$('#content [data-due-tab=pending] small').textContent), 1);
      assert.equal(host.document.querySelector('#due-list-region .empty-card'), null);
    });
    state.tasks[0].canvas_status = {state: 'unknown', current: false}; await refresh();
    check('无法确认来源仍可发现且不宣称没有事情要做', () => {
      section('待核对', 1); assert.equal(host.document.querySelector('#due-list-region .empty-card'), null);
      assert.match(card('transition').textContent, /需核对来源/);
    });
    state.tasks[0].status = 'archived';
    state.tasks[0].task_view = {source_obligation: false, received: false, canvas_label: '需核对来源'};
    await refresh();
    check('持久归档与未知投影不解除来源核对，也不把个人状态重置', () => {
      section('待核对', 1);
      assert.equal(state.tasks[0].status, 'archived');
      assert.equal(host.window.CK.state().tasks[0].status, 'archived');
      assert.equal(host.window.CK.state().tasks[0].task_view.received, false);
    });
    await host.click('#due-list-region [data-task="' + scope + '/assignments/transition"]');
    check('已归档待核对事项真实详情仍显示历史而不是官方截止', () => {
      assert.match(host.$('#drawer-layer .fact-box').textContent, /历史截止.*待核对/);
      assert.doesNotMatch(host.$('#drawer-layer').textContent, /官方截止/);
      assert.equal(host.$('#task-edit input[name=status]').value, 'archived');
    });
    await host.click('#drawer-layer [data-close-drawer]');
    for (const [task, label] of [
      [source('only-overdue', {source_due_at: iso(-day)}), '已过截止未提交'],
      [clone(initialTasks[2]), '未设日期'], [source('only-verify', {deadline_authoritative: false}), '待核对'],
    ]) {
      state.tasks = [task]; await refresh();
      check('仅有' + label + '时不渲染空的即将截止分区', () => {
        section(label, 1);
        assert.equal(host.document.querySelector('#due-list-region section[aria-label="即将截止"]'), null);
        assert.equal(Number(host.$('#content [data-due-tab=pending] small').textContent), 1);
      });
    }
    assert.deepEqual(asyncErrors, []); assert.deepEqual(host.forbidden, []);
    if (mutation) assert.ok(mutationApplied, '变异必须实际应用');
  } finally {
    host?.clock.timers.clear(); process.removeListener('unhandledRejection', onUnhandled);
    Object.defineProperty(Element.prototype, 'innerHTML', htmlProperty);
  }
  return {status: 'PASS', checks, pendingTimers: host.clock.timers.size,
    mutation, mutationApplied, externalRequests: host.forbidden.length,
    engine: 'node:vm/full-app.js', scope: '纯内置 Node VM 模拟 DOM/Event 与合成 API；不是浏览器布局、真实 Canvas 或原生验收。'};
}
run().then(result => console.log(JSON.stringify(result))).catch(error => {
  console.log(JSON.stringify({status: 'FAIL', checks, mutation, mutationApplied, error: error.message}));
  console.error(error.stack); process.exitCode = 1;
});
