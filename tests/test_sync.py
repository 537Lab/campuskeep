import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(ROOT))

import sync
from sync import Failure, Store, Sync, canvas_file_references

# These tests exercise only fake API responses and a temporary data directory.
sync.ensure_awake = lambda: None


class MemoryResponse:
    def __init__(self, body, content_type='application/zip'):
        self.stream = io.BytesIO(body)
        self.headers = {'Content-Type': content_type}
    def __enter__(self): return self
    def __exit__(self, *args): self.stream.close()
    def read(self, size=-1): return self.stream.read(size)


class FakeAPI:
    base = 'https://canvas.example'
    def __init__(self, fail_file=False):
        self.fail_file = fail_file
        self.paths = []
        self.payload = b'course attachment bytes'
    def get(self, path, params=None):
        self.paths.append(path)
        if path == 'courses/42/assignments/81':
            return {'id': 81, 'description': (
                '<p><a class="instructure_file_link" '
                'href="/courses/42/files/7001/download?wrap=1" '
                'data-api-endpoint="https://canvas.example/api/v1/courses/42/files/7001" '
                'data-api-returntype="File">Lab.zip</a></p>')}
        if path == 'courses/42/files/7001':
            if self.fail_file: raise Failure('HTTP_403')
            return {'id': 7001, 'filename': 'Lab.zip', 'display_name': 'Lab.zip',
                    'size': len(self.payload), 'updated_at': '2035-05-01T00:00:00Z',
                    'url': 'https://canvas.example/download/7001?signature=temporary'}
        raise AssertionError('Unexpected API path: '+path)
    def request(self, url, download=False):
        if not download or not url.startswith('https://'):
            raise AssertionError('Expected an HTTPS attachment download')
        return MemoryResponse(self.payload)


