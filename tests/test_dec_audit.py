"""Offline audit regressions against public production code and synthetic data.

These exercise the form-to-store contract and atomic updates.
No excluded module is restored or stubbed. Node executes the real app.js with
the existing in-memory DOM/API host; Python exercises real SQLite stores.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[1]
TARGET = 1893578400


class DecemberAudit(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='ck-dec-audit-')
        self.addCleanup(temp.cleanup)
        self.private = Path(temp.name)
        self.root = self.private / 'data'
        home = self.private / 'home'
        home.mkdir()
        config = self.private / 'config.json'
        config.write_text(json.dumps({
            'canvas_url': 'https://canvas.example.invalid',
            'data_root': str(self.root),
            'recordings_root': str(self.private / 'recordings'),
            'timezone': 'UTC', 'cloud_adapter': {'type': 'disabled'},
        }), encoding='utf-8')
        config.chmod(0o600)
        self.enterContext(patch.dict(os.environ, {
            'HOME': str(home), 'CAMPUSKEEP_BASE_DIR': str(self.private),
            'CAMPUSKEEP_CONFIG': str(config), 'PYTHONDONTWRITEBYTECODE': '1',
        }))
        from workbench_store import Store
        self.store = Store(self.root)
        self.wb = SimpleNamespace(root=self.root, store=self.store, lock=threading.RLock())

    def node(self, body, tasks=()):
        script = r'''
const {Host, fixture} = require(process.cwd() + '/tests/starfleet_frontend_harness.cjs');
(async () => {
  const state = structuredClone(fixture);
  state.courses = [{scope:'course_42', course:'SYN1042', course_name:'Synthetic Course'}];
  state.tasks = JSON.parse(process.argv[1]);
  state.desktop_sync.course_scope = [42];
  const actions = [];
  const h = new Host({state, fetch:async (url, options={}, host) => {
    if (options.method === 'POST') {
      actions.push(JSON.parse(options.body));
      return {ok:true, json:async () => ({ok:true, status:'committed', key:'manual/synthetic'})};
    }
    return host.readOnlyFetch(url, options);
  }});
  try {
    await h.settle();
''' + body + r'''
    if (h.errors.length || h.forbidden.length) throw Error('unexpected VM error or external request');
    console.log(JSON.stringify({actions, result}));
  } finally { h.tasks.length = 0; h.clock.timers.clear(); }
})().catch(error => {console.error(error.stack); process.exitCode = 1;});
'''
        env = {key: value for key, value in os.environ.items()
               if key.upper() not in {'NODE_PATH', 'NODE_OPTIONS'}}
        result = subprocess.run(
            ['node', '-e', script, json.dumps(list(tasks))], cwd=REPO, env=env,
            text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout.strip().splitlines()[-1])

    def new_task_request(self):
        result = self.node(r'''
    h.window.CK.openNewTask('course_42'); await h.settle();
    const form = h.$('#new-task-form');
    form.elements.title.value = 'Synthetic reading';
    form.elements.course_scope.value = 'course_42';
    form.elements.personal_due.value = '2030-01-02T10:00';
    form.elements.note.value = 'Synthetic note';
    const expected = Date.parse(form.elements.personal_due.value) / 1000;
    h.submit(form); await h.settle();
    const result = {expected};
''')
        self.assertEqual(len(result['actions']), 1)
        self.assertEqual(result['actions'][0]['action'], 'add_task')
        return result['actions'][0], result['result']['expected']

    def test_new_task_form_preserves_selected_deadline(self):
        self.store.set_setting('desktop_discovery', {'courses': [{'id': 42, 'code': 'SYN1042'}]})
        body, expected = self.new_task_request()
        key = self.store.add_task(body)
        row = next(task for task in self.store.tasks() if task['key'] == key)
        self.assertEqual(row['due_epoch'], expected, 'real form date was silently discarded')

    def test_new_task_form_preserves_selected_course_identity(self):
        index = self.root / 'assistant_shared/STUDY_INDEX.json'
        index.parent.mkdir()
        index.write_text(json.dumps({'items': [], 'courses': [{
            'scope': 'course_42', 'course': 'SYN1042', 'course_name': 'Synthetic Course',
        }]}), encoding='utf-8')
        body, _ = self.new_task_request()
        key = self.store.add_task(body)
        row = next(task for task in self.store.tasks() if task['key'] == key)
        self.assertEqual((row.get('course_scope'), row['course']),
                         ('course_42', 'SYN1042'), 'selected course became an unbound label')

    def test_note_only_save_keeps_existing_manual_goal(self):
        key = self.store.add_task({'title': 'Synthetic goal', 'due_at': TARGET, 'note': 'before'})
        result = self.node(r'''
    h.window.CK.openTask(state.tasks[0].key); await h.settle();
    const form = h.$('#task-edit');
    form.elements.note.value = 'Only the note changed';
    h.submit(form); await h.settle();
    const result = {};
''', self.store.tasks())
        self.assertEqual(len(result['actions']), 1)
        self.store.save_task(result['actions'][0])
        row = next(task for task in self.store.tasks() if task['key'] == key)
        self.assertEqual(row['note'], 'Only the note changed')
        self.assertEqual(row['due_epoch'], TARGET, 'saving a note cleared the old manual goal')

    def test_unknown_or_stale_submission_cannot_be_presented_as_overdue_unsubmitted(self):
        from test_rc52_student_state import NOW, record, source, sub
        from student_state import submission
        from action_priority import project
        raw = source(submission=sub())
        for proof, clock in ((record(), NOW + 21601), (dict(verified=False), NOW)):
            with self.subTest(proof=proof):
                canvas = submission(raw, proof, clock)
                task = {
                    'key': 'course_1/assignments/1', 'kind': 'canvas', 'status': 'todo',
                    'title': 'Synthetic uncertain task', 'source_due_at': '2026-01-01T00:00:00Z',
                    'source_due': 1767225600, 'deadline_authoritative': False,
                    'canvas_status': canvas,
                }
                task.update(project(task, clock))
                self.assertTrue(task['task_view']['needs_verification'])
                result = self.node(r'''
    const result = h.window.CK.classifyTask(state.tasks[0]);
''', [task])['result']
                self.assertFalse(result['isOverdue'],
                                 'unverified source date became a current missed-deadline claim')
                self.assertNotIn('未交', result['pillText'])

    def test_new_manual_goal_triggers_one_desktop_notification(self):
        from notifier import ReminderNotifier
        now = 1803286800
        self.store.add_task({'title': 'Synthetic due goal', 'due_at': now - 1})
        notifier = ReminderNotifier(self.wb)
        with patch('notifier.time.time', return_value=now), \
                patch('notifier.send_os_notification', return_value=True) as send:
            self.assertEqual(notifier.check_once(), 1, 'new manual goal was not checked')
            self.assertEqual(notifier.check_once(), 0)
            self.assertEqual(send.call_count, 1)

    def test_explicit_no_deadline_cannot_resurrect_recorded_date_in_calendar(self):
        from calendar_export import export_ics_bytes
        from test_source_freshness import fixture
        from study_portal import build
        fixture(self.root)
        index = build(self.root)
        self.assertTrue(index['items'])
        # Inject only the authority decision at its I/O boundary; the real Store
        # must retain the canonical base date and the explicit effective null.
        gate = {
            'authoritative': True, 'effective_due_at': None, 'due_at_state': 'PRESENT_NULL',
            'deadline_applicability': 'VERIFIED', 'identity': {'status': 'CURRENT'},
            'enrollment': {'status': 'CURRENT'},
        }
        with patch('workbench_store.deadline_authority_at_read', return_value=gate):
            task = self.store.tasks()[0]
        self.assertIsNone(task['source_due_at'])
        self.assertIsNotNone(task['recorded_source_due_at'])
        raw = export_ics_bytes({'tasks': [task]}, mode='official')
        self.assertNotIn(b'BEGIN:VEVENT', raw, 'explicit null fell back to the old Canvas date')

    def test_bulk_status_preserves_another_connection_committed_note(self):
        from daily_driver import DailyDriver
        from workbench_store import Store
        key = self.store.add_task({'title': 'Synthetic concurrent task', 'note': 'before'})
        other = Store(self.root)
        daily = DailyDriver(self.wb, None, None, None)
        original = self.store.task_states
        calls = 0

        def snapshot():
            nonlocal calls
            calls += 1
            before = original()
            # tasks() reads once, then bulk() takes its pre-transaction baseline.
            if calls == 2:
                other.save_task({'key': key, 'patch': {'note': 'other committed'}})
            return before

        with patch.object(self.store, 'task_states', side_effect=snapshot):
            daily.bulk({'keys': [key], 'status': 'done'})
        state = self.store.task_states()[key]
        self.assertEqual(state['status'], 'done')
        self.assertEqual(state['note'], 'other committed', 'bulk restored a stale full row')

    def test_bulk_export_failure_still_returns_committed_undo_receipt(self):
        from daily_driver import DailyDriver
        key = self.store.add_task({'title': 'Synthetic batch task'})
        daily = DailyDriver(self.wb, None, None, None)
        with patch.object(self.store, 'export_tasks', side_effect=OSError('synthetic export failure')):
            result = daily.bulk({'keys': [key], 'status': 'done'})
        self.assertTrue(result['ok'])
        self.assertEqual(result['warning'], 'task_export_pending')
        self.assertEqual(self.store.task_states()[key]['status'], 'done')
        daily.undo({'id': result['undo_id']})
        self.assertEqual(self.store.task_states()[key]['status'], 'todo')

    def test_lost_reply_explicit_retry_keeps_original_undo(self):
        from daily_driver import DailyDriver
        key = self.store.add_task({'title': 'Synthetic lost reply', 'note': 'before'})
        script = r'''
const cp = require('node:child_process');
const {Host, fixture} = require(process.cwd() + '/tests/starfleet_frontend_harness.cjs');
const code = process.argv[1];
function store(body) {
  const child = cp.spawnSync(process.argv[2], ['-B', '-c', code, process.argv[3]],
    {input:JSON.stringify(body), encoding:'utf8', env:process.env, cwd:process.cwd()});
  if (child.status !== 0) throw Error(child.stdout + child.stderr);
  return JSON.parse(child.stdout);
}
(async () => {
  const state = structuredClone(fixture);
  state.tasks = store({}).tasks;
  const actions = []; let lost = false;
  const h = new Host({state, fetch:async (url, options={}, host) => {
    if (options.method === 'POST') {
      const body = JSON.parse(options.body); actions.push(body);
      const result = store(body);
      if (!lost && body.action === 'task' && result.ok) {
        lost = true; throw Error('synthetic reply lost after SQLite commit');
      }
      return {ok:result.ok === true, json:async () => result};
    }
    host.state.tasks = store({}).tasks;
    return host.readOnlyFetch(url, options);
  }});
  try {
    await h.settle(); h.window.CK.openTask(state.tasks[0].key); await h.settle();
    const form = h.$('#task-edit'); form.elements.note.value = 'after';
    h.submit(form); await h.settle();
    h.submit(form); await h.settle();
    if (h.errors.length || h.forbidden.length) throw Error('unexpected VM error or external request');
    console.log(JSON.stringify({actions}));
  } finally {h.tasks.length=0; h.clock.timers.clear();}
})().catch(error => {console.error(error.stack);process.exitCode=1;});
'''
        python = (
            'import json,sys; from workbench_store import Store; '
            's=Store(sys.argv[1]); body=json.load(sys.stdin)\n'
            'try:\n'
            ' result=s.save_task(body) if body.get("action")=="task" else '
            's.task_save_status(body["operation_id"],body["key"]) '
            'if body.get("action")=="task_save_status" else {"tasks":s.tasks()}\n'
            'except ValueError as error: result={"ok":False,"error":str(error)}\n'
            'print(json.dumps(result))\n'
        )
        env = {name: value for name, value in os.environ.items()
               if name.upper() not in {'NODE_PATH', 'NODE_OPTIONS'}}
        run = subprocess.run(['node', '-e', script, python, sys.executable, str(self.root)],
                             cwd=REPO, env=env, text=True, capture_output=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(self.store.task_states()[key]['note'], 'after')
        undo = self.store.setting('rc5_undo')
        DailyDriver(self.wb, None, None, None).undo({'id': undo['id']})
        self.assertEqual(self.store.task_states()[key]['note'], 'before',
                         'retry replaced original Undo with an already-saved baseline')

    def test_ics_tzid_is_converted_to_local_time(self):
        import time
        from timetable import parse_ics_timetable
        calendar = '\r\n'.join([
            'BEGIN:VCALENDAR', 'BEGIN:VEVENT', 'SUMMARY:Synthetic class',
            'DTSTART;TZID=America/New_York:20261214T090000',
            'DTEND;TZID=America/New_York:20261214T100000',
            'RRULE:FREQ=WEEKLY;BYDAY=MO', 'END:VEVENT', 'END:VCALENDAR',
        ])
        try:
            with patch.dict(os.environ, {'TZ': 'UTC'}):
                time.tzset()
                row = parse_ics_timetable(calendar)[0]
        finally:
            time.tzset()
        self.assertEqual((row['weekday'], row['start_time'], row['end_time']),
                         (1, '14:00', '15:00'), 'TZID was dropped before parsing the event')


if __name__ == '__main__':
    unittest.main()
