"""Synthetic display mode never creates a real source/current-account proof."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from demo_semester import enabled, project


class DemoSemesterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='campuskeep-demo-test-')
        self.private = Path(self.tmp.name)
        self.root = self.private / 'data'
        self.root.mkdir()
        self.config = {'demo_semester': True, 'canvas_url': 'https://canvas.example.invalid',
                       'rc_offline': True, 'rc2_desktop': False}
        self.write_config()

    def tearDown(self):
        self.tmp.cleanup()

    def write_config(self):
        (self.private / 'config.json').write_text(json.dumps(self.config), encoding="utf-8")

    def test_requires_explicit_offline_invalid_origin(self):
        self.assertTrue(enabled(self.root))
        for patch in ({'canvas_url': 'https://canvas.example.edu'}, {'rc2_desktop': True},
                      {'demo_semester': False}, {'rc_offline': False}):
            old = dict(self.config)
            self.config.update(patch)
            self.write_config()
            self.assertFalse(enabled(self.root))
            self.config = old

    def test_synthetic_submission_is_labelled_not_proven(self):
        task = {'key': 'course_1/assignments/1', 'kind': 'canvas', 'status': 'doing',
                'personal_due': 1800000000, 'personal_progress_explicit': True,
                'canvas_status': {'raw': {'workflow_state': 'submitted',
                                          'submitted_at': '2026-11-21T12:00:00Z'},
                                  'observed_at': '2026-11-22T00:00:00Z', 'current': False}}
        view = {'tasks': [task], 'recent_changes': []}
        self.assertIs(project(view, self.root), view)
        status = task['canvas_status']
        self.assertEqual(status['label'], '演示 · 已提交')
        self.assertTrue(status['demo'])
        self.assertFalse(status['current'])
        self.assertFalse(task['source_verified'])
        self.assertFalse(task['deadline_authoritative'])
        self.assertEqual(task['status'], 'doing')
        self.assertEqual(task['personal_due'], 1800000000)
        self.assertIn('无真实 Canvas', view['demo_semester']['label'])
        self.assertFalse((self.root / 'DESKTOP_SYNC.json').exists())

    def test_missing_workflow_stays_unknown(self):
        task = {'key': 'manual', 'kind': 'canvas', 'status': 'todo', 'canvas_status': {}}
        project({'tasks': [task]}, self.root)
        self.assertEqual(task['canvas_status']['state'], 'unknown')
        self.assertIsNone(task['canvas_status']['received'])

    def test_demo_seed_survives_missing_real_account_proof(self):
        (self.root / 'DEMO_SEMESTER.json').write_text(json.dumps({
            'submissions': {'course_1/assignments/1': {'workflow_state': 'submitted'}}}), encoding="utf-8")
        task = {'key': 'course_1/assignments/1', 'kind': 'canvas', 'status': 'done',
                'canvas_status': {'state': 'unknown', 'raw': None, 'current': False}}
        project({'tasks': [task]}, self.root)
        self.assertEqual(task['canvas_status']['label'], '演示 · 已提交')
        self.assertFalse(task['canvas_status']['current'])


if __name__ == '__main__':
    unittest.main()
