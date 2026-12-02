'use strict';
const assert = require('node:assert/strict');
const {Host, fixture, base} = require('./starfleet_frontend_harness.cjs');

async function main() {
  const now = Date.now();
  const staleAt = new Date(now - 24 * 3600 * 1000).toISOString();
  const futureDue = new Date(now + 2 * 86400000).toISOString();
  const pastDue = new Date(now - 2 * 86400000).toISOString();
  const state = JSON.parse(JSON.stringify(fixture));
  state.courses = [
    {course_scope: 'c1', course_code: 'CS5489', course_name: 'Machine Learning'},
    {course_scope: 'c2', course_code: 'CS5351', course_name: 'Software Engineering'},
  ];
  state.tasks = [
    {
      key: 'c1/a1', id: 'a1', kind: 'canvas', course_scope: 'c1', course_code: 'CS5489',
      title: '两天后要交的实验报告', status: 'todo', source_due_at: futureDue,
      deadline_authoritative: true, source_current: true,
      canvas_status: {state: 'unsubmitted', current: false, observed_at: staleAt},
      task_view: {schema: 'campuskeep.task-view.v1', source_obligation: true, received: false},
    },
    {
      key: 'c1/a2', id: 'a2', kind: 'canvas', course_scope: 'c1', course_code: 'CS5489',
      title: '已标处理的旧作业', status: 'done', source_due_at: pastDue,
      deadline_authoritative: true, source_current: true,
      canvas_status: {state: 'unsubmitted', current: false, observed_at: staleAt},
      task_view: {schema: 'campuskeep.task-view.v1', source_obligation: true, received: false},
    },
    {
      key: 'c1/a3', id: 'a3', kind: 'canvas', course_scope: 'c1', course_code: 'CS5351',
      title: '逾期未交作业', status: 'todo', source_due_at: pastDue,
      deadline_authoritative: true, source_current: true,
      canvas_status: {state: 'unsubmitted', current: false, observed_at: staleAt, submission_types: ['external_tool']},
      task_view: {schema: 'campuskeep.task-view.v1', source_obligation: true, received: false},
    },
    {
      key: 'c1/a4', id: 'a4', kind: 'canvas', course_scope: 'c1', course_code: 'CS5489',
      title: '老师给零分但实际未交的作业', status: 'todo', source_due_at: futureDue,
      canvas_status: {state: 'graded', current: false, observed_at: staleAt, raw: {workflow_state: 'graded', score: 0, grade: '0'}},
      task_view: {schema: 'campuskeep.task-view.v1', source_obligation: true, received: false},
    },
    {
      key: 'c2/a5', id: 'a5', kind: 'canvas', course_scope: 'c2', course_code: 'CS5351',
      title: '无截止日期的 Canvas 作业', status: 'todo', source_due_at: null,
      canvas_status: {state: 'unsubmitted', current: false, observed_at: staleAt},
      task_view: {schema: 'campuskeep.task-view.v1', source_obligation: true, received: false},
    },
    {
      key: 'c1/a6', id: 'a6', kind: 'canvas', course_scope: 'c1', course_code: 'CS5489',
      title: '用户已归档的作业', status: 'archived', source_due_at: futureDue,
      canvas_status: {state: 'unsubmitted', current: false, observed_at: staleAt},
      task_view: {schema: 'campuskeep.task-view.v1', source_obligation: true, received: false},
    },
    {
      key: 'manual/m1', id: 'm1', kind: 'manual', course_scope: '', course_code: '个人',
      title: '未设日期的个人待办', status: 'todo', personal_due: null,
    },
  ];
  for (const task of state.tasks) task.personal_revision = '0'.repeat(64);
  const h = new Host({state});
  await h.settle();
  h.location.hash = '#due';
  await h.settle();
  h.server = JSON.parse(JSON.stringify(state));
  const taskRequests = [];
  h.fetchImpl = async (url, opts = {}) => {
    const u = new URL(url, base);
    assert.equal(u.origin, base, '只允许同源请求');
    if (u.pathname !== '/api/action') assert.equal(opts.method || 'GET', 'GET');
    if (u.pathname === '/api/state' || u.pathname === '/api/live-status') return {ok: true, json: async () => JSON.parse(JSON.stringify(h.server))};
    if (u.pathname === '/api/ping') return {ok: true, json: async () => ({ok: true})};
    if (u.pathname === '/api/action') {
      assert.equal(opts.method, 'POST');
      assert.equal(opts.headers['X-Canvas-Study-Token'], state.token);
      const body = JSON.parse(opts.body || '{}');
      assert.equal(body.action, 'task', '只允许本地任务操作');
      assert.match(body.operation_id, /^[0-9a-f]{32}$/);
      assert.deepEqual(Object.keys(body).sort(), ['action', 'expected_revision', 'key', 'operation_id', 'patch']);
      assert.deepEqual(body.patch, {status: 'done'}, '状态必须通过真实 patch 格式提交');
      const task = h.server.tasks.find(x => x.key === body.key);
      assert.ok(task, '任务必须存在');
      assert.equal(body.expected_revision, task.personal_revision);
      taskRequests.push(body);
      Object.assign(task, body.patch);
      task.personal_revision = (BigInt('0x' + task.personal_revision) + 1n).toString(16).padStart(64, '0');
      return {ok: true, json: async () => ({ok: true, personal_revision: task.personal_revision})};
    }
    throw new Error('unexpected url: ' + url);
  };
  await h.window.CK.refresh();
  await h.settle();
  await h.click('#content [data-due-tab=pending]');

  const text = h.$('#due-list-region').textContent;
  const checks = [];
  const check = (name, cond) => { assert.ok(cond, name); checks.push({name, pass: true}); };

  check('超过24小时未同步的真实未来作业仍在即将截止展示而非待核对',
    Boolean(h.document.querySelector('#due-list-region section[aria-label="即将截止"] [data-task="c1/a1"]')));
  check('个人待办与 Canvas 无截止日期作业均在独立无截止日期小节可见',
    Boolean(h.document.querySelector('#due-list-region section[aria-label="无截止日期"] [data-task="manual/m1"]'))
    && Boolean(h.document.querySelector('#due-list-region section[aria-label="无截止日期"] [data-task="c2/a5"]')));
  check('已评分但 received 为 false 的未处理作业必须留在待交页',
    Boolean(h.document.querySelector('#due-list-region section[aria-label="即将截止"] [data-task="c1/a4"]')));
  check('待交分组依次为即将截止、已过截止未提交和无截止日期',
    JSON.stringify(Array.from(h.document.querySelectorAll('#due-list-region section')).map(s => s.getAttribute('aria-label')))
      === JSON.stringify(['即将截止', '已过截止未提交', '无截止日期']));
  check('即将截止统计只计有日期的未来未交作业',
    h.$('#content .stat-tile[data-due-tab=pending] strong').textContent === '2'
    && h.$('#due-list-region section[aria-label="即将截止"] .section-count').textContent === '2');
  check('未处理的逾期作业在已过截止未提交分区可见',
    Boolean(h.document.querySelector('#due-list-region section[aria-label="已过截止未提交"] [data-task="c1/a3"]')));
  check('用户已标处理的旧作业绝不滞留在默认待交页',
    h.document.querySelector('#due-list-region [data-task="c1/a2"]') === null
    && h.document.querySelector('#due-list-region [data-task="c1/a6"]') === null);
  check('页面绝不出现过度防御的待核对与暂无已核实虚线空框',
    !/待核对|日期待核对|历史截止|需核对来源|暂无已核实的近期提交截止/.test(text));
  check('顶部待交分栏计数与实际可见未交条目一致',
    h.$('#content [data-due-tab=pending] small').textContent === '5');

  // 真实点击标已处理，确认立即离开默认待交页
  await h.click('#content .check-circle[data-complete="c1/a1"]');
  await h.settle();
  check('点击标已处理后卡片立即移出默认待交页且计数减一',
    h.document.querySelector('#due-list-region [data-task="c1/a1"]') === null
    && h.$('#content [data-due-tab=pending] small').textContent === '4');

  check('真实任务 patch 已将已处理状态持久化至模拟服务端',
    taskRequests.length === 1 && taskRequests[0].patch.status === 'done'
    && h.server.tasks.find(t => t.key === 'c1/a1').status === 'done');
  await h.window.CK.refresh();
  await h.settle();
  check('刷新服务端持久状态后已处理任务仍离开默认待交页',
    h.document.querySelector('#due-list-region [data-task="c1/a1"]') === null
    && h.window.CK.state().tasks.find(t => t.key === 'c1/a1').status === 'done'
    && h.$('#content [data-due-tab=pending] small').textContent === '4');

  const externalObligationVisible = Boolean(h.document.querySelector('#due-list-region section[aria-label="已过截止未提交"] [data-task="c1/a3"]'));
  await h.click('#content .check-circle[data-complete="c1/a3"]');
  await h.settle();
  await h.window.CK.refresh();
  await h.settle();
  check('有来源义务且未收到提交的逾期 external_tool 作业保留在已过截止未提交，标已处理并刷新后移出',
    externalObligationVisible
    && taskRequests.length === 2 && taskRequests[1].key === 'c1/a3'
    && h.server.tasks.find(t => t.key === 'c1/a3').status === 'done'
    && h.window.CK.state().tasks.find(t => t.key === 'c1/a3').status === 'done'
    && h.document.querySelector('#due-list-region [data-task="c1/a3"]') === null);

  // 切到「全部」仍可查到已处理作业
  await h.click('#content [data-due-tab=all]');
  check('切到全部分栏仍可查阅已处理作业',
    Boolean(h.document.querySelector('#due-list-region [data-task="c1/a1"]'))
    && Boolean(h.document.querySelector('#due-list-region [data-task="c1/a2"]'))
    && Boolean(h.document.querySelector('#due-list-region [data-task="c1/a6"]')));

  await h.click('#content [data-due-course=c1]');
  await h.click('#content [data-due-tab=pending]');
  check('没有无日期条目时不渲染无截止日期小节',
    h.document.querySelector('#due-list-region section[aria-label="无截止日期"]') === null);
  check('所有请求均保持同源', h.forbidden.length === 0);
  console.log(JSON.stringify({status: 'PASS', engine: 'node:vm/full-app.js', externalRequests: h.forbidden.length, checks}));
  if (typeof h.dispose === 'function') h.dispose();
}

main().catch((err) => { console.error(err); process.exit(1); });
