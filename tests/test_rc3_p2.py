"""RC3-P2 product changes only: six courses, independent failures, pagination/UI data."""
import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import test_desktop_sync as baseline
from c1_live import DesktopReadClient
COURSES = {70588:'CS5187',70590:'CS5222',70607:'CS5351',70584:'CS5481',70596:'CS5489',72512:'CS6480'}


class SixCourseFlows(unittest.TestCase):
    setUp = baseline.DesktopFlows.setUp
    tearDown = baseline.DesktopFlows.tearDown

    def collect(self, fail=None):
        origin = 'https://canvas.example.invalid'
        course_ids = list(COURSES)
        sync = self.sync
        sync.config.update(desktop_course_scope=course_ids, hide_synthetic_courses=True)
        client = DesktopReadClient(origin, budget=140, max_pages=10)
        snapshots = []
        save = sync.save
        def saved(value):
            snapshots.append(json.loads(json.dumps(value)))
            save(value)
        class Response:
            status = 200
            def __init__(self, url):
                self.url = url
                self.headers = {}
                if '/profile' in url:
                    self.payload = {'id': 42}
                elif url.endswith('/courses?per_page=20'):
                    self.payload = [{'id': cid, 'course_code': code, 'name': code} for cid, code in COURSES.items()]
                else:
                    cid = int(url.split('/courses/')[1].split('/')[0])
                    family = 'assignments' if '/assignments?' in url else 'announcements'
                    page = int(url.rsplit('page=',1)[-1]) if '&page=' in url else 1
                    self.payload = [{'id': page, 'course_id': cid, 'name': f'Work {page}',
                                     'title': f'Notice {page}', 'description': 'Read this', 'message': 'Read this',
                                     'html_url': f'{origin}/courses/{cid}/{family}/{page}'}]
                    if family == 'assignments' and (page < 3 or fail == 'limit' and cid == course_ids[1]):
                        base = url.split('&page=')[0]
                        self.headers['Link'] = f'<{base}&page={page+1}>; rel="next"'
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def geturl(self): return self.url
            def read(self,limit): return json.dumps(self.payload).encode()
        calls = []
        def opened(request, timeout):
            url = request.full_url
            calls.append(url)
            if fail in ('permission', 'auth') and f'/courses/{course_ids[1]}/assignments?' in url:
                raise HTTPError(url, 401 if fail == 'auth' else 403, 'denied', {}, io.BytesIO(b''))
            return Response(url)
        with patch('c1_live.credentials.read', return_value='synthetic-only'), patch.object(client.opener, 'open', side_effect=opened), patch('c1_live.DesktopReadClient', return_value=client), patch.object(sync, 'save', side_effect=saved):
            sync.start({'mode': 'live', 'courses': course_ids, 'consent': True})
            sync.thread.join(10)
            self.assertFalse(sync.thread.is_alive())
        return sync.state(), snapshots, calls

    def test_six_uncached_courses_and_three_page_progress(self):
        state, snapshots, calls = self.collect()
        self.assertEqual(state['status'], 'success')
        self.assertEqual(state['courses'], 6)
        self.assertTrue(state['pagination_complete'])
        self.assertEqual(len(calls), 27)
        self.assertTrue(any('第 3 页' in s['message'] for s in snapshots))
        view = self.sync.project(self.wb.overview())
        self.assertEqual(len(view['courses']), 6)
        self.assertEqual(len(view['tasks']), 18)
        self.assertEqual(len(view['announcements']), 6)
        self.assertTrue(all(r['pages']['assignments']['complete'] for r in state['course_results'].values()))
        with self.assertRaises(ValueError):
            self.sync.start({'mode':'live','courses':list(COURSES)})

    def test_course_permission_failure_keeps_prior_data_and_updates_five_others(self):
        self.collect()
        key = 'course_70590/assignments/1'
        self.wb.action({'action':'task','key':key,'patch':{'status':'doing','note':'Keep this'}})
        state, _, calls = self.collect('permission')
        self.assertEqual(state['status'], 'partial')
        self.assertEqual(state['courses'], 5)
        self.assertFalse(state['pagination_complete'])
        self.assertIn('访问权限', state['course_results']['70590']['message'])
        task = next(t for t in self.wb.overview()['tasks'] if t['key'] == key)
        self.assertEqual(task['note'], 'Keep this')
        self.assertEqual(task['status'], 'doing')
        self.assertEqual(state['course_results']['72512']['status'], 'success')
        self.assertEqual(len([u for u in calls if '/70590/assignments?' in u]), 1)

    def test_page_limit_is_visible_and_other_courses_complete(self):
        state, _, _ = self.collect('limit')
        self.assertEqual(state['status'], 'partial')
        result = state['course_results']['70590']
        self.assertIn('页数上限', result['message'])
        self.assertEqual(result['pages']['assignments']['pages'], 10)
        self.assertFalse(result['pages']['assignments']['complete'])
        self.assertEqual(state['course_results']['72512']['status'], 'success')

    def test_authentication_failure_stops_without_saving_or_retrying(self):
        state, _, calls = self.collect('auth')
        self.assertEqual(state['status'], 'failed')
        self.assertEqual(len(calls), 7)
        self.assertFalse(any('/70607/' in u for u in calls))
        self.assertIn('登录已失效', state['message'])
        self.assertEqual(self.wb.overview()['tasks'], [])

    def test_synthetic_hidden_without_removing_saved_records(self):
        self.sync.start({'mode':'mock'})
        self.sync.thread.join(10)
        before = self.wb.overview()
        self.assertEqual(len(before['tasks']), 4)
        self.sync.config['hide_synthetic_courses'] = True
        view = self.sync.project(self.wb.overview())
        self.assertEqual(len(view['courses']), 0)
        for name in ('tasks','news','announcements','news_timeline'):
            self.assertEqual(view[name], [], name)
        self.assertEqual(len(self.wb.overview()['tasks']), 4)


if __name__ == '__main__': unittest.main()
