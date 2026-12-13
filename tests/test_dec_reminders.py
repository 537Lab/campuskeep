"""Offline reminder regressions; synthetic SQLite and injected native inventory only."""
import copy
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import reminder_export as export
import reminder_local_candidates as local
import reminder_policy as policy
import reminder_preferences as preferences
from native_reminders import Bridge
from workbench_store import Store


class ReminderRegression(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='/private/tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.now = 1797119970  # 2026-12-12 23:59:30 UTC
        self.addCleanup(patch.stopall)
        now = self.now

        class FrozenDateTime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromtimestamp(now, tz)

        patch('source_runtime.dt.datetime', FrozenDateTime).start()
        patch('native_reminders.time.time', return_value=self.now).start()
        patch('ui_preferences.base_dir', return_value=self.root).start()
        patch('socket.socket', side_effect=AssertionError('network forbidden')).start()
        patch('subprocess.run', side_effect=AssertionError('native process forbidden')).start()
        at = dt.datetime.fromtimestamp(self.now, dt.timezone.utc).isoformat()
        gen = {'id': 'synthetic', 'status': 'success', 'at': at,
               'valid_run_ids': ['synthetic']}
        proof = dict(source_generation_id='synthetic', endpoint='assignments',
                     status='current', confirmed_in_generation=True, trust_status='CURRENT',
                     **{key: at for key in ('checked', 'last_success', 'observation_at', 'item_last_seen')})
        self.key = 'course_42/assignments/1'
        self.index = {'source_generation': dict(gen, verified=True),
                      'source_health': [dict(scope='course_42', endpoint='assignments',
                                             status='ok', checked=at, last_success=at)],
                      'items': [dict(key=self.key, kind='assignments', title='Synthetic assignment',
                                     text='submit required', assessment={'points_possible': 10},
                                     source_confirmation=proof, submission_confirmation=proof,
                                     last_seen=at, submission={'workflow_state': 'unsubmitted'},
                                     course_state='available', enrollments=[{'enrollment_state': 'active'}])]}
        (self.root / 'assistant_shared').mkdir()
        (self.root / 'SOURCE_GENERATION.json').write_text(json.dumps(gen))
        (self.root / 'RUN_RESULT.json').write_text(json.dumps(dict(source_generation_id='synthetic', status='success', at=at)))
        self.write_index()
        self.store = Store(self.root)
        self.store.save_state(self.key, dict(personal_due=self.now + 86400, personal_due_override=True, native_enabled=True, offsets=[0, 60]))
        self.store.save_state('manual/test', dict(title='Synthetic personal task', status='todo',
                                                due_epoch=self.now + 3600, native_enabled=True, offsets=[0, 60]))
        self.bridge = Bridge(self.store, 'unused')
        self.rows = []
        self.writes = []
        self.round_minutes = False
        self.bridge.call = self.native

    def write_index(self):
        (self.root / 'assistant_shared/STUDY_INDEX.json').write_text(json.dumps(self.index))

    def native(self, mode, payload=None, **kwargs):
        if mode == 'apply':
            self.writes.append(copy.deepcopy(payload['tasks']))
            for wanted in payload['tasks']:
                row = next((r for r in self.rows if r['key'] == wanted['key']), None)
                if wanted.get('alarms_only'):
                    row['alarms'] = []
                    continue
                if row is None:
                    row = {'key': wanted['key'], 'id': 'synthetic-' + wanted['key'],
                           'title': wanted['title'], 'notes': wanted['notes']}
                    self.rows.append(row)
                due = wanted['due_epoch']
                if self.round_minutes and due is not None:
                    due = due // 60 * 60
                row.update(completed=wanted['completed'], due_epoch=due, alarms=wanted['alarm_epochs'])
        return dict(status='ready', calendar_id='synthetic-calendar', reminders=copy.deepcopy(self.rows))

    def plan(self):
        return self.bridge.plan(self.native('list'))

    def apply(self, plan=None):
        plan = self.plan() if plan is None else plan
        result = self.bridge.apply(plan['digest'], authorize_write=True)
        self.assertEqual(result['status'], 'ready', result)
        return result

    def update(self, key, **values):
        state = self.store.task_states()[key]
        state.update(values)
        self.store.save_state(key, state)

    def test_submitted_states_cancel_existing_alarms(self):
        self.apply()
        native = next(r for r in self.rows if r['key'] == self.key)
        original = copy.deepcopy(native)
        self.assertTrue(original['alarms'])
        for value in ('submitted', 'graded', 'pending_review', 'excused'):
            with self.subTest(value=value):
                native['alarms'] = original['alarms'][:]
                self.index['items'][0]['submission']['workflow_state'] = value
                self.write_index()
                self.apply()
                self.assertEqual(native, dict(original, alarms=[]))

    def test_done_and_disabled_cancel_existing_source_and_manual_alarms(self):
        self.apply()
        original = copy.deepcopy(self.rows)
        self.assertEqual(len(original), 2)
        self.assertTrue(all(r['alarms'] for r in original))
        for key in (self.key, 'manual/test'):
            for values in ({'status': 'done'}, {'native_enabled': False}):
                with self.subTest(key=key, values=values):
                    self.rows = copy.deepcopy(original)
                    self.update(key, status='todo', native_enabled=True, pending_native=True)
                    self.update(key, **values)
                    self.apply()
                    row = next(r for r in self.rows if r['key'] == key)
                    before = next(r for r in original if r['key'] == key)
                    self.assertEqual(row, dict(before, alarms=[]))
                    self.assertTrue(self.store.task_states()[key]['pending_native'])
                    self.update(key, status='todo', native_enabled=True, pending_native=False)

    def test_valid_waiting_and_archived_states_do_not_block_other_tasks(self):
        self.apply()
        for status in ('waiting', 'archived'):
            with self.subTest(status=status):
                self.update('manual/test', status=status, pending_native=True)
                plan = self.plan()
                self.assertEqual(plan['status'], 'ready')
                self.assertIn(self.key, plan['selected_keys'])
                if status == 'archived':
                    self.assertNotIn('manual/test', plan['selected_keys'])
                    self.apply(plan)
                    self.assertEqual(next(r for r in self.rows if r['key'] == 'manual/test')['alarms'], [])

    def test_expired_target_and_snooze_cancel_without_new_reminders(self):
        self.apply()
        for key in (self.key, 'manual/test'):
            self.update(key, personal_due=self.now - 1, personal_due_override=True,
                        snooze_until=self.now, pending_native=True)
        plan = self.plan()
        self.assertFalse(any(not p.get('alarms_only') for p in plan['payloads']))
        self.assertEqual(len(plan['payloads']), 2)
        self.assertTrue(all(p.get('alarms_only') for p in plan['payloads']))
        self.apply(plan)
        self.assertTrue(all(not r['alarms'] for r in self.rows))
        self.rows = []
        self.assertEqual(self.plan()['payloads'], [])

    def test_expired_target_boundaries_and_future_snooze(self):
        self.index['items'] = []
        self.write_index()
        for delta in (-1, 0, 1):
            with self.subTest(delta=delta):
                self.update('manual/test', due_epoch=self.now + delta, snooze_until=self.now)
                self.assertEqual(len(self.plan()['payloads']), int(delta > 0))
        self.update('manual/test', due_epoch=self.now - 1, snooze_until=self.now + 1)
        self.assertEqual(self.plan()['payloads'][0]['alarm_epochs'], [self.now + 1])

    def test_native_minute_precision_does_not_repeat_updates(self):
        self.round_minutes = True
        self.apply()
        self.assertEqual(self.plan()['payloads'], [])
        self.apply()
        self.assertEqual(len(self.writes), 1)
        self.update('manual/test', personal_due=self.now + 7200, personal_due_override=True, pending_native=True)
        self.assertIn('manual/test', [p['key'] for p in self.plan()['payloads']])

    def test_native_adjacent_minute_edit_is_imported(self):
        self.round_minutes = True
        self.apply()
        native = next(r for r in self.rows if r['key'] == 'manual/test')
        native['due_epoch'] += 60
        plan = self.plan()
        self.assertIn('manual/test', plan['import_keys'])
        result = self.bridge.apply(plan['digest'], authorize_write=True)
        self.assertEqual(result['status'], 'native_observed_replan_required')
        self.assertEqual(self.store.task_states()['manual/test']['personal_due'], native['due_epoch'])
        self.assertEqual(len(self.writes), 1)

    def test_duplicate_native_keys_rejected_without_writes(self):
        self.apply()
        self.rows.append(copy.deepcopy(self.rows[0]))
        before = self.store.task_states()
        plan = self.plan()
        self.assertEqual(plan['status'], 'plan_unavailable')
        self.assertEqual(plan['payloads'], [])
        self.assertEqual(self.bridge.apply(plan['digest'], authorize_write=True)['status'], 'reviewed_plan_required')
        self.assertEqual(self.store.task_states(), before)
        self.assertEqual(len(self.writes), 1)

    def test_duplicate_offsets_snooze_and_cutoff(self):
        row = dict(key='manual/test', kind='manual', status='todo', due_epoch=self.now + 3600,
                   offsets=[60, 0, 0], snooze_until=self.now + 3600)
        self.assertEqual(export.desired(row, {}, None, self.now)['alarm_epochs'], [self.now + 3600])
        row.update(status='done')
        self.assertEqual(export.desired(row, {}, None, self.now)['alarm_epochs'], [])

    def test_offset_dates_and_dst_use_absolute_instants(self):
        pairs = [('2026-12-13T00:30:00+08:00', '2026-12-12T16:30:00Z'),
                 ('2026-03-08T03:30:00-04:00', '2026-03-08T07:30:00Z'),
                 ('2026-11-01T01:30:00-04:00', '2026-11-01T05:30:00Z'),
                 ('2026-11-01T01:30:00-05:00', '2026-11-01T06:30:00Z')]
        for a, b in pairs:
            with self.subTest(date=a):
                self.assertEqual(local.epoch(a), local.epoch(b))
                row = dict(key='manual/test', due_epoch=local.epoch(a), offsets=[60, 0])
                cutoff = local.epoch(b) - 3601
                self.assertEqual(export.desired(row, {}, None, cutoff)['alarm_epochs'],
                                 [local.epoch(b) - 3600, local.epoch(b)])
        self.assertIsNone(local.epoch('2026-12-13T00:30:00'))

    def test_due_crosses_midnight_after_review_blocks_writer(self):
        self.update('manual/test', due_epoch=self.now + 30, offsets=[0])
        plan = self.plan()
        with patch('native_reminders.time.time', return_value=self.now + 31):
            result = self.bridge.apply(plan['digest'], authorize_write=True)
        self.assertEqual(result['status'], 'plan_changed')
        self.assertEqual(self.writes, [])

    def test_policy_exclusions_keep_existing_course_and_type_untouched(self):
        self.apply()
        self.index['items'][0]['submission']['workflow_state'] = 'submitted'
        self.write_index()
        for values in ({'excluded_course_ids': ['42']}, {'types': ['manual']}, {'categories': []}):
            with self.subTest(values=values):
                preferences.save(dict(values=dict(copy.deepcopy(policy.DEFAULTS), **values),
                                      revision=preferences.snapshot()['revision']))
                self.assertNotIn(self.key, [p['key'] for p in self.plan()['payloads']])


if __name__ == '__main__':
    unittest.main()
