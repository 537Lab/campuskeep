import io
import json
import sqlite3
import tempfile
import threading
import unittest
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import data_lifecycle
import storage_location
import sync
from desktop_sync import DesktopSync
from sync_checkpoint import Checkpoint


def page(number, *links):
    response = io.BytesIO(json.dumps([{'id': number}]).encode())
    response.headers = Message()
    for link in links:
        response.headers['Link'] = link
    return response


class StorageSyncFixes(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.data = self.root / 'private' / 'data'
        self.data.mkdir(parents=True)
        (self.data.parent / 'config.json').write_text('{"canvas_url":"https://canvas.invalid"}')

    def test_next_in_second_header(self):
        api = Mock(base='https://canvas.invalid')
        api.request.side_effect = [page(1, '<?page=1>; rel="first"', '<?page=2>; rel="next"'), page(2)]
        self.assertEqual(sync.API.get(api, 'courses'), [{'id': 1}, {'id': 2}])
        api.request.assert_called_with('https://canvas.invalid/api/v1/courses?page=2')

    def test_invalid_pagination_across_headers(self):
        for first, second, code in [
            ('<?page=2>; rel=next', '<?page=3>; rel=next', 'pagination_link_invalid'),
            ('<?page=1>; rel=first', '<https://other.invalid/>; rel=next', 'pagination_cross_origin'),
            ('<?page=1>; rel=first', '<?per_page=100>; rel=next', 'pagination_loop'),
        ]:
            with self.subTest(code=code):
                api = Mock(base='https://canvas.invalid')
                api.request.return_value = page(1, first, second)
                with self.assertRaisesRegex(sync.Failure, code):
                    sync.API.get(api, 'courses')
                self.assertEqual(api.request.call_count, 1)

    def test_relocation_rejects_either_database_or_lone_sidecar(self):
        wb = SimpleNamespace(root=self.data)
        for db in ('history.sqlite3', 'workbench.sqlite3'):
            for suffix in ('', '-wal', '-shm', '-journal'):
                with self.subTest(db=db, suffix=suffix):
                    target = self.root / ('prior-' + db + suffix)
                    path = target / 'data' / (db + suffix)
                    path.parent.mkdir(parents=True)
                    path.write_bytes(b'old')
                    with patch.object(storage_location, 'pointer_file_path', return_value=self.root / 'pointer'):
                        with self.assertRaisesRegex(ValueError, 'storage_target_has_existing_data'):
                            storage_location.relocate_storage(wb, target)
                    self.assertEqual(path.read_bytes(), b'old')
                    self.assertFalse((self.root / 'pointer').exists())

    def test_desktop_preserves_unfinished_cli_checkpoint(self):
        checkpoint = Checkpoint(self.data, 'cli')
        checkpoint.complete_scope('course_1', {'id': 1}, [])
        before = checkpoint.path.read_bytes()
        store = Mock(setting={}.get)
        desktop = DesktopSync(SimpleNamespace(root=self.data, store=store, lock=threading.Lock()))
        client = Mock(used=0, row_observations={1: sync.now()}, last_pages=[{'observed_at': sync.now()}],
                      receipts=[], terminal=True)
        client.get.return_value = {'data': {'id': 5}}

        def listing(url):
            if client.progress:
                client.progress(1, 1)
            return [{'id': 1}] if url.startswith('/api/v1/courses?') else []

        client.list.side_effect = listing
        with patch.object(desktop, 'apply_batches', return_value={}), patch('study_portal.build'):
            desktop.run('live', [1], client)
        self.assertEqual(desktop.state()['status'], 'success')
        self.assertEqual(checkpoint.path.read_bytes(), before)
        client.get.side_effect = ValueError('canvas_auth_failed')
        desktop.run('live', [1], client)
        self.assertEqual(desktop.state()['status'], 'failed')
        self.assertEqual(checkpoint.path.read_bytes(), before)

    def test_summary_reads_changes_once(self):
        store = sync.Store(self.data)
        self.addCleanup(store.db.close)
        job = sync.Sync({'cloud_adapter': {}}, SimpleNamespace(base='https://canvas.invalid'), store)
        store.ingest('course_1', 'files', [{'id': 1, 'name': 'lecture'}], job.stamp)
        statements = []
        store.db.set_trace_callback(statements.append)
        job.summaries('success')
        self.assertEqual(len([s for s in statements if 'from changes' in s.lower()]), 1)
        self.assertIn('lecture', (self.data / 'LATEST_CHANGES.txt').read_text(encoding='utf-8'))

    def test_backup_restores_download_bytes_and_live_history(self):
        folder = self.data / 'courses/course_1/files/2/revision'
        folder.mkdir(parents=True)
        originals = ['poetry.lock', 'lab-journal', 'sample-wal', 'sample-shm',
                     'history.sqlite3', 'notes.db', '.example', 'demo.pyc']
        for name in originals:
            (folder / name).write_bytes(name.encode() + b'\x00\xff')
        (self.data / 'sync.lock').touch()
        db = sqlite3.connect(self.data / 'history.sqlite3')
        self.addCleanup(db.close)
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE notes (text)')
        db.execute("INSERT INTO notes VALUES ('saved')")
        db.commit()
        snapshot = self.root / 'snapshot'
        report = data_lifecycle.backup(self.data.parent, snapshot)
        self.assertEqual(set(report['databases']), {'data/history.sqlite3'})
        self.assertEqual(report['databases']['data/history.sqlite3']['tables']['notes']['count'], 1)
        for name in ('sync.lock', 'history.sqlite3-wal', 'history.sqlite3-shm'):
            self.assertFalse((snapshot / 'data' / name).exists())
        target = self.root / 'restored'
        data_lifecycle.restore(snapshot, target, 'beta', allow_test_root=True)
        for name in originals:
            original = folder / name
            self.assertEqual((target / original.relative_to(self.data.parent)).read_bytes(), original.read_bytes())

    def test_readable_export_preserves_annotations_and_personal_files(self):
        source = self.data / 'courses/course_1/lab.pdf'
        source.parent.mkdir(parents=True)
        source.write_bytes(b'lecture')
        mirror = self.root / 'mirror'
        course = mirror / sync.READABLE_COURSES_DIR / 'course_1'
        course.mkdir(parents=True)
        (course / 'lab.pdf').write_bytes(b'personal')
        sync._build_readable_courses(self.data, mirror)
        self.assertEqual((course / 'lab.pdf').read_bytes(), b'personal')
        (course / 'lab (2).pdf').write_bytes(b'annotations')
        sync._build_readable_courses(self.data, mirror)
        source.write_bytes(b'updated')
        sync._build_readable_courses(self.data, mirror)
        self.assertEqual({p.name: p.read_bytes() for p in course.iterdir()}, {
            'lab.pdf': b'personal', 'lab (2).pdf': b'annotations', 'lab (3).pdf': b'updated'})
        source.unlink()
        sync._build_readable_courses(self.data, mirror)
        self.assertEqual({p.name for p in course.iterdir()}, {'lab.pdf', 'lab (2).pdf'})
        self.assertEqual(len(list((mirror / '历史课件').rglob('lab (3).pdf'))), 1)

    def test_dataset_note_respects_personal_copy(self):
        folder = self.data / 'courses/course_1'
        folder.mkdir(parents=True)
        for number in range(31):
            (folder / f'{number}.npy').touch()
        mirror = self.root / 'mirror'
        note = mirror / sync.READABLE_COURSES_DIR / 'course_1/图片与数据集说明.txt'
        note.parent.mkdir(parents=True)
        note.write_bytes(b'personal')
        self.assertEqual(sync._build_readable_courses(self.data, mirror), 1)
        self.assertEqual(note.read_bytes(), b'personal')
        self.assertIn('31', note.with_name('图片与数据集说明 (2).txt').read_text(encoding='utf-8'))

    def test_prior_snapshot_with_sqlite_course_still_checks_app_inventory(self):
        rel = 'data/courses/course_1/example.db'
        original = self.data.parent / rel
        original.parent.mkdir(parents=True)
        for path in (original, self.data / 'history.sqlite3'):
            db = sqlite3.connect(path)
            db.execute('CREATE TABLE sample(id)')
            db.close()
        snapshot = self.root / 'snapshot'
        data_lifecycle.backup(self.data.parent, snapshot)
        manifest = snapshot / 'MANIFEST.json'
        info = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertNotIn(rel, info['databases'])
        self.assertEqual((snapshot / rel).read_bytes(), original.read_bytes())
        info['databases'][rel] = data_lifecycle._counts(snapshot / rel)
        manifest.write_text(json.dumps(info), encoding='utf-8')
        data_lifecycle._verify_snapshot(snapshot)
        del info['databases']['data/history.sqlite3']
        manifest.write_text(json.dumps(info), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'lifecycle_snapshot_database_inventory_mismatch'):
            data_lifecycle._verify_snapshot(snapshot)
