"""Public-contract cases exercise the current conservative consumer, never a resolver.

Synthetic sources only. Prospective authoritative gates in the matrix are not
implemented here and passing this suite cannot certify those future gates.
"""
import copy
import datetime as dt
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_deadline_applicability as baseline

MATRIX = Path(__file__).resolve().parents[1] / 'docs/migration/effective-deadline-acceptance-matrix.json'


class EffectiveDeadlineContract(unittest.TestCase):
    def exercise(self, case):
        harness = baseline.DeadlineApplicability()
        harness.setUp()
        self.addCleanup(harness.tearDown)
        due = harness.assignment['due_at']
        personal = {'id': 71, 'student_ids': [901], 'due_at': '2035-04-01T00:00:00Z'}
        section = {'id': 72, 'course_section_id': 81, 'due_at': '2035-04-02T00:00:00Z'}
        group = {'id': 73, 'group_id': 61, 'due_at': '2035-04-03T00:00:00Z'}
        harness.assignment.update(course_id=42, group_category_id=9, has_overrides=True)
        harness.assignment['overrides'] = {
            'personal': [personal], 'section': [section], 'group': [group],
            'multiple_sections': [section, dict(section, id=74, course_section_id=82, due_at='2035-04-04T00:00:00Z')],
            'personal_before_group': [personal, group], 'personal_before_section': [personal, section],
            'mixed': [personal, section, group],
            'missing_membership': [group], 'server_adjusted': [personal, section, group],
            'missing_due': [{'id': 71, 'student_ids': [901], 'unlock_at': '2035-01-01T00:00:00Z'}],
        }.get(case['fixture'], [])
        harness.assignment['all_dates'] = [{'base': True, 'due_at': due}]
        if case['fixture'] == 'no_override':
            harness.assignment['has_overrides'] = False
        if case['fixture'] == 'null':
            harness.assignment['due_at'] = None
        if case['fixture'] == 'server_adjusted':
            # Even plausible adjusted values/raw profile cannot forge binding
            # into an existing task consumer that has no authoritative route.
            harness.assignment['due_at'] = personal['due_at']
            harness.source.ingest('account', 'profile', {'id': 901}, harness.run)
            harness.source.endpoint('account', 'profile', 'ok', harness.run)
        expected = copy.deepcopy(harness.assignment)
        _, item, _ = harness.build()
        if case['fixture'] == 'partial':
            p = harness.root / 'SOURCE_GENERATION.json'
            data = json.loads(p.read_text()); data['status'] = 'partial_failure'
            p.write_text(json.dumps(data))
        if case['fixture'] in ('http_403', 'http_404'):
            status = 'HTTP_' + case['fixture'].split('_')[1]
            harness.source.endpoint('course_42', 'assignments', status, harness.run)
            baseline.study_portal.build(harness.root)
            endpoint = harness.source.db.execute("SELECT last_success FROM endpoints WHERE scope='course_42' AND name='assignments'").fetchone()
            self.assertEqual(endpoint[0], harness.run)
        if case['fixture'] == 'stale':
            with patch('workbench_store.time.time', return_value=dt.datetime.fromisoformat(harness.run).timestamp()+7*3600):
                task = harness.store.tasks()[0]
            self.assertEqual(task['source_trust'], 'STALE')
        else:
            task = harness.store.tasks()[0]
        if case['fixture'] in ('partial', 'http_403', 'http_404'):
            self.assertNotEqual(task['source_trust'], 'CURRENT')
            self.assertFalse(task['actionable'])
        stored = harness.source.objects('course_42', 'assignments')[0]
        self.assertEqual(stored['due_at'], expected['due_at'])
        self.assertEqual(stored['overrides'], expected['overrides'])
        self.assertEqual(item['assessment']['overrides'], expected['overrides'])
        self.assertEqual(task['deadline_applicability'], case['current_deadline_applicability'])
        self.assertEqual(task['deadline_authoritative'], case['current_deadline_authoritative'])
        self.assertEqual(task['bucket'], 'review')
        self.assertTrue(task['deadline_needs_review'])
        if case['fixture'] == 'null':
            self.assertIsNone(task['source_due'])
            self.assertIsNone(task['due_epoch'])
        else:
            self.assertEqual(task['source_due'], dt.datetime.fromisoformat(expected['due_at'].replace('Z', '+00:00')).timestamp())
        export = harness.store.export_tasks().read_text()
        self.assertIn('Canvas 截止适用性: UNKNOWN', export)
        self.assertIn('有效个人 DDL 已确认: False', export)

    def test_omitted_and_explicit_null_override_are_distinct_source_evidence(self):
        harness = baseline.DeadlineApplicability()
        harness.setUp(); self.addCleanup(harness.tearDown)
        for override in ({'id': 71, 'student_ids': [901]}, {'id': 71, 'student_ids': [901], 'due_at': None}):
            with self.subTest(explicit_null='due_at' in override):
                harness.assignment['overrides'] = [override]
                _, item, task = harness.build()
                retained = item['assessment']['overrides'][0]
                self.assertEqual('due_at' in retained, 'due_at' in override)
                self.assertEqual(retained, override)
                self.assertFalse(task['deadline_authoritative'])
                self.assertEqual(task['bucket'], 'review')


def make_case(case):
    def test(self):
        self.exercise(case)
    test.__doc__ = case['scenario'] + ': conservative consumer only.'
    return test


for case in json.loads(MATRIX.read_text())['rows']:
    setattr(EffectiveDeadlineContract, 'test_matrix_' + case['id'], make_case(case))
