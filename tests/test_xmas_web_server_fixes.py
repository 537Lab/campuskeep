import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
# This source slice omits the unrelated assignment projection module.
with patch.object(sys, 'path', [str(ROOT / 'src'), *sys.path]), patch.dict(sys.modules, assignment_workflow=Mock()):
    import workbench_server as server


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wb = wb = server.Workbench.__new__(server.Workbench)
        wb.root = Path(tmp.name)
        with patch.object(sys, 'path', [str(ROOT / 'src'), *sys.path]):
            wb.store = server.Store(wb.root)
        wb.lock = threading.RLock()
        wb.process = wb.job = None
        wb.library = Mock(recordings=wb.root)
        wb.library.get.return_value = {}

    def seed(self, statuses):
        with self.wb.store.db() as db:
            db.executemany("insert into jobs values(?, 'transcribe', ?, ?, ?, ?, '{}')",
                           [(str(i), str(i), s, i, i) for i, s in enumerate(statuses)])

    @patch.object(server, 'lid_state', return_value='open')
    @patch.object(server.subprocess, 'Popen')
    def test_fifo_and_completion_beyond_display_limit(self, popen, lid):
        wb = self.wb
        self.seed(['deferred', 'deferred'] + ['queued'] * 35)
        wb.job_state('0', 'deferred')  # still cooling down
        self.assertEqual(len(wb.jobs()), 30)
        popen.return_value.pid = 42
        popen.return_value.returncode = 0
        popen.return_value.poll.return_value = 0
        for i in range(1, 37):
            wb.step()
            self.assertEqual(wb.job['id'], str(i))
        wb.step()
        self.assertIsNone(wb.process)
        self.assertIsNone(wb.job)
        with wb.store.db() as db:
            self.assertEqual(db.execute("select count(*) from jobs where status='done'").fetchone()[0], 36)

    @patch.object(server, 'lid_state', return_value='open')
    def test_pause_and_reap_hidden_running_job(self, lid):
        wb = self.wb
        self.seed(['running'] + ['done'] * 31)
        wb.job = dict(id='0', kind='transcribe', target='0')
        wb.process = Mock(returncode=0)
        wb.process.poll.return_value = 0
        wb.action({'action': 'pause', 'key': '0'})
        wb.step()
        self.assertIsNone(wb.process)
        with wb.store.db() as db:
            self.assertEqual(db.execute("select status from jobs where id='0'").fetchone()[0], 'paused')

    def test_restart_recovers_all_running(self):
        wb = self.wb
        self.seed(['running'] * 34 + ['queued', 'done'])
        wb.closed = True
        wb.briefs = Mock()
        wb.tick()
        with wb.store.db() as db:
            rows = db.execute('select status, result from jobs order by created').fetchall()
        self.assertEqual([s for s, _ in rows], ['deferred'] * 34 + ['queued', 'done'])
        self.assertTrue(all(json.loads(r)['reason'] == 'server_restarted' for _, r in rows[:34]))


