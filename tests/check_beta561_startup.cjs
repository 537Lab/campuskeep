'use strict';

// 纯 Node.js VM 启动行为门禁：执行完整 app.js 与仓库现有模拟宿主。
const assert = require('node:assert/strict');
const {Host, fixture, base} = require('./starfleet_frontend_harness.cjs');

const clone = value => structuredClone(value);
const checks = [];
const MIN_STARTUP_CHECKS = 11;

function check(name, condition) {
  assert.equal(Boolean(condition), true, name);
  checks.push({name, pass: true});
}

function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return {promise, resolve};
}

async function drain(host) {
  for (let i = 0; i < 120; i += 1) {
    await host.micro();
    if (host.tasks.length) {
      await host.step();
      continue;
    }
    host.clock.runDue();
    await host.micro();
    if (!host.tasks.length) return;
  }
  throw new Error('VM 事件队列未在界内收敛');
}

function responseFor(outcome, state) {
  if (outcome === 'fail') {
    return {ok: false, status: 503, json: async () => ({error: 'synthetic_state_unavailable'})};
  }
  return {ok: true, status: 200, json: async () => clone(state)};
}

function createHost(initialMode) {
  const state = clone(fixture);
  let mode = initialMode;
  let stateRequests = 0;
  const pending = [];
  const messages = [];

  const fetch = async (url, options = {}) => {
    const request = new URL(url, base);
    const method = options.method || 'GET';
    assert.equal(request.origin, base, '行为门禁禁止外部请求');
    assert.equal(method, 'GET', '启动场景只允许读取本地状态');
    if (request.pathname === '/api/ping') return responseFor('success', state);
    assert.equal(request.pathname, '/api/state', '行为门禁收到未声明的本地请求');
    stateRequests += 1;
    if (mode === 'delay') {
      const gate = deferred();
      pending.push(gate);
      return responseFor(await gate.promise, state);
    }
    return responseFor(mode, state);
  };

  const host = new Host({state, fetch});
  host.window.webkit = {
    messageHandlers: {
      campuskeepPage: {postMessage: message => messages.push(message)},
    },
  };
  return {
    host,
    messages,
    pending,
    get stateRequests() { return stateRequests; },
    setMode(next) { mode = next; },
    release(outcome = 'success') {
      const gate = pending.shift();
      assert.ok(gate, '没有可释放的延迟状态请求');
      gate.resolve(outcome);
    },
  };
}

async function run() {
  const warm = createHost('delay');
  const cold = createHost('fail');
  try {
    // 首次状态读取被刻意挂起：完整 app.js 不得把空壳 DOM 当作就绪页面。
    await warm.host.micro();
    check('首次状态延迟期间不发送 ready', warm.host.window.campuskeepPageReady !== true
      && warm.messages.length === 0 && warm.host.document.querySelector('[data-task]') === null);

    warm.setMode('success');
    warm.release();
    await drain(warm.host);
    check('首次成功渲染后恰好发送一次 ready', warm.host.window.campuskeepPageReady === true
      && warm.messages.length === 1 && warm.messages[0] === 'ready');
    // 进入真实产品待交路由，确认成功渲染后读到的是状态响应而非空壳 DOM。
    warm.host.location.hash = '#due';
    await drain(warm.host);
    check('首次成功渲染使用真实缓存状态', warm.host.window.CK.state()?.tasks?.length === 1
      && warm.host.document.querySelector('#content')?.textContent.includes('合成导航作业'));

    // 先进入有可见缓存的待交页，再让后续状态请求失败，验证失败不抹掉缓存。
    const cachedTask = warm.host.document.querySelector('#content [data-task]');
    const cachedText = warm.host.document.querySelector('#content').textContent;
    const readyBeforeFailure = warm.messages.length;
    warm.setMode('fail');
    await warm.host.window.CK.refresh();
    await drain(warm.host);
    check('状态失败保留已有缓存且不重复报告 ready', warm.host.document.querySelector('#content [data-task]') === cachedTask
      && warm.host.document.querySelector('#content').textContent === cachedText
      && warm.messages.length === readyBeforeFailure
      && warm.host.window.campuskeepPageReady === true);
    check('状态失败显示可恢复的本机服务提示', warm.host.document.querySelector('#banner')?.textContent.includes('本地资料与笔记安全保留'));

    warm.setMode('success');
    await warm.host.window.CK.refresh();
    await drain(warm.host);
    check('显式重试成功后清除失败提示且 ready 仍只发送一次', warm.host.document.querySelector('#banner')?.textContent === ''
      && warm.messages.length === 1);

    // 三个并发刷新共享同一条真实 refreshPromise，只产生一个状态读取。
    warm.setMode('delay');
    const before = warm.stateRequests;
    const joined = [warm.host.window.CK.refresh(), warm.host.window.CK.refresh(), warm.host.window.CK.refresh()];
    await warm.host.micro();
    check('重复并发刷新合并为一个状态请求', warm.stateRequests - before === 1 && warm.pending.length === 1);
    warm.setMode('success');
    warm.release();
    await Promise.all(joined);
    await drain(warm.host);
    check('合并刷新完成后页面仍保持单次 ready', warm.messages.length === 1
      && warm.host.window.campuskeepPageReady === true);

    // 冷启动失败不能误报；只有显式重试成功后才进入就绪态。
    await drain(cold.host);
    check('冷启动状态失败不报告 ready', cold.host.window.campuskeepPageReady !== true
      && cold.messages.length === 0 && cold.host.window.CK.state() === null);
    check('冷启动失败保留重试入口', cold.host.document.querySelector('#banner')?.textContent.includes('本地资料与笔记安全保留'));
    cold.setMode('success');
    await cold.host.window.CK.refresh();
    await drain(cold.host);
    check('冷启动显式重试成功后恢复就绪且只报告一次', cold.host.window.campuskeepPageReady === true
      && cold.messages.length === 1 && cold.messages[0] === 'ready');

    assert.deepEqual(warm.host.forbidden, []);
    assert.deepEqual(cold.host.forbidden, []);
    assert.equal(warm.pending.length + cold.pending.length, 0);
    assert.ok(checks.length >= MIN_STARTUP_CHECKS,
      `启动行为断言不足：${checks.length} < ${MIN_STARTUP_CHECKS}`);
    return {
      status: 'PASS',
      engine: 'node:vm/full-app.js',
      checks,
      externalRequests: warm.host.forbidden.length + cold.host.forbidden.length,
      pendingRequests: warm.pending.length + cold.pending.length,
      stateRequests: {warm: warm.stateRequests, cold: cold.stateRequests},
      readyMessages: {warm: warm.messages.length, cold: cold.messages.length},
      scope: '纯 Node.js 内置 VM 执行完整 src/web/app.js；合成同源状态响应与仓库现有 DOM 模拟宿主，无浏览器运行时。',
    };
  } finally {
    for (const scenario of [warm, cold]) {
      scenario.host.tasks.length = 0;
      scenario.host.clock.timers.clear();
    }
  }
}

run().then(receipt => {
  console.log(JSON.stringify(receipt));
}).catch(error => {
  console.log(JSON.stringify({status: 'FAIL', checks, error: error.message}));
  console.error(error.stack);
  process.exitCode = 1;
});
