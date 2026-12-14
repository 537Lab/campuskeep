'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {Host, Event, fixture, scope} = require('./starfleet_frontend_harness.cjs');

test('uncertain deadlines retain their recorded dates and separate personal goals without asserting lateness', async () => {
  const state = structuredClone(fixture);
  const task = state.tasks[0];
  Object.assign(task, {key: 'recorded', source_due_at: '2024-04-19T12:35:00Z', personal_due: 4070908800,
    deadline_authoritative: false, source_lock_known: true, source_lock_at: '2024-04-19T12:35:00Z',
    canvas_status: {state: 'unsubmitted', current: false},
    task_view: {needs_verification: true, source_obligation: false, received: false}});
  state.tasks.push({...task, key: 'undated', source_due_at: null, recorded_source_due_at: task.source_due_at,
    task_view: {needs_verification: false, source_obligation: true, received: false}, deadline_authoritative: true,
    source_lock_at: null, personal_due: null});
  const h = new Host({state});
  await h.settle();
  h.location.hash = '#due';
  await h.settle();
  const card = h.$('section[aria-label="待核实"] [data-card-task="' + task.key + '"]');
  assert.match(card.textContent, /上次记录.*19/);
  assert.match(card.textContent, /个人目标/);
  assert.match(card.textContent, /待核实/);
  assert.doesNotMatch(card.textContent, /无截止日期|已过|未交|已关闭/);
  assert.equal(card.querySelector('.countdown-badge'), null);
  assert.equal(h.$('section[aria-label="无截止日期"] .section-count').textContent, '1');
  assert.doesNotMatch(h.$('[data-card-task="undated"]').textContent, /19/);
  assert.equal(h.$('[data-scroll-overdue] strong').textContent, '0');
  assert.equal(h.$('.segmented [data-due-tab="pending"] small').textContent, '2');
  h.window.CK.openTask(task.key);
  await h.settle();
  assert.match(h.$('.facts-grid').textContent, /记录截止时间\s*2024/);
  assert.doesNotMatch(h.$('.facts-grid').textContent, /未提供截止日期|官方截止/);
  await h.click('[data-close-drawer]');
  h.location.hash = '#course?id=' + encodeURIComponent(scope) + '&tab=grades';
  await h.settle();
  assert.match(h.$('.grade-item-row[data-task="' + task.key + '"]').textContent, /上次记录.*19/);
});

test('manual goals that elapsed are not labelled as missing submissions', async () => {
  const state = structuredClone(fixture);
  state.tasks = [{key: 'manual/overdue', kind: 'manual', title: 'Read chapter', status: 'todo', personal_due: 1700000000}];
  const h = new Host({state});
  await h.settle();
  h.location.hash = '#due';
  await h.settle();
  assert.match(h.$('[data-card-task="manual/overdue"]').textContent, /个人目标已过/);
  assert.doesNotMatch(h.$('#overdue-section').textContent + h.$('[data-scroll-overdue]').textContent, /未提交|未交/);
});

test('a resolved grade or exemption without a receipt is neither missing nor a submission', async () => {
  const state = structuredClone(fixture);
  state.tasks = ['excused', 'graded'].map(st => ({...state.tasks[0], key: st, source_due_at: '2024-05-04T08:30:00Z',
    task_view: {received: false, source_resolved: true, source_obligation: false}, canvas_status: {state: st}}));
  const h = new Host({state});
  await h.settle();
  h.location.hash = '#due';
  await h.settle();
  assert.equal(h.$('[data-scroll-overdue] strong').textContent, '0');
  assert.equal(h.$('.segmented [data-due-tab="submitted"] small').textContent, '0');
  await h.click('.segmented [data-due-tab="all"]');
  assert.match(h.$('[data-card-task="excused"]').textContent, /已免交/);
  assert.match(h.$('[data-card-task="graded"]').textContent, /已评分/);
  assert.doesNotMatch(h.$('#due-list-region').textContent, /已过|未交|已提交/);
});

function setLocalClock(h, start) {
  h.context.time = () => start + h.clock.now;
  require('node:vm').runInContext('Date = class extends Date {constructor(...a){super(...(a.length?a:[time()]))} static now(){return time()}}', h.context);
}

test('an idle window rolls the timetable and task groups across local Monday', async () => {
  const monday = new Date(2026, 11, 14).getTime();
  const h = new Host({state: {...fixture, desktop_sync: {status: 'idle'},
    tasks: [{key: 'manual/day', kind: 'manual', title: '阅读', due_epoch: monday / 1000 + 3600}],
    timetable: {entries: [7, 1].map(weekday => ({weekday, id: 'day' + weekday, title: '课',
      start_time: '09:00', end_time: '10:00', start_date: '2026-12-' + (weekday === 7 ? 13 : 14),
      end_date: '2026-12-' + (weekday === 7 ? 13 : 14)}))}}});
  setLocalClock(h, monday - 10000);
  h.location.hash = '#timetable';
  await h.settle();
  assert.equal(h.$('.tt-block').dataset.ttEdit, 'day7');
  h.clock.advance(15000);
  await h.settle();
  assert.equal(h.$('.tt-block').dataset.ttEdit, 'day1');
  h.location.hash = '#due';
  await h.settle();
  assert.equal(h.$('.section-block').getAttribute('aria-label'), '今天');
  assert.equal(h.requests.filter(r => r.url.includes('/api/state')).length, 1);
});

