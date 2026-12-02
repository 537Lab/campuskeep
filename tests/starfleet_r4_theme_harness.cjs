'use strict';
// 主题专用适配：复用草稿宿主，不复制或替换产品主题处理器。
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {Host, fixture, base} = require('./starfleet_r3_draft_harness.cjs');

function mutate(source) {
  source = source.replace(/\r\n/g, '\n');
  const original = '    stateObservationWatermark = ++stateRequestSequence;\n    if (refreshPromise) await refreshPromise;';
  assert.equal(source.split(original).length, 2, '防旧读变异锚点必须唯一');
  return source.replace(original, '    // 内存负对照：移除提交后的水位与排空保护。');
}
async function scenario(removeProtection = false, options = {}) {
  // 场景状态独立注入；不得修改其他场景复用的导出夹具。
  const initialState = structuredClone(fixture);
  initialState.workspace_preferences.theme = 'light';
  const run = vm.runInContext;
  let mutated = false, crlfInput = false;
  let host;
  try {
    // 测试只变换传给 VM 的内存源码，绝不写 app.js。
    if (removeProtection || options.crlfSource) vm.runInContext = function (source, context, runOptions) {
      if (runOptions?.filename === 'src/web/app.js') {
        if (options.crlfSource) {
          source = source.replace(/\r?\n/g, '\r\n');
          crlfInput = source.includes('\r\n');
        }
        if (removeProtection) { source = mutate(source); mutated = true; }
      }
      return run.call(this, source, context, runOptions);
    };
    host = new Host({state: initialState});
  } finally { vm.runInContext = run; }
  const checks = [];
  const events = [];
  const stored = structuredClone(initialState);
  let hold = false, release, captured, posts = 0, reads = 0;
  const gate = new Promise(resolve => { release = resolve; });
  function check(name, pass) { checks.push({name, pass: Boolean(pass)}); }
  try {
    await host.settle();
    host.location.hash = '#settings?tab=appearance'; await host.settle();
    host.context.fetch = async (url, options = {}) => {
      const u = new URL(url, base), method = options.method || 'GET';
      host.requests.push({url: u.href, method});
      assert.equal(u.origin, base, '禁止外部请求');
      if (method === 'POST' && u.pathname === '/api/action') {
        const body = JSON.parse(options.body);
        assert.equal(body.action, 'workspace_preferences');
        assert.equal(body.theme, 'dark');
        assert.equal(options.headers['X-Canvas-Study-Token'], fixture.token);
        assert.equal(posts++, 0, '仅可保存一次');
        stored.workspace_preferences.theme = body.theme;
        events.push('post-dark');
        return {ok: true, json: async () => ({ok: true})};
      }
      assert.equal(method, 'GET');
      assert.equal(u.pathname, '/api/state');
      // 必须先捕获响应快照，再暂停交付；释放后禁止重新读取 stored。
      const snapshot = structuredClone(stored);
      reads++;
      if (hold) {
        hold = false; captured = snapshot; events.push('capture-light');
        await gate; events.push('deliver-light');
      } else events.push('read-' + snapshot.workspace_preferences.theme);
      return {ok: true, json: async () => structuredClone(snapshot)};
    };
    check('初始产品状态和根主题均为 light', host.window.CK.state().workspace_preferences.theme === 'light'
      && host.document.documentElement.dataset.theme === 'light');
    hold = true;
    const pending = host.window.CK.refresh();
    await host.micro();
    assert.equal(captured?.workspace_preferences.theme, 'light', '保存前必须捕获旧 light GET');
    const button = host.$('[data-set-theme=dark]');
    check('通过实际产品主题按钮触发，而非直接调用保存处理器', button.tagName === 'BUTTON');
    button.click();
    for (let i = 0; i < 30 && !posts; i++) await host.micro();
    assert.equal(posts, 1, '产品按钮必须触发 workspace_preferences POST');
    await host.micro();
    check('旧响应仍是 light 且 POST 已合成保存 dark', captured.workspace_preferences.theme === 'light'
      && stored.workspace_preferences.theme === 'dark');
    release(); await pending;
    for (let i = 0; i < 30; i++) await host.micro();
    await host.settle();
    const observed = {stored: stored.workspace_preferences.theme,
      state: host.window.CK.state().workspace_preferences.theme,
      appearance: host.document.documentElement.dataset.theme};
    check('捕获旧 GET → 保存 dark → 交付旧 GET 的顺序不可交换',
      events.indexOf('capture-light') < events.indexOf('post-dark')
      && events.indexOf('post-dark') < events.indexOf('deliver-light'));
    check('合成保存值、产品状态与 documentElement 主题均为 dark',
      Object.values(observed).every(value => value === 'dark'));
    check('保存后重新读取已提交状态', reads >= 2 && events.includes('read-dark'));
    check('没有外部请求、异步错误或额外动作', !host.errors.length && !host.forbidden.length && posts === 1);
    if (removeProtection) assert.ok(mutated, '负对照必须实际修改 VM 内存源码');
    host.finish();
    return {scenario: 'theme-save-stale-get', status: checks.every(x => x.pass) ? 'PASS' : 'FAIL',
      engine: 'node:vm/full-app.js', checks, observed, events, mutation: removeProtection, crlfInput,
      pendingTimers: host.clock.timers.size, externalRequests: host.forbidden.length,
      scope: '模拟内存 HTTP 与 DOM 的真实 app.js 按钮行为证据；不等于真实布局与原生验收。',
      uncovered: ['WKWebView', 'Windows native engine', 'sleep/wake', 'frozen package', 'repository-wide Playwright removal']};
  } finally { release(); host.clock.timers.clear(); }
}
module.exports = {scenario, mutate};
