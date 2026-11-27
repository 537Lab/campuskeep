"""Offline date-trust regressions; isolated synthetic snapshots only."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_rc52_student_state as support
from test_rc52_student_state import source, sub, ORIGIN, NOW
from student_state import project_tasks


class RequesterDateTrustTests(unittest.TestCase):
    root: Path
    store: support.Store
    setUp = support.EvidenceTests.setUp
    tearDown = support.EvidenceTests.tearDown
    ingest = support.EvidenceTests.ingest
    task = support.EvidenceTests.task

    def test_null_without_requester_proof_is_unknown_not_no_deadline(self):
        raw = source(submission=sub())
        raw['due_at'] = None
        self.ingest(raw, contract=False)
        row = project_tasks(self.root, [self.task()], {}, ORIGIN, NOW)[0]
        self.assertFalse(row['deadline_authoritative'])
        self.assertEqual(row['canvas_due_state'], 'unavailable')
        self.assertIsNone(row['recorded_source_due_at'])
        self.assertNotIn('no_deadline', row['action_reasons'])

    def test_old_unproven_date_does_not_hide_work_as_history(self):
        raw = source(submission=sub())
        raw['due_at'] = '2026-01-01T00:00:00Z'
        self.ingest(raw, contract=False)
        (self.root.parent / 'config.json').write_text('{"rc53":true}')
        row = project_tasks(self.root, [self.task()], {}, ORIGIN, NOW)[0]
        self.assertEqual(row['action_class'], 'actionable')
        self.assertEqual(row['inbox_group'], 'needs')
        self.assertEqual(row['action_timing'], 'date_unknown')
        self.assertEqual(row['recorded_source_due_at'], raw['due_at'])

    def test_unproven_lock_cannot_archive_work(self):
        raw = source(submission=sub())
        raw['due_at'] = None
        raw['lock_at'] = '2026-01-01T00:00:00Z'
        self.ingest(raw, contract=False)
        (self.root.parent / 'config.json').write_text('{"rc53":true}')
        row = project_tasks(self.root, [self.task()], {}, ORIGIN, NOW)[0]
        self.assertEqual(row['action_class'], 'actionable')
        self.assertEqual(row['action_acceptance'], 'unknown')

    def test_legacy_inbox_also_preserves_unknown_work(self):
        raw = source(submission=sub())
        raw['due_at'] = '2026-01-01T00:00:00Z'
        self.ingest(raw, contract=False)
        row = project_tasks(self.root, [self.task()], {}, ORIGIN, NOW)[0]
        self.assertEqual(row['inbox_group'], 'needs')

    def test_proven_null_stays_distinct_from_absent_due(self):
        for field in ('null', 'absent', 'malformed'):
            with self.subTest(field=field):
                raw = source(submission=sub())
                if field == 'absent': del raw['due_at']
                else: raw['due_at'] = None if field == 'null' else 'not-a-date'
                self.ingest(raw)
                row = project_tasks(self.root, [self.task()], {}, ORIGIN, NOW)[0]
                self.assertEqual(row['canvas_due_state'], 'none' if field == 'null' else 'unavailable')
                self.assertEqual(row['deadline_authoritative'], field == 'null')

    def test_proven_requester_offset_and_separate_availability_retained(self):
        raw = source(submission=sub())
        raw.update(due_at='2026-10-24T20:00:00+08:00',unlock_at='2026-10-23T08:00:00Z',lock_at='2026-10-28T12:00:00Z')
        self.ingest(raw)
        row = project_tasks(self.root, [self.task()], {}, ORIGIN, NOW)[0]
        self.assertEqual(row['source_due_at'], raw['due_at'])
        self.assertTrue(row['deadline_authoritative'])
        self.assertNotEqual(row['source_due'], row['source_lock_at'])
        self.assertLess(row['source_unlock_at'], row['source_due'])
        self.assertEqual(row['canvas_due_state'], 'dated')

    def test_personal_target_does_not_change_official_due_or_lock(self):
        raw = source(submission=sub())
        self.ingest(raw)
        task = dict(self.task(),personal_due=NOW+1000,personal_due_override=True)
        row = project_tasks(self.root,[task],{task['key']:{'status':'doing','personal_due':NOW+1000}},ORIGIN,NOW)[0]
        self.assertEqual(row['due_epoch'], NOW+1000)
        self.assertEqual(row['source_due_at'], raw['due_at'])
        self.assertEqual(row['due_basis'], 'personal_due_override')
        self.assertEqual(row['canvas_status']['state'], 'unsubmitted')
        self.assertEqual(row['status'], 'doing')

    def test_proven_old_due_preserves_historical_semantics(self):
        raw = source(submission=sub())
        raw['due_at'] = '2026-01-01T00:00:00Z'
        self.ingest(raw)
        (self.root.parent / 'config.json').write_text('{"rc53":true}')
        row = project_tasks(self.root, [self.task()], {}, ORIGIN, NOW)[0]
        self.assertEqual(row['action_class'], 'historical')

    def test_expired_proof_is_historical_observation_not_current(self):
        self.ingest(source(submission=sub()))
        row = project_tasks(self.root, [self.task()], {}, ORIGIN, NOW+21601)[0]
        self.assertTrue(row['deadline_authoritative'])
        self.assertFalse(row['deadline_actionable'])
        self.assertFalse(row['source_current'])
        self.assertEqual(row['canvas_due_state'], 'dated')

    def test_broken_binding_cannot_keep_null_proof(self):
        raw=source(submission=sub());raw['due_at']=None
        self.ingest(raw)
        self.store.db.execute('delete from assignment_bindings');self.store.db.commit()
        row=project_tasks(self.root,[self.task()],{},ORIGIN,NOW)[0]
        self.assertFalse(row['deadline_authoritative'])
        self.assertEqual(row['canvas_due_state'],'unavailable')


class PDFDateTrustTests(unittest.TestCase):
    def test_pdf_cannot_confirm_unproved_canvas_date(self):
        from assignment_intelligence import deadline_checks
        date = {'text':'Due 1 December 2026, 23:59','local_time':'2026-12-01T23:59','page':1}
        for task in ({'source_due_at':'2026-12-01T15:59:00Z','deadline_authoritative':False},
                     {'source_due_at':None,'canvas_due_state':'none','deadline_authoritative':False}):
            with self.subTest(task=task):
                result = deadline_checks([date], task)[0]
                self.assertEqual(result['comparison'], 'unconfirmed')


if __name__ == '__main__':
    unittest.main()