class ReferencedCanvasFiles(unittest.TestCase):
    def test_extracts_course_scoped_canvas_file_and_rejects_other_origins_or_courses(self):
        data = {'description': (
            '<a href="/courses/42/files/7001/download?wrap=1">same course</a>'
            '<a href="https://canvas.example/courses/43/files/7002/download">other course</a>'
            '<a href="https://outside.example/courses/42/files/7003/download">external</a>'
            '<img src="http://canvas.example/courses/42/files/7004/preview">'
            '<a href="javascript:/courses/42/files/7005/download">unsafe scheme</a>')}
        self.assertEqual(canvas_file_references(data, '42', FakeAPI.base), {'7001'})

    def test_assignment_reference_fetches_course_file_metadata_and_downloads(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp))
            api = FakeAPI()
            worker = Sync({}, api, store)
            worker.fetch('course_42', 'assignment_81', 'courses/42/assignments/81')

            self.assertIn('courses/42/files/7001', api.paths)
            saved = store.db.execute(
                'SELECT path FROM downloads WHERE scope=? AND id=?', ('course_42', '7001')
            ).fetchone()
            self.assertIsNotNone(saved)
            self.assertEqual(Path(saved[0]).read_bytes(), api.payload)
            row = store.db.execute(
                'SELECT state,first_missing FROM objects WHERE scope=? AND kind=? AND id=?',
                ('course_42', 'referenced_file_7001', '7001')
            ).fetchone()
            self.assertEqual(row, ('visible', None))
            store.db.close()

    def test_denied_reference_lookup_keeps_content_and_does_not_mark_file_deleted(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first_api = FakeAPI()
            store = Store(root)
            Sync({}, first_api, store).fetch(
                'course_42', 'assignment_81', 'courses/42/assignments/81'
            )

            # A later permission failure updates endpoint health only. It must not
            # erase the last successful file metadata or infer a deletion.
            denied_api = FakeAPI(fail_file=True)
            worker = Sync({}, denied_api, store)
            worker.fetch('course_42', 'assignment_81', 'courses/42/assignments/81')
            file_row = store.db.execute(
                'SELECT state,first_missing,reason FROM objects WHERE scope=? AND kind=? AND id=?',
                ('course_42', 'referenced_file_7001', '7001')
            ).fetchone()
            self.assertEqual(file_row, ('visible', None, 'observed_in_successful_response'))
            self.assertTrue(any(error[2] == 'HTTP_403' for error in worker.errors))
            store.db.close()


class AtomicIngest(unittest.TestCase):
    def test_observation_write_failure_rolls_back_all_canonical_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = Store(root)
            store.ingest('course_42', 'assignments', [{'id': 81, 'name': 'Before'}], 'run-before')
            tables = ('objects', 'changes', 'observations', 'observation_times')
            before = {
                table: store.db.execute(f'SELECT * FROM {table}').fetchall()
                for table in tables
            }
            store.db.execute('''
                CREATE TRIGGER reject_next_observation
                BEFORE INSERT ON observations
                WHEN NEW.run = 'run-after'
                BEGIN SELECT RAISE(ABORT, 'injected observation failure'); END
            ''')

            with self.assertRaises(sqlite3.IntegrityError):
                store.ingest('course_42', 'assignments', [{'id': 81, 'name': 'After'}], 'run-after')

            after = {
                table: store.db.execute(f'SELECT * FROM {table}').fetchall()
                for table in tables
            }
            self.assertEqual(after, before)
            raw_files = list((root / 'raw' / 'course_42' / 'assignments').glob('*.json'))
            self.assertEqual(len(raw_files), 2)
            self.assertEqual(store.db.in_transaction, False)
            store.db.close()


class ModeAPI:
    base = 'https://canvas.example'
    def __init__(self):
        self.calls = []
        self.transfers = 0
        self.fail_courses = False
    def get(self, path, params=None):
        self.calls.append((path, params))
        if path == 'users/self/profile':
            return {'id': 1, 'name': 'PRIVATE', 'token': 'SECRET'}
        if path == 'users/self/enrollments': return [{'id': 3, 'course_id': 42}]
        if path == 'courses':
            if self.fail_courses: raise Failure('HTTP_403')
            return [{'id': 42}]
        if path == 'courses/42/modules': return [{'id': 5}]
        if path == 'courses/42/modules/5/items':
            return [{'type': 'File', 'content_id': 7}]
        if path in ('courses/42/files', 'groups/8/files'):
            return [self.file()]
        if path in ('files/7', 'courses/42/files/7'): return self.file()
        if path == 'users/self/groups': return [{'id': 8}]
        if path == 'courses/42':
            return {'id': 42, 'description': '<a href="/courses/42/files/7/download">file</a>'}
        return []
    def file(self):
        return {'id': 7, 'filename': 'test.txt', 'size': 4,
                'url': self.base+'/download?token=SECRET'}
    def request(self, url, download=False):
        self.transfers += 1
        return MemoryResponse(b'test')


class BoundedSyncModes(unittest.TestCase):
    def test_metadata_budget_pause_resumes_only_completed_isolated_scopes(self):
        class Interrupted(ModeAPI):
            stop=True
            def get(self,path,params=None):
                if path=='users/self/groups' and self.stop:
                    raise Failure('run_budget_exceeded_retry_scheduled')
                return super().get(path,params)
        with tempfile.TemporaryDirectory() as temp:
            api=Interrupted();cfg={'data_root':temp}
            paused=sync.run_metadata_only(cfg,api)
            self.assertEqual(paused['status'],'paused')
            self.assertEqual(paused['reason'],'run_budget_exceeded')
            self.assertFalse((Path(temp)/'SYNC_CHECKPOINT.json').exists())
            self.assertTrue((Path(temp)/'metadata-only/SYNC_CHECKPOINT.json').exists())
            api.stop=False;api.calls=[]
            result=sync.run_metadata_only(cfg,api)
            self.assertEqual(result['status'],'success')
            self.assertEqual(result['resumed_scopes'],1)
            self.assertNotIn(('courses/42',{'include[]':['syllabus_body','term','total_scores','course_image']}),api.calls)
            self.assertEqual(api.transfers,0)
            checkpoint=__import__('json').loads((Path(temp)/'metadata-only/SYNC_CHECKPOINT.json').read_text())
            self.assertEqual(checkpoint['state'],'complete')

    def test_failed_auth_stops_discovery_and_only_fixed_codes_are_reported(self):
        class Unauthorized(ModeAPI):
            def get(self,path,params=None):
                self.calls.append(path)
                raise Failure('HTTP_401')
        api=Unauthorized()
        result=sync.bounded_account(api,True)
        self.assertEqual(api.calls,['users/self/profile'])
        self.assertEqual(result['failure_reasons'],{'HTTP_401':1})
        self.assertEqual(sync.failure_reason(Failure('SECRET')),'unexpected_error')
        self.assertEqual(sync.failure_reason(RuntimeError('https://example.invalid?token=SECRET')),'unexpected_error')

    def test_metadata_permission_limits_are_not_transfer_failures(self):
        class Limited(ModeAPI):
            def get(self,path,params=None):
                if path=='courses/42/quizzes':raise Failure('HTTP_403')
                return super().get(path,params)
        with tempfile.TemporaryDirectory() as temp:
            result=sync.run_metadata_only({'data_root':temp},Limited())
            self.assertEqual(result['status'],'success_with_limits')
            self.assertEqual(result['failed_requests'],0)
            self.assertEqual(result['limited_requests'],1)
            self.assertEqual(result['files_downloaded'],0)
            self.assertEqual(result['file_transfers'],'intentionally_skipped')
    def test_bounded_exact_calls_and_sanitized_output(self):
        api = ModeAPI()
        result = sync.bounded_account(api)
        self.assertEqual(api.calls, [('users/self/profile', None)])
        self.assertTrue(result['profile_ok'])
        self.assertNotIn('SECRET', sync.packed(result))
        self.assertNotIn('PRIVATE', sync.packed(result))
        api.calls.clear()
        result = sync.bounded_account(api, True)
        self.assertEqual(api.calls, [
            ('users/self/profile', None),
            ('users/self/enrollments', {'state[]':['active','invited','creation_pending','completed','inactive']})
        ] + [('courses', params) for _, params in sync.course_discovery_queries()])
        self.assertEqual(len(api.calls), 11)
        self.assertEqual(result['courses'], 1)
        self.assertEqual(api.transfers, 0)
        api.fail_courses = True
        result = sync.bounded_account(api, True)
        self.assertEqual(result['failed_requests'], 9)
        self.assertEqual(result['status'], 'partial_failure')

    def test_main_bounded_modes_do_not_persist(self):
        from unittest.mock import patch
        import contextlib
        for flag in ('--profile-only', '--account-discovery'):
            with tempfile.TemporaryDirectory() as temp:
                root = Path(temp)/'absent'
                api = ModeAPI()
                with patch.object(sync, 'load_config', return_value={'data_root':str(root),'canvas_url':api.base}), \
                     patch.object(sync, 'credential', return_value='SYNTHETIC'), \
                     patch.object(sync, 'API', return_value=api), \
                     patch.object(sync, 'Store', side_effect=AssertionError('persistence')), \
                     patch.object(sys, 'argv', ['sync.py', flag]), \
                     contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(sync.main(), 0)
                self.assertFalse(root.exists())

    def test_metadata_isolation_and_later_full_download(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            canonical = Store(root)
            canonical.ingest('account','known_courses',[{'id':99}], 'old')
            canonical.db.close()
            names = ['SYNC_CHECKPOINT.json','SOURCE_GENERATION.json','LAST_COMPLETED_RUN.json',
                     'RUN_RESULT.json','last_canvas_success.txt','sync.lock']
            for name in names: (root/name).write_text('canonical sentinel')
            before = {p.name:(p.read_bytes(), p.stat().st_mtime_ns) for p in root.iterdir() if p.is_file()}
            api = ModeAPI()
            cfg = {'data_root':str(root),'cloud_adapter':{'type':'disabled'}}
            result = sync.run_metadata_only(cfg, api)
            self.assertEqual(result['status'], 'success')
            self.assertFalse(result['full_sync_completed'])
            self.assertEqual(api.transfers, 0)
            self.assertIn(('files/7',None), api.calls)
            self.assertIn(('courses/42/files/7',None), api.calls)
            self.assertIn(('groups/8/files',None), api.calls)
            for name, value in before.items():
                self.assertEqual(((root/name).read_bytes(), (root/name).stat().st_mtime_ns), value)
            isolated = Store(root/'metadata-only')
            self.assertEqual(isolated.db.execute('SELECT count(*) FROM downloads').fetchone()[0], 0)
            job = Sync(cfg,api,isolated,metadata_only=True)
            job.defer_downloads = True
            job.download('course_42', {})  # even missing URL/id is an intentional skip
            job.pending_downloads[('course_42','7')] = ('course_42',api.file())
            job.flush_downloads()
            self.assertEqual(job.pending_downloads, {})
            self.assertEqual(job.errors, [])
            self.assertEqual(api.transfers, 0)
            prior = isolated.db.execute("SELECT last_success FROM endpoints WHERE scope='account' AND name='courses'").fetchone()[0]
            job.record_fetch('account','courses',None,'HTTP_403',sync.now())
            self.assertEqual(isolated.db.execute("SELECT last_success FROM endpoints WHERE scope='account' AND name='courses'").fetchone()[0], prior)
            self.assertEqual(isolated.objects('account','courses')[0]['id'],42)
            isolated.db.close()
            full_store = Store(root)
            full = Sync(cfg,api,full_store)
            full.download('course_42',api.file())
            self.assertEqual(api.transfers, 1)
            self.assertEqual(full_store.db.execute('SELECT count(*) FROM downloads').fetchone()[0], 1)
            full_store.db.close()

    def test_metadata_rejects_storage_alias(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'metadata-only').symlink_to(root, target_is_directory=True)
            with self.assertRaises(Failure):
                sync.run_metadata_only({'data_root':str(root)}, ModeAPI())


if __name__ == '__main__':
    unittest.main(verbosity=2)
