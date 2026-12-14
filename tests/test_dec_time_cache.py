"""Clock-only changes in synthetic task projections."""
import math
import unittest
from unittest.mock import patch

from action_priority import project
from student_state import iso, next_task_change, project_tasks, submission


class TimeCache(unittest.TestCase):
    now = 1796119200

    def test_freshness_inclusive_then_verify(self):
        record = dict(verified=True, principal=5, observed_at=iso(self.now - 21599),
                      raw=dict(id=1, due_at=iso(self.now - 2), submission_types=['online_upload'],
                               submission=dict(user_id=5, assignment_id=1, workflow_state='unsubmitted')))
        with patch('student_state.observations', return_value={'demo': record}):
            def tasks(at):
                return project_tasks(None, [dict(kind='canvas', key='demo')], {}, None, at)
            rows = tasks(self.now)
            self.assertEqual(rows[0]['canvas_status']['current_until'], self.now + 1)
            end = next_task_change(dict(tasks=rows), self.now)
            self.assertEqual(end, math.nextafter(self.now + 1, math.inf))
            self.assertEqual(tasks(self.now + 1)[0]['action_class'], 'overdue')
            stale = tasks(end)[0]
            self.assertEqual(stale['task_view']['primary'], 'verify')
            self.assertTrue(stale['deadline_authoritative'])
            self.assertFalse(stale['deadline_actionable'])

    def test_snooze_then_near_then_overdue(self):
        due = self.now + 7 * 86400 + 2
        row = dict(kind='manual', due_epoch=due, snooze_until=self.now + 1)
        view = dict(tasks=[row])
        self.assertFalse(project(row, self.now)['home_visible'])
        wake = next_task_change(view, self.now)
        self.assertEqual(wake, self.now + 1)
        self.assertTrue(project(row, wake)['home_visible'])
        near = next_task_change(view, wake)
        self.assertEqual(near, self.now + 2)
        self.assertEqual(project(row, near)['action_class'], 'near_deadline')
        self.assertEqual(project(row, due)['action_class'], 'near_deadline')
        self.assertEqual(project(row, next_task_change(view, due))['action_class'], 'overdue')

    def test_future_evidence_lock_and_unlock(self):
        proof = dict(verified=True, observed_at=iso(self.now + 300.5))
        row = dict(canvas_status=proof, source_unlock_at=self.now + 1, source_lock_at=self.now + 2)
        view = dict(tasks=[row])
        self.assertFalse(submission({}, proof, self.now)['current'])
        start = next_task_change(view, self.now)
        self.assertEqual(start, self.now + .5)
        self.assertTrue(submission({}, proof, start)['current'])
        self.assertEqual(next_task_change(view, start), self.now + 1)
        self.assertEqual(next_task_change(view, self.now + 1), self.now + 2)
        self.assertIsNone(next_task_change({}, start))

    def test_hidden_source_and_wrong_identity(self):
        proof = dict(verified=True, principal=1, observed_at=iso(self.now))
        for flag in (dict(published=False), dict(hidden=True), dict(hidden_for_user=True)):
            self.assertFalse(submission(flag, proof, self.now)['current'])
        wrong = submission(dict(id=1, submission=dict(user_id=2, assignment_id=1)), proof, self.now)
        self.assertEqual(wrong['state'], 'unknown')
        self.assertIsNone(wrong['raw'])
