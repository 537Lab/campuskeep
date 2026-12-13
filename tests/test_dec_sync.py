"""Synthetic pagination, incremental and recovery regressions; no external I/O."""
import io
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlsplit

from sync import API, Failure, Store, Sync
from desktop_sync import DesktopSync
from workbench_store import Store as PersonalStore

ORIGIN = 'https://canvas.example.invalid'
OLD = '2035-01-01T00:00:00+00:00'


class OfflineCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.root = self.home / 'data'
        config = self.home / 'config.json'
        config.write_text(json.dumps(dict(canvas_url=ORIGIN, data_root=str(self.root),
                                         cloud_adapter={'type': 'disabled'}, rc_offline=True, rc2_desktop=True)))
        env = patch.dict(os.environ, HOME=str(self.home), CAMPUSKEEP_CONFIG=str(config))
        env.start(); self.addCleanup(env.stop)
        for target in ('socket.create_connection', 'socket.socket.connect', 'socket.getaddrinfo',
                       'subprocess.Popen', 'sync.credential', 'keychain_setup.read_canvas'):
            guard = patch(target, side_effect=AssertionError('external operation forbidden'))
            guard.start(); self.addCleanup(guard.stop)
        power = patch('sync.ensure_awake', return_value=None)
        power.start(); self.addCleanup(power.stop)
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)


class Response(io.BytesIO):
    def __init__(self, payload, link=''):
        super().__init__(json.dumps(payload).encode())
        self.headers = {'Link': link}


class Pagination(OfflineCase):
    def api(self, responses):
        api = API(ORIGIN, 'synthetic-only')
        request = patch.object(api, 'request', side_effect=responses)
        self.opened = request.start(); self.addCleanup(request.stop)
        return api

    def test_empty_first_page_then_object_preserves_prior_records(self):
        self.store.ingest('course_1', 'assignments', [{'id': 1, 'name': 'Retain'}], OLD)
        next_url = ORIGIN + '/api/v1/courses/1/assignments?page=2'
        api = self.api([Response([], '<' + next_url + '>; rel="next"'),
                        Response({'id': 2, 'name': 'Wrong shape'})])
        worker = Sync({}, api, self.store)
        self.assertIsNone(worker.fetch('course_1', 'assignments', 'courses/1/assignments'))
        self.assertEqual(self.store.objects('course_1', 'assignments'), [{'id': 1, 'name': 'Retain'}])
        self.assertEqual(worker.errors, [('course_1', 'assignments', 'pagination_shape_changed')])
        self.assertEqual(self.store.db.execute('select count(*) from observations').fetchone()[0], 1)

    def test_single_object_cannot_ignore_next_link(self):
        api = self.api([Response({'id': 1}, '<' + ORIGIN + '/api/v1/courses/1?page=2>; rel="next"')])
        with self.assertRaisesRegex(Failure, 'pagination_shape_changed'):
            api.get('courses/1')

    def test_malformed_next_link_never_certifies_a_partial_list(self):
        api = self.api([Response([{'id': 1}], '<missing-end; rel="next"')])
        with self.assertRaisesRegex(Failure, 'pagination_link_invalid'):
            api.get('courses')

    def test_link_parameters_and_relation_tokens_still_collect_all_pages(self):
        next_url = ORIGIN + '/api/v1/courses?page=2'
        api = self.api([Response([{'id': 1}], '<' + next_url + '>; type="application/json"; rel="next last"'),
                        Response([{'id': 2}])])
        self.assertEqual(api.get('courses'), [{'id': 1}, {'id': 2}])
        self.assertEqual(self.opened.call_count, 2)

    def test_duplicate_next_links_are_rejected(self):
        link = ', '.join('<' + ORIGIN + '/api/v1/courses?page=' + str(n) + '>; rel="next"' for n in (2, 3))
        api = self.api([Response([{'id': 1}], link), Response([{'id': 2}])])
        with self.assertRaisesRegex(Failure, 'pagination_link_invalid'):
            api.get('courses')

    def test_second_page_failure_is_atomic_and_exact_retry_is_idempotent(self):
        self.store.ingest('course_1', 'assignments', [{'id': 1, 'name': 'Before'}], OLD)
        next_url = ORIGIN + '/api/v1/courses/1/assignments?page=2'
        api = self.api([Response([{'id': 1, 'name': 'After'}], '<' + next_url + '>; rel="next"'),
                        Failure('HTTP_503')])
        worker = Sync({}, api, self.store)
        self.assertIsNone(worker.fetch('course_1', 'assignments', 'courses/1/assignments'))
        self.assertEqual(self.store.objects('course_1', 'assignments')[0]['name'], 'Before')
        with patch.object(api, 'request', side_effect=[Response([{'id': 1, 'name': 'After'}]),
                                                     Response([{'id': 1, 'name': 'After'}])]):
            for _ in range(2):
                Sync({}, api, self.store).fetch('course_1', 'assignments', 'courses/1/assignments')
        self.assertEqual(self.store.db.execute('select count(*) from changes').fetchone()[0], 2)