class WebTests(unittest.TestCase):
    def run_js(self, filename, checks):
        source = (ROOT / 'src/web' / filename).read_text()
        if filename == 'app.js':
            # Replace only startup in memory, keeping real settings HTML and click handling.
            source = source.replace('  refresh();\n})();', """
              S = { local_files: { entries: [] } };
              settingsTab = 'updates';
              window.matchFiles = matchRelatedCourseFiles;
              api = body => window.request(body);
              renderAll = () => { window.html = renderSettingsPage().html; };
              window.render = renderAll;
              toast = msg => messages.push(msg);
            })();""")
        script = """
            import assert from 'node:assert/strict';
            const events = {}, timers = [], messages = [];
            const localStorage = {getItem: () => null};
            const location = { hash: '' }, window = { addEventListener() {} };
            const document = {
              documentElement: { dataset: {} }, querySelector() {},
              addEventListener(name, cb) { events[name] = cb; },
            };
            const setInterval = () => {}, setTimeout = cb => timers.push(cb);
        """ + source + checks
        subprocess.run(['node', '--input-type=module'], input=script, text=True, check=True)

    def test_archive_failure_stops_until_manual_success(self):
        self.run_js('app.js', r"""
            let calls = 0;
            window.request = async () => { calls++; throw Error('<offline>'); };
            const refresh = () => events.click({target: {closest: s => s === '#archive-refresh-preview'}});
            window.render();
            await timers.shift()();
            window.render();
            assert.equal(timers.length, 0);
            assert.equal(calls, 1);
            assert.match(window.html, /档案预览失败.*&lt;offline&gt;/);
            assert.match(window.html, /id="archive-refresh-preview"/);
            await refresh();
            assert.equal(calls, 2);
            assert.deepEqual(messages, []);
            window.request = async () => ({courses: [], summary: {courses_count: 7}});
            await refresh();
            assert.doesNotMatch(window.html, /档案预览失败/);
            assert.match(window.html, /课程<\/span><strong>7</);
            assert.deepEqual(messages, ['统计已刷新']);
            assert.equal(timers.length, 0);
        """)

    def test_attachment_index_reuse_and_replacement(self):
        self.run_js('app.js', """
            const files = window.CK.state().local_files;
            let reads = 0;
            const file = {key: 'a', scope: 'course_1', name: 'Lab 1.pdf'};
            files.entries = [file, {...file, key: 'b', get scope() { reads++; return 'course_2'; }},
                             {...file, key: 'blocked', status: 'UNSAFE_PATH'}];
            const keys = (scope, attached = []) => window.matchFiles(
              {scope, title: 'Lab 1'}, new Set(attached)).files.map(f => f.key);
            assert.deepEqual(keys('course_1'), ['a']);
            assert.deepEqual(keys('course_1', ['a']), []);
            assert.deepEqual(keys('course_2'), ['b']);
            assert.equal(reads, 1);
            files.entries = [{...file, key: 'new'}];
            assert.deepEqual(keys('course_1'), ['new']);
            assert.deepEqual(keys('course_2'), []);
        """)

    def test_macos_new_task_script(self):
        swift = (ROOT / 'macos/DesktopHost.swift').read_text()
        script = swift.split('func addPersonalTask(', 1)[1].split('web.evaluateJavaScript("', 1)[1].split('")', 1)[0]
        self.run_js('app.js', """
            const modal = {showModal() { this.open = true; }};
            document.querySelector = s => s === '#modal' ? modal : null;
        """ + script + """;
            assert.equal(modal.open, true);
            assert.match(modal.innerHTML, /id="new-task-form"/);
        """)

    def test_palette_classification_and_keyboard(self):
        self.run_js('command-palette.js', r"""
            let classified = 0, renders = 0, searches = 0;
            const tasks = ['Alpha', 'Beta'].map(title => ({title, key: title}));
            window.CK = {
              isWindowsPlatform: () => false,
              state() { searches++; return {tasks}; },
              classifyTask() { classified++; return {bucket: 'upcoming', pillText: '待交'}; },
            };
            const attrs = {setAttribute(k, v) { this[k] = v; }, removeAttribute(k) { delete this[k]; }};
            const input = {...attrs, focus() {}, addEventListener(k, cb) { this[k] = cb; }};
            const nodes = {'#cmdk-input': input, '#cmdk-list': {set innerHTML(html) {
              renders++;
              for (const [, id, selected] of html.matchAll(/id="(cmdk-option-\d+)"[^>]*aria-selected="(true|false)"/g)) {
                nodes['#' + id] = {...attrs, id, 'aria-selected': selected, scrollIntoView() {},
                  classList: new Set(selected === 'true' ? ['active'] : [])};
                nodes['#' + id].classList.remove = Set.prototype.delete;
              }
            }}};
            const dialog = {showModal() { this.open = true; }, querySelector: s => nodes[s]};
            document.getElementById = () => dialog;
            window.CKCommandPalette.open();
            assert.equal(classified, 2);
            input.value = '待交';
            input.input();
            assert.equal(classified, 4);
            for (const [key, idx] of [['ArrowUp', 1], ['ArrowDown', 0], ['ArrowDown', 1]]) {
              events.keydown({key, target: input, preventDefault() {}});
              assert.equal(input['aria-activedescendant'], 'cmdk-option-' + idx);
              for (const i of [0, 1]) {
                const node = nodes['#cmdk-option-' + i];
                assert.equal(node.classList.has('active'), i === idx);
                assert.equal(node['aria-selected'], String(i === idx));
              }
            }
            assert.deepEqual([searches, renders, classified], [2, 2, 4]);
        """)


if __name__ == '__main__':
    unittest.main()
