"""Bounded, in-memory source-change projection; no accounts or disk data."""
import copy
import datetime as dt
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import product_experience


class PlanningChanges(unittest.TestCase):
    def project(self, changes, **task_fields):
        task = dict(key='course_1/assignments/1', kind='canvas', title='Synthetic report',
                    source_due_at='2026-12-02T12:00:00Z', deadline_authoritative=False,
                    source_current=False, canvas_status={'current': False})
        task.update(task_fields)
        view = {'tasks': [task], 'recent_changes': copy.deepcopy(changes)}
        store = SimpleNamespace(setting=lambda key, default=None: default)
        wb = SimpleNamespace(store=store)
        now = dt.datetime(2026, 12, 1, 12, tzinfo=dt.timezone.utc).timestamp()
        with patch('settings.timezone', return_value='UTC'), patch('product_experience.time.time', return_value=now):
            product_experience.project(wb, view)
        return view['activities'][0]

    def event(self, identifier, at, fields, before=None, after=None):
        return dict(id=identifier, key='course_1/assignments/1', scope='course_1',
                    kind='assignments', event='updated', at=at,
                    labels=['截止日期变化'] if 'due_at' in fields else ['作业要求修改'],
                    changed_fields=fields, date_before=before, date_after=after,
                    read=False, evidence_status='complete_historical_observation',
                    source_version='synthetic-hash', observation_run='synthetic-run')

    def test_history_keeps_individual_source_changes_newest_first(self):
        newest = self.event('newest', '2026-12-01T08:00:00Z', ['description'])
        due = self.event('due', '2026-11-30T08:00:00Z', ['due_at'], '2026-12-01T12:00:00Z', '2026-12-02T12:00:00Z')
        old = self.event('old', '2026-11-20T08:00:00Z', ['due_at'], None, '2026-12-01T12:00:00Z')
        row = self.project([old, newest, due])
        self.assertEqual([c['id'] for c in row.get('source_changes', [])], ['newest', 'due', 'old'])
        self.assertEqual(row['date_after'], '2026-12-02T12:00:00Z')
        self.assertEqual(row['source_changes'][0]['changed_fields'], ['description'])

    def test_unconfirmed_historical_due_cannot_create_current_three_day_urgency(self):
        row = self.project([self.event('due', '2026-12-01T08:00:00Z', ['due_at'], None, '2026-12-02T12:00:00Z')])
        self.assertFalse(row['urgent'])

    def test_current_proven_matching_due_retains_urgency(self):
        row = self.project([self.event('due', '2026-12-01T08:00:00Z', ['due_at'], None, '2026-12-02T12:00:00Z')],
                           deadline_authoritative=True, source_current=True, canvas_status={'current': True})
        self.assertTrue(row['urgent'])

    def test_historical_due_different_from_current_cannot_escalate(self):
        row = self.project([self.event('due', '2026-12-01T08:00:00Z', ['due_at'], None, '2026-12-02T12:00:00Z')],
                           deadline_authoritative=True, source_current=True, canvas_status={'current': True},
                           source_due_at='2026-12-20T12:00:00Z')
        self.assertFalse(row['urgent'])


if __name__ == '__main__':
    unittest.main()