class Resume(OfflineCase):
    def test_checkpoint_is_bound_to_source_account_and_collection_mode(self):
        metadata = {'id': 1, 'name': 'Unchanged shared course'}
        first = Sync({}, SimpleNamespace(base=ORIGIN), self.store, resume=True)
        first.user_id = 11
        collected = []
        first.scope_work('course_1', metadata, lambda: collected.append('first'))
        same = Sync({}, SimpleNamespace(base=ORIGIN), self.store, resume=True)
        same.user_id = 11
        same.scope_work('course_1', metadata, lambda: collected.append('duplicate'))
        self.assertEqual(same.checkpoint.reused, 1)
        for principal, origin, metadata_only in ((22, ORIGIN, False),
                                               (22, 'https://other.example.invalid', False),
                                               (22, 'https://other.example.invalid', True)):
            worker = Sync({}, SimpleNamespace(base=origin), self.store, resume=True, metadata_only=metadata_only)
            worker.user_id = principal
            worker.scope_work('course_1', metadata, lambda: collected.append('fresh'))
            self.assertEqual(worker.checkpoint.reused, 0)
        self.assertEqual(collected, ['first', 'fresh', 'fresh', 'fresh'])

    def test_changed_enrollment_recollects_instead_of_reusing_old_membership(self):
        first = Sync({}, SimpleNamespace(base=ORIGIN), self.store, resume=True)
        first.user_id = 11
        first.enrollments = [{'id': 7, 'course_id': 1, 'course_section_id': 3}]
        first.scope_work('course_1', {'id': 1}, lambda: None)
        second = Sync({}, SimpleNamespace(base=ORIGIN), self.store, resume=True)
        second.user_id = 11
        second.enrollments = [{'id': 7, 'course_id': 1, 'course_section_id': 4}]
        collected = []
        second.scope_work('course_1', {'id': 1}, lambda: collected.append(True))
        self.assertEqual(collected, [True])
        self.assertEqual(second.checkpoint.reused, 0)

    def test_interrupted_recollection_invalidates_checkpoint_before_work(self):
        from power_state import Deferred
        worker = Sync({}, SimpleNamespace(base=ORIGIN), self.store, resume=True)
        worker.scope_work('course_1', {'id': 1, 'name': 'Before'}, lambda: None)
        def interrupted():
            raise Deferred('synthetic interruption')
        with self.assertRaises(Deferred):
            worker.scope_work('course_1', {'id': 1, 'name': 'After'}, interrupted)
        restarted = Sync({}, SimpleNamespace(base=ORIGIN), self.store, resume=True)
        collected = []
        restarted.scope_work('course_1', {'id': 1, 'name': 'Before'}, lambda: collected.append(True))
        self.assertEqual(collected, [True])
        self.assertEqual(restarted.checkpoint.reused, 0)

    def test_failed_upstream_enrollments_cannot_checkpoint_course_as_complete(self):
        class CourseAPI:
            base = ORIGIN
            def get(self, path, params=None):
                return {'id': 1} if path == 'courses/1' else []
        worker = Sync({}, CourseAPI(), self.store, resume=True, metadata_only=True)
        worker.scope_work('course_1', {'id': 1}, lambda: worker.course({'id': 1}))
        self.assertNotIn('course_1', worker.checkpoint.data['scopes'])
        self.assertIn(('course_1', 'enrollments', 'upstream_own_enrollments_failed'), worker.errors)


