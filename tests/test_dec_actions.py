"""Offline interaction regressions against the complete product script."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = r"""
const assert = require('node:assert/strict');
const {Host, Event, Element, fixture, base, scope} = require('./tests/starfleet_frontend_harness.cjs');
Object.defineProperty(Element.prototype, 'type', {get() {return this.getAttribute('type') || '';}});
// The shared parser omits innerHTML for parsed descendants; implement DOM serialization
// so the real search handler's temporary-region copy is exercised faithfully.
const innerHTML = Object.getOwnPropertyDescriptor(Element.prototype, 'innerHTML');
const escape = value => String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;');
const serialize = node => node.nodeType === 3 ? escape(node.textContent)
  : '<' + node.tagName.toLowerCase() + Object.entries(node.attrs).map(([k,v]) => ' ' + k + '="' + escape(v) + '"').join('')
    + '>' + node.childNodes.map(serialize).join('') + '</' + node.tagName.toLowerCase() + '>';
Object.defineProperty(Element.prototype, 'innerHTML', {get() {return this.childNodes.map(serialize).join('');}, set: innerHTML.set});
Element.prototype.insertAdjacentHTML = function(position, html) {
  assert.equal(position, 'beforeend');
  const tmp = this.host.document.createElement('div'); tmp.innerHTML = html;
  for (const child of [...tmp.childNodes]) this.appendChild(child);
};
const response = (value, ok = true) => ({ok, json: async () => structuredClone(value)});
function gate() {
  let release; const waiting = new Promise(resolve => {release = resolve;});
  return {waiting, release};
}
async function makeHost() {
  const state = structuredClone(fixture);
  state.desktop_sync.course_scope = [1];
  state.ai_settings = {enabled: true, provider: 'compatible', model: 'saved-model',
    base_url: 'http://127.0.0.1:11434/v1', enable_summary: true, enable_translate: true};
  state.cloud_sync = {status: 'idle', config: {type: 'folder', folder: '/synthetic/saved'}};
  const posts = [], holds = [];
  const host = new Host({state, fetch: async (url, options = {}) => {
    const u = new URL(url, base), method = options.method || 'GET';
    assert.equal(u.origin, base);
    const body = method === 'POST' ? JSON.parse(options.body) : null;
    const snapshot = structuredClone(state);
    if (body) {assert.equal(u.pathname, '/api/action'); posts.push(body);}
    const i = holds.findIndex(h => h.match(u.pathname, body));
    const hold = i < 0 ? null : holds.splice(i, 1)[0];
    if (hold) {hold.started = true; await hold.waiting;}
    if (!body) {
      assert.ok(['/api/state', '/api/live-status', '/api/ping'].includes(u.pathname));
      return response(u.pathname === '/api/ping' ? {ok: true} : snapshot);
    }
    if (hold?.fail) return response({error: 'synthetic_failure'}, false);
    if (body.action === 'detect_cloud_folders') return response({folders: []});
    if (body.action === 'add_task') state.tasks.push({key: 'manual/' + posts.length, kind: 'manual',
      title: body.title, note: body.note, personal_due: body.due_at, scope: body.course_scope, status: 'todo'});
    else if (body.action === 'ai_settings') Object.assign(state.ai_settings, body);
    else if (body.action === 'cloud_sync_settings') Object.assign(state.cloud_sync.config, body);
    else if (body.action === 'ai_test') {}
    else if (body.action === 'manual_sync') state.desktop_sync.status = 'running';
    else if (body.action === 'sync_files') state.file_sync.status = 'running';
    else if (body.action === 'download_course_files') state.file_download.status = 'running';
    else assert.fail('Unexpected synthetic action: ' + body.action);
    return response({ok: true});
  }});
  host.authority = state; host.posts = posts;
  host.hold = match => {const g = {...gate(), match}; holds.push(g); return g;};
  await host.settle(); return host;
}
function edit(node, value) {node.value = value; node.dispatchEvent(new Event('input', {bubbles: true}));}
async function navigate(host, hash) {host.location.hash = hash; await host.settle();}
async function scenario(name) {
  const h = await makeHost();
  try {
    if (name === 'settings_draft') {
      await navigate(h, '#settings?tab=ai');
      const f = h.$('#ai-settings-form');
      edit(f.elements.model, 'unsaved-model'); edit(f.elements.base_url, 'http://127.0.0.1:1234/v1');
      await h.click('[data-ai-content-mode=summary]');
      await h.window.CK.refresh(); await h.settle();
      assert.equal(h.$('#ai-settings-form').elements.model.value, 'unsaved-model', 'polling must retain typed settings after blur');
      assert.equal(h.$('#ai-settings-form').elements.content_mode.value, 'summary');
      const hold = h.hold((p, b) => b?.action === 'ai_settings'); hold.fail = true;
      h.submit(h.$('#ai-settings-form')); await h.settle();
      assert.ok(hold.started); hold.release(); await h.settle();
      assert.equal(h.$('#ai-settings-form').elements.base_url.value, 'http://127.0.0.1:1234/v1', 'failed save must retain every entered field');
      assert.equal(h.$('#ai-settings-form').elements.model.value, 'unsaved-model');
      const save = h.hold((p, b) => b?.action === 'ai_settings');
      h.submit(h.$('#ai-settings-form')); await h.settle();
      h.submit(h.$('#ai-settings-form')); await h.settle();
      assert.equal(h.posts.filter(b => b.action === 'ai_settings').length, 2);
      edit(h.$('#ai-settings-form').elements.model, 'later-model');
      save.release(); await h.settle();
      assert.equal(h.authority.ai_settings.model, 'unsaved-model');
      assert.equal(h.$('#ai-settings-form').elements.model.value, 'later-model', 'successful earlier save must retain later typing');
      h.submit(h.$('#ai-settings-form')); await h.settle();
      assert.equal(h.authority.ai_settings.model, 'later-model');
      edit(h.$('#ai-settings-form').elements.model, 'switch-auth-draft');
      await h.click('[data-ai-auth-tab=oauth]');
      assert.equal(h.$('#ai-settings-form').elements.enabled.type, 'hidden', 'explicit auth switch must still render');
    } else if (name === 'ai_test') {
      await navigate(h, '#settings?tab=ai');
      const f = h.$('#ai-settings-form'); edit(f.elements.model, 'test-model');
      const test = h.hold((p, b) => b?.action === 'ai_test'); test.fail = true;
      await h.click('#ai-test-btn'); assert.ok(test.started);
      test.release(); await h.settle();
      assert.equal(Boolean(h.$('#ai-test-btn').disabled), false, 'failed test must allow explicit retry');
      assert.equal(h.$('#ai-settings-form').elements.model.value, 'test-model');
      await h.click('#ai-test-btn');
      assert.equal(Boolean(h.$('#ai-test-btn').disabled), false);
      assert.equal(h.authority.ai_settings.model, 'test-model');
    } else if (name === 'cloud_draft') {
      await navigate(h, '#settings?tab=cloud');
      const f = h.$('#cloud-settings-form'); f.elements.type.value = 'folder';
      edit(f.elements.folder, '/synthetic/unsaved');
      await h.window.CK.refresh(); await h.settle();
      assert.equal(h.$('#cloud-settings-form').elements.folder.value, '/synthetic/unsaved');
      const hold = h.hold((p, b) => b?.action === 'cloud_sync_settings'); hold.fail = true;
      h.submit(h.$('#cloud-settings-form')); await h.settle();
      h.submit(h.$('#cloud-settings-form')); await h.settle();
      assert.equal(h.posts.filter(b => b.action === 'cloud_sync_settings').length, 1);
      assert.equal(h.$('#cloud-settings-form').elements.folder.value, '/synthetic/unsaved', 'pending cloud save must preserve input');
      hold.release(); await h.settle();
      assert.equal(h.$('#cloud-settings-form').elements.folder.value, '/synthetic/unsaved', 'failed cloud save must preserve input');
      h.submit(h.$('#cloud-settings-form')); await h.settle();
      assert.equal(h.authority.cloud_sync.config.folder, '/synthetic/unsaved');
    } else if (name === 'new_task_contract') {
      await navigate(h, '#due'); await h.click('[data-new-task]');
      const f = h.$('#new-task-form'); edit(f.elements.title, 'dated course todo');
      f.elements.course_scope.value = scope; f.elements.personal_due.value = '2099-11-30T11:45';
      h.submit(f); await h.settle();
      const body = h.posts.find(b => b.action === 'add_task');
      assert.equal(body.course_scope, scope, 'store.add_task consumes course_scope');
      assert.equal(body.due_at, Math.floor(Date.parse('2099-11-30T11:45') / 1000), 'store.add_task consumes due_at');
    } else if (name === 'new_task_duplicate' || name === 'new_task_modal') {
      await navigate(h, '#due'); await h.click('[data-new-task]');
      const f = h.$('#new-task-form'); edit(f.elements.title, 'synthetic todo');
      const hold = h.hold((p, b) => b?.action === 'add_task');
      h.submit(f); await h.settle(); assert.ok(hold.started);
      if (name === 'new_task_duplicate') {
        h.submit(f); await h.settle();
        assert.equal(h.posts.filter(b => b.action === 'add_task').length, 1, 'double submission must create one task');
        hold.fail = true; hold.release(); await h.settle();
        assert.equal(h.$('#new-task-form'), f);
        assert.equal(f.elements.title.value, 'synthetic todo');
        h.submit(f); await h.settle();
        assert.equal(h.authority.tasks.filter(t => t.title === 'synthetic todo').length, 1, 'explicit retry must work');
      } else {
        await h.click('#modal [data-close-modal]'); await h.click('[data-new-task]');
        const next = h.$('#new-task-form'); edit(next.elements.title, 'next draft');
        hold.release(); await h.settle();
        assert.equal(h.$('#modal').open, true, 'older response must not close a newly opened modal');
        assert.equal(h.$('#new-task-form'), next); assert.equal(next.elements.title.value, 'next draft');
      }
    } else if (name === 'stale_live') {
      const hold = h.hold(p => p === '/api/live-status');
      h.clock.advance(1500); await h.settle(); assert.ok(hold.started);
      h.authority.desktop_sync = {...h.authority.desktop_sync, status: 'success', finished_at: 123};
      await h.window.CK.refresh(); await h.settle();
      assert.equal(h.window.CK.state().desktop_sync.status, 'success');
      hold.release(); await h.settle();
      assert.equal(h.window.CK.state().desktop_sync.status, 'success', 'late live poll must not restore stale running state');
      assert.equal(h.window.CK.state().desktop_sync.finished_at, 123);
    } else if (name === 'stale_state_live') {
      const hold = h.hold(p => p === '/api/state');
      const pending = h.window.CK.refresh(); await h.settle(); assert.ok(hold.started);
      h.authority.desktop_sync.status = 'success'; h.authority.desktop_sync.finished_at = 456;
      h.clock.advance(1500); await h.settle();
      assert.equal(h.window.CK.state().desktop_sync.status, 'success');
      hold.release(); await pending; await h.settle();
      assert.equal(h.window.CK.state().desktop_sync.status, 'success', 'old full snapshot must not undo newer live result');
    } else if (name === 'sync_chain') {
      h.authority.desktop_sync.status = 'success'; h.authority.file_sync.status = 'success';
      h.authority.workspace_preferences.auto_download_files = true;
      await h.window.CK.refresh(); await navigate(h, '#settings?tab=sync');
      const hold = h.hold((p, b) => b?.action === 'manual_sync');
      await h.click('#quick-full-sync-btn'); assert.ok(hold.started);
      await h.click('#quick-full-sync-btn');
      assert.equal(h.posts.filter(b => b.action === 'manual_sync').length, 1);
      await h.window.CK.refresh(); await h.settle();
      assert.equal(h.posts.filter(b => b.action === 'sync_files').length, 0, 'chain must not advance against previous successful run while start is pending');
      hold.release(); await h.settle();
      h.authority.desktop_sync.status = 'success';
      const files = h.hold((p, b) => b?.action === 'sync_files');
      await h.window.CK.refresh(); await h.settle(); assert.ok(files.started);
      await h.window.CK.refresh(); await h.settle();
      assert.equal(h.posts.filter(b => b.action === 'download_course_files').length, 0, 'download must wait for new directory run');
      files.release(); await h.settle();
      h.authority.file_sync.status = 'success';
      await h.window.CK.refresh(); await h.settle();
      assert.equal(h.posts.filter(b => b.action === 'manual_sync').length, 1);
      assert.equal(h.posts.filter(b => b.action === 'sync_files').length, 1);
      assert.equal(h.posts.filter(b => b.action === 'download_course_files').length, 1);
    } else if (name === 'search') {
      await navigate(h, '#due'); const due = h.$('#due-search'); due.focus();
      edit(due, 'no match'); assert.equal(h.document.querySelector('#due-list-region [data-task]'), null);
      edit(due, ''); assert.ok(h.document.querySelector('#due-list-region [data-task]'));
      h.authority.local_files = {entries: [
        {key: 'f1', scope, name: 'lecture.pdf', status: 'AVAILABLE'},
        {key: 'f2', scope, name: 'exam.pdf', status: 'REMOTE_ONLY'}], folders: []};
      await h.window.CK.refresh(); await navigate(h, '#files');
      const search = h.$('#file-search'); search.focus(); edit(search, 'exam');
      h.clock.advance(120); await h.settle();
      assert.equal(h.$('#file-search'), search);
      assert.ok(h.document.querySelector('[data-file=f2]'));
      assert.equal(h.document.querySelector('[data-file=f1]'), null);
      await h.click('#reset-file-browse');
      assert.equal(h.$('#file-search').value, '');
      await h.click('[data-file-course]');
      assert.ok(h.document.querySelector('[data-file=f1]'));
    } else assert.fail(name);
    assert.deepEqual(h.forbidden, []);
    console.log(JSON.stringify({scenario: name, pass: true, posts: h.posts.length, externalRequests: 0}));
  } finally {h.tasks.length = 0; h.clock.timers.clear();}
}
scenario(process.argv[1]).catch(error => {console.error(error.stack); process.exitCode = 1;});
"""


class DecActionsTests(unittest.TestCase):
    def run_scenario(self, name):
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node.js is required for interaction regressions")
        with tempfile.TemporaryDirectory(prefix="dec-actions-home-") as home:
            env = {"HOME": home, "PATH": os.environ.get("PATH", ""), "TMPDIR": home}
            result = subprocess.run([node, "-e", SCRIPT, name], cwd=ROOT, env=env,
                                    text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        print(result.stdout.strip())

    def test_settings_draft(self):
        self.run_scenario("settings_draft")

    def test_ai_test(self):
        self.run_scenario("ai_test")

    def test_cloud_draft(self):
        self.run_scenario("cloud_draft")

    def test_new_task_duplicate(self):
        self.run_scenario("new_task_duplicate")

    def test_new_task_modal(self):
        self.run_scenario("new_task_modal")

    def test_new_task_contract(self):
        self.run_scenario("new_task_contract")

    def test_stale_live(self):
        self.run_scenario("stale_live")

    def test_stale_state_live(self):
        self.run_scenario("stale_state_live")

    def test_sync_chain(self):
        self.run_scenario("sync_chain")

    def test_search(self):
        self.run_scenario("search")