test('expired Canvas evidence cannot become a new overdue claim while the service is offline', async () => {
  const end = 1792767600;
  const task = {...fixture.tasks[0], source_due_at: end, canvas_status: {state: 'unsubmitted', current: true, current_until: end},
    task_view: {received: false, source_obligation: true}};
  const h = new Host({state: {...fixture, tasks: [task], desktop_sync: {status: 'idle'}, next_task_change_at: end}});
  h.context.time = () => end * 1000 - 1000 + h.clock.now;
  require('node:vm').runInContext('Date.now = time', h.context);
  h.location.hash = '#due';
  await h.settle();
  h.clock.advance(1000);
  assert.equal(h.window.CK.classifyTask(task).pillText, '待提交');
  h.fetchImpl = async () => { throw Error('offline'); };
  h.clock.advance(5);
  await h.settle();
  assert.equal(h.$('.section-block').getAttribute('aria-label'), '待核实');
  assert.doesNotMatch(h.$('#content').textContent, /已过期未交/);
  h.state.next_task_change_at = null;
  h.state.tasks[0].canvas_status = {state: 'submitted', current: true};
  h.state.tasks[0].task_view = {received: true};
  h.fetchImpl = h.readOnlyFetch.bind(h);
  h.window.dispatchEvent(new Event('focus'));
  h.document.dispatchEvent(new Event('visibilitychange'));
  await h.settle();
  assert.equal(h.window.CK.classifyTask(h.window.CK.state().tasks[0]).pillText, '已提交');
  assert.equal(h.requests.filter(r => r.url.includes('/api/state')).length, 3);
});

test('the countdown labels the official deadline and does not round a minute overdue up to a day', async () => {
  const start = new Date(2026, 11, 14, 8).getTime();
  const tasks = [81, 1, 0, -1, -65, -1500].map(minutes => ({...fixture.tasks[0],
    key: 'a' + minutes, source_due_at: start + minutes * 60000, personal_due: start + 600000}));
  const h = new Host({state: {...fixture, tasks, desktop_sync: {status: 'idle'}}});
  setLocalClock(h, start);
  h.location.hash = '#due';
  await h.settle();
  const badge = n => h.$(`[data-card-task="a${n}"] .countdown-badge`).textContent;
  assert.deepEqual([81, 1, 0, -1, -65, -1500].map(badge),
    ['1 小时 21 分后截止', '1 分钟后截止', '即将到期', '已过 1 分钟', '已过 1 小时', '已过 1 天']);
  h.clock.advance(90000);
  await h.settle();
  assert.equal(badge(1), '刚刚到期');
  assert.equal(badge(81), '1 小时 20 分后截止');
});

test('an idle countdown catches up without remounting cards or interrupting a draft', async () => {
  const start = new Date(2026, 11, 14, 8).getTime();
  const task = {key: 'manual/day', kind: 'manual', title: '阅读', due_epoch: start / 1000 + 12 * 3600};
  const h = new Host({state: {...fixture, tasks: [task], desktop_sync: {status: 'idle'}}});
  setLocalClock(h, start);
  h.location.hash = '#due';
  await h.settle();
  await h.openDraft();
  const badge = h.$('.countdown-badge');
  assert.equal(badge.textContent, '12 小时内');
  h.clock.advance(36000000);
  h.window.dispatchEvent(new Event('focus'));
  await h.settle();
  assert.equal(badge.textContent, '2 小时内');
  h.preserved();
  assert.equal(h.requests.filter(r => r.url.includes('/api/state')).length, 1);
});

test('矛盾的提交时间不能覆盖服务端待核实结论', async () => {
  const task = {...fixture.tasks[0], canvas_status: {state:'unknown', raw:{workflow_state:'unsubmitted', submitted_at:'2026-01-01'}}};
  const h = new Host({state:{...fixture, tasks:[task]}});
  await h.settle();
  assert.equal(h.window.CK.classifyTask(task).needsVerification, true);
  assert.equal(h.window.CK.classifyTask(task).isSubmitted, false);
});

test('personal done or archived status never hides an explicit Canvas resubmission request', async () => {
  for (const status of ['done', 'archived', 'todo']) {
    const state = structuredClone(fixture);
    const t = Object.assign(state.tasks[0], {
      status,
      canvas_status: {state: 'submitted', current: true, needs_resubmission: true},
      task_view: {received: false, source_obligation: true, canvas_label: '需重新提交'},
    });
    const h = new Host({state});
    await h.settle();
    h.location.hash = '#due';
    await h.settle();
    await h.click('[data-due-tab="all"]');
    const card = h.$('[data-card-task="' + t.key + '"]').textContent;
    assert.match(card, /需重新提交/);
    h.window.CK.openTask(t.key);
    await h.settle();
    const facts = h.$('.facts-grid').textContent;
    assert.match(facts, /需重新提交/);
    if (status === 'done') assert.match(facts, /已处理/);
    if (status === 'archived') assert.match(facts, /已归档/);
  }
});
