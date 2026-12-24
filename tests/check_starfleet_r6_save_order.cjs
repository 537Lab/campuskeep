'use strict';
// 只读复用既有纯内置 DOM/时钟宿主；完整当前 app.js 由 node:vm 原样执行。
// 不替换产品保存、事件、渲染、分类或内存状态；HTTP 与原生通知桥为内存模拟。
const assert = require('node:assert/strict');
const {Host, Event, fixture, base, key} = require('./starfleet_frontend_harness.cjs');
const clone = value => JSON.parse(JSON.stringify(value));
const checks = [];
const hosts = [];
const revision = n => n.toString(16).padStart(64, '0');
const editedNote = '保存中的新笔记';

async function setup(extraTasks = [], initialStatus = 'todo') {
  const state = clone(fixture);
  state.workspace_preferences.welcome_dismissed = true;
  state.tasks[0].personal_revision = revision(0);
  state.tasks[0].personal_due = 4070908800;
  state.tasks[0].status = initialStatus;
  state.tasks.push(...extraTasks);
  const h = new Host({state});
  hosts.push(h);
  await h.settle();
  h.server = clone(state);
  h.pending = [];
  h.posts = [];
  h.replies = [];
  h.plans = [];
  h.window.webkit = {messageHandlers: {campuskeepNotifications: {
    postMessage: message => h.plans.push(clone(message)),
  }}};
  h.fetchImpl = (url, options = {}) => {
    const u = new URL(url, base);
    assert.equal(u.origin, base);
    if ((options.method || 'GET') === 'GET') {
      assert.ok(['/api/state', '/api/live-status', '/api/ping'].includes(u.pathname));
      return Promise.resolve({ok: true, json: async () => clone(u.pathname === '/api/ping' ? {ok: true} : h.server)});
    }
    assert.equal(options.method, 'POST');
    assert.equal(u.pathname, '/api/action');
    const body = JSON.parse(options.body);
    assert.equal(body.action, 'task', '只允许任务保存，不连接 Canvas 或存储目录');
    assert.equal(options.headers['X-Canvas-Study-Token'], state.token);
    assert.match(body.operation_id, /^[0-9a-f]{32}$/);
    h.posts.push(body);
    return new Promise((resolve, reject) => {
      const request = {body, resolve, reject};
      h.pending.push(request);
      options.signal.addEventListener('abort', () => {
        h.pending = h.pending.filter(item => item !== request);
        const error = new Error('请求已取消'); error.name = 'AbortError'; reject(error);
      }, {once: true});
    });
  };
  await h.click('nav a[data-page=due]');
  await h.click('#content [data-due-tab=all]');
  await h.click('#content [data-task]');
  return h;
}
function task(h, taskKey = key) { return h.window.CK.state().tasks.find(t => t.key === taskKey); }
async function edit(h, note = editedNote) {
  const input = h.$('#personal-note-input');
  input.focus(); input.value = note;
  input.setSelectionRange(1, 3, 'backward');
  input.dispatchEvent(new Event('input', {bubbles: true}));
  await h.settle();
  return input;
}
async function save(h) { h.submit(h.$('#task-edit')); await h.settle(); }
async function complete(h) {
  // 抽屉按钮在保存中禁用；列表上的独立真实按钮仍可提交连续切换。
  const selector = h.$('#task-edit [data-complete]').disabled
    ? '#content [data-complete]' : '#task-edit [data-complete]';
  await h.click(selector);
}
async function reply(h, request = h.pending[0], error = '') {
  assert.ok(request, '必须实际发出请求后才能响应');
  h.pending = h.pending.filter(item => item !== request);
  h.replies.push(request.body.operation_id);
  if (error) {
    request.resolve({ok: false, json: async () => ({error})});
  } else {
    const current = h.server.tasks.find(t => t.key === request.body.key);
    assert.equal(request.body.expected_revision, current.personal_revision, '串行请求必须使用前次保存的新版本');
    Object.assign(current, request.body.patch);
    current.personal_revision = revision(parseInt(current.personal_revision, 16) + 1);
    request.resolve({ok: true, json: async () => ({ok: true, personal_revision: current.personal_revision})});
  }
  await h.settle();
}
function formStatus(h, status) {
  assert.equal(h.$('#task-edit').elements.status.value, status, '隐藏状态不可落后于实际完成操作');
  assert.equal(h.$('#task-edit [data-complete]').textContent, status === 'done' ? '恢复待交' : '标为已处理');
}
function listStatus(h, status) {
  const button = h.$('#content .check-circle[data-complete="' + key + '"]');
  assert.equal(button.classList.contains('checked'), status === 'done', '列表勾选必须与抽屉及内存一致');
}
function noPersonalReminder(h) {
  assert.ok(h.plans.length > 0, '必须实际执行产品通知投影');
  assert.ok(h.plans.every(message => message.action === 'plans' && message.plans.length === 0), '旧笔记响应不得为已处理任务复活个人提醒');
}
function recoveryState(h, status, serverStatus, input, dueDraft) {
  assert.equal(h.server.tasks[0].status, serverStatus, '权威模拟服务状态');
  assert.equal(task(h).status, status, '产品内存必须投影确认基线与有效待提交操作');
  formStatus(h, status);
  listStatus(h, status);
  for (const current of [task(h), h.server.tasks[0]]) {
    assert.equal(current.note, editedNote, '状态恢复不得覆盖已保存笔记');
    assert.equal(current.personal_due, 4070908800, '状态恢复不得覆盖个人截止日期');
  }
  assert.ok(h.$('#personal-note-input') === input, '不得替换脏表单节点');
  assert.equal(input.value, '连续操作期间尚未保存的笔记');
  assert.equal(h.$('#task-edit').elements.personal_due.value, dueDraft, '不得覆盖个人日期草稿');
  assert.equal(h.$('#task-edit').dataset.dirty, 'true');
  const message = h.plans.at(-1);
  assert.equal(message?.action, 'plans', '必须实际触发产品提醒同步');
  assert.equal(message.plans.length, status === 'done' ? 0 : 1, '个人提醒必须与恢复状态一致');
  if (status !== 'done') {
    assert.equal(message.plans[0].at, 4070908800);
    assert.ok(message.plans[0].body.includes(editedNote));
  }
}
async function reopen(h, status, note) {
  await h.click('#drawer-layer [data-close-drawer]');
  if (h.document.querySelector('#discard-draft-confirm')) await h.click('#discard-draft-confirm');
  assert.equal(h.document.querySelector('#task-edit'), null);
  // 已处理任务可能移出待交分区，通过真实“全部”页签重新打开。
  await h.click('#content [data-due-tab=all]');
  await h.click('#content [data-task]');
  assert.equal(task(h).status, status);
  assert.equal(h.$('#personal-note-input').value, note);
  formStatus(h, status);
}
async function scenario(name, fn) {
  try { await fn(); checks.push({name, pass: true}); }
  catch (error) { checks.push({name, pass: false}); throw error; }
}

