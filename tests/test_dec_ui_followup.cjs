'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {Host, Event, fixture, scope} = require('./starfleet_frontend_harness.cjs');

function edit(input, value) {
  input.value = value;
  input.dispatchEvent(new Event('input', {bubbles: true}));
}

test('clearing a manual goal removes its date and native plan immediately', async () => {
  const state = structuredClone(fixture);
  state.tasks = [{key: 'manual/demo', kind: 'manual', title: 'Reading', status: 'todo', due_epoch: 4070908800, personal_revision: '0'.repeat(64)}];
  const plans = [];
  const h = new Host({state, fetch: async (url, options, host) => {
    if (options.method !== 'POST') return host.readOnlyFetch(url, options);
    const body = JSON.parse(options.body);
    assert.equal(body.patch.personal_due, null);
    return {ok: true, json: async () => ({ok: true})};
  }});
  h.window.webkit = {messageHandlers: {campuskeepNotifications: {postMessage: msg => plans.push(msg.plans)}}};
  await h.settle();
  assert.equal(plans.at(-1).length, 1);
  h.window.CK.openTask(state.tasks[0].key);
  await h.settle();
  const form = h.$('#task-edit');
  edit(form.elements.personal_due, '');
  h.submit(form);
  await h.settle();
  assert.equal(plans.at(-1).length, 0);
  assert.equal(h.$('#task-edit').elements.personal_due.value, '');
  assert.equal(h.window.CK.classifyTask(h.window.CK.state().tasks[0]).dueMs, null);
});

test('a sync completion arriving during an old full read refreshes task content', async () => {
  const h = new Host();
  await h.settle();
  let release;
  const oldState = structuredClone(h.state);
  h.fetchImpl = async (url, options) => {
    if (url.includes('/api/state')) {
      h.fetchImpl = h.readOnlyFetch.bind(h);
      await new Promise(resolve => { release = resolve; });
      return {ok: true, json: async () => oldState};
    }
    return h.readOnlyFetch(url, options);
  };
  const pending = h.window.CK.refresh();
  await h.settle();
  h.state.tasks[0].title = 'New assignment';
  h.state.desktop_sync = {status: 'success', finished_at: 123};
  h.clock.advance(1500);
  await h.settle();
  assert.equal(h.window.CK.state().desktop_sync.status, 'success');
  release();
  await pending;
  await h.settle();
  assert.equal(h.window.CK.state().tasks[0].title, 'New assignment');
});

for (const outcome of ['success', 'failed', 'interrupted', 'partial', 'auto_upload_off', 'auto_download_off', 'already_started', 'available']) {
  test('a directory run advances each enabled stage once: ' + outcome, async () => {
    const state = structuredClone(fixture);
    const times = ['2026-11-02T09:00:00+00:00', '2026-11-02T09:01:00+00:00', '2026-11-02T09:02:00+00:00'];
    state.desktop_sync = {...state.desktop_sync, status: 'success', course_scope: [1]};
    state.workspace_preferences.auto_download_files = outcome !== 'auto_download_off';
    state.cloud_sync = {status: 'idle', config: {type: 'folder', auto_upload: true}};
    const posts = [];
    const h = new Host({state, fetch: async (url, options, host) => {
      if (options.method !== 'POST') return host.readOnlyFetch(url, options);
      const {action, after_stage, after_sync, consent} = JSON.parse(options.body);
      posts.push([action, after_stage, after_sync, consent]);
      if (action === 'download_course_files' && ['already_started', 'available'].includes(outcome)) {
        return {ok: true, json: async () => ({ok: true, status: outcome})};
      }
      const stage = {manual_sync:'desktop_sync', sync_files:'file_sync', download_course_files:'file_download', cloud_sync_run:'cloud_sync'}[action];
      host.state[stage].status = 'running';
      return {ok: true, json: async () => ({ok: true, status: 'running'})};
    }});
    await h.settle();
    h.location.hash = '#settings?tab=sync';
    await h.settle();
    await h.click('#quick-full-sync-btn');
    Object.assign(h.state.desktop_sync, {status: 'success', finished_at: times[0]});
    await h.window.CK.refresh(); await h.settle();
    Object.assign(h.state.file_sync, {status: 'success', finished_at: times[1]});
    h.state.local_files = {entries: [{key:'f1', scope, name: 'reading.pdf', status: 'REMOTE_ONLY'}]};
    await h.window.CK.refresh(); await h.settle();
    const expected = [['manual_sync', undefined, undefined, true], ['sync_files', 'desktop', times[0], true]];
    if (outcome === 'auto_download_off') {
      expected.push(['cloud_sync_run', 'files', times[1], true]);
    } else {
      expected.push(['download_course_files', 'files', times[1], true]);
      if (outcome === 'auto_upload_off') h.state.cloud_sync.config.auto_upload = false;
      const status = ['failed', 'interrupted', 'partial'].includes(outcome) ? outcome : 'success';
      Object.assign(h.state.file_download, {status, finished_at: times[2]});
      if (['success', 'partial'].includes(outcome)) expected.push(['cloud_sync_run', 'download', times[2], true]);
    }
    await h.window.CK.refresh(); await h.settle();
    assert.deepEqual(posts, expected);
  });
}

