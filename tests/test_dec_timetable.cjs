'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {Host, fixture} = require('./starfleet_frontend_harness.cjs');

const lecture = {id: 'math', title: 'Calculus', weekday: 1, start_time: '09:00', end_time: '10:00'};
async function open(entries, desktop_sync, canvas_events = []) {
  const h = new Host({state: {...fixture, desktop_sync, timetable: {entries, canvas_events}}});
  vm.runInContext('Date = class extends Date { constructor(...args) { super(...(args.length ? args : [2026,11,14,8])); } }', h.context);
  h.location.hash = '#timetable';
  await h.settle();
  return h;
}

test('a rescheduled class appears only on its actual day, cancelled and out-of-term dates are empty', async () => {
  const h = await open([
    {...lecture, start_date: '2026-12-14', end_date: '2026-12-28', excluded_dates: ['2026-12-21','2026-12-28']},
    {...lecture, id: 'moved', weekday: 2, start_date: '2026-12-22', end_date: '2026-12-22'},
  ]);
  for (const expected of [['math'], ['moved'], [], []]) {
    assert.deepEqual(h.document.querySelectorAll('[data-tt-edit]').map(node => node.dataset.ttEdit), expected);
    await h.click('[data-tt-week="1"]');
  }
  await h.click('#tt-nearest-week');
  assert.equal(h.$('.tt-block').dataset.ttEdit, 'math');
});

test('biweekly classes respect their first actual week and do not change manual entries', async () => {
  const h = await open([lecture, {...lecture, id: 'lab', start_date: '2026-12-21', interval_weeks: 2}]);
  for (const count of [1, 2, 1, 2]) {
    assert.equal(h.document.querySelectorAll('.tt-block').length, count);
    await h.click('[data-tt-week="1"]');
  }
});

test('Canvas exams span local days and weeks, excluding midnight ends and counting each event once', async () => {
  const h = await open([], {}, [
    {title: 'Night exam', start_at: '2026-12-20T21:00', end_at: '2026-12-21T01:00', course_scope: 'course_1'},
    {title: 'Take-home', all_day: true, start_at: '2026-12-20T00:00', end_at: '2026-12-23T00:00'},
    {title: 'Point', start_at: '2026-12-20T23:59', end_at: '2026-12-20T23:59'},
  ]);
  const sunday = h.$('.tt-allday-row').children[7].textContent;
  assert.match(sunday, /21:00–24:00/);
  assert.match(sunday, /23:59 · Point/);
  await h.click('[data-tt-week="1"]');
  const days = h.$('.tt-allday-row').children;
  assert.match(days[1].textContent, /00:00–01:00/);
  assert.equal(days[1].querySelector('.tt-allday-chip').dataset.go, 'course?id=course_1');
  assert.match(days[2].textContent, /全天 · Take-home/);
  assert.equal(days[3].textContent.trim(), '');
  assert.equal(h.$('#context-badge').textContent, '2 项日程');
});

test('keep early, late and bottom-clipped cards outside the grid without moving a 22:00 finish', async () => {
  const h = await open([{...lecture, start_time: '21:30', end_time: '22:30'}], {}, [
    {title: 'Early', start_at: '2026-12-14T07:30', end_at: '2026-12-14T09:00'},
    {title: 'Late', start_at: '2026-12-15T21:55', end_at: '2026-12-15T22:00'},
    {title: 'Class', start_at: '2026-12-16T21:00', end_at: '2026-12-16T22:00'},
  ]);
  assert.deepEqual(h.document.querySelectorAll('.tt-block-title').map(n => n.textContent), ['Class']);
  assert.equal(h.document.querySelectorAll('.tt-allday-chip').length, 3);
  assert.equal(h.$('.tt-allday-chip[data-tt-edit]').dataset.ttEdit, 'math');
});

test('concurrent classes keep separate readable cards, room numbers and keyboard actions', async () => {
  const h = await open([
    {...lecture, location: 'AC1 4402'}, {...lecture, id: 'next', start_time: '10:00', end_time: '10:15', location: 'AC2 2203'},
  ], {}, [
    {title: 'Tutorial', start_at: '2026-12-14T09:00', end_at: '2026-12-14T09:20', location: 'Hall 1729', course_scope: 'course_1'},
    {title: 'Early', start_at: '2026-12-14T07:00', end_at: '2026-12-14T08:00', location: 'Lab 507'},
  ]);
  const math = h.$('[data-tt-edit=math]');
  const tutorial = h.$('.tt-block[data-go]');
  assert.ok(math.parentElement !== tutorial.parentElement);
  assert.ok(h.$('[data-tt-edit=next]').parentElement === math.parentElement);
  assert.match(tutorial.textContent, /Hall 1729/);
  assert.match(h.$('.tt-allday-chip').textContent, /07:00–08:00.*Lab 507/s);
  math.focus();
  h.document.activeElement.click();
  await h.settle();
  assert.equal(h.$('#tt-location').value, 'AC1 4402');
});

test('a background update keeps the part of the week being read', async () => {
  const h = await open([lecture]);
  h.$('.tt-board').scrollLeft = 386;
  await h.window.CK.refresh();
  assert.equal(h.$('.tt-board').scrollLeft, 386);
});

test('jump to the nearest week includes an event continuing into this week', async () => {
  const h = await open([], {}, [{title: 'Weekend', start_at: '2026-12-13T20:00', end_at: '2026-12-14T09:00'}]);
  await h.click('[data-tt-week="1"]');
  assert.equal(h.document.activeElement, h.$('[data-tt-week="1"]'));
  await h.click('#tt-nearest-week');
  assert.equal(h.document.activeElement, h.$('[data-tt-week="1"]'));
  assert.match(h.$('.tt-week-label').textContent, /本周/);
  assert.match(h.$('.tt-allday-chip').textContent, /00:00–09:00/);
});

test('calendar warnings follow the selected courses and disappear after a successful retry', async () => {
  const h = await open([], {course_scope: [1,2], course_results: {
    1: {calendar_warning: '日历读取失败'}, 2: {calendar_warning: '日历读取失败'}, 3: {calendar_warning: '已移除课程'}}});
  const content = () => h.$('#content').textContent;
  assert.equal(content().split('日历读取失败').length, 2);
  assert.doesNotMatch(content(), /已移除课程/);
  h.state.desktop_sync.course_results = {};
  await h.window.CK.refresh();
  assert.doesNotMatch(content(), /日历读取失败/);
});