async function main() {
  await scenario('笔记未返回时勾选：旧响应不回退表单、内存、提醒；完成落盘并重开', async () => {
    const h = await setup();
    await edit(h); await save(h);
    assert.equal(h.posts.length, 1);
    assert.equal(h.posts[0].patch.note, editedNote);
    await complete(h);
    assert.equal(task(h).status, 'done');
    assert.equal(h.posts.length, 1, '同任务后续勾选应排队而非并发写后端');
    await reply(h);
    assert.equal(task(h).status, 'done', '较早笔记响应不得覆盖较新完成状态');
    formStatus(h, 'done');
    assert.equal(task(h).note, editedNote);
    assert.equal(h.posts.length, 2);
    assert.deepEqual(h.posts[1].patch, {status: 'done'});
    noPersonalReminder(h);
    await reply(h);
    assert.equal(h.server.tasks[0].status, 'done');
    await reopen(h, 'done', editedNote);
    await h.window.CK.refresh(); await h.settle();
    formStatus(h, 'done'); noPersonalReminder(h);
  });
  await scenario('先勾选再保存笔记：脏表单隐藏状态同步且笔记不写旧完成字段', async () => {
    const h = await setup();
    await edit(h); await complete(h);
    formStatus(h, 'done');
    await save(h);
    assert.equal(h.posts.length, 1);
    await reply(h);
    assert.equal(h.posts.length, 2);
    assert.deepEqual(Object.keys(h.posts[1].patch), ['note']);
    await reply(h);
    assert.equal(task(h).status, 'done');
    noPersonalReminder(h);
    await reopen(h, 'done', editedNote);
  });
  for (const failure of ['服务器保存失败', '取消']) {
    await scenario('旧笔记' + failure + '不阻断后续完成保存，保留原输入与选区', async () => {
      const h = await setup();
      const input = await edit(h); await save(h); await complete(h);
      if (failure === '取消') { h.clock.advance(20000); await h.settle(); }
      else await reply(h, h.pending[0], 'synthetic_save_failed');
      assert.equal(h.posts.length, 2, '失败后队列必须继续');
      assert.equal(task(h).status, 'done');
      assert.ok(h.$('#personal-note-input') === input);
      assert.equal(input.value, editedNote);
      assert.equal(input.selectionStart, 1); assert.equal(input.selectionEnd, 3);
      assert.equal(h.$('#task-edit').dataset.dirty, 'true');
      formStatus(h, 'done');
      await reply(h);
      noPersonalReminder(h);
      await reopen(h, 'done', '已保存笔记');
    });
  }
  await scenario('后续完成保存失败只回滚完成字段，不丢已保存笔记', async () => {
    const h = await setup();
    await edit(h); await save(h); await complete(h);
    await reply(h); await reply(h, h.pending[0], 'synthetic_complete_failed');
    assert.equal(task(h).status, 'todo');
    assert.equal(task(h).note, editedNote);
    formStatus(h, 'todo');
    await reopen(h, 'todo', editedNote);
  });
  await scenario('正常无交错保存保留身份版本、提醒及重开内容', async () => {
    const h = await setup();
    await edit(h); await save(h); await reply(h);
    assert.equal(h.posts.length, 1);
    assert.equal(task(h).note, editedNote);
    assert.equal(task(h).personal_revision, revision(1));
    assert.equal(h.$('#task-edit').dataset.dirty, 'false');
    assert.equal(h.$('#save-state').textContent, '已保存');
    assert.ok(h.plans.at(-1).plans.some(plan => plan.body.includes(editedNote)));
    await reopen(h, 'todo', editedNote);
  });
  await scenario('不同任务响应真实倒序：晚发先回不污染另一个脏草稿', async () => {
    const otherKey = key + '-other';
    const other = {...clone(fixture.tasks[0]), key: otherKey, personal_revision: revision(0)};
    const h = await setup([other]);
    await edit(h, '任务甲'); await save(h);
    const first = h.pending[0];
    await h.click('#drawer-layer [data-close-drawer]');
    await h.click('#discard-draft-confirm');
    await h.click('#content [data-task="' + otherKey + '"]');
    await edit(h, '任务乙'); await save(h);
    const second = h.pending[1];
    assert.equal(h.posts.length, 2);
    const input = await edit(h, '任务乙尚未提交的后续输入');
    await reply(h, second);
    assert.equal(task(h, otherKey).note, '任务乙');
    await reply(h, first);
    assert.deepEqual(h.replies, [second.body.operation_id, first.body.operation_id]);
    assert.equal(task(h).note, '任务甲');
    assert.equal(task(h, otherKey).note, '任务乙');
    assert.ok(h.$('#personal-note-input') === input);
    assert.equal(input.value, '任务乙尚未提交的后续输入');
    assert.equal(h.$('#task-edit').dataset.dirty, 'true');
  });
  await scenario('无日期个人待办独立分组，超6小时旧同步作业仍在即将截止清晰展示，标已处理后立刻移出待交页', async () => {
    const manualKey = 'manual/no-date';
    const h = await setup([{key: manualKey, kind: 'manual', title: '个人无日期', status: 'todo', personal_due: null,
      task_view: {schema: 'campuskeep.task-view.v1', source_obligation: false}}]);
    // 即使超过 24 小时未同步，真实未交作业依然正常展示在即将截止，绝不打成待核对
    h.server.tasks[0].canvas_status = {state: 'unsubmitted', current: false, observed_at: new Date(Date.now() - 86400000).toISOString()};
    h.server.tasks[0].task_view = {schema: 'campuskeep.task-view.v1', source_obligation: true, received: false};
    await h.click('#drawer-layer [data-close-drawer]');
    await h.window.CK.refresh(); await h.settle();
    await h.click('#content [data-due-tab=pending]');
    assert.ok(h.$('#due-list-region section[aria-label="即将截止"] [data-task="' + key + '"]'));
    assert.ok(h.$('#due-list-region section[aria-label="无截止日期"] [data-task="' + manualKey + '"]'));
    assert.equal(h.$('#content [data-due-tab=pending] small').textContent, '2');
    assert.ok(!/待核对|暂无已核实的近期提交截止/.test(h.$('#due-list-region').textContent));
    // 用户点击标已处理后，立刻从默认待交列表移出，可在「全部」分栏查到并打开抽屉
    await h.click('#content .check-circle[data-complete="' + key + '"]');
    await reply(h);
    assert.equal(task(h).status, 'done');
    assert.equal(h.$('#content [data-due-tab=pending] small').textContent, '1');
    assert.equal(h.document.querySelector('#due-list-region [data-task="' + key + '"]'), null);
    await h.click('#content [data-due-tab=all]');
    await h.click('#content [data-task="' + key + '"]');
    formStatus(h, 'done');
  });
  for (const refreshAfterSave of [false, true]) {
    await scenario(`完成保存期间后台刷新返回旧快照：${refreshAfterSave ? '确认后' : '确认前'}返回仍保持列表、抽屉和提醒一致`, async () => {
      const h = await setup();
      const input = await edit(h, '后台刷新期间未保存的草稿');
      const due = h.$('#task-edit').elements.personal_due;
      due.value = '2098-06-01T09:30';
      due.dispatchEvent(new Event('input', {bubbles: true}));
      await complete(h);
      const fetch = h.fetchImpl;
      const stale = clone(h.server);
      let returnSnapshot;
      h.fetchImpl = (url, options = {}) => {
        if (new URL(url, base).pathname === '/api/state' && (options.method || 'GET') === 'GET') {
          return new Promise(resolve => { returnSnapshot = () => resolve({ok: true, json: async () => clone(stale)}); });
        }
        return fetch(url, options);
      };
      const refreshing = h.window.CK.refresh();
      await h.settle();
      assert.equal(typeof returnSnapshot, 'function', '必须实际拦截产品后台 GET');
      assert.equal(stale.tasks[0].status, 'todo');
      if (refreshAfterSave) await reply(h);
      returnSnapshot();
      await refreshing; await h.settle();
      assert.equal(task(h).status, 'done');
      formStatus(h, 'done'); listStatus(h, 'done');
      noPersonalReminder(h);
      if (!refreshAfterSave) await reply(h);
      assert.equal(h.server.tasks[0].status, 'done');
      assert.equal(task(h).personal_revision, revision(1));
      assert.ok(h.$('#personal-note-input') === input);
      assert.equal(input.value, '后台刷新期间未保存的草稿');
      assert.equal(input.selectionStart, 1); assert.equal(input.selectionEnd, 3);
      assert.equal(h.$('#task-edit').elements.personal_due.value, '2098-06-01T09:30');
      assert.equal(h.$('#task-edit').dataset.dirty, 'true');
      formStatus(h, 'done'); listStatus(h, 'done'); noPersonalReminder(h);
      h.fetchImpl = fetch;
      await reopen(h, 'done', '已保存笔记');
      await h.window.CK.refresh(); await h.settle();
      formStatus(h, 'done'); listStatus(h, 'done'); noPersonalReminder(h);
      assert.equal(h.posts.length, 1, '后台刷新不得额外提交个人草稿');
    });
  }
  for (const initial of ['todo', 'done']) {
    for (const outcomes of [[false, false], [false, true], [true, false], [true, true]]) {
      await scenario(`连续切换 ${initial}：${outcomes.map(ok => ok ? '成功' : '失败').join('→')}，权威状态、表单及提醒恢复一致`, async () => {
        const h = await setup([], initial);
        await edit(h); await save(h); await reply(h);
        const input = await edit(h, '连续操作期间尚未保存的笔记');
        const due = h.$('#task-edit').elements.personal_due;
        const dueDraft = '2098-06-01T09:30';
        due.value = dueDraft; due.dispatchEvent(new Event('input', {bubbles: true}));
        const firstStatus = initial === 'done' ? 'todo' : 'done';
        await complete(h); await complete(h);
        assert.equal(h.posts.length, 2, '笔记与第一次状态已发出，第二次必须排队');
        assert.equal(h.pending.length, 1);
        await reply(h, h.pending[0], outcomes[0] ? '' : 'synthetic_first_failed');
        recoveryState(h, initial, outcomes[0] ? firstStatus : initial, input, dueDraft);
        assert.equal(h.posts.length, 3, '前次失败后仍须实际发送后续状态操作');
        assert.deepEqual(h.posts[2].patch, {status: initial});
        await reply(h, h.pending[0], outcomes[1] ? '' : 'synthetic_second_failed');
        const finalStatus = outcomes[1] ? initial : outcomes[0] ? firstStatus : initial;
        recoveryState(h, finalStatus, finalStatus, input, dueDraft);
        await reopen(h, finalStatus, editedNote);
        await h.window.CK.refresh(); await h.settle();
        assert.equal(task(h).status, finalStatus);
        formStatus(h, finalStatus);
      });
    }
  }
  await scenario('三次切换中间操作被取代：首尾失败仍回到确认基线', async () => {
    const h = await setup();
    await edit(h); await save(h); await reply(h);
    const input = await edit(h, '连续操作期间尚未保存的笔记');
    const dueDraft = h.$('#task-edit').elements.personal_due.value;
    await complete(h); await complete(h); await complete(h);
    await reply(h, h.pending[0], 'synthetic_first_failed');
    assert.equal(h.posts.length, 3, '已被取代的中间操作不得发送');
    assert.deepEqual(h.posts[2].patch, {status: 'done'});
    recoveryState(h, 'done', 'todo', input, dueDraft);
    await reply(h, h.pending[0], 'synthetic_last_failed');
    recoveryState(h, 'todo', 'todo', input, dueDraft);
  });
  await scenario('完成失败后排队撤销也失败：不留下过期乐观状态', async () => {
    const h = await setup();
    await edit(h); await save(h); await reply(h);
    const input = await edit(h, '连续操作期间尚未保存的笔记');
    const dueDraft = h.$('#task-edit').elements.personal_due.value;
    await complete(h); await h.click('#undo-action');
    await reply(h, h.pending[0], 'synthetic_complete_failed');
    await reply(h, h.pending[0], 'synthetic_undo_failed');
    recoveryState(h, 'todo', 'todo', input, dueDraft);
  });
  for (const initial of ['todo', 'done']) {
    for (const failure of ['error', 'timeout']) {
      await scenario(`P1 冲突重试${failure}：${initial}恢复服务器状态与提醒`, async () => {
        const h = await setup([], initial);
        const input = await edit(h, '冲突期间保留的草稿');
        await complete(h);
        h.server.tasks[0].personal_revision = revision(4);
        await reply(h, h.pending[0], 'task_revision_conflict');
        assert.equal(h.posts.length, 2);
        assert.equal(h.posts[1].expected_revision, revision(4));
        assert.equal(task(h).status, initial === 'done' ? 'todo' : 'done');
        if (failure === 'timeout') { h.clock.advance(20000); await h.settle(); }
        else await reply(h, h.pending[0], 'synthetic_retry_failed');
        assert.equal(task(h).status, initial, '冲突 GET 的乐观投影不得变成 confirmed');
        formStatus(h, initial); listStatus(h, initial);
        assert.equal(h.plans.at(-1).plans.length, initial === 'done' ? 0 : 1);
        assert.ok(h.$('#personal-note-input') === input);
        assert.equal(input.value, '冲突期间保留的草稿');
        assert.equal(h.$('#task-edit').dataset.dirty, 'true');
        await reopen(h, initial, '已保存笔记');
        await h.window.CK.refresh(); await h.settle();
        assert.equal(task(h).status, initial);
      });
    }
  }
  for (const conflict of [false, true]) {
    for (const failure of ['error', 'timeout']) {
      await scenario(`P1 笔记提醒${conflict ? '冲突重试' : '后台刷新'}${failure}恢复确认字段并重开`, async () => {
        const h = await setup();
        await edit(h);
        const due = h.$('#task-edit').elements.personal_due;
        due.value = '2098-06-01T09:30';
        due.dispatchEvent(new Event('input', {bubbles: true}));
        await save(h);
        if (conflict) {
          // 非重叠字段引起的版本递增允许安全自动重试；同字段冲突保护由 test_xmas_wave2_fixes 单独验证。
          h.server.tasks[0].snooze_until = 4070995200;
          h.server.tasks[0].personal_revision = revision(7);
          await reply(h, h.pending[0], 'task_revision_conflict');
          assert.equal(h.posts[1].expected_revision, revision(7));
        }
        for (let i = 0; i < 2; i++) { await h.window.CK.refresh(); await h.settle(); }
        assert.equal(task(h).note, editedNote, '必须实际经过未确认字段叠加');
        assert.equal(task(h).personal_due, h.posts[0].patch.personal_due);
        const input = await edit(h, '保存发出后的后续草稿');
        input.focus();
        if (failure === 'timeout') { h.clock.advance(20000); await h.settle(); }
        else await reply(h, h.pending[0], 'synthetic_note_failed');
        const baseline = h.server.tasks[0];
        assert.equal(task(h).note, baseline.note, '失败后立即恢复最新权威笔记');
        assert.equal(task(h).personal_due, baseline.personal_due, '失败后立即恢复最新权威提醒');
        assert.equal(task(h).personal_revision, baseline.personal_revision);
        assert.ok(h.$('#personal-note-input') === input);
        assert.ok(h.document.activeElement === input);
        assert.equal(input.value, '保存发出后的后续草稿');
        assert.equal(input.selectionStart, 1); assert.equal(input.selectionEnd, 3);
        assert.equal(h.$('#task-edit').elements.personal_due.value, '2098-06-01T09:30');
        assert.equal(h.$('#task-edit').dataset.dirty, 'true');
        assert.equal(h.plans.at(-1).plans[0].at, baseline.personal_due);
        assert.ok(h.plans.at(-1).plans[0].body.includes(baseline.note));
        await reopen(h, 'todo', baseline.note);
        assert.equal(task(h).personal_due, baseline.personal_due);
        await h.window.CK.refresh(); await h.settle();
        assert.equal(h.$('#personal-note-input').value, baseline.note);
        assert.equal(task(h).personal_due, baseline.personal_due);
        assert.equal(h.posts.length, conflict ? 2 : 1);
      });
    }
  }
  for (const missing of [false, true]) {
    await scenario(`P1 确认基线${missing ? '字段缺失' : '空值'}必须准确恢复`, async () => {
      const h = await setup();
      await edit(h); await save(h);
      if (missing) { delete h.server.tasks[0].note; delete h.server.tasks[0].personal_due; }
      else { h.server.tasks[0].note = ''; h.server.tasks[0].personal_due = null; }
      await h.window.CK.refresh(); await h.settle();
      assert.equal(task(h).note, editedNote);
      await reply(h, h.pending[0], 'synthetic_fields_failed');
      for (const field of ['note', 'personal_due']) {
        assert.equal(Object.hasOwn(task(h), field), !missing);
        assert.equal(task(h)[field], h.server.tasks[0][field]);
      }
      assert.equal(h.plans.at(-1).plans.length, 0);
      await reopen(h, 'todo', '');
    });
  }
  await scenario('P1 冲突基线更新后重试成功仍保留保存值', async () => {
    const h = await setup();
    await edit(h); await save(h);
    h.server.tasks[0].personal_due = 4070995200;
    h.server.tasks[0].personal_revision = revision(5);
    await reply(h, h.pending[0], 'task_revision_conflict');
    await reply(h);
    assert.equal(task(h).note, editedNote);
    assert.equal(task(h).personal_due, 4070995200);
    assert.equal(task(h).personal_revision, revision(6));
    await reopen(h, 'todo', editedNote);
    await h.window.CK.refresh(); await h.settle();
    assert.equal(task(h).note, editedNote);
  });
  await scenario('P1 冲突刷新接受其他窗口最新完成状态作为确认基线', async () => {
    const h = await setup();
    await edit(h); await complete(h);
    h.server.tasks[0].status = 'done';
    h.server.tasks[0].personal_revision = revision(8);
    await reply(h, h.pending[0], 'task_revision_conflict');
    assert.equal(h.pending.length, 0, '同字段状态已由其他窗口更新时不再盲目重试');
    assert.equal(task(h).status, 'done', '必须采用新服务器状态，不能永远退回初始状态');
    formStatus(h, 'done'); listStatus(h, 'done'); noPersonalReminder(h);
    await reopen(h, 'done', '已保存笔记');
  });
  for (const h of hosts) {
    assert.equal(h.pending.length, 0, '所有受控请求必须完成或取消');
    assert.deepEqual(h.forbidden, []);
    assert.deepEqual(h.errors, []);
    h.tasks.length = 0; h.clock.timers.clear();
  }
}

