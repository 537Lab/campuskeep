import gzip
import http.client
import json
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import ModuleType

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
# This checkout omits assignment_workflow.py even though workbench_server imports
# it. The cache route does not call this projector, so keep this unit fixture local.
if 'assignment_workflow' not in sys.modules:
    _workflow = ModuleType('assignment_workflow')
    _workflow.project = lambda *args, **kwargs: None
    sys.modules['assignment_workflow'] = _workflow
import workbench_server


class _StateWorkbench:
    token = 'state-cache-test-token'

    def __init__(self):
        self.revision = 0
        self.state = {
            'tasks': [{'key': 'task-1', 'status': 'todo', 'title': 'Synthetic task'}],
            'activities': [{'key': 'activity-1', 'text': 'large repeated state ' * 500}],
            'local_files': {'entries': []},
            'courses': [], 'announcements': [], 'calendar_events': [], 'decks': [],
            'recent_changes': [], 'trust_coverage': {}, 'source_health': {},
            'auto_sync': {}, 'desktop_sync': {}, 'cloud_sync': {},
            'news': [{'key': 'legacy-news'}],
        }

    def _overview_fingerprint(self):
        return (self.revision,)

    def overview(self):
        return json.loads(json.dumps(self.state))

    def action(self, body):
        if body.get('action') != 'task':
            raise ValueError('unsupported_action')
        self.state['tasks'][0].update(body.get('patch') or {})
        self.revision += 1
        return {'ok': True}


class StateResponseCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wb = _StateWorkbench()
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), workbench_server.Handler)
        cls.server.wb = cls.wb
        cls.server.no_background = True
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def request(self, path, *, headers=None, body=None):
        request_headers = {'Host': '127.0.0.1:'+str(self.port)}
        request_headers.update(headers or {})
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            conn.request('POST' if body is not None else 'GET', path,
                         json.dumps(body).encode() if body is not None else None,
                         request_headers)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def setUp(self):
        self.wb.state['tasks'][0]['status'] = 'todo'
        self.wb.revision += 1
        with getattr(self.server, '_state_response_lock', threading.Lock()):
            self.server._state_epoch = getattr(self.server, '_state_epoch', 0) + 1
            getattr(self.server, '_state_response_cache', {}).clear()

    def test_compact_etag_gzip_cache_and_write_invalidation(self):
        gzip_headers = {'Accept-Encoding': 'gzip'}
        status, headers, first_gzip = self.request('/api/state?view=compact', headers=gzip_headers)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get('Content-Encoding'), 'gzip')
        etag = headers.get('ETag')
        self.assertRegex(etag or '', r'^"[0-9a-f]{16}"$')
        self.assertEqual(headers.get('Cache-Control'), 'no-cache')
        first_state = json.loads(gzip.decompress(first_gzip))
        for key in ('tasks', 'activities', 'local_files', 'courses', 'announcements',
                    'calendar_events', 'decks', 'recent_changes', 'trust_coverage',
                    'source_health', 'auto_sync', 'desktop_sync', 'cloud_sync'):
            self.assertIn(key, first_state)
        self.assertNotIn('news', first_state)

        status, headers, second_gzip = self.request(
            '/api/state?view=compact', headers=gzip_headers | {'If-None-Match': etag})
        self.assertEqual((status, second_gzip), (304, b''))
        self.assertEqual(headers.get('ETag'), etag)

        hits_before = getattr(self.server, '_state_response_cache_hits', 0)
        status, _headers, cached_gzip = self.request('/api/state?view=compact', headers=gzip_headers)
        self.assertEqual(status, 200)
        self.assertEqual(cached_gzip, first_gzip)
        self.assertGreater(getattr(self.server, '_state_response_cache_hits', 0), hits_before)

        post_headers = {
            'Origin': 'http://127.0.0.1:'+str(self.port),
            'X-Canvas-Study-Token': self.wb.token,
            'Content-Type': 'application/json',
        }
        status, _headers, _body = self.request('/api/action', headers=post_headers,
            body={'action': 'task', 'key': 'task-1', 'patch': {'status': 'done'}})
        self.assertEqual(status, 200)
        status, new_headers, new_body = self.request('/api/state?view=compact',
            headers={'If-None-Match': etag})
        self.assertEqual(status, 200)
        self.assertNotEqual(new_headers.get('ETag'), etag)
        self.assertEqual(json.loads(new_body)['tasks'][0]['status'], 'done')

    def test_full_and_compact_cache_views_are_isolated(self):
        status, _headers, full_body = self.request('/api/state')
        self.assertEqual(status, 200)
        status, _headers, compact_body = self.request('/api/state?view=compact')
        self.assertEqual(status, 200)
        full, compact = json.loads(full_body), json.loads(compact_body)
        self.assertIn('news', full)
        self.assertNotIn('news', compact)
        self.assertNotEqual(full_body, compact_body)

    def test_fingerprint_change_during_snapshot_never_caches_stale_bytes(self):
        status, old_headers, _body = self.request('/api/state?view=compact')
        self.assertEqual(status, 200)
        old_etag = old_headers['ETag']
        old_fingerprint = self.wb._overview_fingerprint()
        with self.server._state_response_lock:
            self.server._state_response_cache.clear()

        original_overview = self.wb.overview
        changed = False

        def overview_with_background_update():
            nonlocal changed
            snapshot = original_overview()
            if not changed:
                changed = True
                self.wb.state['tasks'][0]['status'] = 'latest'
                self.wb.revision += 1
            return snapshot

        self.wb.overview = overview_with_background_update
        try:
            status, _headers, stale_body = self.request('/api/state?view=compact')
        finally:
            self.wb.overview = original_overview
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(stale_body)['tasks'][0]['status'], 'todo')

        latest_fingerprint = self.wb._overview_fingerprint()
        self.assertNotEqual(old_fingerprint, latest_fingerprint)
        self.assertNotIn((self.server._state_epoch, latest_fingerprint, 'compact'),
                         self.server._state_response_cache)

        status, latest_headers, latest_body = self.request(
            '/api/state?view=compact', headers={'If-None-Match': old_etag})
        self.assertEqual(status, 200)
        self.assertNotEqual(latest_headers.get('ETag'), old_etag)
        self.assertEqual(json.loads(latest_body)['tasks'][0]['status'], 'latest')


if __name__ == '__main__':
    unittest.main()
