"""Offline behavioral reliability checks / 离线行为级可靠性测试。

Standard library only, Python 3.9+. Real runtime dispatch, pipeline, JSON/SQLite
persistence and threads; external services and individual transfer I/O are fakes.
No audit hooks, credentials, installed application or user storage are touched.
"""
import contextlib
import copy
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import rc_runtime
import settings
import storage_location
from desktop_files import DesktopDownload, DesktopFiles
from workbench_store import Store


class MetadataClient:
    """Small deterministic Canvas boundary, with per-course permission failures."""
    terminal = False
    used = 0
    budget = 140

    def __init__(self, forbidden=()):
        self.forbidden = set(forbidden)
        self.closed = False

    def get(self, path):
        self.used += 1
        return {'data': {'id': 42}}

    def list(self, path):
        self.used += 1
        cid = int(path.split('/courses/')[1].split('/')[0])
        if cid in self.forbidden:
            raise ValueError('canvas_permission_failed')
        return [{'id': cid * 10, 'course_id': cid, 'name': 'Fixture'}]

    def close(self):
        self.closed = True


class RuntimeFixture(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.private = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.root = self.private / 'data'
        self.root.mkdir()
        self.config = {'canvas_url': 'https://canvas.example.invalid',
                       'data_root': str(self.root),
                       'recordings_root': str(self.private / 'recordings'),
                       'rc2_desktop': True, 'rc41': True,
                       'desktop_course_scope': [11, 22]}
        (self.private / 'config.json').write_text(json.dumps(self.config), encoding='utf-8')
        self.stack.enter_context(settings.override_config(self.config))
        self.stack.enter_context(patch('storage_location.default_channel_root', return_value=self.private))
        # Polling cloud state must not start an unrelated size estimator.
        self.stack.enter_context(patch('storage_location.storage_snapshot', return_value={}))
        self.stack.enter_context(patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden')))
        self.stack.enter_context(patch('notifier.ReminderNotifier'))
        self.stack.enter_context(patch('app_updater.AppUpdater'))
        self.stack.enter_context(patch('cloud_oauth.CloudQuickConnect'))
        self.stack.enter_context(patch('legacy_import.LegacyImporter'))
        # Optional AI module imports an unavailable OAuth integration in this
        # checkout; provide only its unrelated constructor boundary.
        ai_module = ModuleType('ai_organizer')
        ai_module.Organizer = lambda wb: SimpleNamespace(snapshot=lambda: {'enabled': False})
        self.stack.enter_context(patch.dict(sys.modules, ai_organizer=ai_module))
        self.daily = SimpleNamespace(pulse=lambda launch=False: {'status': 'idle'})
        self.stack.enter_context(patch('daily_driver.DailyDriver', return_value=self.daily))
        self.wb = SimpleNamespace(root=self.root, lock=threading.RLock(), store=Store(self.root),
                                  overview=lambda: {}, settings_overview=lambda: {}, action=lambda body: {})
        # Capture the real pipeline stages while leaving their implementations intact.
        real_download_init = DesktopDownload.__init__

        def capture(download, wb, desktop, files):
            real_download_init(download, wb, desktop, files)
            self.files, self.download = files, download

        with patch.object(DesktopDownload, '__init__', capture):
            rc_runtime.configure(self.wb)
        self.desktop = self.wb.desktop_sync
        self.workers = []
        self.cleaned = []
        real_thread = threading.Thread

        def thread_factory(*args, **kwargs):
            target = kwargs.pop('target')

            def run(*a, **kw):
                try:
                    target(*a, **kw)
                finally:
                    self.cleaned.append((getattr(rc_runtime._cloud_write, 'root', None),
                                         getattr(rc_runtime._launch, 'cloud_rclone_bin', None),
                                         getattr(rc_runtime._network, 'enabled', False),
                                         hasattr(settings._CONFIG_LOCAL, 'config')))
            worker = real_thread(*args, target=run, **kwargs)
            self.workers.append(worker)
            return worker

        self.stack.enter_context(patch('rc_runtime.threading.Thread', side_effect=thread_factory))
        # Register after patches so all workers finish before patches/tempdir disappear.
        self.addCleanup(self.join_workers)
        self.adapter = Mock()
        self.adapter.publish.return_value = 'local_mirror_written_remote_unverified'
        self.adapter_factory = self.stack.enter_context(patch('sync.cloud_adapter', return_value=self.adapter))
        self.stack.enter_context(patch('rc_runtime.detect_active_cloud_provider', return_value=None))
        self.set_cloud('folder')

    def join_workers(self):
        for worker in self.workers:
            worker.join(5)
            self.assertFalse(worker.is_alive(), 'background operation did not terminate')

    def set_cloud(self, kind):
        cfg = {'type': kind, 'auto_upload': True}
        cfg.update({'folder': str(self.private / 'mirror')} if kind == 'folder'
                   else {'remote': 'fixture:CampusKeep'})
        self.wb.store.set_setting('cloud_sync_config', cfg)

    def cloud(self):
        return self.wb.live_status()['cloud_sync']

    def upload(self):
        result = self.wb.action({'action': 'cloud_sync_run', 'consent': True})
        self.assertTrue(result['ok'])
        self.join_workers()
        return self.cloud()

    def pulse(self):
        self.daily.pulse()
        self.join_workers()

    def disk(self, name):
        return json.loads((self.root / name).read_text(encoding='utf-8'))


class CloudSyncBehavior(RuntimeFixture):
    def test_cloud_evidence_follows_destination_and_transport(self):
        from sync import FolderAdapter
        receipt = self.root / 'CLOUD_RESULT.json'
        self.assertEqual(self.cloud()['health'], 'idle')
        FolderAdapter({'folder': str(self.private / 'mirror')}).publish(self.root)
        self.assertEqual(self.cloud()['health'], 'local')
        self.wb.store.set_setting('cloud_sync_config', {'type': 'folder', 'folder': str(self.private / 'other')})
        self.assertEqual(self.cloud()['health'], 'idle')
        self.set_cloud('rclone')
        for remote, expected in [('other:CampusKeep', 'idle'), ('fixture:CampusKeep', 'ok')]:
            receipt.write_text(json.dumps({'status': 'remote_check_passed', 'remote': remote}))
            self.assertEqual(self.cloud()['health'], expected)
        self.set_cloud('folder')
        self.assertEqual(self.cloud()['health'], 'idle')
        receipt.write_text('[]')
        self.assertEqual(self.cloud()['health'], 'idle')

    def test_unexpected_outcomes_are_errors_and_retry_is_unlocked(self):
        for kind, bad in (('folder', None), ('folder', 'remote_check_passed'),
                          ('rclone', 'local_mirror_written_remote_unverified'),
                          ('rclone', 'uploading')):
            with self.subTest(kind=kind, outcome=bad):
                self.set_cloud(kind)
                self.adapter.publish.return_value = bad
                with patch('bridge_runtime._binary', return_value='fixture-rclone'):
                    state = self.upload()
                self.assertEqual(state['status'], 'failed')
                self.assertEqual(state['health'], 'error')
                self.assertIn('cloud_sync_unexpected_outcome', state['message'])
                self.assertIsNotNone(state['finished_at'])
                self.assertEqual(self.cleaned[-1], (None, None, False, False))
        self.adapter.publish.return_value = 'remote_check_passed'
        with patch('bridge_runtime._binary', return_value='fixture-rclone'):
            self.assertEqual(self.upload()['status'], 'success')

    def test_legal_outcomes_publish_success_and_clear_worker_capabilities(self):
        for kind, outcome in (('folder', 'local_mirror_written_remote_unverified'),
                              ('rclone', 'remote_check_passed')):
            with self.subTest(kind=kind):
                self.set_cloud(kind)

                def publish(root):
                    self.assertEqual(root, self.root)
                    self.assertTrue(rc_runtime._network.enabled)
                    if kind == 'rclone':
                        cfg = settings.load_config()
                        self.assertEqual(cfg['data_root'], str(self.root))
                        self.assertEqual(cfg['cloud_adapter']['remote'], 'fixture:CampusKeep')
                        self.assertEqual(rc_runtime._launch.cloud_rclone_bin, 'fixture-rclone')
                    else:
                        self.assertEqual(rc_runtime._cloud_write.root, (self.private / 'mirror').resolve())
                    return outcome

                self.adapter.publish.side_effect = publish
                with patch('bridge_runtime._binary', return_value='fixture-rclone'):
                    state = self.upload()
                self.assertEqual(state['status'], 'success')
                self.assertIsNotNone(state['started_at'])
                self.assertGreaterEqual(state['finished_at'], state['started_at'])
                self.assertEqual(self.cleaned[-1], (None, None, False, False))
                self.adapter_factory.assert_called_with(self.wb.store.setting('cloud_sync_config'))

    def test_rclone_exception_restores_configuration_before_retry(self):
        self.set_cloud('rclone')
        before = settings.load_config()
        self.adapter.publish.side_effect = OSError('fixture transfer failure')
        with patch('bridge_runtime._binary', return_value='fixture-rclone'):
            self.assertEqual(self.upload()['status'], 'failed')
            self.assertEqual(settings.load_config(), before)
            self.assertEqual(self.cleaned[-1], (None, None, False, False))
            self.adapter.publish.side_effect = None
            self.adapter.publish.return_value = 'remote_check_passed'
            self.assertEqual(self.upload()['status'], 'success')


class ConfigIsolation(unittest.TestCase):
    def test_nested_exception_restores_exact_prior_and_isolates_threads(self):
        original = dict(vars(settings._CONFIG_LOCAL))
        outer = {'canvas_url': 'https://outer.example.invalid', 'nested': {'items': [1]}}
        inner = {'canvas_url': 'https://inner.example.invalid', 'nested': {'items': [2]}}
        entered, release = threading.Event(), threading.Event()
        errors = []
        observed = []

        def worker():
            try:
                self.assertFalse(hasattr(settings._CONFIG_LOCAL, 'config'))
                try:
                    with settings.override_config(inner):
                        entered.set()
                        if not release.wait(5):
                            raise AssertionError('main thread did not release worker')
                        observed.append(copy.deepcopy(settings._CONFIG_LOCAL.config))
                        raise RuntimeError('fixture')
                except RuntimeError:
                    pass
                self.assertFalse(hasattr(settings._CONFIG_LOCAL, 'config'))
            except BaseException as error:
                errors.append(error)

        with settings.override_config(outer):
            prior = settings._CONFIG_LOCAL.config
            with self.assertRaisesRegex(ValueError, 'nested failure'):
                with settings.override_config(inner):
                    settings._CONFIG_LOCAL.config['nested']['items'].append(3)
                    raise ValueError('nested failure')
            self.assertIs(settings._CONFIG_LOCAL.config, prior)
            self.assertEqual(prior, outer)
            thread = threading.Thread(target=worker)
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(settings._CONFIG_LOCAL.config, outer)
            finally:
                release.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(observed, [inner])
        self.assertEqual(vars(settings._CONFIG_LOCAL), original)
        self.assertEqual(inner['nested']['items'], [2])


class PipelineBehavior(RuntimeFixture):
    def test_partial_metadata_and_download_advance_once_preserving_disk_state(self):
        clients = []

        def client(**limits):
            value = MetadataClient(forbidden=(22,))
            clients.append(value)
            return value

        entries = [dict(key='one', name='one.pdf', scope='course_11', status='MISSING'),
                   dict(key='two', name='two.pdf', scope='course_11', status='MISSING')]
        catalog = SimpleNamespace(status='READY', entries=entries)
        with patch.object(self.desktop, 'read_client', side_effect=client), \
                patch('local_files.Catalog', return_value=catalog), \
                patch.object(self.download, '_download_single', side_effect=[('saved-one', 12), ValueError('download_invalid_pdf')]):
            self.desktop.save({'status': 'partial', 'finished_at': 'fixture-source-1'})
            self.pulse()  # Source partial -> real metadata worker.
            state = self.disk('DESKTOP_FILES.json')
            self.assertEqual(state['status'], 'partial')
            self.assertEqual(state['course_results']['11']['status'], 'success')
            self.assertEqual(state['course_results']['22']['status'], 'forbidden')
            self.pulse()  # Metadata partial -> real batch worker.
            state = self.disk('DESKTOP_DOWNLOAD.json')
            self.assertEqual(state['status'], 'partial', state)
            self.assertEqual(state['batch']['done'], 1)
            self.assertEqual(state['batch']['failed'], 1)
            self.assertEqual(state['files']['one']['status'], 'success')
            self.assertEqual(state['files']['two']['status'], 'failed')
            self.pulse()  # Download partial -> cloud, without upgrading source state.
            self.assertEqual(self.cloud()['status'], 'success')
            self.pulse()
            self.adapter.publish.assert_called_once_with(self.root)
            self.assertEqual(self.disk('DESKTOP_SYNC.json')['status'], 'partial')
            self.assertEqual(self.disk('DESKTOP_FILES.json')['status'], 'partial')
            self.assertEqual(self.disk('DESKTOP_DOWNLOAD.json')['status'], 'partial')
            self.assertTrue(all(c.closed for c in clients))
            # Persisted failure cannot leave a running flag that blocks a manual retry.
            with patch.object(self.download, '_download_single', return_value=('saved-two', 10)):
                self.wb.action({'action': 'download_course_files', 'consent': True, 'keys': ['two']})
                self.join_workers()
            self.assertEqual(self.disk('DESKTOP_DOWNLOAD.json')['status'], 'success')
            self.assertEqual(self.disk('DESKTOP_DOWNLOAD.json')['files']['one']['status'], 'success')

    def test_failed_metadata_does_not_advance_and_manual_retry_recovers(self):
        client = MetadataClient()
        client.get = Mock(side_effect=OSError('fixture offline'))
        with patch.object(self.desktop, 'read_client', return_value=client):
            self.wb.action({'action': 'sync_files', 'consent': True, 'courses': [11]})
            self.join_workers()
        state = self.disk('DESKTOP_FILES.json')
        self.assertEqual(state['status'], 'failed')
        self.assertIsNotNone(state['finished_at'])
        self.assertTrue(client.closed)
        with patch.object(self.download, 'start_batch') as start:
            self.pulse()
            start.assert_not_called()
        self.adapter.publish.assert_not_called()
        with patch.object(self.desktop, 'read_client', side_effect=lambda **kw: MetadataClient()):
            self.wb.action({'action': 'sync_files', 'consent': True, 'courses': [11]})
            self.join_workers()
        self.assertEqual(self.disk('DESKTOP_FILES.json')['status'], 'success')

    def test_stage_launch_failure_retries_same_completion_without_deadlock(self):
        self.desktop.save({'status': 'partial', 'finished_at': 'fixture-source-retry'})
        with patch.object(self.files, 'start', side_effect=OSError('fixture launch failure')) as start:
            self.pulse()
            self.pulse()
            self.assertEqual(start.call_count, 2)
        with patch.object(self.desktop, 'read_client', side_effect=lambda **kw: MetadataClient()):
            self.pulse()
        self.assertEqual(self.disk('DESKTOP_FILES.json')['status'], 'success')
        with patch.object(self.download, 'start_batch', side_effect=OSError('fixture launch failure')) as start:
            self.pulse()
            self.pulse()
            self.assertEqual(start.call_count, 2)
        with patch.object(self.download, 'start_batch', return_value={'status': 'available'}) as start:
            self.pulse()
            self.pulse()
            start.assert_called_once_with({'consent': True})
        self.adapter.publish.assert_called_once_with(self.root)


class StorageConcurrency(unittest.TestCase):
    def test_cold_concurrent_snapshots_return_before_single_scan_completes(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as stack:
            root = Path(directory) / 'data'
            root.mkdir()
            wb = SimpleNamespace(root=root)
            stack.enter_context(patch('storage_location.default_channel_root', return_value=Path(directory)))
            stack.enter_context(patch('storage_location._disk_usage_safe', return_value=(1000, 2000)))
            # Isolate module globals and restore them only after the real worker exits.
            stack.enter_context(patch.object(storage_location, '_SIZE_CACHE', {'root': None, 'ts': 0.0, 'bytes': 0}))
            stack.enter_context(patch.object(storage_location, '_SIZE_REQUEST', None))
            stack.enter_context(patch.object(storage_location, '_SIZE_WORKER', None))
            stack.enter_context(patch.object(storage_location, '_PENDING_TARGET', {'dir': None}))
            scanning, release = threading.Event(), threading.Event()
            barrier = threading.Barrier(17)
            results, errors, scan_threads = [], [], []

            def scan(path, max_files):
                scan_threads.append(threading.current_thread())
                scanning.set()
                if not release.wait(5):
                    raise AssertionError('scan was never released')
                return 321

            scan_mock = stack.enter_context(patch('storage_location._scan_dir_size', side_effect=scan))

            def snapshot():
                try:
                    barrier.wait(5)
                    results.append(storage_location.storage_snapshot(wb))
                except BaseException as error:
                    errors.append(error)

            callers = [threading.Thread(target=snapshot) for _ in range(16)]
            for caller in callers:
                caller.start()
            try:
                barrier.wait(5)
                self.assertTrue(scanning.wait(5))
                for caller in callers:
                    caller.join(1)
                # Ordering, not a fragile millisecond budget, proves nonblocking cold start.
                self.assertTrue(all(not c.is_alive() for c in callers))
                self.assertEqual(errors, [])
                self.assertEqual(len(results), 16)
                self.assertTrue(all(s['used_bytes'] == 0 and s['used_bytes_calculating'] for s in results))
                scan_mock.assert_called_once_with(root, 8000)
                self.assertEqual(len(scan_threads), 1)
                self.assertTrue(scan_threads[0].daemon)
                self.assertEqual(scan_threads[0].name, 'campuskeep-storage-size')
            finally:
                release.set()
                for caller in callers:
                    caller.join(5)
                worker = storage_location._SIZE_WORKER
                if worker is not None:
                    worker.join(5)
                    self.assertFalse(worker.is_alive())
            warm = storage_location.storage_snapshot(wb)
            self.assertEqual(warm['used_bytes'], 321)
            self.assertFalse(warm['used_bytes_calculating'])
            self.assertIsNone(storage_location._SIZE_WORKER)
            self.assertIsNone(storage_location._SIZE_REQUEST)
            scan_mock.assert_called_once()


if __name__ == '__main__':
    unittest.main()