async function routeMain() {
  const origin = '#course?id=' + encodeURIComponent(fixture.courses[0].scope);
  for (const sameHash of [false, true]) {
    for (const direction of ['back', 'forward']) {
      await scenario(`P1 无标记${sameHash ? '同路由' : '异路由'}历史${direction}保留草稿并确认`, async () => {
        const h = new Host(); hosts.push(h); await h.settle();
        await h.click('nav a[data-page=due]'); await h.click('#course-nav a');
        const target = sameHash ? origin : '#due';
        const unknown = direction === 'back' ? 1 : 3;
        if (direction === 'forward') {
          h.history.pushState({foreign: 'must-preserve'}, '', target);
          h.history.back(); await h.settle();
        } else {
          h.history.entries[unknown].state = {foreign: 'must-preserve'};
          h.history.entries[unknown].url = base + '/?fixture=route-state' + target;
        }
        await h.openDraft();
        let traversals = 0;
        const go = h.history.go.bind(h.history);
        h.history.go = delta => { traversals++; go(delta); };
        h.history[direction](); await h.settle();
        assert.equal(traversals, 1, '方向未知时禁止猜测相反方向 history.go');
        assert.equal(h.confirmations, 1);
        assert.equal(h.$('#modal').open, true);
        h.preserved(false); h.at(origin);
        assert.equal(h.history.state.foreign, 'must-preserve');
        const stay = h.$('#modal').querySelectorAll('[data-close-modal]').find(x => x.textContent === '留下');
        stay.click(); await h.settle(); h.preserved(); h.at(origin);
        await h.click('nav a[data-page=news]');
        assert.equal(h.confirmations, 2, '兜底后必须解除 restoringRoute，正常导航仍能询问');
        await h.discard('#news');
        // 再走到旧标记项，不能把跨越未知项的旧编号当作可靠距离。
        h.history.back(); await h.settle(); h.at(origin);
        await h.openDraft();
        const destination = new URL(h.history.entries[h.history.index - 1].url).hash;
        h.history.back(); await h.settle();
        assert.equal(h.$('#modal').open, true);
        await h.discard(destination);
        h.clock.advance(5000); await h.settle(); h.finish();
        assert.deepEqual(h.forbidden, []); assert.deepEqual(h.errors, []);
      });
    }
  }
  await scenario('P1 历史恢复无响应超时后仍可留下或放弃草稿', async () => {
    const h = new Host(); hosts.push(h); await h.settle();
    await h.click('nav a[data-page=due]'); await h.click('#course-nav a'); await h.openDraft();
    const go = h.history.go.bind(h.history);
    let traversals = 0;
    h.history.go = delta => { if (++traversals === 1) go(delta); };
    h.history.back(); await h.settle();
    assert.equal(h.$('#modal').open, false);
    h.clock.advance(1000); await h.settle();
    assert.equal(h.$('#modal').open, true); h.at(origin); h.preserved(false);
    await h.discard('#due');
    await h.click('nav a[data-page=news]'); h.at('#news');
    h.clock.advance(5000); await h.settle(); h.finish();
    assert.deepEqual(h.forbidden, []); assert.deepEqual(h.errors, []);
  });
}
const routesOnly = process.argv.includes('--routes');
(routesOnly ? routeMain() : main()).then(() => {
  console.log(JSON.stringify({status: 'PASS', engine: 'node:vm/full-app.js', checks,
    externalRequests: 0, pendingRequests: 0, scope: '合成 DOM、HTTP 延迟/失败/取消及通知桥模拟；非浏览器布局、真实后端或系统通知验收'}));
}).catch(error => {
  console.error(error.stack);
  console.log(JSON.stringify({status: 'FAIL', checks, error: error.message}));
  process.exitCode = 1;
}).finally(() => { for (const h of hosts) { h.tasks.length = 0; h.clock.timers.clear(); } });
