"""Offline Wave 12C regressions with disposable files and synthetic Canvas rows."""
from contextlib import closing
import datetime as dt
import os
from pathlib import Path, PureWindowsPath
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import desktop_sync
import legacy_import as legacy
import local_files
import rc2_multicourse as rc2
import semester_archive as archive
from workbench_store import Store


ORIGIN = 'https://canvas.example.invalid'


class Wave12C(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.root = self.base / 'data'
        self.root.mkdir()

    def test_live_rejects_bad_second_row_before_publication(self):
        session = rc2.LiveMulticourseSession.__new__(rc2.LiveMulticourseSession)
        session._phase = 'collecting'
        session._auth = SimpleNamespace(attempt_id='test', instance=ORIGIN)
        session.confirmed = (1, 2)
        session.plan = {'rounds': 1}
        session._discovered = {1: {'id': 1}, 2: {'id': 2}}
        session.discovery_observed = {1: 'first', 2: 'second'}
        session._get = Mock(side_effect=AssertionError('unexpected request'))
        desktop = Mock()
        desktop.wb.root = self.root
        valid = {'id': 1, 'course_id': '1', 'html_url': ORIGIN + '/courses/1/assignments/1'}
        cases = [
            ({}, rc2.g.Rejected, 'course_identity_required'),
            ({'course_id': None}, rc2.g.Rejected, 'course_identity_required'),
            ({'course_id': 2}, rc2.replay.ReplayError, 'cross_course_payload'),
        ]
        for origin in ('http://canvas.example.invalid', ORIGIN + ':443',
                       'https://user:pass@canvas.example.invalid', ORIGIN + '.other'):
            cases.append(({'course_id': 1, 'html_url': origin + '/courses/1/assignments/2'},
                          (rc2.g.Rejected, rc2.replay.ReplayError), 'source_origin_mismatch'))
        for fields, error, code in cases:
            with self.subTest(fields=fields):
                session._pages = Mock(return_value=([valid, dict(fields, id=2)], 'now', []))
                with self.assertRaisesRegex(error, code):
                    session.collect(desktop)
                session._pages.assert_called_once()
                desktop.apply_batches.assert_not_called()

    def test_desktop_rejects_same_host_http_before_store(self):
        sync = desktop_sync.DesktopSync.__new__(desktop_sync.DesktopSync)
        sync.config = {'canvas_url': ORIGIN}
        row = {'id': 1, 'course_id': 1, 'html_url': 'http://canvas.example.invalid/courses/1/assignments/1'}
        batch = {'course': {'id': 1}, 'assignments': [row], 'announcements': []}
        for mode in ('mock', 'live'):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, 'source_origin_mismatch'):
                sync.apply_batches([batch], 'test', mode)

    def test_execute_restores_config_on_success_and_failure(self):
        for previous, fail in ((None, False), ('', True), ('original.json', True)):
            with self.subTest(previous=previous), patch.dict(os.environ):
                if previous is None:
                    os.environ.pop('CAMPUSKEEP_CONFIG', None)
                else:
                    os.environ['CAMPUSKEEP_CONFIG'] = previous
                session = rc2.MulticourseSession.__new__(rc2.MulticourseSession)
                session._lock = threading.Lock()
                session._state, session._executing = 'ready', False
                session.root, session.data = self.base, self.root
                session.plan_sha = 'test'
                session._snapshot = None
                session._check = Mock(return_value=None)
                session._auth = SimpleNamespace(attempt_id='test', instance=ORIGIN)
                session.plan = {'courses': [1, 2], 'principal': 3}
                session._requests = 0
                session._inflight_request = None
                session._ledger = sqlite3.connect(':memory:')
                session._ledger.executescript('CREATE TABLE attempt(state); CREATE TABLE requests(n,receipt,state);')
                session._apply_course = Mock(return_value={})
                response = SimpleNamespace(link='', url=ORIGIN + rc2.DISCOVERY)
                replies = [({'id': 3}, response, {}), ([{'id': 1}, {'id': 2}], response, {})] * 2
                seen = []

                def request(*args):
                    seen.append(os.environ['CAMPUSKEEP_CONFIG'])
                    if fail:
                        raise rc2.g.Rejected('injected_failure')
                    return replies.pop(0)

                session._request = request
                result = session.execute()
                self.assertEqual(result['status'], 'failed' if fail else 'complete_mock', result)
                self.assertEqual(result['error'], 'injected_failure' if fail else None)
                self.assertEqual(seen, [str(self.base / 'config.json')] * (1 if fail else 4))
                self.assertEqual(os.environ.get('CAMPUSKEEP_CONFIG'), previous)

    def test_outside_path_never_enters_directory_cache(self):
        cache = set()
        with self.assertRaisesRegex(ValueError, 'local_file_unsafe'):
            local_files.checked_path(self.root, {'path': self.base / 'other' / 'file'}, cache)
        self.assertEqual(cache, set())

    def test_junction_cannot_cache_descendants_on_repeated_lookup(self):
        junction = self.root / 'courses' / 'course_1'
        path = junction / 'files' / '7' / ('a' * 64) / 'notes.txt'
        path.parent.mkdir(parents=True)
        path.write_text('notes')
        row = {'path': path, 'scope': 'course_1', 'id': '7', 'version': 'a' * 64}
        cache = set()
        with patch('platform_compat.is_reparse_or_symlink', side_effect=lambda p: p == junction):
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, 'local_file_unsafe'):
                    local_files.checked_path(self.root, row, cache)
                self.assertNotIn(path.parent, cache)
        self.assertEqual(local_files.checked_path(self.root, row, cache), path)

    def test_archive_blocks_each_text_output_before_writing_it(self):
        course = {'scope': 'course_1', 'name': 'Offline'}
        leak = '{"CaNvAs_ToKeN" \t: "synthetic"}'
        cases = [
            ('notes', {'tasks': [{'kind': 'manual', 'note': leak}]}, []),
            ('html', {'announcements': [{'scope': 'course_1', 'text': leak}]}, []),
            ('coverage', {'local_files': {'status': 'UNAVAILABLE', 'note': leak}}, ['index.html']),
            ('manifest', {'tasks': [{'scope': 'course_1', 'key': leak,
                                     'status': 'todo', 'source_state': 'missing'}]},
             ['index.html', 'COVERAGE.md']),
            ('manifest_compact', {'tasks': [{'scope': 'course_1', 'key': '{"cookie":"synthetic"}',
                                             'status': 'todo', 'source_state': 'missing'}]},
             ['index.html', 'COVERAGE.md']),
        ]
        wb = SimpleNamespace(root=self.root, lock=threading.Lock(), store=Mock())
        write_bytes = Path.write_bytes
        for output, view, before in cases:
            wb.overview = Mock(return_value=dict(view, courses=[course]))
            written = []

            def record(path, data):
                written.append(path.name)
                return write_bytes(path, data)

            # Gap details also appear in HTML. Isolate the later Markdown check.
            render = Mock(return_value='<html></html>') if output == 'coverage' else archive._render_offline_html
            with self.subTest(output=output), patch.object(Path, 'write_bytes', record), \
                    patch.object(archive, '_render_offline_html', render), \
                    patch.object(archive, 'app_timezone', return_value=dt.timezone.utc):
                with self.assertRaisesRegex(ValueError, 'archive_credential_leak_detected'):
                    archive.export_archive(wb, include_files=False)
                self.assertEqual(written, before)
                self.assertEqual(list((self.base / 'exports').iterdir()), [])
                wb.store.set_setting.assert_not_called()

    def test_legacy_read_only_windows_uri(self):
        path = Mock()
        path.lstat.return_value = Path(__file__).lstat()
        path.absolute.return_value = PureWindowsPath('C:/旧 数据/100% #1.sqlite3')
        with patch.object(legacy.sqlite3, 'connect') as connect:
            legacy._ro(path)
        connect.assert_called_once_with('file:///C:/%E6%97%A7%20%E6%95%B0%E6%8D%AE/100%25%20%231.sqlite3?mode=ro',
                                        uri=True, timeout=10)
        path.resolve.assert_not_called()

    def test_legacy_read_only_special_path_and_symlink(self):
        path = self.root / '旧 数据 % #.sqlite3'
        with closing(sqlite3.connect(path)) as db:
            db.execute('CREATE TABLE records(id)')
        with closing(legacy._ro(path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM records').fetchone(), (0,))
            db.execute('PRAGMA query_only=OFF')
            with self.assertRaises(sqlite3.OperationalError):
                db.execute('INSERT INTO records VALUES (1)')
        link = self.root / 'link.sqlite3'
        link.symlink_to(path)
        with self.assertRaisesRegex(ValueError, 'legacy_unsafe_file'):
            legacy._ro(link)

    def test_legacy_apply_and_undo_reject_replaced_database_before_connect(self):
        importer = legacy.LegacyImporter(Store(self.root), sources=[])
        snapshot = importer.preview()['snapshot_id']
        saved = importer.path.rename(self.root / 'original.sqlite3')
        for kind in ('symlink', 'hardlink', 'directory'):
            if kind == 'symlink':
                importer.path.symlink_to(saved)
            elif kind == 'hardlink':
                importer.path.hardlink_to(saved)
            else:
                importer.path.mkdir()
            error = 'legacy_symlink_path' if kind == 'symlink' else 'legacy_unsafe_file'
            for method, args in ((importer.apply, (snapshot, {})), (importer.undo, ('a' * 64,))):
                with self.subTest(kind=kind, method=method.__name__), patch.object(legacy.sqlite3, 'connect') as connect:
                    with self.assertRaisesRegex(ValueError, error):
                        method(*args)
                    connect.assert_not_called()
            if kind == 'directory':
                importer.path.rmdir()
            else:
                importer.path.unlink()

    def test_legacy_save_rejects_replaced_parent(self):
        importer = legacy.LegacyImporter(self.root, sources=[])
        moved = self.root.rename(self.base / 'moved')
        self.root.symlink_to(moved, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'legacy_symlink_path'):
            importer._save('preview.json', {})
        self.assertFalse((moved / 'legacy-import' / 'preview.json').exists())
