"""Synthetic offline regressions for desktop projections and snapshot caches."""
import ast
import copy
import io
import json
import os
from pathlib import Path
import sqlite3
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

# Reuse the existing cache fixture's explicit shim for the excluded workflow
# projector. None of these cases claims to validate that excluded module.
import test_state_perf_cache
import workbench_server as server
import workbench_store as store_module
from source_runtime import read_object
from desktop_sync import DesktopSync
from product_experience import project as experience_project
from study_briefs import atomic, cache_path
from study_policy import content_hash
import tempfile


class RuntimeProjectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='dec-runtime-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / 'data'
        self.root.mkdir()
        self.index = self.root / 'assistant_shared/STUDY_INDEX.json'
        self.index.parent.mkdir()
        self.item = {'key': 'course_1/announcements/2', 'kind': 'announcements',
                     'title': 'Synthetic notice', 'text': 'Read this notice.',
                     'course': 'SYN1001'}
        self.index.write_text(json.dumps({'items': [self.item], 'courses': [
            {'scope': 'course_1', 'course': 'SYN1001', 'course_name': 'Source name'}]}))
        self.wb = server.Workbench(self.root, self.root / 'recordings', 'missing')
        self.wb.recordings_snapshot = lambda: {'rows': [], 'error': None, 'state': 'disabled'}
        self.history = sqlite3.connect(self.root / 'history.sqlite3')
        self.history.execute('create table objects(scope,kind,id,body,hash,last_seen,first_missing,state,reason)')
        self.history.execute('create table downloads(scope,id,version,path,hash)')
        self.history.commit()
        self.addCleanup(self.history.close)
        self.wb.news = lambda: []

    def overview(self):
        with patch.object(server, 'build_timeline', return_value=[]):
            return self.wb.overview()

    def runtime_function(self, name, **values):
        # Compile an existing nested function so excluded configure dependencies
        # are unnecessary; this executes the current production function body.
        import rc_runtime
        tree = ast.parse(Path(rc_runtime.__file__).read_text())
        configure = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'configure')
        function = next(n for n in configure.body if isinstance(n, ast.FunctionDef) and n.name == name)
        scope = dict(vars(rc_runtime), wb=self.wb, **values)
        exec(compile(ast.Module(body=[function], type_ignores=[]), rc_runtime.__file__, 'exec'), scope)
        return scope[name]

    def request(self, wb, *, state_server=None, method='GET', path='/api/state', body=None):
        handler = server.Handler.__new__(server.Handler)
        handler.server = state_server or SimpleNamespace(wb=wb, server_port=18474)
        handler.path = path
        handler.headers = {'Host': '127.0.0.1:18474', 'Origin': 'http://127.0.0.1:18474',
                           'X-Canvas-Study-Token': wb.token}
        handler.wfile = io.BytesIO()
        handler.send_header = lambda *args: None
        handler.end_headers = lambda: None
        handler.send_response = lambda status: setattr(handler, 'response_status', status)
        if body is not None:
            raw = json.dumps(body).encode()
            handler.rfile = io.BytesIO(raw)
            handler.headers['Content-Length'] = str(len(raw))
        getattr(handler, 'do_' + method)()
        return handler.response_status, json.loads(handler.wfile.getvalue())

    def test_source_index_returns_isolated_nested_rows(self):
        first, status = store_module.source_index(self.index)
        first['courses'][0]['course_name'] = 'Projected name'
        first['items'][0]['text'] = 'Mutated in memory'
        status['status'] = 'UNAVAILABLE'
        second, current = store_module.source_index(self.index)
        self.assertEqual(second['courses'][0]['course_name'], 'Source name')
        self.assertEqual(second['items'][0]['text'], self.item['text'])
        self.assertEqual(current['status'], 'AVAILABLE')

    def test_index_cache_respects_reader_rejection_after_hardlink(self):
        self.assertEqual(store_module.source_index(self.index)[1]['status'], 'AVAILABLE')
        os.link(self.index, self.root / 'linked-index.json')
        self.assertEqual(read_object(self.index), {})
        self.assertEqual(store_module.source_index(self.index)[1]['status'], 'UNAVAILABLE')

    def test_desktop_projection_cannot_change_cached_source_course(self):
        self.wb.store.set_setting('desktop_selected_courses', [1])
        self.wb.store.set_setting('desktop_discovery', {'courses': [
            {'id': 1, 'code': 'SYN1001', 'name': 'Discovery name'}]})
        (self.root.parent / 'config.json').write_text(json.dumps({'rc2_desktop': False}))
        desktop = DesktopSync(self.wb)
        first = desktop.project(self.overview())
        self.assertEqual(first['courses'][0]['course_name'], 'Discovery name')
        self.assertEqual(self.overview()['courses'][0]['course_name'], 'Source name')
        self.assertEqual(store_module.source_index(self.index)[0]['courses'][0]['course_name'], 'Source name')

    def test_activity_projection_does_not_accumulate_cached_changes(self):
        key = self.wb.store.add_task({'title': 'Synthetic task'})
        first = self.overview()
        change = {'id': 'change-1', 'key': key, 'kind': 'assignments',
                  'labels': ['Synthetic change'], 'event': 'updated',
                  'at': '2030-01-01T00:00:00Z', 'read': False}
        first['recent_changes'] = [change]
        experience_project(self.wb, first)
        second = self.overview()
        second['recent_changes'] = [change]
        experience_project(self.wb, second)
        self.assertEqual(second['activities'][0]['change_ids'], ['change-1'])
        self.assertEqual(len(second['activities'][0]['source_changes']), 1)
        self.assertEqual(second['activities'][0]['signature'], first['activities'][0]['signature'])
        second = self.overview()
        self.assertEqual(second['tasks'][0]['kind'], 'manual')
        self.assertNotIn('source_changes', second['tasks'][0])
        self.assertEqual(second['tasks'][0]['key'], key)

    def test_brief_and_generation_file_changes_refresh_overview(self):
        self.assertIsNone(self.overview()['announcements'][0]['brief'])
        value = {'source_hash': content_hash(self.item), 'status': 'ready',
                 'title_zh': '合成公告', 'summary_zh': '合成摘要', 'steps': []}
        atomic(cache_path(self.root, self.item), value)
        self.assertEqual(self.overview()['announcements'][0]['brief'], value)
        (self.root / 'RUN_RESULT.json').write_text(json.dumps({'status': 'running'}))
        self.assertEqual(self.overview()['health']['RUN_RESULT']['status'], 'running')

    def test_warm_overview_reuses_catalog_and_source_parse(self):
        with patch.object(server, 'Catalog', wraps=server.Catalog) as catalog, \
                patch.object(store_module, 'read_object', wraps=read_object) as reader:
            self.overview()
            self.overview()
            self.assertEqual(catalog.call_count, 1)
            self.assertEqual(reader.call_count, 1)

    def test_http_cache_expires_without_source_file_change(self):
        wb = test_state_perf_cache._StateWorkbench()
        http = SimpleNamespace(wb=wb, server_port=18474)
        with patch.object(server.time, 'monotonic', return_value=100):
            self.assertEqual(self.request(wb, state_server=http)[1]['tasks'][0]['status'], 'todo')
        wb.state['tasks'][0]['status'] = 'background update'
        with patch.object(server.time, 'monotonic', return_value=161):
            self.assertEqual(self.request(wb, state_server=http)[1]['tasks'][0]['status'], 'background update')

    def test_successful_post_invalidates_overview_after_action_read(self):
        wb = SimpleNamespace(token='synthetic-token', lock=threading.RLock(), _overview_cache=None)
        def action(_body):
            # A wrapper may read overview before committing a file-only write.
            wb._overview_cache = ('old source', 100, {'old': True})
            return {'ok': True}
        wb.action = action
        self.assertEqual(self.request(wb, method='POST', path='/api/action', body={'action': 'synthetic'})[0], 200)
        self.assertIsNone(wb._overview_cache)

    def test_failed_post_after_partial_write_invalidates_cached_state(self):
        wb = test_state_perf_cache._StateWorkbench()
        http = SimpleNamespace(wb=wb, server_port=18474)
        self.request(wb, state_server=http)
        def action(_body):
            wb.state['tasks'][0]['status'] = 'committed before export failure'
            raise OSError('synthetic export failure')
        wb.action = action
        self.assertEqual(self.request(wb, state_server=http, method='POST', path='/api/action', body={'action': 'synthetic'})[0], 400)
        self.assertEqual(self.request(wb, state_server=http)[1]['tasks'][0]['status'],
                         'committed before export failure')

    def test_runtime_progress_changes_http_fingerprint_immediately(self):
        progress = {'file_download': {'status': 'running'}}
        fingerprint = self.runtime_function('state_response_fingerprint',
                                             live_status=lambda: copy.deepcopy(progress))
        before = fingerprint()
        progress['file_download']['status'] = 'success'
        self.assertNotEqual(fingerprint(), before)

    def test_compact_preserves_false_zero_submission_and_announcement_data(self):
        canvas = {'state': 'unknown', 'current': False, 'received': False,
                  'label': 'Historical observation', 'reason': 'stale',
                  'raw': {'score': 0, 'excused': False, 'unused': 'large audit'}}
        announcement = dict(self.item, local_files={'entries': [{'key': 'attachment'}]},
                            ai_summary={'status': 'ready'}, read=False)
        full = {'activities': [], 'tasks': [{'canvas_status': canvas}],
                'announcements': [announcement], 'local_files': {'entries': [
                    {'key': 'empty-file', 'size': 0, 'favorite': False}]}}
        original = copy.deepcopy(full)
        compact = server.compact_state_view(full)
        self.assertEqual(compact['tasks'][0]['canvas_status']['current'], False)
        self.assertEqual(compact['tasks'][0]['canvas_status']['label'], canvas['label'])
        self.assertEqual(compact['tasks'][0]['canvas_status']['raw']['score'], 0)
        self.assertNotIn('unused', compact['tasks'][0]['canvas_status']['raw'])
        self.assertEqual(compact['announcements'][0], announcement)
        self.assertEqual(compact['local_files']['entries'][0]['size'], 0)
        self.assertIs(compact['local_files']['entries'][0]['favorite'], False)
        self.assertEqual(full, original)

    def test_calendar_projection_filters_removed_unselected_and_duplicate_events_without_truncation(self):
        for number in range(405):
            event = {'id': number, 'title': f'Synthetic event {number}', 'context_code': 'course_1',
                     'start_at': '2030-01-01T09:00:00Z'}
            self.history.execute('insert into objects values(?,?,?,?,?,?,?,?,?)',
                ('account', 'calendar_events', str(number), json.dumps(event), '', '2030-01-01', None, 'visible', ''))
        for scope, number, state, context in [('course_1', 0, 'visible', 'course_1'),
                ('account', 900, 'missing', 'course_1'), ('account', 901, 'deleted', 'course_1'),
                ('account', 902, 'visible', 'course_2')]:
            event = {'id': number, 'title': f'Synthetic event {number}', 'context_code': context,
                     'start_at': '2030-01-01T09:00:00Z'}
            self.history.execute('insert into objects values(?,?,?,?,?,?,?,?,?)',
                (scope, 'calendar_events', str(number), json.dumps(event), '', '2030-01-01', None, state, ''))
        self.history.commit()
        # Execute the production nested projector without configure's excluded
        # AI/OAuth dependencies or notifier threads. All local SQL stays real.
        base = {'tasks': [], 'courses': [{'scope': 'course_1'}]}
        state = lambda: {}
        identity = lambda view: view
        overview = self.runtime_function('overview', original_overview=lambda: copy.deepcopy(base),
                     daily=SimpleNamespace(project=identity), desktop=SimpleNamespace(project=identity),
                     desktop_state=state, files=SimpleNamespace(state=state), download=SimpleNamespace(state=state),
                     cloud_snapshot=state, updater=SimpleNamespace(snapshot=state),
                     legacy=SimpleNamespace(status=state),
                     notifier=SimpleNamespace(enabled=lambda: False, recent_events=lambda: []))
        self.wb.ai_organizer = SimpleNamespace(project=identity)
        with patch('app_channels.runtime_info', return_value={}), patch('storage_location.storage_snapshot', return_value={}):
            view = overview()
        expected = {str(i) for i in range(405)}
        self.assertEqual({str(r['id']) for r in view['calendar_events']}, expected)
        self.assertEqual(len(view['calendar_events']), 405)
        self.assertEqual(len(view['timetable']['canvas_events']), 405)


if __name__ == '__main__':
    unittest.main()
