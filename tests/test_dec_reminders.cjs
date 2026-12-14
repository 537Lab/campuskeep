'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {Host, fixture, Event} = require('./starfleet_frontend_harness.cjs');

const now = Math.floor(Date.now() / 1000);
function reminder(key, delta) {
  return {key, kind: 'manual', title: key, status: 'todo', due_epoch: now + delta};
}
function event(t, age) {
  return {key: t.key, id: t.key + ':' + t.due_epoch, at: now - age, body: '到时 ' + t.title};
}
async function app(tasks, recent = [], enabled = true) {
  const h = new Host({state: {...fixture, tasks, notifications: {enabled, recent}}});
  const sent = [];
  h.window.webkit = {messageHandlers: {campuskeepNotifications: {postMessage: msg => sent.push(structuredClone(msg))}}};
  await h.settle();
  return {h, sent, plans: () => sent.filter(m => m.action === 'plans').at(-1).plans};
}

test('stale events never play on startup, including the second and later entries', async () => {
  const rows = [reminder('manual/a', -500), reminder('manual/b', -600)];
  const {h, sent} = await app(rows, rows.map(t => event(t, 400)));
  assert.ok(!h.$('#toast').textContent.includes('到时'));
  assert.ok(!sent.some(m => m.action === 'send_now'));
});

test('upcoming plans are ordered before truncation and dismissals remove their own alarm', async () => {
  const rows = Array.from({length: 125}, (_, i) => reminder('manual/' + i, 8000 - i * 20));
  const {h, plans} = await app(rows);
  assert.equal(plans().length, 120);
  assert.equal(plans()[0].at, rows.at(-1).due_epoch);
  h.state.tasks.at(-1).status = 'done';
  await h.window.CK.refresh();
  assert.ok(!plans().some(p => p.at === rows.at(-1).due_epoch));
});

test('selecting a reminder opens its own task once and preserves dirty navigation guards', async () => {
  const rows = [reminder('manual/A', 150), reminder('manual/目标 + B', 200)];
  const {h, plans} = await app(rows);
  assert.equal(plans()[1].route, 'tasks?key=' + encodeURIComponent(rows[1].key));
  h.location.hash = '#' + plans()[1].route;
  await h.settle();
  assert.equal(h.$('#task-edit').dataset.key, rows[1].key);
  await h.click('#drawer-layer [data-close-drawer]');
  h.location.hash = '#' + plans()[1].route;
  await h.settle();
  assert.equal(h.$('#task-edit').dataset.key, rows[1].key);
  await h.click('#drawer-layer [data-close-drawer]');
  await h.window.CK.refresh();
  assert.equal(h.document.querySelector('#task-edit'), null);
  h.window.CK.openTask(rows[1].key);
  const note = h.$('#personal-note-input');
  note.value = '不能丢失';
  note.dispatchEvent(new Event('input', {bubbles: true}));
  h.location.hash = '#' + plans()[1].route;
  await h.settle();
  assert.equal(h.$('#modal').open, false);
  assert.equal(h.$('#personal-note-input'), note);
  h.location.hash = '#' + plans()[0].route;
  await h.settle();
  assert.equal(h.$('#personal-note-input').value, '不能丢失');
  assert.ok(h.$('#discard-draft-confirm'));
});

test('native opt-in is read from the host and tests wait for acknowledgement', async () => {
  const {h, sent} = await app([]);
  h.location.hash = '#settings?tab=sync';
  await h.settle();
  assert.ok(sent.some(m => m.action === 'status'));
  h.window.campuskeepSystemNotificationStatus('not_requested', false);
  assert.equal(h.$('#pref-notify-on').hasAttribute('checked'), false);
  await h.click('#test-notify-btn');
  assert.equal(sent.at(-1).action, 'test');
  assert.ok(!h.$('#toast').textContent.includes('已发送'));
  h.window.campuskeepNotificationStatus('not_requested');
  assert.match(h.$('#toast').textContent, /开启/);
  h.window.campuskeepSystemNotificationStatus('authorized', true);
  assert.equal(h.$('#pref-notify-on').hasAttribute('checked'), true);
  await h.click('#test-notify-btn');
  h.window.campuskeepNotificationStatus('test_accepted');
  assert.match(h.$('#toast').textContent, /3 秒/);
  h.window.campuskeepSystemNotificationStatus('denied', true);
  assert.match(h.$('#content').textContent, /系统设置/);
});

test('turning notifications back on cannot disable a fast native authorization callback', async () => {
  const {h, sent} = await app([reminder('manual/lab', 300)], [], false);
  h.location.hash = '#settings?tab=sync';
  await h.settle();
  sent.length = 0;
  h.window.webkit.messageHandlers.campuskeepNotifications.postMessage = msg => {
    sent.push(msg);
    if (msg.action === 'enable') h.window.campuskeepSyncNativeReminders();
  };
  h.fetchImpl = async (url, opts) => {
    if (opts.method !== 'POST') return h.readOnlyFetch(url, opts);
    h.state.notifications.enabled = true;
    return {ok: true, json: async () => ({ok: true, enabled: true})};
  };
  const toggle = h.$('#pref-notify-on');
  toggle.checked = true;
  toggle.dispatchEvent(new Event('change', {bubbles: true}));
  await h.settle();
  assert.equal(sent[0].action, 'enable');
  assert.equal(sent[1].action, 'plans');
  assert.ok(!sent.some(msg => msg.action === 'disable'));
});

