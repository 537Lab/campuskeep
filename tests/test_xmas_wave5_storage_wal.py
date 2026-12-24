from contextlib import closing
import json
import shutil
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import history_snapshot
import local_files
import storage_location
import sync
import workbench_store


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / 'old' / 'data'

    def test_record_fetch_single_commit(self):
        store = sync.Store(self.root)
        self.addCleanup(store.db.close)
        runner = sync.Sync({}, None, store)
        statements = []
        store.db.set_trace_callback(statements.append)
        self.assertTrue(runner.record_fetch('account', 'courses', [{'id': 1}], None, 'seen'))
        self.assertEqual(statements.count('COMMIT'), 1)
        self.assertEqual(store.objects('account', 'courses'), [{'id': 1}])
        self.assertEqual(store.db.execute('SELECT status,checked,last_success FROM endpoints').fetchone(),
                         ('ok', 'seen', 'seen'))

    def test_record_fetch_endpoint_failure_rolls_back_observation(self):
        store = sync.Store(self.root)
        self.addCleanup(store.db.close)
        runner = sync.Sync({}, None, store)
        store.endpoint('account', 'courses', 'ok', 'previous')
        store.db.execute("""CREATE TRIGGER interrupt BEFORE UPDATE ON endpoints
                            BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'interrupted'):
            runner.record_fetch('account', 'courses', [{'id': 1}], None, 'new')
        self.assertFalse(store.db.in_transaction)
        for table in ('objects', 'changes', 'observations', 'observation_times', 'observation_coverage'):
            self.assertEqual(store.db.execute('SELECT count(*) FROM ' + table).fetchone(), (0,), table)
        self.assertEqual(store.db.execute('SELECT checked,last_success FROM endpoints').fetchone(),
                         ('previous', 'previous'))

    def test_edit_task_preserves_concurrent_note(self):
        editor = workbench_store.Store(self.root)
        writer = workbench_store.Store(self.root)
        key = editor.add_task({'title': 'Report', 'note': 'draft'})
        read = editor.task_states

        def read_then_write(keys=None):
            baseline = read(keys)
            if keys == [key]:
                writer.save_task({'key': key, 'patch': {'note': 'committed'}})
            return baseline

        with patch.object(editor, 'task_states', read_then_write):
            with self.assertRaisesRegex(ValueError, 'task_revision_conflict'):
                editor.edit_task(key, {'status': 'done'})
        self.assertEqual(read()[key]['note'], 'committed')
        self.assertEqual(read()[key]['status'], 'todo')
        state = editor.edit_task(key, {'status': 'done'})
        self.assertEqual(state, read()[key])
        self.assertEqual((state['status'], state['note']), ('done', 'committed'))

    def prepare_move(self):
        self.old = self.root.parent
        self.target = self.base / 'new'
        self.wb = SimpleNamespace(root=self.root, lock=threading.Lock())
        default = patch.object(storage_location, 'default_channel_root', return_value=self.base / 'default')
        default.start()
        self.addCleanup(default.stop)
        pending = patch.object(storage_location, '_PENDING_TARGET', {'dir': None})
        pending.start()
        self.addCleanup(pending.stop)
        snapshot = patch.object(storage_location, 'storage_snapshot', return_value={})
        snapshot.start()
        self.addCleanup(snapshot.stop)
        store = sync.Store(self.root)
        with closing(store.db) as db:
            item = {'id': 7, 'filename': 'slides.pdf', 'size': 5}
            store.ingest('course_1', 'files', [item], sync.now())
            self.rev = local_files.version(item)
            self.rel = Path('courses/course_1/files/7') / self.rev / 'slides.pdf'
            original = self.root / self.rel
            original.parent.mkdir(parents=True)
            original.write_bytes(b'slide')
            for revision in (self.rev, '0' * 64):
                db.execute(sync.BIND_DOWNLOAD, ('course_1', '7', revision, str(original), sync.file_digest(original)))
            db.commit()

    def test_relocation_resolves_verified_copy_without_old_drive(self):
        self.prepare_move()
        external = str(self.base / 'external')
        (self.old / 'config.json').write_text(json.dumps({'recordings_root': external}))
        (self.old / 'preferences').mkdir()
        (self.old / 'preferences/theme.json').write_text('{"dark":true}')
        (self.old / 'ui_preferences.json').write_text('{"schema_version":1}')
        storage_location.relocate_storage(self.wb, self.target)
        self.assertEqual(storage_location.read_saved_custom_base_dir(), self.target)
        self.old.rename(self.base / 'disconnected')
        root = self.target / 'data'
        config = json.loads((self.target / 'config.json').read_text())
        self.assertEqual((config['data_root'], config['recordings_root']), (str(root), external))
        self.assertEqual((self.target / 'preferences/theme.json').read_text(), '{"dark":true}')
        self.assertEqual((self.target / 'ui_preferences.json').read_text(), '{"schema_version":1}')
        catalog = local_files.Catalog(root, 'https://canvas.example')
        key = local_files.opaque('course_1', '7', self.rev)
        self.assertEqual(catalog.resolve(key), root / self.rel)
        with closing(sqlite3.connect(root / 'history.sqlite3')) as db:
            paths = dict(db.execute('SELECT version,path FROM downloads'))
        self.assertEqual(paths['0' * 64], str(self.root / self.rel))

    def test_corrupt_copy_does_not_switch_pointer(self):
        self.prepare_move()
        copy = shutil.copy2

        def corrupt(src, dst):
            copy(src, dst)
            if Path(src) == self.root / self.rel:
                Path(dst).write_bytes(b'wrong')

        with patch.object(shutil, 'copy2', corrupt):
            with self.assertRaisesRegex(ValueError, 'storage_download_hash_mismatch'):
                storage_location.relocate_storage(self.wb, self.target)
        self.assertFalse(storage_location.pointer_file_path().exists())
        self.assertEqual((self.root / self.rel).read_bytes(), b'slide')

    def prepare_wal(self):
        self.root.mkdir(parents=True)
        db = sqlite3.connect(self.root / 'history.sqlite3')
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE evidence(value TEXT)')
        db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        db.execute("INSERT INTO evidence VALUES('wal only')")
        db.commit()
        return db

    def test_windows_snapshot_reads_wal_from_private_copy(self):
        with closing(self.prepare_wal()), patch.object(sys, 'platform', 'win32'):
            with history_snapshot.history_snapshot(self.root) as db:
                opened = Path(db.execute('PRAGMA database_list').fetchone()[2])
                self.assertNotEqual(opened.parent, self.root)
                self.assertEqual(db.execute('SELECT value FROM evidence').fetchone(), ('wal only',))
            self.assertFalse(opened.exists())

    def test_windows_wal_disappears_during_copy(self):
        writer = self.prepare_wal()
        self.addCleanup(writer.close)
        copy = shutil.copy2

        def checkpoint(src, dst):
            copy(src, dst)
            if Path(src).name == 'history.sqlite3':
                writer.close()
                # macOS SQLite can retain an empty WAL after the last close.
                (self.root / 'history.sqlite3-wal').unlink(missing_ok=True)

        with patch.object(sys, 'platform', 'win32'), patch.object(shutil, 'copy2', checkpoint), \
                patch.object(sqlite3, 'connect') as connect:
            with self.assertRaisesRegex(ValueError, 'local_history_changed'):
                with history_snapshot.history_snapshot(self.root):
                    self.fail('accepted a checkpoint during copy')
            connect.assert_not_called()

    def test_windows_rejects_changed_copy_with_same_size(self):
        copy = shutil.copy2
        with closing(self.prepare_wal()), patch.object(sys, 'platform', 'win32'):
            for suffix in ('', '-wal', '-shm'):
                def damage(src, dst):
                    copy(src, dst)
                    if Path(src).name == 'history.sqlite3' + suffix:
                        with Path(dst).open('r+b') as stream:
                            byte = stream.read(1)[0]
                            stream.seek(0)
                            stream.write(bytes([byte ^ 1]))

                with self.subTest(suffix=suffix), patch.object(shutil, 'copy2', damage):
                    with self.assertRaisesRegex(ValueError, 'local_history_changed'):
                        with history_snapshot.history_snapshot(self.root):
                            self.fail('accepted a damaged private copy')

    def test_windows_rejects_source_replacement_with_identical_bytes(self):
        self.prepare_wal().close()
        copy = shutil.copy2

        def replace_main(src, dst):
            copy(src, dst)
            if Path(src).name == 'history.sqlite3':
                replacement = self.root / 'replacement'
                copy(src, replacement)
                replacement.replace(src)

        with patch.object(sys, 'platform', 'win32'), patch.object(shutil, 'copy2', replace_main):
            with self.assertRaisesRegex(ValueError, 'local_history_changed'):
                with history_snapshot.history_snapshot(self.root):
                    self.fail('accepted a replacement database')
