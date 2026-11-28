"""Focused student workflows; all provider responses are synthetic."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from desktop_sync import DesktopSync
from workbench_server import Workbench


class DesktopFlows(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.private = Path(self.temp.name)
        self.root = self.private / 'data'
        self.root.mkdir()
        config = self.private / 'config.json'
        config.write_text(json.dumps({'canvas_url': 'https://canvas.example.invalid',
            'data_root': str(self.root), 'rc_offline': True, 'rc2_desktop': True}))
        self.env = patch.dict(os.environ, CAMPUSKEEP_CONFIG=str(config))
        self.env.start()
        self.wb = Workbench(self.root, self.private / 'recordings', 'missing-helper')
        self.wb.recordings_snapshot = lambda: {'rows': [], 'error': None, 'state': 'disabled'}
        self.sync = DesktopSync(self.wb)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def seed(self):
        self.sync.start({'mode': 'mock'})
        self.sync.thread.join(10)
        self.assertEqual(self.sync.state()['status'], 'success')
        return self.wb.overview()

    def test_multicourse_projection_and_repeat_preserves_personal_progress(self):
        view = self.seed()
        self.assertEqual(len(view['courses']), 2)
        self.assertEqual(len(view['announcements']), 4)
        self.assertEqual(len(view['tasks']), 4)
        self.assertTrue(all(c['test_data'] for c in view['courses']))
        key = view['tasks'][0]['key']
        self.wb.action({'action': 'task', 'key': key, 'patch': {'status': 'doing', 'note': 'My reading plan'}})
        self.seed()
        reopened = Workbench(self.root, self.private / 'recordings', 'missing-helper')
        task = next(t for t in reopened.store.tasks() if t['key'] == key)
        self.assertEqual(task['status'], 'doing')
        self.assertEqual(task['note'], 'My reading plan')

    def test_network_failure_keeps_saved_course_and_personal_state(self):
        view = self.seed()
        key = view['tasks'][0]['key']
        self.wb.action({'action': 'task', 'key': key, 'patch': {'status': 'done'}})
        class Offline:
            used = 1
            def get(self, path):
                raise OSError('network unavailable')
        self.sync.run('live', [990001], client=Offline())
        self.assertEqual(self.sync.state()['status'], 'failed')
        after = self.wb.overview()
        self.assertEqual(len(after['tasks']), 4)
        self.assertEqual(next(t for t in after['tasks'] if t['key'] == key)['status'], 'done')

    def test_live_requires_per_run_consent_and_real_course(self):
        self.seed()
        for body in ({'mode': 'live'}, {'mode': 'live', 'consent': True, 'courses': [990001]}):
            with self.assertRaises(ValueError):
                self.sync.start(body)

    def test_desktop_http_to_store_updates_repeat_failure_and_personal_state(self):
        from c1_live import DesktopReadClient
        import sqlite3
        import threading
        self.sync.config['desktop_course_scope'] = [88, 89]
        revision = [0]
        def payload(url):
            if 'profile' in url: return {'id': 42}
            if url.endswith('/courses?per_page=20'):
                return [{'id': c, 'name': 'Course ' + str(c), 'course_code': 'CS' + str(c)} for c in (88, 89)]
            cid = 88 if '/88/' in url else 89
            if '/assignments?' in url:
                rows = [{'id': 1, 'course_id': cid, 'name': 'Read paper' if not revision[0] else 'Updated requirement',
                         'html_url': f'https://canvas.example.invalid/courses/{cid}/assignments/1',
                         'description': '<p>Read and submit a PDF.</p>', 'due_at': '2026-10-25T12:00:00Z'}]
                if revision[0]: rows.append(dict(rows[0], id=2, name='New assignment'))
                return rows
            if '/calendar_events?' in url:
                return [{'id': 9001, 'context_code': 'course_88', 'title': 'CS88 Lecture', 'start_at': '2026-10-26T01:00:00Z', 'end_at': '2026-10-26T02:50:00Z', 'location_name': 'LT-1'}]
            if '/assignment_groups?' in url:
                return [{'id': 100 + cid, 'name': 'Assignments', 'group_weight': 100.0, 'position': 1}]
            return [{'id': 10, 'course_id': cid, 'title': 'Notice', 'message': '<p>Read this.</p>',
                     'posted_at': '2026-10-21T12:00:00Z'}]
        class Response:
            status = 200
            headers = {}
            def __init__(self, url): self.url = url
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def geturl(self): return self.url
            def read(self, limit): return json.dumps(payload(self.url)).encode()
        def run(start=False):
            client = DesktopReadClient('https://canvas.example.invalid')
            entered, release = threading.Event(), threading.Event()
            def opened(request, timeout):
                self.assertEqual(request.get_method(), 'GET')
                self.assertIsNone(request.data)
                if start and not entered.is_set():
                    entered.set(); self.assertTrue(release.wait(5))
                return Response(request.full_url)
            with patch('c1_live.credentials.read', return_value='synthetic-only'), patch.object(client.opener, 'open', side_effect=opened), patch('c1_live.DesktopReadClient', return_value=client):
                if start:
                    self.sync.start({'mode': 'live', 'consent': True, 'courses': [88,89]})
                    self.assertTrue(entered.wait(5))
                    self.assertEqual(self.sync.state()['status'], 'running')
                    with self.assertRaisesRegex(ValueError, 'sync_already_running'):
                        self.sync.start({'mode': 'live', 'consent': True, 'courses': [88,89]})
                    release.set(); self.sync.thread.join(10)
                else: self.sync.run('live', [88,89], client=client)
            self.assertEqual(self.sync.state()['status'], 'success')
            self.assertEqual(self.sync.state()['requests'], 10)
        run()
        key = 'course_88/assignments/1'
        self.wb.action({'action': 'task', 'key': key, 'patch': {'status': 'doing', 'note': 'Keep my note', 'personal_due': 1793000000}})
        saved = next(t for t in self.wb.store.tasks() if t['key'] == key)
        revision[0] = 1
        run(start=True)
        view = self.wb.overview()
        self.assertEqual(len(view['tasks']), 4)
        self.assertEqual(len(view['announcements']), 2)
        self.assertIn('Updated requirement', next(t for t in view['tasks'] if t['key'] == key)['title'])
        self.assertFalse(next(t for t in view['tasks'] if t['key'] == key)['deadline_authoritative'])
        with sqlite3.connect(self.root / 'history.sqlite3') as db:
            changes = db.execute('SELECT count(*) FROM changes').fetchone()[0]
        run()
        with sqlite3.connect(self.root / 'history.sqlite3') as db:
            self.assertEqual(db.execute('SELECT count(*) FROM changes').fetchone()[0], changes)
        last_success = self.sync.state()['last_live_success_at']
        client = DesktopReadClient('https://canvas.example.invalid')
        with patch('c1_live.credentials.read', return_value='synthetic-only'), patch.object(client.opener, 'open', side_effect=OSError('offline')) as opened:
            self.sync.run('live', [88,89], client=client)
            self.assertEqual(opened.call_count, 1)
        self.assertEqual(self.sync.state()['status'], 'failed')
        self.assertEqual(self.sync.state()['last_live_success_at'], last_success)
        reopened = Workbench(self.root, self.private / 'recordings', 'missing-helper')
        self.assertEqual(len(reopened.overview()['tasks']), 4)
        after = next(t for t in reopened.store.tasks() if t['key'] == key)
        for field in ('status', 'note', 'personal_due'): self.assertEqual(after[field], saved[field])

    def test_interrupted_sync_is_not_automatically_resumed(self):
        self.sync.save({'status': 'running', 'mode': 'live'})
        other = DesktopSync(self.wb)
        self.assertEqual(other.state()['status'], 'interrupted')
        self.assertIsNone(other.thread)


class ReadClientFlow(unittest.TestCase):
    def test_existing_get_client_and_bounded_next_page(self):
        from c1_live import DesktopReadClient
        calls = []
        class Response:
            status = 200
            def __init__(self, url):
                self.url = url
                self.headers = {'Link': '<https://canvas.example.invalid/api/v1/courses/88/assignments?per_page=10&page=2>; rel="next"'} if 'page=2' not in url else {}
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def geturl(self): return self.url
            def read(self, limit): return b'[{"id":1}]' if 'page=2' not in self.url else b'[{"id":2}]'
        client = DesktopReadClient('https://canvas.example.invalid')
        def opened(req, timeout):
            self.assertEqual(req.get_method(), 'GET')
            self.assertIsNone(req.data)
            calls.append(req.full_url)
            return Response(req.full_url)
        with patch('c1_live.credentials.read', return_value='synthetic-only'), patch.object(client.opener, 'open', side_effect=opened):
            rows = client.list('/api/v1/courses/88/assignments?per_page=10')
        self.assertEqual([r['id'] for r in rows], [1, 2])
        self.assertEqual(len(calls), 2)
        client.close()

    def test_failed_request_is_terminal_without_retry(self):
        from c1_live import DesktopReadClient
        client = DesktopReadClient('https://canvas.example.invalid')
        with patch('c1_live.credentials.read', return_value='synthetic-only'), patch.object(client.opener, 'open', side_effect=OSError('offline')) as opened:
            with self.assertRaises(ValueError): client.get('/api/v1/users/self/profile')
            with self.assertRaises(ValueError): client.get('/api/v1/users/self/profile')
            self.assertEqual(opened.call_count, 1)


if __name__ == '__main__':
    unittest.main()
