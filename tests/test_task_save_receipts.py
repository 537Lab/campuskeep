"""Offline personal-save receipts, real SQLite transactions and conflict fences."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from daily_driver import DailyDriver
from workbench_server import Workbench
from workbench_store import Store


class TaskSaveReceipts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='campuskeep-save-receipts-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root)
        self.key = self.store.add_task({'title': 'Synthetic reading plan', 'note': 'before'})
        self.driver = self.driver_for(self.store)

    def driver_for(self, store):
        wb = type('WB', (), {'root': self.root, 'store': store, 'lock': threading.RLock()})()
        idle = type('Idle', (), {'state': lambda self: {'status': 'idle'}})()
        return DailyDriver(wb, idle, idle, idle)

    def request(self, note='after', **extra):
        # Compute the requested baseline independently so the old implementation
        # reaches the lost-reply/Undo defects rather than failing at a new field.
        raw = json.dumps(self.store.task_states().get(self.key), ensure_ascii=False,
                         sort_keys=True, separators=(',', ':'), allow_nan=False)
        revision = hashlib.sha256(raw.encode('utf-8')).hexdigest()
        return dict(action='task', key=self.key, patch={'note': note},
                    operation_id=uuid.uuid4().hex, expected_revision=revision, **extra)

    def events(self):
        with self.store.db() as db:
            return db.execute('select count(*) from events').fetchone()[0]

    def status(self, body, store=None):
        store = store or self.store
        return store.task_save_status(body['operation_id'], body['key'])

    def test_projection_hashes_full_local_state_and_distinguishes_absence(self):
        state = self.store.task_states()[self.key]
        row = self.store.tasks()[0]
        self.assertEqual(row['personal_revision'], self.store.personal_revision(state))
        self.assertNotEqual(self.store.personal_revision(None), self.store.personal_revision({}))
        changed = dict(state, native_error='synthetic local observation')
        self.assertNotEqual(row['personal_revision'], self.store.personal_revision(changed))
        self.assertEqual(self.store.personal_revision(dict(reversed(list(state.items())))), row['personal_revision'])

    def test_canvas_without_personal_row_uses_absent_baseline_and_undo_deletes_only_new_row(self):
        index = self.root / 'assistant_shared/STUDY_INDEX.json'
        index.parent.mkdir(exist_ok=True)
        index.write_text(json.dumps({'items': [{'key': 'course_1/assignments/1',
            'kind': 'assignments', 'title': 'Synthetic assignment', 'course': 'SYN1001',
            'source': 'https://canvas.invalid/courses/1/assignments/1'}]}))
        task = next(t for t in self.store.tasks() if t['kind'] == 'canvas')
        self.assertEqual(task['personal_revision'], self.store.personal_revision(None))
        result = self.driver.edit({'key': task['key'], 'patch': {'note': 'new personal plan'},
                                  'operation_id': uuid.uuid4().hex,
                                  'expected_revision': task['personal_revision']})
        self.driver.undo({'id': result['undo_id']})
        self.assertNotIn(task['key'], self.store.task_states())
        self.assertIn(self.key, self.store.task_states())

    def test_lost_reply_replay_preserves_original_undo_and_has_no_second_write(self):
        body = self.request()
        before = self.store.task_states()[self.key]
        result = self.driver.edit(body)  # Deliberately discard this first transport reply.
        events = self.events()
        undo = self.store.setting('rc5_undo')
        with patch.object(self.store, 'export_tasks') as export:
            replay = self.driver.edit(body)
        self.assertEqual(replay, result)
        export.assert_not_called()
        self.assertEqual(self.events(), events)
        self.assertEqual(self.store.setting('rc5_undo'), undo)
        self.assertEqual(self.status(body), result)
        self.driver.undo({'id': result['undo_id']})
        self.assertEqual(self.store.task_states()[self.key], before)

    def test_same_id_other_patch_key_or_expected_revision_is_conflict(self):
        body = self.request()
        self.driver.edit(body)
        other = self.store.add_task({'title': 'Other synthetic course'})
        for values in ({'patch': {'note': 'different'}}, {'key': other},
                       {'expected_revision': '0' * 64}):
            with self.subTest(values=values), self.assertRaisesRegex(ValueError, 'task_operation_conflict'):
                self.driver.edit(dict(body, **values))

    def test_stale_revision_does_not_overwrite_or_replace_receipt(self):
        first, stale = self.request('first'), self.request('stale')
        saved = self.driver.edit(first)
        events = self.events()
        with self.assertRaisesRegex(ValueError, 'task_revision_conflict'):
            self.driver.edit(stale)
        self.assertEqual(self.store.task_states()[self.key]['note'], 'first')
        self.assertEqual(self.store.setting('rc5_undo')['id'], saved['undo_id'])
        self.assertEqual(self.events(), events)
        self.assertEqual(self.status(stale)['status'], 'unknown')

    def test_receipt_survives_real_process_reopen_without_exposing_note(self):
        body = self.request('Synthetic private note must stay out of receipt')
        expected = self.driver.edit(body)
        script = ('import json,sys;sys.path.insert(0,sys.argv[1]);from workbench_store import Store;'
                  'print(json.dumps(Store(sys.argv[2]).task_save_status(sys.argv[3],sys.argv[4])))')
        output = subprocess.check_output([sys.executable, '-B', '-c', script,
                                         str(Path(__file__).resolve().parents[1] / 'src'),
                                         str(self.root), body['operation_id'], self.key], text=True)
        self.assertEqual(json.loads(output), expected)
        self.assertNotIn('private note', output)
        with self.store.db() as db:
            receipt = db.execute('select body from settings where key=?',
                                 ('rc5_task_save:' + body['operation_id'],)).fetchone()[0]
        self.assertNotIn('private note', receipt)
        self.assertNotIn('before', receipt)
        self.assertNotIn('after', receipt)

    def test_status_queries_do_not_mutate_any_database_row_or_derived_export(self):
        body = self.request()
        self.driver.edit(body)
        def snapshot():
            with self.store.db() as db:
                return list(db.iterdump())
        before = snapshot()
        export = (self.root / 'assistant_shared/USER_TASKS.md').read_bytes()
        self.status(body)
        self.store.task_save_status(uuid.uuid4().hex, self.key)
        self.store.task_save_status(body['operation_id'], 'manual/different-course')
        self.assertEqual(snapshot(), before)
        self.assertEqual((self.root / 'assistant_shared/USER_TASKS.md').read_bytes(), export)

    def test_receipt_failure_rolls_back_task_event_undo_and_native_dirty(self):
        body = self.request()
        before, events = self.store.task_states(), self.events()
        with self.store.db() as db:
            db.execute("CREATE TRIGGER fail_save_receipt BEFORE INSERT ON settings "
                       "WHEN NEW.key LIKE 'rc5_task_save:%' BEGIN SELECT RAISE(ABORT,'synthetic receipt failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.driver.edit(body)
        self.assertEqual(self.store.task_states(), before)
        self.assertEqual(self.events(), events)
        self.assertIsNone(self.store.setting('rc5_undo'))
        self.assertIsNone(self.store.setting('native_dirty'))
        self.assertEqual(self.status(body)['status'], 'unknown')

    def test_export_failure_reports_committed_warning_and_keeps_receipt(self):
        body = self.request()
        with patch.object(self.store, 'export_tasks', side_effect=OSError('synthetic export failure')):
            result = self.driver.edit(body)
        self.assertTrue(result['ok'])
        self.assertEqual(result['status'], 'committed')
        self.assertEqual(result['warning'], 'task_export_pending')
        self.assertEqual(self.store.task_states()[self.key]['note'], 'after')
        self.assertEqual(self.status(body), {k: v for k, v in result.items() if k != 'warning'})

    def test_two_independent_connections_same_operation_commit_exactly_once(self):
        body, barrier = self.request(), threading.Barrier(2)
        drivers = [self.driver_for(Store(self.root)) for _ in range(2)]
        initial = self.events()
        def submit(driver):
            barrier.wait(timeout=5)
            return driver.edit(body)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, drivers))
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.events(), initial + 1)

    def test_two_independent_writers_with_same_revision_have_one_winner(self):
        bodies, barrier = [self.request('first writer'), self.request('second writer')], threading.Barrier(2)
        drivers = [self.driver_for(Store(self.root)) for _ in range(2)]
        initial = self.events()
        def submit(pair):
            driver, body = pair
            barrier.wait(timeout=5)
            try:
                return driver.edit(body)['status']
            except ValueError as error:
                return str(error)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, zip(drivers, bodies)))
        self.assertCountEqual(results, ['committed', 'task_revision_conflict'])
        self.assertEqual(self.events(), initial + 1)

    def test_unknown_while_original_transaction_is_pending_can_become_committed(self):
        body, entered, release = self.request(), threading.Event(), threading.Event()
        original = self.store.edited_task_state
        def delayed(*args):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('synthetic test release timed out')
            return original(*args)
        observer = Store(self.root)
        with patch.object(self.store, 'edited_task_state', side_effect=delayed):
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(self.driver.edit, body)
                try:
                    self.assertTrue(entered.wait(5))
                    self.assertEqual(self.status(body, observer)['status'], 'unknown')
                finally:
                    release.set()
                result = future.result(timeout=5)
        self.assertEqual(self.status(body, observer), result)

    def test_legacy_save_is_atomic_and_still_undoable(self):
        before = self.store.task_states()[self.key]
        result = self.driver.edit({'key': self.key, 'patch': {'note': 'legacy'}})
        self.assertEqual(result['status'], 'committed')
        self.driver.undo({'id': result['undo_id']})
        self.assertEqual(self.store.task_states()[self.key], before)

    def test_invalid_inputs_do_not_write_and_status_is_exact_key_bound(self):
        body = self.request()
        initial = self.events()
        for values in ({'operation_id': 'not-a-uuid'}, {'expected_revision': None},
                       {'patch': {'note': 3}}, {'patch': {'personal_due': float('nan')}}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.driver.edit(dict(body, **values))
        self.assertEqual(self.events(), initial)
        self.assertEqual(self.status(body)['status'], 'unknown')
        result = self.driver.edit(body)
        self.assertEqual(self.store.task_save_status(body['operation_id'], 'manual/other')['status'], 'unknown')
        self.assertEqual(set(result), {'ok', 'status', 'operation_id', 'key', 'undo_id', 'personal_revision'})

    def test_replay_after_another_task_save_does_not_revive_old_undo(self):
        body = self.request()
        first = self.driver.edit(body)
        other = self.store.add_task({'title': 'Other course plan'})
        second = self.driver.edit({'key': other, 'patch': {'note': 'newer task'}})
        events = self.events()
        self.assertEqual(self.driver.edit(body), first)
        self.assertEqual(self.events(), events)
        self.assertEqual(self.store.setting('rc5_undo')['id'], second['undo_id'])
        with self.assertRaisesRegex(ValueError, 'undo_expired'):
            self.driver.undo({'id': first['undo_id']})

    def test_undo_rejects_later_native_or_personal_change(self):
        result = self.driver.edit(self.request())
        self.store.edit_task(self.key, {'note': 'newer local edit'})
        with self.assertRaisesRegex(ValueError, 'undo_conflict'):
            self.driver.undo({'id': result['undo_id']})
        self.assertEqual(self.store.task_states()[self.key]['note'], 'newer local edit')

    def test_workbench_base_action_supports_save_and_read_only_status(self):
        wb = type('WB', (), {'store': self.store, 'lock': threading.RLock()})()
        body = self.request()
        result = Workbench.action(wb, body)
        events = self.events()
        status = Workbench.action(wb, {'action': 'task_save_status',
                                     'operation_id': body['operation_id'], 'key': self.key})
        self.assertEqual(status, result)
        self.assertEqual(self.events(), events)


if __name__ == '__main__':
    unittest.main()