test('after a failed snapshot the previous successful sync must not advance the new run', async () => {
  const state = structuredClone(fixture);
  Object.assign(state.desktop_sync, {status: 'success', course_scope: [1], finished_at: '2026-11-02T08:00:00+00:00'});
  const posts = [];
  let failRead = false;
  const h = new Host({state, fetch: async (url, options, host) => {
    if (options.method === 'POST') {
      const body = JSON.parse(options.body);
      posts.push(body.action);
      if (body.action === 'manual_sync') {
        host.state.desktop_sync.status = 'running';
        failRead = true;
      } else host.state.file_sync.status = 'running';
      return {ok: true, json: async () => ({ok: true, status: 'running'})};
    }
    if (failRead && url.includes('/api/state')) {
      failRead = false;
      throw Error('synthetic lost snapshot');
    }
    return host.readOnlyFetch(url, options);
  }});
  await h.settle();
  h.location.hash = '#settings?tab=sync';
  await h.settle();
  await h.click('#quick-full-sync-btn');
  assert.deepEqual(posts, ['manual_sync']);
  Object.assign(h.state.desktop_sync, {status:'success', finished_at:'2026-11-02T09:00:00+00:00'});
  h.clock.advance(1500);
  await h.settle();
  assert.deepEqual(posts, ['manual_sync', 'sync_files']);
});

test('after a conflict and lost retry reply, explicit retry reuses the committed operation', async () => {
  const state = structuredClone(fixture);
  state.tasks[0].personal_revision = '0'.repeat(64);
  const posts = [];
  const h = new Host({state, fetch: async (url, options, host) => {
    if (options.method !== 'POST') return host.readOnlyFetch(url, options);
    const body = JSON.parse(options.body);
    posts.push(body);
    if (posts.length === 1) {
      host.state.tasks[0].personal_revision = '1'.repeat(64);
      return {ok: false, json: async () => ({error: 'task_revision_conflict'})};
    }
    if (posts.length === 2) {
      Object.assign(host.state.tasks[0], body.patch, {personal_revision: '2'.repeat(64)});
      throw Error('lost after commit');
    }
    return {ok: true, json: async () => ({ok: true, personal_revision: '2'.repeat(64)})};
  }});
  await h.settle();
  await h.click('nav a[data-page=due]');
  await h.click('#content [data-due-tab=all]');
  await h.openDraft();
  h.submit(h.form); await h.settle();
  assert.equal(posts[1].expected_revision, '1'.repeat(64));
  await h.window.CK.refresh(); await h.settle();
  h.submit(h.form); await h.settle();
  assert.equal(posts.length, 3);
  assert.deepEqual(posts[2], posts[1]);
});

test('two saves of an unchanged draft share one pending task request', async () => {
  let release;
  const posts = [];
  const h = new Host({fetch: async (url, options, host) => {
    if (options.method !== 'POST') return host.readOnlyFetch(url, options);
    const body = JSON.parse(options.body);
    posts.push(body);
    if (posts.length === 1) await new Promise(resolve => { release = resolve; });
    return {ok: true, json: async () => ({ok: true, personal_revision: '1'.repeat(64)})};
  }});
  await h.settle();
  await h.click('nav a[data-page=due]');
  await h.click('#content [data-due-tab=all]');
  await h.openDraft();
  h.submit(h.form);
  h.submit(h.form);
  await h.settle();
  release();
  await h.settle();
  assert.equal(posts.length, 1);
  assert.equal(posts[0].action, 'task');
  assert.equal(h.window.CK.state().tasks[0].note, posts[0].patch.note);
});

test('rescanning local cloud folders retains an unsaved target directory', async () => {
  const state = structuredClone(fixture);
  state.cloud_sync = {status: 'idle', config: {type: 'folder', folder: '/synthetic/saved'}};
  let scans = 0;
  const h = new Host({state, fetch: async (url, options, host) => {
    if (options.method !== 'POST') return host.readOnlyFetch(url, options);
    assert.equal(JSON.parse(options.body).action, 'detect_cloud_folders');
    scans++;
    return {ok: true, json: async () => ({folders: [{label: 'Fixture', folder: '/synthetic/cloud' + scans}]})};
  }});
  await h.settle();
  h.location.hash = '#settings?tab=cloud';
  await h.settle();
  edit(h.$('#cloud-settings-form').elements.folder, '/synthetic/draft');
  await h.click('#cloud-rescan-btn');
  assert.equal(h.$('#cloud-settings-form').elements.folder.value, '/synthetic/draft');
  assert.equal(h.$('#cloud-rescan-btn').hasAttribute('disabled'), false);
  assert.equal(h.$('#cloud-rescan-btn').textContent, '重新扫描');
  assert.equal(h.$('[data-quick-cloud-folder]').dataset.quickCloudFolder, '/synthetic/cloud2');
});

