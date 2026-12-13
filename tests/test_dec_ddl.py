"""Offline deadline regressions with synthetic SQLite and immutable snapshots."""
import copy
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import assignment_provenance as provenance
from assignment_intelligence import deadline_checks
from deadline_authority import native_date_permitted
from desktop_sync import endpoint
from student_state import iso, observations, project_tasks
from sync import Store


NOW = dt.datetime(2026, 12, 13, 9, tzinfo=dt.timezone.utc).timestamp()
DAY = 86400
ORIGIN = 'https://canvas.example.invalid'


class DeadlineRegressions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='dec-ddl-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'data'
        self.root.mkdir()
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)
        self.store.db.execute('CREATE TABLE rc2_source_evidence(run TEXT,scope TEXT,body TEXT,PRIMARY KEY(run,scope))')

    def raw(self, **changes):
        raw = dict(id=1, name='Synthetic assignment', due_at=iso(NOW + DAY),
                   unlock_at=None, lock_at=None, locked_for_user=False,
                   submission_types=['online_upload'],
                   submission=dict(assignment_id=1, user_id=7, workflow_state='unsubmitted',
                                   submitted_at=None, missing=False))
        raw.update(changes)
        return raw

    def ingest(self, course, raw, clock=NOW, contract=True):
        run = iso(clock)
        scope = 'course_' + str(course)
        self.store.ingest(scope, 'assignments', [raw], run, observed_at=run)
        def receipt(path, at):
            return dict(url=ORIGIN + path, status=200, observed_at=iso(at), sha256='a' * 64)
        evidence = dict(authenticated_profile_id=7, confirmed_courses=[course], requests=[
            receipt('/api/v1/users/self/profile', clock - 1),
            receipt(endpoint(course, 'assignments'), clock),
            receipt('/api/v1/users/self/profile', clock + 1)])
        if contract:
            evidence['assignment_contract'] = dict(version='rc52', principal_id=7,
                principal_stable=True, submission_included=True, override_assignment_dates=True)
        self.store.db.execute('INSERT OR REPLACE INTO rc2_source_evidence VALUES(?,?,?)',
                              (run, scope, json.dumps(evidence)))
        self.store.db.commit()
        return scope + '/assignments/' + str(raw['id'])

    def task(self, key, **changes):
        task = dict(key=key, kind='canvas', title='Synthetic assignment')
        task.update(changes)
        return task

    def project(self, tasks, states=None, clock=NOW):
        return project_tasks(self.root, tasks, states or {}, ORIGIN, clock)

    def test_missing_snapshot_is_local_and_keeps_other_course_current(self):
        first = self.ingest(1, self.raw())
        second = self.ingest(2, self.raw())
        snapshot = next((self.root / 'raw/course_1/assignments').glob('*.json'))
        snapshot.unlink()  # This test created the file.
        records = observations(self.root, ORIGIN)
        self.assertEqual(set(records), {first, second})
        self.assertFalse(records[first]['verified'])
        self.assertEqual(records[first]['raw']['due_at'], iso(NOW + DAY))
        self.assertTrue(records[second]['verified'])
        rows = {t['key']: t for t in self.project([self.task(first), self.task(second)])}
        self.assertEqual(rows[first]['canvas_status']['state'], 'unknown')
        self.assertFalse(rows[first]['deadline_authoritative'])
        self.assertTrue(rows[second]['deadline_actionable'])

    def test_unreadable_object_is_local_to_one_assignment(self):
        first = self.ingest(1, self.raw())
        second = self.ingest(2, self.raw())
        self.store.db.execute(
            "UPDATE objects SET body='{' WHERE scope='course_1' AND kind='assignments'")
        self.store.db.commit()
        records = observations(self.root, ORIGIN)
        self.assertEqual(set(records), {first, second})
        self.assertFalse(records[first]['verified'])
        self.assertTrue(records[second]['verified'])

    def test_unreadable_receipt_is_local_to_one_course(self):
        first = self.ingest(1, self.raw())
        second = self.ingest(2, self.raw())
        self.store.db.execute(
            "UPDATE rc2_source_evidence SET body='{' WHERE scope='course_1'")
        self.store.db.commit()
        records = observations(self.root, ORIGIN)
        self.assertEqual(set(records), {first, second})
        self.assertFalse(records[first]['verified'])
        self.assertTrue(records[second]['verified'])

    def test_source_without_desktop_receipts_retains_every_assignment(self):
        first = self.ingest(1, self.raw())
        second = self.ingest(2, self.raw())
        self.store.db.execute('DROP TABLE rc2_source_evidence')
        self.store.db.commit()
        records = observations(self.root, ORIGIN)
        self.assertEqual(set(records), {first, second})
        for record in records.values():
            self.assertFalse(record['verified'])
            self.assertEqual(record['raw']['due_at'], iso(NOW + DAY))

    def test_disappeared_source_cannot_permit_native_official_date(self):
        key = self.ingest(1, self.raw())
        (self.root.parent / 'config.json').write_text('{"rc52":true}')
        row = self.project([self.task(key)])[0]
        with patch('settings.canvas_url', return_value=ORIGIN), patch('time.time', return_value=NOW):
            self.assertTrue(native_date_permitted(row, self.root))
            for state in ('missing', 'deleted'):
                with self.subTest(state=state):
                    self.store.db.execute('UPDATE objects SET state=?', (state,))
                    self.store.db.commit()
                    self.assertFalse(native_date_permitted(row, self.root))

    def test_graded_missing_without_receipt_stays_pending_then_needs_verification(self):
        raw = self.raw()
        raw['submission'].update(workflow_state='graded', missing=True, score=0)
        key = self.ingest(1, raw)
        row = self.project([self.task(key)])[0]
        self.assertEqual(row['canvas_status']['state'], 'graded')
        self.assertFalse(row['canvas_status']['received'])
        self.assertFalse(row['canvas_status']['resolved'])
        self.assertTrue(row['task_view']['source_obligation'])
        self.assertEqual(row['task_view']['primary'], 'pending')
        self.assertEqual(row['inbox_group'], 'needs')
        stale = self.project([self.task(key)], clock=NOW + 21601)[0]
        self.assertEqual(stale['task_view']['primary'], 'verify')
        self.assertEqual(stale['inbox_group'], 'needs')
        self.assertFalse(stale['task_view']['source_obligation'])

    def test_positive_receipt_and_waiver_still_resolve_submission(self):
        for changes in (dict(workflow_state='graded', submitted_at=iso(NOW - 60),
                             submission_type='online_upload'),
                        dict(workflow_state='unsubmitted', excused=True)):
            with self.subTest(changes=changes):
                raw = self.raw()
                raw['submission'].update(missing=True, **changes)
                key = self.ingest(1, raw)
                for clock in (NOW, NOW + 21601):
                    row = self.project([self.task(key)], clock=clock)[0]
                    self.assertTrue(row['canvas_status']['resolved'])
                    self.assertFalse(row['task_view']['source_obligation'])
                    self.assertEqual(row['inbox_group'], 'complete')

    def test_unknown_past_date_does_not_sort_ahead_of_confirmed_near_due(self):
        unknown = self.ingest(1, self.raw(due_at=iso(NOW - 100 * DAY)), contract=False)
        known = self.ingest(2, self.raw())
        rows = self.project([self.task(unknown), self.task(known)])
        self.assertEqual([t['key'] for t in rows], [known, unknown])
        self.assertEqual(rows[1]['recorded_source_due_at'], iso(NOW - 100 * DAY))
        self.assertEqual(rows[1]['action_timing'], 'date_unknown')

    def test_stale_official_date_does_not_sort_ahead_of_current_deadline(self):
        stale = self.ingest(1, self.raw(due_at=iso(NOW - DAY)), NOW - 21601)
        current = self.ingest(2, self.raw())
        rows = self.project([self.task(stale), self.task(current)])
        self.assertEqual([t['key'] for t in rows], [current, stale])
        self.assertEqual(rows[1]['source_due'], NOW - DAY)
        self.assertTrue(rows[1]['deadline_authoritative'])
        self.assertFalse(rows[1]['source_current'])

    def test_completed_personal_target_does_not_sort_official_obligation(self):
        first = self.ingest(1, self.raw(due_at=iso(NOW + 2 * DAY)))
        second = self.ingest(2, self.raw())
        task = self.task(first, personal_due=NOW - DAY, personal_due_override=True)
        states = {first: {'status': 'done', 'personal_due': NOW - DAY}}
        rows = self.project([task, self.task(second)], states)
        self.assertEqual([t['key'] for t in rows], [second, first])
        self.assertEqual(rows[1]['personal_due'], NOW - DAY)
        self.assertTrue(rows[1]['task_view']['source_obligation'])
        self.assertEqual(rows[1]['action_scope'], 'submission')

    def test_extension_updates_official_date_without_changing_personal_plan(self):
        raw = self.raw(due_at=iso(NOW - DAY), lock_at=iso(NOW + 4 * DAY))
        key = self.ingest(1, raw)
        target = NOW + 3600
        state = {'status': 'doing', 'personal_due': target, 'note': 'Synthetic plan'}
        before = copy.deepcopy(state)
        task = self.task(key, **state, personal_due_override=True)
        old = self.project([dict(task)], {key: state})[0]
        raw['due_at'] = iso(NOW + 2 * DAY)
        self.ingest(1, raw, NOW + 60)
        row = self.project([dict(task)], {key: state}, NOW + 60)[0]
        self.assertEqual(old['source_due'], NOW - DAY)
        self.assertEqual(row['source_due'], NOW + 2 * DAY)
        self.assertEqual(row['source_lock_at'], NOW + 4 * DAY)
        self.assertEqual(row['due_epoch'], target)
        self.assertEqual(row['due_basis'], 'personal_due_override')
        self.assertEqual(row['canvas_status']['state'], 'unsubmitted')
        self.assertEqual(state, before)
        with patch('settings.timezone', return_value=dt.timezone.utc):
            check = deadline_checks([{'local_time': '2026-12-15T09:00'}], row)[0]
        self.assertEqual(check['comparison'], 'same_local_time')

    def test_null_missing_and_expired_dates_remain_distinct(self):
        for variant in ('null', 'missing'):
            with self.subTest(variant=variant):
                raw = self.raw(due_at=None)
                if variant == 'missing':
                    del raw['due_at']
                key = self.ingest(1, raw)
                row = self.project([self.task(key)])[0]
                self.assertEqual(row['canvas_due_state'], 'none' if variant == 'null' else 'unavailable')
                self.assertEqual(row['deadline_authoritative'], variant == 'null')
        key = self.ingest(1, self.raw(due_at=iso(NOW - DAY)))
        fresh = self.project([self.task(key)], clock=NOW + 21600)[0]
        stale = self.project([self.task(key)], clock=NOW + 21601)[0]
        self.assertEqual(fresh['action_class'], 'overdue')
        self.assertEqual(stale['action_class'], 'actionable')
        self.assertEqual(stale['next_action_kind'], 'verify_source')
        self.assertTrue(stale['deadline_authoritative'])
        self.assertFalse(stale['deadline_actionable'])
        self.assertEqual(stale['source_due'], NOW - DAY)

    def test_sort_uses_instants_then_stable_key(self):
        later = self.ingest(1, self.raw(due_at='2026-12-14T01:00:00-08:00'))
        earlier = self.ingest(2, self.raw(due_at='2026-12-14T16:00:00+08:00'))
        same = self.ingest(3, self.raw(due_at='2026-12-14T08:00:00Z'))
        tasks = [self.task(k) for k in (later, same, earlier)]
        self.assertEqual([t['key'] for t in self.project(tasks)], [earlier, same, later])

    def test_provenance_round_trip_and_changed_snapshot_fail_closed(self):
        run, profile_at, seen = iso(NOW - 3), iso(NOW - 2), iso(NOW - 1)
        profile = {'id': 7}
        profile_request = provenance.page_metadata(ORIGIN + '/api/v1/users/self/profile?per_page=100')
        self.store.ingest('account', 'profile', profile, run, observed_at=profile_at)
        self.store.endpoint('account', 'profile', 'ok', profile_at)
        page = provenance.page_metadata(ORIGIN + '/api/v1/courses/42/assignments?per_page=100&include[]=submission&override_assignment_dates=true')
        receipt = provenance.make_receipt([page], 'course_42', 'assignments', run, seen, 7,
            {'id': '7', 'hash': provenance.sha(profile), 'observed_at': profile_at,
             'request': profile_request})
        self.assertIsNotNone(receipt)
        raw = self.raw()
        self.store.ingest('course_42', 'assignments', [raw], run, observed_at=seen,
                          request_receipt=receipt)
        generation = {'verified': True, 'valid_run_ids': [run]}
        row = dict(scope='course_42', kind='assignments', id='1', body=raw,
                   hash=provenance.sha(raw), last_seen=seen)
        proof = provenance.verify(self.root, self.store.db, row, generation, ORIGIN)
        self.assertEqual(proof['status'], 'VERIFIED')
        self.assertEqual(proof['request_mode'], 'explicit_true')
        item = dict(key='course_42/assignments/1', scope='course_42', due_at=raw['due_at'],
                    due_at_state='PRESENT_VALID_TZ', assignment_provenance=proof)
        self.assertEqual(provenance.at_read(self.root, item, generation, ORIGIN), proof)
        changed = dict(item, due_at=iso(NOW + 10 * DAY))
        self.assertEqual(provenance.at_read(self.root, changed, generation, ORIGIN)['reason'],
                         'index_binding_mismatch')
        snapshot = self.root / 'raw/course_42/assignments' / (proof['snapshot_hash'] + '.json')
        snapshot.write_text('[]')
        self.assertEqual(provenance.at_read(self.root, item, generation, ORIGIN)['status'],
                         'DEGRADED')


if __name__ == '__main__':
    unittest.main()
