"""Offline cloud regressions using synthetic snapshots and subprocesses only."""
import io
import hashlib
import json
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cloud_oauth
import publish_library
import sync
from power_state import Deferred
from settings import MIRROR_NAME


class RepublishRegression(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.original = {
            'status': 'success; cloud_failure',
            'started_at': '2026-12-01T00:00:00+00:00',
            'at': '2026-12-01T00:01:00+00:00',
            'source_generation_id': 'synthetic-generation',
            'errors': [], 'final_status_publication': 'failed',
        }
        sync.atomic(self.root / 'RUN_RESULT.json', sync.packed(self.original))
        sync.atomic(self.root / 'LAST_COMPLETED_RUN.json', sync.packed(self.original))
        sync.atomic(self.root / 'assistant_shared/READABILITY_STATUS.json',
                    sync.packed({'status': 'ready', 'deck_count': 0}))
        self.adapter = mock.Mock()
        self.adapter.publish.return_value = 'remote_check_passed'
        for patcher in (
            mock.patch.object(publish_library, 'cloud_adapter', return_value=self.adapter),
            mock.patch.object(publish_library, 'notify'),
            mock.patch('study_health.notify_readability'),
            mock.patch('study_reader.build'),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.cfg = {'cloud_adapter': {'type': 'rclone', 'remote': 'synthetic:course'}}

    def load(self, name):
        return json.loads((self.root / name).read_text(encoding='utf-8'))

    def test_finalize_failure_is_visible_and_retry_recovers(self):
        self.adapter.finalize.side_effect = sync.Failure('cloud_final_status_publication_failed')
        self.assertEqual(publish_library.republish(self.cfg, self.root), 1)
        failed = self.load('RUN_RESULT.json')
        self.assertIn('cloud_failure', failed['status'])
        self.assertEqual(failed['final_status_publication'], 'failed')
        self.assertNotIn('last_cloud_refresh_at', failed)
        self.assertEqual(self.load('LAST_COMPLETED_RUN.json'), failed)
        self.assertEqual(self.load('CLOUD_RESULT.json')['status'], 'final_status_publication_failed')
        self.assertEqual(self.load('SCHEDULE_STATE.json')['state'], 'retry_scheduled')
        self.adapter.finalize.side_effect = None
        self.assertEqual(publish_library.republish(self.cfg, self.root), 0)
        recovered = self.load('RUN_RESULT.json')
        self.assertEqual(recovered['status'], 'success')
        self.assertNotIn('final_status_publication', recovered)
        for key in ('started_at', 'at', 'errors', 'source_generation_id'):
            self.assertEqual(recovered[key], self.original[key])
        self.assertEqual(self.load('SCHEDULE_STATE.json')['state'], 'idle')

    def test_successful_retry_clears_old_finalization_failure(self):
        self.assertEqual(publish_library.republish(self.cfg, self.root), 0)
        self.assertNotIn('final_status_publication', self.load('RUN_RESULT.json'))

    def test_finalize_sleep_does_not_leave_a_successful_run(self):
        self.adapter.finalize.side_effect = Deferred('lid_closed')
        self.assertEqual(publish_library.republish(self.cfg, self.root), 0)
        self.assertIn('cloud_', self.load('RUN_RESULT.json')['status'])
        self.assertEqual(self.load('CLOUD_REFRESH_RESULT.json')['status'], 'deferred')
        self.assertEqual(self.load('SCHEDULE_STATE.json')['state'], 'waiting_for_open_lid')

    def test_publish_failure_schedules_retry(self):
        self.adapter.publish.side_effect = sync.Failure('cloud_copy_failed')
        self.assertEqual(publish_library.republish(self.cfg, self.root), 1)
        self.assertEqual(self.load('SCHEDULE_STATE.json')['state'], 'retry_scheduled')
        self.adapter.finalize.assert_not_called()

    def test_finalize_safety_rejection_retains_the_specific_cloud_failure(self):
        self.adapter.finalize.side_effect = sync.Failure('unsafe_existing_cloud_mirror')
        self.assertEqual(publish_library.republish(self.cfg, self.root), 1)
        self.assertEqual(self.load('CLOUD_RESULT.json')['status'], 'unsafe_existing_cloud_mirror')


class SyntheticProcess:
    def __init__(self, returncode=0):
        self.returncode = returncode
        self.stdin = io.StringIO()
        self.stdout = io.StringIO('Open http://127.0.0.1:53682/auth?state=synthetic\n')

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def terminate(self):
        self.returncode = -15

    def kill(self):
        self.returncode = -9


class QuickConnectRegression(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.connected = mock.Mock()
        self.allowed = mock.Mock()
        self.threads = []
        native_thread = threading.Thread

        def thread(*args, **kwargs):
            result = native_thread(*args, **kwargs)
            self.threads.append(result)
            return result

        for patcher in (
            mock.patch('atexit.register'),
            mock.patch.object(cloud_oauth.threading, 'Thread', side_effect=thread),
            mock.patch('bridge_runtime._environment', return_value={}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.quick = cloud_oauth.CloudQuickConnect(
            SimpleNamespace(root=self.root / 'data'), nullcontext, self.allowed, self.connected)
        self.process = SyntheticProcess()
        self.install = mock.patch.object(cloud_oauth, 'ensure_rclone_binary',
                                         return_value=self.root / 'synthetic-rclone').start()
        self.addCleanup(mock.patch.stopall)
        self.popen = mock.patch.object(cloud_oauth.subprocess, 'Popen',
                                      return_value=self.process).start()
        self.mkdir = mock.patch.object(cloud_oauth.subprocess, 'run',
                                      return_value=subprocess.CompletedProcess('synthetic', 0)).start()

    def join(self):
        for thread in self.threads:
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive(), 'synthetic worker did not finish')

    def test_cancelled_install_cannot_resume_through_late_progress(self):
        def install(private_dir, on_progress):
            self.quick.cancel()
            on_progress('synthetic late installation progress')
            return self.root / 'synthetic-rclone'

        self.install.side_effect = install
        self.quick.start('google_drive', consent=True)
        self.join()
        self.assertEqual(self.quick.snapshot()['status'], 'cancelled')
        self.popen.assert_not_called()
        self.connected.assert_not_called()

    def test_cancelled_worker_must_finish_before_retry(self):
        entered, release = threading.Event(), threading.Event()

        def install(private_dir, on_progress):
            entered.set()
            if not release.wait(timeout=3):
                raise RuntimeError('synthetic installation not released')
            return self.root / 'synthetic-rclone'

        self.install.side_effect = install
        self.quick.start('google_drive', consent=True)
        self.assertTrue(entered.wait(timeout=3))
        self.quick.cancel()
        try:
            with self.assertRaisesRegex(ValueError, 'already_running'):
                self.quick.start('onedrive', consent=True)
        finally:
            release.set()
            self.join()
        self.install.side_effect = None
        self.quick.start('onedrive', consent=True)
        self.join()
        self.assertEqual(self.quick.snapshot()['status'], 'success')
        self.assertEqual(self.connected.call_count, 1)
        self.assertEqual(self.connected.call_args.args[0]['provider'], 'onedrive')

    def test_cancel_during_remote_mkdir_does_not_save_connection(self):
        def mkdir(*args, **kwargs):
            self.quick.cancel()
            return subprocess.CompletedProcess('synthetic', 0)

        self.mkdir.side_effect = mkdir
        self.quick.start('google_drive', consent=True)
        self.join()
        self.assertEqual(self.quick.snapshot()['status'], 'cancelled')
        self.connected.assert_not_called()

    def test_failed_authorization_can_retry_and_closes_process_pipes(self):
        self.process.returncode = 1
        self.quick.start('google_drive', consent=True)
        self.join()
        self.assertEqual(self.quick.snapshot()['status'], 'failed')
        self.assertTrue(self.process.stdout.closed)
        self.process = SyntheticProcess()
        self.popen.return_value = self.process
        self.quick.start('google_drive', consent=True)
        self.join()
        self.assertEqual(self.quick.snapshot()['status'], 'success')
        self.assertTrue(self.process.stdout.closed)
        self.connected.assert_called_once()

    def test_connection_callback_can_read_snapshot(self):
        observed = []
        self.connected.side_effect = lambda cfg: observed.append(self.quick.snapshot()['provider'])
        self.quick.start('google_drive', consent=True)
        self.join()
        self.assertEqual(observed, ['google_drive'])
        self.assertEqual(self.quick.snapshot()['status'], 'success')

    def test_connection_callback_does_not_hold_the_snapshot_lock(self):
        observed = []
        read = threading.Event()

        def callback(cfg):
            def snapshot():
                self.quick.snapshot()
                read.set()
            threading.Thread(target=snapshot).start()
            observed.append(read.wait(timeout=0.5))

        self.connected.side_effect = callback
        self.quick.start('google_drive', consent=True)
        self.join()
        self.assertEqual(observed, [True])


class CloudScopeEvidence(unittest.TestCase):
    """Record current export behavior outside the permitted production edits."""

    def catalog_fixture(self, root):
        body = {'id': 1, 'filename': 'lecture.pdf', 'display_name': 'lecture.pdf',
                'size': len(b'synthetic old lecture'), 'updated_at': '2026-12-01T00:00:00+00:00'}
        from local_files import version
        revision = version(body)
        source = root / 'courses/course_7/files/1' / revision / 'lecture.pdf'
        source.parent.mkdir(parents=True)
        source.write_bytes(b'synthetic old lecture')
        with closing(sqlite3.connect(root / 'history.sqlite3')) as db, db:
            db.executescript('''
                CREATE TABLE objects(scope TEXT,kind TEXT,id TEXT,body TEXT,hash TEXT,last_seen TEXT,state TEXT,first_missing TEXT,reason TEXT);
                CREATE TABLE downloads(scope TEXT,id TEXT,version TEXT,path TEXT,hash TEXT);
                CREATE TABLE endpoints(scope TEXT,name TEXT,status TEXT,checked TEXT,last_success TEXT);
                CREATE TABLE changes(run TEXT,scope TEXT,kind TEXT,id TEXT,event TEXT,before TEXT,after TEXT);
            ''')
            raw = json.dumps(body, sort_keys=True)
            db.execute('INSERT INTO objects VALUES(?,?,?,?,?,?,?,?,?)',
                       ('course_7', 'files', '1', raw, hashlib.sha256(raw.encode()).hexdigest(),
                        body['updated_at'], 'visible', None, 'synthetic'))
            db.execute('INSERT INTO downloads VALUES(?,?,?,?,?)',
                       ('course_7', '1', revision, str(source),
                        hashlib.sha256(source.read_bytes()).hexdigest()))
        return source, body

    def test_removed_final_source_must_not_remain_in_current_course_view(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / 'data'
            source = root / 'courses/course_7/files/1/version/lecture.pdf'
            source.parent.mkdir(parents=True)
            source.write_bytes(b'synthetic lecture')
            destination = root.parent / 'mirror'
            adapter = sync.FolderAdapter({'folder': str(destination)})
            adapter.publish(root)
            current = destination / MIRROR_NAME / sync.READABLE_COURSES_DIR
            self.assertTrue(list(current.rglob('*.pdf')))
            source.unlink()
            adapter.publish(root)
            self.assertEqual(list(current.rglob('*.pdf')), [])

    def test_deleted_catalog_file_must_not_remain_in_current_course_view(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            source, _ = self.catalog_fixture(root)
            mirror = root / 'mirror'
            sync._build_readable_courses(root, mirror)
            current = mirror / sync.READABLE_COURSES_DIR
            self.assertTrue(list(current.rglob('*.pdf')))
            with closing(sqlite3.connect(root / 'history.sqlite3')) as db, db:
                db.execute("UPDATE objects SET state='deleted',reason='HTTP_404'")
            sync._build_readable_courses(root, mirror)
            self.assertTrue(source.is_file(), 'historical originals must be retained')
            self.assertEqual(list(current.rglob('*.pdf')), [])

    def test_undownloaded_new_version_must_not_publish_old_bytes_as_current(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            source, body = self.catalog_fixture(root)
            body['updated_at'] = '2026-12-02T00:00:00+00:00'
            raw = json.dumps(body, sort_keys=True)
            with closing(sqlite3.connect(root / 'history.sqlite3')) as db, db:
                db.execute('UPDATE objects SET body=?,hash=?,last_seen=?',
                           (raw, hashlib.sha256(raw.encode()).hexdigest(), body['updated_at']))
            from local_files import Catalog
            self.assertEqual(Catalog(root, 'https://canvas.invalid').entries[0]['status'],
                             'VERSION_NOT_DOWNLOADED')
            mirror = root / 'mirror'
            sync._build_readable_courses(root, mirror)
            self.assertTrue(source.is_file(), 'historical originals must be retained')
            self.assertEqual(list((mirror / sync.READABLE_COURSES_DIR).rglob('*.pdf')), [])

    def test_failed_copy_retry_replaces_partial_copy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / 'data'
            source = root / 'courses/course_7/files/1/version/lecture.pdf'
            source.parent.mkdir(parents=True)
            source.write_bytes(b'synthetic complete lecture')
            adapter = sync.RcloneAdapter({'remote': 'synthetic:course'})
            native_copy = sync.shutil.copyfile

            def interrupted(src, dst, *args, **kwargs):
                if src == source:
                    Path(dst).write_bytes(b'partial')
                    raise OSError('synthetic interrupted export')
                return native_copy(src, dst, *args, **kwargs)

            with mock.patch.object(sync.shutil, 'copyfile', side_effect=interrupted):
                with self.assertRaises(OSError):
                    adapter.publish(root)
            exported = []

            def transport(args, **kwargs):
                if args[0] == 'copy':
                    stage = Path(args[1])
                    exported.extend(p.relative_to(stage) for p in stage.rglob('*') if p.is_file())
                return subprocess.CompletedProcess(args, 0, b'', b'')

            with mock.patch('bridge_runtime.run', side_effect=transport):
                self.assertEqual(adapter.publish(root), 'remote_check_passed')
            self.assertIn(source.relative_to(root), exported)
            self.assertEqual([p for p in exported if p.name.endswith('.uploading')], [])
            self.assertEqual((root / 'cloud_export_v2' / MIRROR_NAME /
                              source.relative_to(root)).read_bytes(), source.read_bytes())

    def test_removed_source_after_failed_copy_must_not_upload_partial_temporary_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / 'data'
            source = root / 'courses/course_7/files/1/version/lecture.pdf'
            source.parent.mkdir(parents=True)
            source.write_bytes(b'synthetic complete lecture')
            adapter = sync.RcloneAdapter({'remote': 'synthetic:course'})

            def interrupted(src, dst):
                Path(dst).write_bytes(b'partial')
                raise OSError('synthetic interrupted export')

            with mock.patch.object(sync.shutil, 'copyfile', side_effect=interrupted):
                with self.assertRaises(OSError):
                    adapter.publish(root)
            source.unlink()
            exported = []

            def transport(args, **kwargs):
                if args[0] == 'copy':
                    stage = Path(args[1])
                    exported.extend(p.relative_to(stage) for p in stage.rglob('*') if p.is_file())
                return subprocess.CompletedProcess(args, 0, b'', b'')

            with mock.patch('bridge_runtime.run', side_effect=transport):
                self.assertEqual(adapter.publish(root), 'remote_check_passed')
            self.assertEqual([p for p in exported if p.name.endswith('.uploading')], [])

    def test_unchanged_large_file_is_hashed_and_readable_copy_is_rebuilt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / 'data'
            source = root / 'courses/course_7/files/1/version/lecture.pdf'
            source.parent.mkdir(parents=True)
            with source.open('wb') as stream:
                stream.truncate(8 * 1024 * 1024)
            destination = root.parent / 'mirror'
            adapter = sync.FolderAdapter({'folder': str(destination), 'mirror_all_files': True})
            adapter.publish(root)
            with mock.patch.object(sync, 'file_digest', wraps=sync.file_digest) as hashed, \
                    mock.patch.object(sync, '_link_or_copy_file', wraps=sync._link_or_copy_file) as copied:
                adapter.publish(root)
            self.assertEqual(sum(call.args[0] == source for call in hashed.call_args_list), 1)
            self.assertEqual(sum(call.args[0] == source for call in copied.call_args_list), 1)
            self.assertEqual((destination / MIRROR_NAME / source.relative_to(root)).stat().st_size,
                             8 * 1024 * 1024)

    def test_concurrent_readonly_readers_do_not_break_readable_course_snapshot(self):
        import threading
        import daily_automation
        import student_state
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / 'data'
            self.catalog_fixture(root)
            mirror = root.parent / 'mirror'
            stop = threading.Event()
            errors = []

            def reader():
                try:
                    while not stop.is_set():
                        daily_automation.project_changes(root, set())
                        student_state.observations(root, 'https://canvas.invalid')
                except Exception as err:
                    errors.append(err)

            worker = threading.Thread(target=reader, daemon=True)
            worker.start()
            try:
                for _ in range(25):
                    sync._build_readable_courses(root, mirror)
            finally:
                stop.set()
                worker.join(timeout=5)
            self.assertEqual(errors, [])
            self.assertTrue(list((mirror / sync.READABLE_COURSES_DIR).rglob('*.pdf')))


if __name__ == '__main__':
    unittest.main()