function assignmentHost(status = 'idle') {
  const state = structuredClone(fixture);
  const pdf = {scope: 'course_1', course: 'SYN101', name: 'Lab.pdf', status: 'AVAILABLE',
    key: 'a'.repeat(64), file_id: '15', version: 'b'.repeat(64)};
  const item = state.tasks[0];
  Object.assign(item, {scope: pdf.scope, key: 'course_1/assignments/5', local_files: {entries: [pdf]}, ai_summary: {status}});
  state.local_files = {entries: [pdf, {...pdf, key: 'c'.repeat(64), file_id: '17', name: 'Rubric.pdf'}]};
  state.ai_settings = {enabled: true, provider: 'compatible', model: 'synthetic-model'};
  const posts = [];
  const h = new Host({state, fetch: async (url, options, host) => {
    if (options.method !== 'POST') return host.readOnlyFetch(url, options);
    const body = JSON.parse(options.body);
    posts.push(body);
    if (body.action === 'ai_preview') {
      const documents = body.pdfs.map(({key}) => ({name: state.local_files.entries.find(f => f.key === key).name,
        start: 1, end: 1, total_pages: 1, pages: [{page: 1, text: 'Use <code> in the report.'}]}));
      return {ok: true, json: async () => ({ai_preview: {id: 'preview-' + posts.length, model: 'synthetic-model',
        base_url: 'https://example.invalid/v1', canvas_body: 'Read attached files.', documents}})};
    }
    return {ok: true, json: async () => ({ok: true})};
  }});
  return {h, item, pdf, posts};
}

test('PDF preview is local until confirmed and the exact selection is sent once', async () => {
  const {h, item, pdf, posts} = assignmentHost();
  await h.settle();
  h.window.CK.openTask(item.key);
  const choices = h.document.querySelectorAll('[data-ai-pdf]');
  assert.equal(choices.length, 2);
  assert.equal(choices[0].checked, true);
  choices[1].checked = true;
  choices[1].dispatchEvent(new Event('change', {bubbles: true}));
  await h.click('[data-run-ai]');
  assert.equal(posts.length, 1);
  assert.equal(posts[0].action, 'ai_preview');
  assert.deepEqual(posts[0].pdfs, [{key: pdf.key}, {key: 'c'.repeat(64)}]);
  assert.match(h.$('#modal').textContent, /Rubric\.pdf/);
  assert.match(h.$('#modal').textContent, /Use <code> in the report\./);
  assert.equal(h.document.querySelector('#modal code'), null);
  await h.click('#modal [data-close-modal]');
  assert.equal(posts.length, 1);
  await h.click('[data-run-ai]');
  await h.click('#ai-confirm-pdfs');
  assert.equal(posts.length, 3);
  assert.equal(posts[2].action, 'ai_summarize');
  assert.equal(posts[2].preview_id, 'preview-2');
  assert.deepEqual(posts[2].pdfs, posts[1].pdfs);
  assert.equal(posts[2].consent, true);
});

test('retry of a failed body-only generation bypasses the failed cache', async () => {
  const {h, item, posts} = assignmentHost('failed');
  await h.settle();
  h.window.CK.openTask(item.key);
  const choice = h.$('[data-ai-pdf]');
  choice.checked = false;
  choice.dispatchEvent(new Event('change', {bubbles: true}));
  await h.click('[data-run-ai]');
  assert.equal(posts.length, 2);
  assert.deepEqual(posts[0].pdfs, []);
  assert.deepEqual(posts[1].pdfs, []);
  assert.equal(posts[1].retry, true);
});

test('copying a simulated result preserves quote, page and simulation warning', async () => {
  const {h, item} = assignmentHost('ready');
  const quote = 'evidence '.repeat(18) + 'ending';
  Object.assign(h.state.tasks[0].ai_summary, {provider: 'mock', result: {
    summary: [{text: '结果', evidence_label: 'Lab.pdf · 第 3 页', quote}], uncertain: ['日期待确认']}});
  let copied;
  h.context.navigator.clipboard = {writeText: async text => { copied = text; }};
  await h.settle();
  h.window.CK.openTask(item.key);
  assert.match(h.$('.ai-panel').textContent, /本机模拟/);
  assert.ok(h.$('.ai-quote').textContent.includes(quote));
  await h.click('.ai-panel [data-copy-text]');
  assert.match(copied, /^Mock 演示 · 本机模拟/);
  assert.ok(copied.includes(quote));
  assert.match(copied, /Lab\.pdf · 第 3 页/);
  assert.match(copied, /日期待确认/);
});