class SyntheticClient:
    def __init__(self, courses=(1,), fail=None, calendar=()):
        self.courses, self.fail, self.calendar = courses, fail, list(calendar)
        self.used = 0
        self.terminal = False
        self.receipts = []
        self.progress = None

    def get(self, path):
        self.used += 1
        return {'data': {'id': 42}}

    def list(self, path):
        self.used += 1
        if self.fail:
            failure = self.fail(path)
            if failure:
                raise ValueError(failure)
        if path.startswith('/api/v1/courses?'):
            rows = [{'id': cid, 'name': 'Course ' + str(cid)} for cid in self.courses]
        elif path.startswith('/api/v1/calendar_events?'):
            rows = self.calendar
        elif '/assignments?' in path:
            cid = int(path.split('/courses/')[1].split('/')[0])
            rows = [{'id': cid, 'course_id': cid, 'name': 'Task'}]
        else:
            rows = []
        from sync import now
        observed = now()
        self.last_pages = [{'observed_at': observed}]
        self.row_observations = {row['id']: observed for row in rows}
        if self.progress:
            self.progress(1, len(rows))
        return rows

    def close(self):
        pass


class Desktop(OfflineCase):
    def setUp(self):
        super().setUp()
        self.wb = SimpleNamespace(root=self.root, lock=threading.RLock(),
                                  store=PersonalStore(self.root), feed_cache=(None, []))
        self.desktop = DesktopSync(self.wb)
        self.desktop.label = lambda cid: str(cid)
        self.wb.store.set_setting('desktop_selected_courses', [1, 2])

    def calendar_rows(self):
        return self.store.db.execute('select id,state,last_seen from objects where kind="calendar_events" order by id').fetchall()

    def seed_calendar(self):
        events = [{'id': cid, 'context_code': 'course_' + str(cid), 'title': 'Event'} for cid in (1, 2)]
        self.store.ingest('account', 'calendar_events', events, OLD)

    def test_filtered_calendar_never_marks_unqueried_course_missing(self):
        self.seed_calendar()
        self.desktop.run('live', [1], SyntheticClient(calendar=[{'id': 1, 'context_code': 'course_1', 'title': 'Updated'}]))
        self.assertEqual(self.desktop.state()['status'], 'success')
        self.assertEqual(self.calendar_rows()[1], ('2', 'visible', OLD))
        self.assertEqual(self.store.db.execute('select complete from observation_coverage where kind="calendar_events" order by rowid desc limit 1').fetchone()[0], 0)

    def test_partial_course_failure_preserves_failed_courses_calendar(self):
        self.seed_calendar()
        fail = lambda path: 'canvas_permission_failed' if '/courses/2/assignments?' in path else None
        self.desktop.run('live', [1, 2], SyntheticClient(courses=(1, 2), fail=fail,
                         calendar=[{'id': 1, 'context_code': 'course_1', 'title': 'Updated'}]))
        self.assertEqual(self.desktop.state()['status'], 'partial')
        self.assertEqual(self.calendar_rows()[1], ('2', 'visible', OLD))

    def test_empty_calendar_success_reconciles_only_queried_context(self):
        self.seed_calendar()
        self.desktop.run('live', [1], SyntheticClient())
        self.assertEqual(self.desktop.state()['status'], 'success')
        self.assertEqual(self.calendar_rows(), [('1', 'missing', OLD), ('2', 'visible', OLD)])
        self.assertEqual(self.store.db.execute('select count(*) from observations where kind="calendar_events"').fetchone()[0], 2)

    def test_calendar_failure_retains_prior_rows_and_observation_time(self):
        self.seed_calendar()
        fail = lambda path: 'canvas_network_failed' if '/calendar_events?' in path else None
        self.desktop.run('live', [1], SyntheticClient(fail=fail))
        self.assertEqual(self.calendar_rows(), [('1', 'visible', OLD), ('2', 'visible', OLD)])
        self.assertEqual(self.store.db.execute('select count(*) from observations where kind="calendar_events"').fetchone()[0], 1)

    def test_empty_assignment_groups_success_retires_stale_weight(self):
        self.store.ingest('course_1', 'assignment_groups', [{'id': 7, 'name': 'Old group', 'group_weight': 80}], OLD)
        self.desktop.run('live', [1], SyntheticClient())
        self.assertEqual(self.desktop.state()['status'], 'success')
        self.assertEqual(self.store.objects('course_1', 'assignment_groups'), [])
        self.assertEqual(self.store.db.execute('select state from objects where kind="assignment_groups"').fetchone()[0], 'missing')

    def test_assignment_groups_failure_keeps_prior_weight(self):
        group = {'id': 7, 'name': 'Old group', 'group_weight': 80}
        self.store.ingest('course_1', 'assignment_groups', [group], OLD)
        fail = lambda path: 'canvas_permission_failed' if '/assignment_groups?' in path else None
        self.desktop.run('live', [1], SyntheticClient(fail=fail))
        self.assertEqual(self.store.objects('course_1', 'assignment_groups'), [group])
        self.assertEqual(self.store.db.execute('select last_seen from objects where kind="assignment_groups"').fetchone()[0], OLD)

    def test_failed_calendar_commit_rolls_back_missing_and_changes(self):
        self.seed_calendar()
        self.store.db.execute('''CREATE TRIGGER reject_calendar BEFORE INSERT ON observations
            WHEN NEW.kind='calendar_events' AND NEW.run != '2035-01-01T00:00:00+00:00'
            BEGIN SELECT RAISE(ABORT, 'synthetic disk failure'); END''')
        self.store.db.commit()
        self.desktop.run('live', [1], SyntheticClient())
        self.assertEqual(self.calendar_rows(), [('1', 'visible', OLD), ('2', 'visible', OLD)])
        self.assertEqual(self.store.db.execute('select count(*) from changes where kind="calendar_events"').fetchone()[0], 2)

    def test_failed_course_save_rolls_back_families_and_keeps_last_success(self):
        original = {'id': 1, 'name': 'Before'}
        self.store.ingest('course_1', 'assignments', [original], OLD)
        self.desktop.save({'status': 'success', 'last_live_success_at': OLD})
        self.store.db.execute('''CREATE TRIGGER reject_notice BEFORE INSERT ON observations
            WHEN NEW.kind='announcements'
            BEGIN SELECT RAISE(ABORT, 'synthetic disk failure'); END''')
        self.store.db.commit()
        self.desktop.run('live', [1], SyntheticClient())
        state = self.desktop.state()
        self.assertEqual(state['status'], 'failed')
        self.assertFalse(state['retryable'])
        self.assertEqual(state['last_live_success_at'], OLD)
        self.assertEqual(self.store.objects('course_1', 'assignments'), [original])
        self.assertEqual(self.store.db.execute('select count(*) from observations').fetchone()[0], 2)
        self.assertNotIn('course_1', json.loads((self.root/'SYNC_CHECKPOINT.json').read_text())['scopes'])

    def test_http_second_page_failure_keeps_course_then_retry_commits_once(self):
        from c1_live import DesktopReadClient
        original = [{'id': 1, 'course_id': 1, 'name': 'Before'}]
        self.store.ingest('course_1', 'assignments', original, OLD)
        self.desktop.save({'status': 'success', 'last_live_success_at': OLD})
        key = 'course_1/assignments/1'
        personal = {'status': 'doing', 'note': 'Keep my work'}
        self.wb.store.save_state(key, personal)
        failures = [True]
        class WireResponse(Response):
            status = 200
            def __init__(self, url, payload, link=''):
                self.url = url
                super().__init__(payload, link)
            def geturl(self):
                return self.url
        def opened(request, timeout):
            url = request.full_url
            path = urlsplit(url).path
            link = ''
            if path.endswith('/profile'):
                payload = {'id': 42}
            elif path == '/api/v1/courses':
                payload = [{'id': 1, 'name': 'One'}, {'id': 2, 'name': 'Two'}]
            elif path.endswith('/assignments'):
                cid = int(path.split('/courses/')[1].split('/')[0])
                if cid == 1 and '&page=2' in url:
                    if failures[0]:
                        raise HTTPError(url, 503, 'synthetic', {}, io.BytesIO())
                    payload = [{'id': 3, 'course_id': 1, 'name': 'Second page'}]
                else:
                    payload = [{'id': cid, 'course_id': cid, 'name': 'After'}]
                    if cid == 1:
                        link = '<' + url + '&page=2>; rel="next"'
            else:
                payload = []
            return WireResponse(url, payload, link)
        def run():
            client = DesktopReadClient(ORIGIN, budget=140, max_pages=10)
            with patch('c1_live.credentials.read_canvas', return_value='synthetic-only'), \
                    patch.object(client.opener, 'open', side_effect=opened):
                self.desktop.run('live', [1, 2], client)
        run()
        state = self.desktop.state()
        self.assertEqual(state['status'], 'partial')
        self.assertTrue(state['retryable'])
        self.assertFalse(state['course_results']['1']['pages']['assignments']['complete'])
        self.assertEqual(state['last_live_success_at'], OLD)
        self.assertEqual(self.store.objects('course_1', 'assignments'), original)
        self.assertEqual(self.store.objects('course_2', 'assignments')[0]['name'], 'After')
        failures[0] = False
        run()
        self.assertEqual(self.desktop.state()['status'], 'success')
        self.assertEqual({row['id'] for row in self.store.objects('course_1', 'assignments')}, {1, 3})
        events = self.store.db.execute('select count(*) from changes').fetchone()[0]
        run()
        self.assertEqual(self.store.db.execute('select count(*) from changes').fetchone()[0], events)
        self.assertEqual(self.wb.store.task_states()[key], personal)

    def test_timeout_keeps_failed_course_and_commits_other_course_then_recovers(self):
        self.store.ingest('course_1', 'assignments', [{'id': 1, 'name': 'Keep old'}], OLD)
        key = 'course_1/assignments/1'
        personal = {'status': 'doing', 'note': 'Keep my plan'}
        self.wb.store.save_state(key, personal)
        fail = lambda path: 'canvas_timeout' if '/courses/1/assignments?' in path else None
        self.desktop.run('live', [1, 2], SyntheticClient(courses=(1, 2), fail=fail))
        state = self.desktop.state()
        self.assertEqual(state['status'], 'partial')
        self.assertTrue(state['retryable'])
        self.assertEqual(state['course_results']['1']['failure_code'], 'canvas_timeout')
        self.assertEqual(self.store.objects('course_1', 'assignments')[0]['name'], 'Keep old')
        self.assertEqual(self.store.objects('course_2', 'assignments')[0]['name'], 'Task')
        self.desktop.run('live', [1, 2], SyntheticClient(courses=(1, 2)))
        self.assertEqual(self.desktop.state()['status'], 'success')
        self.assertFalse(self.desktop.state()['retryable'])
        self.assertEqual(self.wb.store.task_states()[key], personal)


if __name__ == '__main__':
    unittest.main()
