"""Offline regressions with synthetic files, metadata and transport bodies."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from classroom_library import Library, sha
from desktop_files import DesktopDownload
from download_relocation import prepare_download_copy
from local_files import Catalog, version
from sync import Store
from workbench_store import Store as LectureStore

ORIGIN = 'https://canvas.example.invalid'


class Client:
    origin = ORIGIN

    def __init__(self, meta):
        self.meta = meta
        self.used = 0
        self.budget = 140
        self.closed = False
        self.api = SimpleNamespace(request=lambda url, **kwargs: url)

    def get(self, path):
        self.used += 1
        return {'data': {'id': 42} if path.endswith('/profile') else self.meta}

    def close(self):
        self.closed = True


class Transport:
    def __init__(self, body):
        self.body = body

    def open(self, request, timeout):
        response = io.BytesIO(self.body)
        response.status = 200
        response.headers = {'Content-Type': 'application/pdf'}
        return response


class FilesRegression(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='dec-files-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / 'data'
        self.root.mkdir()
        config = self.base / 'config.json'
        config.write_text(json.dumps({'canvas_url': ORIGIN, 'timezone': 'Asia/Shanghai',
                                     'data_dir': str(self.root), 'data_root': str(self.root)}))
        env = patch.dict(os.environ, {'HOME': str(self.base), 'CAMPUSKEEP_CONFIG': str(config)})
        env.start()
        self.addCleanup(env.stop)
        network = patch('rc_runtime.manual_network', contextlib.nullcontext)
        network.start()
        self.addCleanup(network.stop)
        self.body = b'%PDF-1.4 synthetic'
        self.meta = {'id': 7, 'course_id': 42, 'filename': 'Lab.pdf',
                     'size': len(self.body), 'updated_at': '2026-12-01T00:00:00Z',
                     'url': ORIGIN + '/files/7/download'}
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)
        self.store.ingest('course_42', 'files', [self.meta], 'fixture',
                          observed_at='2026-12-01T00:00:00Z')
        self.entry = Catalog(self.root, ORIGIN).entries[0]
        wb = SimpleNamespace(root=self.root, lock=threading.RLock())
        desktop = SimpleNamespace(config={'canvas_url': ORIGIN},
                                  state=lambda: {'course_scope': [42], 'status': 'idle'})
        self.download = DesktopDownload(wb, desktop, SimpleNamespace(state=lambda: {'status': 'idle'}))

    def target(self):
        return self.root / 'courses/course_42/files/7' / version(self.meta) / 'Lab.pdf'

    def save_binding(self):
        path = self.target()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.body)
        self.store.db.execute('INSERT INTO downloads VALUES(?,?,?,?,?)',
                              ('course_42', '7', version(self.meta), str(path),
                               hashlib.sha256(self.body).hexdigest()))
        self.store.db.commit()
        return path

    def run_batch(self, entry=None):
        entry = entry or self.entry
        self.download.save({'status': 'running', 'files': {entry['key']: {'status': 'queued'}}})
        self.download.run_batch([entry], Client(self.meta), Transport(self.body))
        return self.download.state()

    def test_batch_source_link_returns_actionable_current_key(self):
        self.store.db.execute('DELETE FROM objects')
        self.store.db.commit()
        self.store.ingest('course_42', 'assignments', [{'id': 8, 'description':
                          '<a href="/courses/42/files/7">Lab</a>'}], 'linked')
        entry = Catalog(self.root, ORIGIN).entries[0]
        state = self.run_batch(entry)
        self.assertEqual(state['status'], 'success')
        current = Catalog(self.root, ORIGIN)
        key = state['files'][entry['key']]['file_key']
        self.assertNotEqual(key, entry['key'])
        with current.open_verified(key) as opened:
            self.assertEqual(opened.stream.read(), self.body)

    def test_batch_same_size_disk_change_is_not_success(self):
        real = os.fsync
        def corrupt(fd):
            path = next(self.target().parent.glob('*.part-*'))
            path.write_bytes(b'x' * len(self.body))
            real(fd)
        with patch('os.fsync', side_effect=corrupt), patch.object(self.download, 'save'):
            with self.assertRaisesRegex(ValueError, 'local_file_changed'):
                self.download._download_single(self.entry, Client(self.meta), Transport(self.body),
                                               42, lambda message: None, time.monotonic() + 30)

    def test_download_preserves_existing_target(self):
        target = self.target()
        target.parent.mkdir(parents=True)
        target.write_bytes(b'local edit')
        state = self.run_batch()
        self.assertEqual(state['status'], 'success')
        self.assertEqual(target.read_bytes(), b'local edit')
        with Catalog(self.root, ORIGIN).open_verified(self.entry['key']) as opened:
            self.assertEqual(opened.stream.read(), self.body)

    def test_recovered_name_collision_preserves_both_local_files(self):
        from platform_compat import fit_path_for_windows
        target = self.target()
        target.parent.mkdir(parents=True)
        target.write_bytes(b'original edit')
        recovered = self.download._recovered_target(target, fit_path_for_windows, 123)
        recovered.write_bytes(b'previous recovered edit')
        with patch('time.time_ns', return_value=123):
            state = self.run_batch()
        self.assertEqual(state['status'], 'success')
        self.assertEqual(target.read_bytes(), b'original edit')
        self.assertEqual(recovered.read_bytes(), b'previous recovered edit')

    def test_missing_parent_is_missing_local_and_relocation_missing(self):
        path = self.save_binding()
        path.unlink()
        path.parent.rmdir()
        self.assertEqual(Catalog(self.root, ORIGIN).entries[0]['status'], 'MISSING_LOCAL')
        result = prepare_download_copy(self.root, self.base / 'copy')
        self.assertEqual(result['counts'], {'MISSING': 1})

    def test_selected_unsafe_file_is_not_reported_available(self):
        path = self.save_binding()
        path.unlink()
        outside = self.base / 'outside.pdf'
        outside.write_bytes(self.body)
        path.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, 'download_file_unavailable'):
            self.download.start_batch({'keys': [self.entry['key']], 'consent': True})

    def test_download_refuses_symlink_parent_before_writing(self):
        outside = self.base / 'outside'
        outside.mkdir()
        (self.root / 'courses').symlink_to(outside, target_is_directory=True)
        state = self.run_batch()
        self.assertEqual(state['status'], 'failed')
        self.assertEqual(list(outside.iterdir()), [])

    def test_single_download_preserves_local_copy_and_verifies_new_copy(self):
        path = self.target()
        path.parent.mkdir(parents=True)
        path.write_bytes(b'personal edit')
        self.download.save({'status': 'running', 'files': {self.entry['key']: {'status': 'running'}}})
        client = Client(self.meta)
        self.download.run(self.entry, client, Transport(self.body))
        self.assertEqual(self.download.state()['status'], 'success')
        self.assertTrue(client.closed)
        self.assertEqual(path.read_bytes(), b'personal edit')
        with Catalog(self.root, ORIGIN).open_verified(self.download.state()['file_key']) as opened:
            self.assertEqual(opened.stream.read(), self.body)
            self.assertEqual(opened.path.stat().st_nlink, 1)

    def test_catalog_detects_byte_change_and_duplicate_mapping(self):
        path = self.save_binding()
        catalog = Catalog(self.root, ORIGIN)
        path.write_bytes(b'x' * len(self.body))
        with self.assertRaisesRegex(ValueError, 'local_file_changed'):
            catalog.open_verified(self.entry['key'])
        self.store.db.execute('ALTER TABLE downloads RENAME TO unique_downloads')
        self.store.db.execute('CREATE TABLE downloads AS SELECT * FROM unique_downloads')
        self.store.db.execute('INSERT INTO downloads SELECT * FROM downloads')
        self.store.db.commit()
        self.assertEqual(Catalog(self.root, ORIGIN).entries[0]['status'], 'AMBIGUOUS')


class LectureRegression(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='dec-lectures-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.raw = self.base / 'recordings/COURSE/01_原始录音'
        self.raw.mkdir(parents=True)
        self.source = self.raw / 'Lecture.wav'
        self.source.write_bytes(b'original audio')
        self.store = LectureStore(self.base / 'data')
        self.library = Library(self.base / 'data', self.base / 'recordings', self.store)

    def complete(self, source=None):
        source = source or self.source
        output = self.raw.parent / '02_转写' / (source.stem + '_' + sha(source)[:8])
        run = output / 'run_test'
        run.mkdir(parents=True)
        (run / (source.stem + '.json')).write_text(json.dumps({'segments': [
            {'start': 0, 'end': 1, 'text': 'synthetic transcript'}]}))
        (run / (source.stem + '.srt')).write_text('synthetic srt')
        (output / '完成.json').write_text(json.dumps({'source_sha256': sha(source),
            'srt_files': ['run_test/' + source.stem + '.srt']}))
        return output

    def test_preserved_mtime_replacement_is_new_content(self):
        self.complete()
        first = self.library.catalog()[0]
        info = self.source.stat()
        replacement = self.raw / 'replacement'
        replacement.write_bytes(b'different data')
        os.utime(replacement, ns=(info.st_atime_ns, info.st_mtime_ns))
        replacement.replace(self.source)
        row = self.library.catalog()[0]
        self.assertNotEqual(first['id'], row['id'])
        self.assertEqual(row['status'], 'new')

    def test_incomplete_expected_output_does_not_hide_completed_duplicate(self):
        completed = self.complete()
        duplicate = self.raw / 'A duplicate.wav'
        duplicate.write_bytes(self.source.read_bytes())
        expected = self.raw.parent / '02_转写' / (duplicate.stem + '_' + sha(duplicate)[:8])
        expected.mkdir()
        (expected / '完成.json').write_text(json.dumps({'source_sha256': sha(duplicate),
            'srt_files': ['run_missing/A duplicate.srt']}))
        row = self.library.catalog()[0]
        self.assertEqual(row['status'], 'transcribed')
        self.assertEqual(Path(row['output']), completed)
        self.assertEqual(len(self.library.catalog()), 1)
        self.assertEqual(self.library.segments(row)[0]['text'], 'synthetic transcript')

    def test_missing_srt_is_not_completed(self):
        output = self.complete()
        (output / 'run_test/Lecture.srt').unlink()
        self.assertNotEqual(self.library.catalog()[0]['status'], 'transcribed')

    def test_worker_refuses_source_replaced_after_selection(self):
        import classroom_worker
        row = self.library.catalog()[0]
        self.source.write_bytes(b'replacement audio')
        with (patch('classroom_worker.Library.get', return_value=row),
              patch('classroom_worker.ensure_awake'),
              patch('classroom_worker.engine.transcribe') as engine):
            with self.assertRaisesRegex(RuntimeError, 'source_changed'):
                classroom_worker.run(self.base / 'data', self.base / 'recordings', row['id'])
        engine.assert_not_called()


if __name__ == '__main__':
    unittest.main()
