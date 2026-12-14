"""Offline repairs keep user edits, original hashes and completed queue receipts."""
import unittest
from unittest.mock import Mock, patch

from desktop_files import DesktopDownload
from local_files import Catalog
import test_dec_files as fixtures


class Recovery(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.FilesRegression()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.d = self.f.download
        self.key = self.f.entry['key']

    def test_truncated_copy_is_repaired_once(self):
        f = self.f
        path = f.save_binding()
        path.write_bytes(b'edit')
        self.assertEqual(Catalog(f.root, fixtures.ORIGIN).entries[0]['status'], 'MISSING_LOCAL')
        with patch('desktop_files.threading.Thread') as thread:
            self.assertEqual(self.d.start_batch({'consent': True})['total'], 1)
            entries, = thread.call_args.kwargs['args']
        self.d.run_batch(entries, fixtures.Client(f.meta), fixtures.Transport(f.body))
        self.assertEqual(self.d.state()['status'], 'success')
        self.assertEqual(path.read_bytes(), b'edit')
        self.assertEqual(self.d.start_batch({'consent': True})['total'], 0)

    def test_explicit_repair_detects_same_size_edit(self):
        f = self.f
        path = f.save_binding()
        path.write_bytes(b'x' * len(f.body))
        request = dict(action='download_file', key=self.key, consent=True)
        with patch('desktop_files.threading.Thread'):
            self.assertEqual(self.d.start_batch({'consent': True})['total'], 0)
            self.assertEqual(self.d.start(request)['status'], 'running')
        self.d.run(f.entry, fixtures.Client(f.meta), fixtures.Transport(f.body))
        self.assertEqual(self.d.start(request)['status'], 'available')
        self.assertEqual(path.read_bytes(), b'x' * len(f.body))

    def test_conflicting_repair_preserves_original_binding(self):
        f = self.f
        path = f.save_binding()
        self.d.save({'status': 'running', 'files': {self.key: {}}})
        self.d.run(f.entry, fixtures.Client(f.meta), fixtures.Transport(f.body[:-1] + b'!'))
        self.assertEqual(self.d.state()['status'], 'failed')
        self.assertIn('同一版本', self.d.state()['message'])
        self.assertEqual(Catalog(f.root, fixtures.ORIGIN).resolve(self.key), path)
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_interrupted_queue_settles_on_restart_and_worker_exit(self):
        for restart in (True, False):
            with self.subTest(restart=restart):
                self.d.save(dict(status='running', files={k: dict(status=k) for k in ('running','queued','success')}))
                if restart:
                    DesktopDownload(self.d.wb, self.d.desktop, self.d.directories)
                else:
                    self.d._recover_stale_running()
                rows = self.d.state()['files']
                self.assertEqual([rows[k]['status'] for k in ('running','queued','success')],
                                 ['interrupted','interrupted','success'])

    def test_workspace_change_stops_before_file_request(self):
        self.d.desktop.check_principal = Mock(side_effect=ValueError('account_changed'))
        client = fixtures.Client(self.f.meta)
        self.d.save(dict(status='running', files={self.key: dict(status='queued')}))
        self.d.run_batch([self.f.entry], client, fixtures.Transport(self.f.body))
        self.assertEqual(client.used, 1)
        self.assertTrue(client.closed)
        self.assertEqual(self.d.state()['files'][self.key]['status'], 'interrupted')
