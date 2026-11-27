"""Focused offline replay regressions; no network, credentials or formal stores."""
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))


class OfflineReplay(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='campuskeep-offline-replay-', dir='/private/tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'private'
        self.root.mkdir(mode=0o700)
        self.data = self.root / 'data'
        self.data.mkdir(mode=0o700)
        self.config = self.root / 'config.json'
        self.config.write_text(json.dumps({'canvas_url': 'https://canvas.example', 'data_root': str(self.data),
                                           'recordings_root': str(self.root / 'recordings'),
                                           'timezone': 'Asia/Shanghai', 'cloud_adapter': {'type': 'disabled'},
                                           'rc_offline': True}))
        self.config.chmod(0o600)
        (self.root / 'tmp').mkdir(mode=0o700)
        os.environ['CAMPUSKEEP_CONFIG'] = str(self.config)
        # The UI user database is separate and must not be rewritten by replay.
        with sqlite3.connect(self.data / 'workbench.sqlite3') as db:
            db.executescript('CREATE TABLE task_state(key TEXT PRIMARY KEY,body TEXT NOT NULL,updated REAL);'
                             'CREATE TABLE settings(key TEXT PRIMARY KEY,body TEXT NOT NULL);')
            db.execute('INSERT INTO task_state VALUES(?,?,?)',
                       ('course_42/assignments/1', json.dumps({'status': 'doing', 'note': 'personal sentinel'}), 1))
            db.execute('INSERT INTO settings VALUES(?,?)', ('seen_news', json.dumps(['kept'])))
        self.snapshot = self.root / 'snapshot'
        self.snapshot.mkdir(mode=0o700)
        self.real = {
            'assignments': [{'id': 1, 'course_id': 42, 'name': 'Real Lab', 'description': '<p>Real</p>',
                             'due_at': '2035-02-01T10:00:00Z',
                             'html_url': 'https://canvas.example/courses/42/assignments/1'}],
            'announcements': [{'id': 2, 'title': 'Real Notice', 'message': '<p>Before</p>',
                               'posted_at': '2035-01-02T10:00:00Z',
                               'html_url': 'https://canvas.example/courses/42/discussion_topics/2'}],
            'course': {'id': 42, 'name': 'Real Course', 'course_code': 'REAL1001',
                       'workflow_state': 'available', 'enrollments': [{'type': 'student', 'enrollment_state': 'active'}]},
        }
        self.synthetic = {
            'assignments': [{'id': 901, 'course_id': 99, 'name': '【合成测试】Task', 'description': '<p>Synthetic</p>',
                             'due_at': '2035-02-02T10:00:00Z',
                             'html_url': 'https://canvas.example/courses/99/assignments/901'}],
            'announcements': [{'id': 902, 'title': '【合成测试】Notice', 'message': '<p>Before</p>',
                               'posted_at': '2035-01-03T10:00:00Z',
                               'html_url': 'https://canvas.example/courses/99/discussion_topics/902'}],
            'course': {'id': 99, 'name': '【合成测试】Course', 'course_code': 'TEST9999', 'test_data': True,
                       'workflow_state': 'available', 'enrollments': [{'type': 'student', 'enrollment_state': 'active'}]},
        }
        for name, body in [('real/assignments.json', self.real['assignments']),
                           ('real/announcements.json', self.real['announcements']),
                           ('real/course.json', self.real['course']),
                           ('synthetic/assignments.json', self.synthetic['assignments']),
                           ('synthetic/announcements.json', self.synthetic['announcements']),
                           ('synthetic/course.json', self.synthetic['course'])]:
            path = self.snapshot / name
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            path.write_text(json.dumps(body))
            path.chmod(0o600)
        self.write_manifest()

    def write_manifest(self, update=None):
        endpoints = [
            {'scope': 'course_42', 'family': 'assignments', 'path': 'real/assignments.json',
             'observed_at': '2035-01-01T00:00:00+00:00', 'complete': True},
            {'scope': 'course_42', 'family': 'announcements', 'path': 'real/announcements.json',
             'observed_at': '2035-01-01T00:00:00+00:00', 'complete': True},
            {'scope': 'account', 'family': 'known_courses', 'path': 'real/course.json',
             'observed_at': '2035-01-01T00:00:00+00:00', 'complete': False},
            {'scope': 'account', 'family': 'known_courses', 'path': 'synthetic/course.json',
             'observed_at': '2035-01-01T00:00:00+00:00', 'complete': False},
            {'scope': 'course_99', 'family': 'assignments', 'path': 'synthetic/assignments.json',
             'observed_at': '2035-01-01T00:00:00+00:00', 'complete': True},
            {'scope': 'course_99', 'family': 'announcements', 'path': 'synthetic/announcements.json',
             'observed_at': '2035-01-01T00:00:00+00:00', 'complete': True},
        ]
        rounds = [
            {'id': 'r1', 'run_id': '2035-01-01T00:00:00+00:00', 'captured_at': '2035-01-01T00:00:00+00:00', 'endpoints': endpoints},
            {'id': 'r2', 'run_id': '2035-01-01T01:00:00+00:00', 'captured_at': '2035-01-01T00:00:00+00:00', 'endpoints': endpoints},
        ]
        if update:
            rounds.append({'id': 'r3', 'run_id': '2035-01-01T02:00:00+00:00',
                           'captured_at': '2035-01-01T02:00:00+00:00',
                           'endpoints': [{'scope': 'course_99', 'family': 'announcements',
                                          'path': 'synthetic/update-announcements.json',
                                          'observed_at': '2035-01-01T02:00:00+00:00', 'complete': True}]})
        path = self.snapshot / 'manifest.json'
        path.write_text(json.dumps({'schema': 'campuskeep.offline-replay.v1', 'label': 'test',
                                    'source_captured_at': '2035-01-01T00:00:00+00:00', 'rounds': rounds}))
        path.chmod(0o600)
        return path

    def test_idempotence_cross_course_and_no_online_generation(self):
        from offline_replay import replay
        status = replay(self.root, self.snapshot / 'manifest.json')
        self.assertEqual(status['status'], 'applied')
        self.assertEqual(status['network_requests'], 0)
        self.assertTrue(status['idempotent'])
        self.assertEqual(status['rounds'][-1]['change_count'], 0)
        self.assertEqual(status['change_count'], 4)  # two records + two course metadata are internal; four visible source changes
        self.assertEqual([(c['course_code'], c['test_data']) for c in status['courses']],
                         [('REAL1001', False), ('TEST9999', True)])
        self.assertFalse((self.data / 'SOURCE_GENERATION.json').exists())
        self.assertFalse((self.data / 'RUN_RESULT.json').exists())
        with sqlite3.connect(self.data / 'history.sqlite3') as db:
            rows = db.execute('SELECT scope,kind,id,body FROM objects').fetchall()
            for scope, kind, oid, body in rows:
                if kind in ('assignments', 'announcements'):
                    payload = json.loads(body)
                    self.assertEqual(str(payload.get('course_id', scope.removeprefix('course_'))), scope.removeprefix('course_'))
            self.assertEqual(db.execute('SELECT count(*) FROM objects WHERE scope="course_42"').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT count(*) FROM objects WHERE scope="course_99"').fetchone()[0], 2)
        with sqlite3.connect(self.data / 'workbench.sqlite3') as db:
            self.assertEqual(json.loads(db.execute('SELECT body FROM task_state').fetchone()[0]),
                             {'status': 'doing', 'note': 'personal sentinel'})
            self.assertEqual(json.loads(db.execute('SELECT body FROM settings').fetchone()[0]), ['kept'])
        index = json.loads((self.data / 'assistant_shared/STUDY_INDEX.json').read_text())
        self.assertEqual(len(index['courses']), 2)
        self.assertEqual(sum(1 for i in index['items'] if i.get('test_data') is True), 2)

    def test_partial_failure_keeps_old_rows_then_recovers_once(self):
        from offline_replay import replay
        first = replay(self.root, self.snapshot / 'manifest.json')
        self.assertEqual(first['status'], 'applied')
        update = [{'id': 902, 'title': '【合成测试】Notice', 'message': '<p>After</p>',
                   'posted_at': '2035-01-03T10:00:00Z',
                   'html_url': 'https://canvas.example/courses/99/discussion_topics/902'}]
        path = self.snapshot / 'synthetic/update-announcements.json'
        path.write_text(json.dumps(update)); path.chmod(0o600)
        manifest = self.write_manifest(update=True)
        partial = replay(self.root, manifest, inject_failures=('course_99/announcements',))
        self.assertEqual(partial['status'], 'partial')
        self.assertTrue(any(f['family'] == 'announcements' for f in partial['rounds'][-1]['endpoints_failed']))
        with sqlite3.connect(self.data / 'history.sqlite3') as db:
            body = json.loads(db.execute('SELECT body FROM objects WHERE scope="course_99" AND kind="announcements"').fetchone()[0])
            self.assertEqual(body['message'], '<p>Before</p>')
            before = db.execute('SELECT count(*) FROM changes').fetchone()[0]
        recovered = replay(self.root, manifest)
        self.assertEqual(recovered['status'], 'applied')
        with sqlite3.connect(self.data / 'history.sqlite3') as db:
            body = json.loads(db.execute('SELECT body FROM objects WHERE scope="course_99" AND kind="announcements"').fetchone()[0])
            self.assertEqual(body['message'], '<p>After</p>')
            self.assertEqual(db.execute('SELECT count(*) FROM changes').fetchone()[0], before + 1)


if __name__ == '__main__':
    unittest.main()
