"""Local reminder plans, synthetic observations and personal goals."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from action_priority import project
from reminder_export import build
from test_reminder_local_candidates import fixture
from workbench_store import Store


class TaskAttention(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.enterContext(patch('ui_preferences.base_dir', return_value=self.root))
        self.index, self.now = fixture(self.root)
        self.item = self.index['items'][0]
        self.key = self.item['key']
        self.store = Store(self.root)
        self.state = self.store.task_states()[self.key]

    def plan(self, elapsed=0):
        (self.root / 'assistant_shared/STUDY_INDEX.json').write_text(json.dumps(self.index))
        native = dict(status='ready', calendar_id='demo', reminders=[])
        plan, _, _ = build(self.root, native, now=self.now + elapsed, cutoff=self.now)
        self.assertEqual(plan['status'], 'ready')
        return plan

    def test_redo_then_receipt(self):
        for workflow in ('submitted', 'pending_review', 'graded'):
            with self.subTest(workflow=workflow):
                self.item['submission'] = dict(workflow_state=workflow, redo_request=True)
                self.assertIn(self.key, self.plan()['selected_keys'])
                self.assertFalse(self.plan()['payloads'][0]['completed'])
                self.assertNotIn(self.key, self.plan(21601)['selected_keys'])
                self.item['submission']['redo_request'] = False
                self.assertNotIn(self.key, self.plan()['selected_keys'])

    def test_redo_respects_opt_out(self):
        self.item['submission'] = dict(workflow_state='graded', redo_request=True)
        for change in (dict(status='done'), dict(status='archived'), dict(native_enabled=False)):
            self.store.save_state(self.key, dict(self.state, **change))
            self.assertNotIn(self.key, self.plan()['selected_keys'])

    def test_missing_grade_and_conflicting_timestamp(self):
        self.item['submission'] = dict(workflow_state='graded', missing=True, score=0)
        self.assertIn(self.key, self.plan()['selected_keys'])
        self.item['submission'].update(submitted_at=self.item['last_seen'], submission_type='online_upload')
        self.assertNotIn(self.key, self.plan()['selected_keys'])
        self.item['submission']['workflow_state'] = 'unsubmitted'
        self.assertIn('submission_unknown', self.plan()['items'][0]['reasons'])

    def test_review_offset_expires(self):
        self.store.save_state(self.key, dict(self.state, personal_due=self.now + 3630,
                                             offsets=[60, 0], snooze_until=self.now + 45))
        before = self.plan()
        self.assertEqual(before['digest'], self.plan(29)['digest'])
        after = self.plan(45)
        self.assertNotEqual(before['digest'], after['digest'])
        self.assertEqual(after['payloads'][0]['alarm_epochs'], [self.now + 3630])

    def test_expired_redo_keeps_personal_goal(self):
        task = dict(kind='canvas', status='todo', personal_due=self.now + 3600,
                    canvas_status=dict(state='graded', current=False, needs_resubmission=True))
        result = project(task, self.now)
        self.assertEqual(result['action_class'], 'near_deadline')
        self.assertTrue(result['task_view']['needs_verification'])
        self.assertEqual(result['next_action_kind'], 'verify_source')
        self.assertNotIn('resubmission_requested', result['action_reasons'])
