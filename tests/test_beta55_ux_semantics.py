"""Synthetic Beta UX semantics; no real account, network or personal data."""
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from action_priority import project
from local_files import Catalog

NOW = 1803286800
DAY = 86400


def task(**patches):
    row = dict(kind='canvas', status='todo', source_due=NOW-DAY,
               source_due_at='2027-02-21T09:00:00Z', due_epoch=NOW-DAY,
               deadline_authoritative=True, canvas_due_state='dated',
               personal_due=None, personal_progress_explicit=True,
               canvas_status=dict(state='submitted', resolved=True, current=False))
    row.update(patches)
    return row


class DeadlineMeaning(unittest.TestCase):
    def test_saved_submission_with_undated_personal_plan_keeps_canvas_date(self):
        for status in ('todo', 'doing', 'waiting'):
            with self.subTest(status=status):
                row = task(status=status)
                before = copy.deepcopy(row)
                result = project(row, NOW)
                self.assertEqual(row, before)
                self.assertTrue(result['personal_work_remaining'])
                self.assertEqual(result['action_class'], 'actionable')
                self.assertEqual(result['next_action_kind'], 'continue_personal_plan')
                text = result['action_label'] + result['action_reason']
                self.assertNotIn('无截止日期', text)
                self.assertNotIn('未设置截止日期', text)
                self.assertIn('个人', text)
                self.assertIn('目标', text)

    def test_explicit_canvas_null_due_is_officially_undated(self):
        row = task(source_due=None, source_due_at=None, due_epoch=None,
                   canvas_due_state='none', personal_progress_explicit=False,
                   canvas_status=dict(state='unsubmitted', resolved=False, current=True))
        result = project(row, NOW)
        self.assertEqual(result['action_timing'], 'no_deadline')
        self.assertIn('无截止日期', result['action_label'])

    def test_unknown_due_does_not_claim_absence_of_deadline(self):
        row = task(source_due=None, source_due_at=None, due_epoch=None,
                   canvas_due_state='unavailable', deadline_authoritative=False,
                   personal_progress_explicit=False,
                   canvas_status=dict(state='unknown', resolved=False, current=False))
        result = project(row, NOW)
        self.assertNotEqual(result['action_timing'], 'no_deadline')
        self.assertNotIn('无截止日期', result['action_label'])

    def test_submission_and_explicit_personal_completion_are_independent(self):
        submitted = task(personal_progress_explicit=False)
        self.assertEqual(project(submitted, NOW)['action_class'], 'complete')
        active = task(status='doing', personal_due=NOW+DAY)
        result = project(active, NOW)
        self.assertTrue(result['personal_work_remaining'])
        self.assertEqual(result['action_class'], 'near_deadline')
        done = task(status='done')
        self.assertEqual(project(done, NOW)['action_class'], 'complete')
        self.assertEqual(done['canvas_status']['state'], 'submitted')


class FileCountMeaning(unittest.TestCase):
    def test_library_union_includes_reference_outside_official_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with sqlite3.connect(root/'history.sqlite3') as db:
                db.executescript('CREATE TABLE objects(scope,kind,id,body,hash,last_seen,state);'
                                 'CREATE TABLE downloads(scope,id,version,path,hash);')
                rows = [('folders', '10', dict(id=10, course_id=42, parent_folder_id=None, name='Root'), 'visible'),
                        ('files', '1', dict(id=1, folder_id=10, filename='official.pdf'), 'visible'),
                        ('referenced_file_2', '2', dict(id=2, folder_id=99, filename='attachment.pdf'), 'hidden')]
                for kind, identity, body, state in rows:
                    raw = json.dumps(body, sort_keys=True)
                    db.execute('INSERT INTO objects VALUES(?,?,?,?,?,?,?)',
                               ('course_42', kind, identity, raw, hashlib.sha256(raw.encode()).hexdigest(),
                                '2027-02-01T00:00:00Z', state))
            catalog = Catalog(root, 'https://canvas.invalid')
            self.assertEqual(catalog.status, 'READY')
            self.assertEqual(len(catalog.entries), 2)
            self.assertEqual(sum(e['folder_status']=='VERIFIED' for e in catalog.entries), 1)
            self.assertEqual(sum(e['folder_status']=='UNKNOWN' for e in catalog.entries), 1)
            self.assertEqual({e['file_id'] for e in catalog.entries}, {'1', '2'})


if __name__ == '__main__':
    unittest.main()
