"""Offline regressions using synthetic data and an isolated HOME only."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import backup
import data_lifecycle as lifecycle
import legacy_import as legacy
from local_files import Catalog, version
import semester_archive as archive


class SyntheticStore:
    def __init__(self):
        self.settings = {}

    def setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value


class IsolatedData(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='dec-backup-')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.private = self.base / 'private'
        self.root = self.private / 'data'
        self.root.mkdir(parents=True)
        self.recordings = self.private / 'recordings'
        self.recordings.mkdir()
        self.config = self.private / 'config.json'
        self.config.write_text(json.dumps({
            'canvas_url': 'https://canvas.example.invalid',
            'timezone': 'UTC',
            'data_root': str(self.root),
            'recordings_root': str(self.recordings),
        }), encoding='utf-8')
        home = self.base / 'home'
        home.mkdir()
        env = patch.dict(os.environ, HOME=str(home),
                         CAMPUSKEEP_CONFIG=str(self.config),
                         CANVAS_STUDY_CONFIG=str(self.config))
        env.start()
        self.addCleanup(env.stop)
        self.view = {'courses': [{'scope': 'course_1', 'code': 'TEST101'}],
                     'tasks': [], 'announcements': [], 'activities': [],
                     'local_files': {'status': 'READY', 'entries': []}}
        self.wb = SimpleNamespace(root=self.root, lock=threading.RLock(),
                                  store=SyntheticStore(), overview=lambda: self.view)

    def database(self, path, statements):
        with closing(sqlite3.connect(path)) as db:
            for sql, values in statements:
                db.execute(sql, values)
            db.commit()

    def download(self, payload=b'synthetic original'):
        metadata = {'id': 1, 'course_id': 1, 'filename': 'lecture.txt',
                    'size': len(payload), 'updated_at': '2026-12-01T00:00:00Z'}
        revision = version(metadata)
        path = self.root / 'courses/course_1/files/1' / revision / 'lecture.txt'
        path.parent.mkdir(parents=True)
        path.write_bytes(payload)
        body = json.dumps(metadata)
        self.database(self.root / 'history.sqlite3', [
            ('CREATE TABLE objects(scope TEXT,kind TEXT,id TEXT,body TEXT,hash TEXT,state TEXT,last_seen TEXT)', ()),
            ('CREATE TABLE downloads(scope TEXT,id TEXT,version TEXT,path TEXT,hash TEXT)', ()),
            ('INSERT INTO objects VALUES(?,?,?,?,?,?,?)',
             ('course_1', 'files', '1', body, hashlib.sha256(body.encode()).hexdigest(), 'active', '2026-12-01T00:00:00Z')),
            ('INSERT INTO downloads VALUES(?,?,?,?,?)',
             ('course_1', '1', revision, str(path), hashlib.sha256(payload).hexdigest())),
        ])
        catalog = Catalog(self.root, 'https://canvas.example.invalid')
        self.assertEqual(catalog.status, 'READY')
        self.assertEqual(len(catalog.entries), 1)
        self.assertEqual(catalog.entries[0]['status'], 'AVAILABLE')
        self.view['local_files']['entries'] = catalog.entries
        return path

    def export(self, **kwargs):
        result = archive.export_archive(self.wb, **kwargs)
        folder = self.private / 'exports' / result['archive']['directory_name']
        return result, folder, json.loads((folder / 'MANIFEST.json').read_text())

    def assert_manifest(self, folder, manifest):
        paths = [row['path'] for row in manifest['files']]
        self.assertEqual(len(paths), len(set(paths)))
        for row in manifest['files']:
            content = (folder / row['path']).read_bytes()
            self.assertEqual(len(content), row['size'])
            self.assertEqual(hashlib.sha256(content).hexdigest(), row['sha256'])


class BackupRegressions(IsolatedData):
    def test_named_files_cannot_be_symlinks_to_unselected_files(self):
        outside = self.base / 'outside.txt'
        outside.write_text('synthetic external content')
        for name in ('STATUS.txt', 'history.sqlite3'):
            with self.subTest(name=name):
                link = self.root / name
                link.symlink_to(outside)
                destination = self.base / ('snapshots-' + name)
                with self.assertRaisesRegex(ValueError, 'symlink'):
                    backup.create(destination)
                link.unlink()
                self.assertEqual(list(destination.iterdir()), [])

    def test_config_secrets_are_excluded_but_preferences_survive(self):
        config = json.loads(self.config.read_text())
        config.update(canvas_token='SYNTHETIC_CANVAS_SECRET', cookie='SYNTHETIC_COOKIE',
                      provider={'api_key': 'SYNTHETIC_AI_SECRET', 'model': 'example'})
        self.config.write_text(json.dumps(config))
        result = backup.create(self.base / 'snapshots')
        exported = json.loads((result / 'config.json').read_text())
        self.assertNotIn('SYNTHETIC_', json.dumps(exported))
        self.assertEqual(exported['provider'], {'model': 'example'})
        self.assertEqual(exported['canvas_url'], config['canvas_url'])

    def test_file_symlink_is_not_dereferenced_into_backup(self):
        outside = self.base / 'outside-secret.txt'
        outside.write_text('synthetic private content')
        raw = self.root / 'raw'
        raw.mkdir()
        (raw / 'leak.txt').symlink_to(outside)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            backup.create(self.base / 'snapshots', include_files=True)
        self.assertEqual(outside.read_text(), 'synthetic private content')
        self.assertEqual(list((self.base / 'snapshots').iterdir()), [])

    def test_source_failure_never_publishes_snapshot(self):
        (self.root / 'history.sqlite3').write_bytes(b'not a database')
        with self.assertRaises(sqlite3.DatabaseError):
            backup.create(self.base / 'snapshots')
        self.assertEqual(list((self.base / 'snapshots').iterdir()), [])


class ArchiveRegressions(IsolatedData):
    def test_existing_zip_collision_preserves_previous_export(self):
        exports = self.private / 'exports'
        exports.mkdir()
        archive_id = '20261201-000000-abcdef'
        previous = exports / ('CampusKeep-Archive-' + archive_id + '.zip')
        previous.write_bytes(b'previous synthetic ZIP')
        class FrozenDateTime:
            @classmethod
            def now(cls, tz):
                return SimpleNamespace(isoformat=lambda: '2026-12-01T00:00:00Z',
                                       strftime=lambda fmt: '20261201-000000')
        with patch.object(archive.dt, 'datetime', FrozenDateTime), \
                patch.object(archive.uuid, 'uuid4', return_value=SimpleNamespace(hex='abcdef' + '0' * 26)):
            with self.assertRaises(FileExistsError):
                archive.export_archive(self.wb)
        self.assertEqual(previous.read_bytes(), b'previous synthetic ZIP')
        self.assertEqual(list(exports.iterdir()), [previous])

    def test_unknown_scope_does_not_export_unselected_personal_notes(self):
        self.view['tasks'] = [{'key': 'manual/' + 'a' * 32, 'kind': 'manual',
                               'title': 'Private plan', 'note': 'SYNTHETIC_PRIVATE_NOTE', 'status': 'todo'}]
        result, folder, manifest = self.export(scopes=['course_999'], create_zip=False)
        self.assertEqual(result['archive']['summary']['manual_tasks_count'], 0)
        self.assertNotIn('SYNTHETIC_PRIVATE_NOTE', (folder / 'index.html').read_text())
        self.assertEqual(list((folder / 'notes').iterdir()), [])
        self.assert_manifest(folder, manifest)

    def test_explicit_personal_scope_includes_personal_notes(self):
        self.view['tasks'] = [{'key': 'manual/' + 'a' * 32, 'kind': 'manual',
                               'title': 'Private plan', 'note': 'synthetic note', 'status': 'todo'}]
        result, folder, manifest = self.export(scopes=[''], create_zip=False)
        self.assertEqual(result['archive']['summary']['manual_tasks_count'], 1)
        self.assertIn('synthetic note', (folder / 'index.html').read_text())
        self.assert_manifest(folder, manifest)

    def test_mutation_after_verification_becomes_a_gap(self):
        path = self.download()
        copy = shutil.copyfileobj
        def mutate(source, destination, *args):
            if os.path.samestat(os.fstat(source.fileno()), path.stat()):
                path.write_bytes(b'changed after verification')
            copy(source, destination, *args)
        with patch.object(archive.shutil, 'copyfileobj', side_effect=mutate):
            result, folder, manifest = self.export(create_zip=True)
        self.assertEqual(manifest['copied_files'], [])
        self.assertEqual(manifest['summary']['gaps_count'], 1)
        self.assertEqual(manifest['gaps'][0]['kind'], 'file_copy_failed')
        self.assert_manifest(folder, manifest)
        with zipfile.ZipFile(self.private / 'exports' / result['archive']['zip_name']) as zf:
            self.assertFalse(any('/files/' in name for name in zf.namelist()))

    def test_excluded_files_are_recorded_as_gaps(self):
        self.download()
        _, folder, manifest = self.export(include_files=False, create_zip=False)
        self.assertEqual(manifest['copied_files'], [])
        self.assertEqual(manifest['summary']['gaps_count'], 1)
        self.assertEqual(manifest['gaps'][0]['kind'], 'file_excluded')
        self.assert_manifest(folder, manifest)

    def test_successful_export_preserves_bytes_zip_and_history(self):
        original = self.download()
        result, folder, manifest = self.export(create_zip=True)
        self.assertEqual(manifest['summary']['gaps_count'], 0)
        self.assertEqual(len(manifest['copied_files']), 1)
        self.assertEqual((folder / manifest['copied_files'][0]['relative_path']).read_bytes(), original.read_bytes())
        self.assert_manifest(folder, manifest)
        with zipfile.ZipFile(self.private / 'exports' / result['archive']['zip_name']) as zf:
            expected = {folder.name + '/' + row['path'] for row in manifest['files']} | {folder.name + '/MANIFEST.json'}
            self.assertEqual(set(zf.namelist()), expected)
            for name in expected:
                self.assertEqual(zf.read(name), (folder / Path(name).relative_to(folder.name)).read_bytes())
        self.assertEqual(self.wb.store.settings['semester_archives'][0],
                         {k: v for k, v in result['archive'].items() if k != 'exists'})

    def test_zip_failure_does_not_publish_or_leave_history(self):
        self.download()
        with patch.object(archive.zipfile.ZipFile, 'write', side_effect=OSError('synthetic zip failure')):
            with self.assertRaisesRegex(OSError, 'synthetic zip failure'):
                archive.export_archive(self.wb)
        self.assertEqual(list((self.private / 'exports').iterdir()), [])
        self.assertEqual(self.wb.store.settings, {})

    def test_history_failure_does_not_leave_published_artifacts(self):
        with patch.object(self.wb.store, 'set_setting', side_effect=OSError('synthetic store failure')):
            with self.assertRaisesRegex(OSError, 'synthetic store failure'):
                archive.export_archive(self.wb)
        self.assertEqual(list((self.private / 'exports').iterdir()), [])
        self.assertEqual(self.wb.store.settings, {})


class LifecycleRegressions(IsolatedData):
    def test_schema_failure_rolls_back_both_databases(self):
        self.database(self.root / 'history.sqlite3', [
            ('CREATE TABLE sample(value TEXT)', ()),
            ('INSERT INTO sample VALUES(?)', ('keep history',))])
        self.database(self.root / 'workbench.sqlite3', [
            ('CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY,applied_at TEXT,description TEXT)', ()),
            ("CREATE TRIGGER fail_migration BEFORE INSERT ON schema_migrations BEGIN SELECT RAISE(ABORT,'synthetic migration failure'); END", ())])
        before = {name: lifecycle._counts(self.root / name)
                  for name in ('history.sqlite3', 'workbench.sqlite3')}
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'synthetic migration failure'):
            lifecycle.migrate_schema(self.private)
        for name, info in before.items():
            self.assertEqual(lifecycle._counts(self.root / name), info)
        saved, = self.private.glob('pre-migration-backup-*')
        for name, info in before.items():
            self.assertEqual(lifecycle._counts(saved / name), info)

    def test_future_schema_refusal_does_not_publish_restore(self):
        self.database(self.root / 'workbench.sqlite3', [('PRAGMA user_version=99', ())])
        snapshot = self.base / 'snapshot'
        lifecycle.backup(self.private, snapshot)
        with self.assertRaisesRegex(RuntimeError, 'newer_version'):
            lifecycle.restore(snapshot, self.base / 'restored', 'beta', allow_test_root=True)
        self.assertFalse((self.base / 'restored').exists())
        self.assertFalse(list(self.base.glob('.restore-*')))

    def test_busy_source_and_concurrent_mutation_never_publish(self):
        lock = self.root / '.workbench-writer.lock'
        lock.touch(mode=0o600)
        with lock.open('r') as handle:
            lifecycle.lock_file(handle, exclusive=True, nonblocking=True)
            with self.assertRaisesRegex(RuntimeError, 'source_busy'):
                lifecycle.backup(self.private, self.base / 'snapshot')
        self.assertFalse((self.base / 'snapshot').exists())
        path = self.root / 'synthetic.txt'
        path.write_text('before')
        copy = shutil.copyfile
        def mutate(source, destination, *args, **kwargs):
            result = copy(source, destination, *args, **kwargs)
            if Path(source) == path:
                path.write_text('concurrent synthetic edit')
            return result
        with patch.object(lifecycle.shutil, 'copyfile', side_effect=mutate):
            with self.assertRaisesRegex(RuntimeError, 'source_changed'):
                lifecycle.backup(self.private, self.base / 'snapshot')
        self.assertFalse((self.base / 'snapshot').exists())
        self.assertEqual(path.read_text(), 'concurrent synthetic edit')

    def test_activation_success_preserves_previous_data_and_rebases_download(self):
        self.download()
        config = json.loads(self.config.read_text())
        config['app_channel'] = 'beta'
        self.config.write_text(json.dumps(config))
        (self.private / 'channel.json').write_text(json.dumps({'version': 1, 'channel': 'beta'}))
        snapshot = self.base / 'snapshot'
        lifecycle.backup(self.private, snapshot)
        marker = self.root / 'current-only.txt'
        marker.write_text('preserve current beta')
        with patch('app_channels.channel_root', return_value=self.private):
            result = lifecycle.activate_restore(snapshot, 'beta', apply=True)
        self.assertTrue(result['applied'])
        self.assertEqual((Path(result['previous_private']) / 'data/current-only.txt').read_text(), 'preserve current beta')
        self.assertTrue(Path(result['pre_restore_backup']).is_dir())
        self.assertFalse(marker.exists())
        self.assertEqual(json.loads((self.private / 'ACTIVATION.json').read_text()), result)
        with closing(sqlite3.connect(self.root / 'history.sqlite3')) as db:
            location, = db.execute('SELECT path FROM downloads').fetchone()
        self.assertTrue(Path(location).is_relative_to(self.root))
        self.assertEqual(Path(location).read_bytes(), b'synthetic original')

    def test_top_level_library_symlinks_are_rejected(self):
        for name in ('recordings', 'preferences'):
            with self.subTest(name=name):
                folder = self.private / name
                if folder.exists():
                    folder.rmdir()
                outside = self.base / ('outside-' + name)
                outside.mkdir()
                (outside / 'private.txt').write_text('synthetic unselected library')
                folder.symlink_to(outside, target_is_directory=True)
                snapshot = self.base / ('snapshot-' + name)
                with self.assertRaisesRegex(ValueError, 'symlink'):
                    lifecycle.backup(self.private, snapshot)
                self.assertFalse(snapshot.exists())
                folder.unlink()

    def test_database_inventory_cannot_omit_a_corrupt_database(self):
        database = self.root / 'extra.db'
        self.database(database, [('CREATE TABLE sample(value TEXT)', ())])
        snapshot = self.base / 'snapshot'
        lifecycle.backup(self.private, snapshot)
        file = snapshot / 'data/extra.db'
        file.write_bytes(b'corrupt synthetic database')
        manifest_path = snapshot / 'MANIFEST.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['databases'] = {}
        row = next(row for row in manifest['files'] if row['path'] == 'data/extra.db')
        row.update(bytes=file.stat().st_size, sha256=hashlib.sha256(file.read_bytes()).hexdigest())
        manifest_path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'database.*inventory'):
            lifecycle.restore(snapshot, self.base / 'restored', 'beta', allow_test_root=True)
        self.assertFalse((self.base / 'restored').exists())

    def test_snapshot_hash_mismatch_preserves_source_and_existing_target(self):
        (self.root / 'synthetic.txt').write_text('original synthetic bytes')
        snapshot = self.base / 'snapshot'
        lifecycle.backup(self.private, snapshot)
        (snapshot / 'data/synthetic.txt').write_text('corrupt bytes')
        target = self.base / 'restored'
        target.mkdir()
        (target / 'keep.txt').write_text('keep current bytes')
        with self.assertRaisesRegex(ValueError, 'hash_mismatch'):
            lifecycle.restore(snapshot, target, 'beta', allow_test_root=True)
        self.assertEqual((target / 'keep.txt').read_text(), 'keep current bytes')
        self.assertEqual((self.root / 'synthetic.txt').read_text(), 'original synthetic bytes')

    def test_closed_wal_backup_does_not_create_source_sidecars(self):
        database = self.root / 'workbench.sqlite3'
        self.database(database, [('PRAGMA journal_mode=WAL', ()),
                                 ('CREATE TABLE sample(value TEXT)', ()),
                                 ('INSERT INTO sample VALUES(?)', ('synthetic WAL row',))])
        self.assertFalse(Path(str(database) + '-wal').exists())
        self.assertFalse(Path(str(database) + '-shm').exists())
        before = database.read_bytes()
        lifecycle.backup(self.private, self.base / 'snapshot')
        self.assertEqual(database.read_bytes(), before)
        self.assertFalse(Path(str(database) + '-wal').exists())
        self.assertFalse(Path(str(database) + '-shm').exists())
        with closing(sqlite3.connect(self.base / 'snapshot/data/workbench.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT value FROM sample').fetchone()[0], 'synthetic WAL row')

    def test_wal_backup_preserves_uncheckpointed_rows(self):
        database = self.root / 'workbench.sqlite3'
        with closing(sqlite3.connect(database)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA wal_autocheckpoint=0')
            db.execute('CREATE TABLE sample(value TEXT)')
            db.execute('INSERT INTO sample VALUES(?)', ('uncheckpointed synthetic row',))
            db.commit()
            self.assertTrue(Path(str(database) + '-wal').exists())
            lifecycle.backup(self.private, self.base / 'snapshot')
        with closing(sqlite3.connect(self.base / 'snapshot/data/workbench.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT value FROM sample').fetchone()[0], 'uncheckpointed synthetic row')

    def test_roundtrip_rebases_exact_download_and_preserves_original(self):
        original = self.download()
        (self.recordings / 'sample.txt').write_text('synthetic recording')
        before = original.read_bytes()
        snapshot = self.base / 'snapshot'
        lifecycle.backup(self.private, snapshot)
        target = self.base / 'restored'
        result = lifecycle.restore(snapshot, target, 'beta', allow_test_root=True)
        self.assertEqual(result['downloads_rebased'], 1)
        with closing(sqlite3.connect(target / 'data/history.sqlite3')) as db:
            location, = db.execute('SELECT path FROM downloads').fetchone()
        self.assertEqual(Path(location).read_bytes(), before)
        self.assertTrue(Path(location).is_relative_to(target))
        self.assertEqual(original.read_bytes(), before)
        self.assertEqual((target / 'recordings/sample.txt').read_text(), 'synthetic recording')
        self.assertFalse(json.loads((target / 'config.json').read_text())['automatic_sync_enabled'])

    def test_database_inventory_cannot_reference_files_outside_snapshot(self):
        snapshot = self.base / 'snapshot'
        lifecycle.backup(self.private, snapshot)
        manifest_path = snapshot / 'MANIFEST.json'
        manifest = json.loads(manifest_path.read_text())
        outside = self.base / 'outside.sqlite3'
        self.database(outside, [('CREATE TABLE private_value(value TEXT)', ())])
        manifest['databases'][str(outside)] = lifecycle._counts(outside)
        manifest_path.write_text(json.dumps(manifest))
        with patch.object(lifecycle, '_counts', wraps=lifecycle._counts) as counts:
            with self.assertRaisesRegex(ValueError, 'manifest'):
                lifecycle.restore(snapshot, self.base / 'restored', 'beta', allow_test_root=True)
            counts.assert_not_called()
        self.assertFalse((self.base / 'restored').exists())

    def test_database_logical_inventory_is_checked(self):
        self.database(self.root / 'workbench.sqlite3', [('CREATE TABLE sample(value TEXT)', ()),
                                                      ('INSERT INTO sample VALUES(?)', ('synthetic',))])
        snapshot = self.base / 'snapshot'
        lifecycle.backup(self.private, snapshot)
        manifest_path = snapshot / 'MANIFEST.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['databases']['data/workbench.sqlite3']['tables']['sample']['count'] = 99
        manifest_path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'database.*mismatch'):
            lifecycle.restore(snapshot, self.base / 'restored', 'beta', allow_test_root=True)
        self.assertFalse((self.base / 'restored').exists())

    def test_restore_failure_keeps_source_and_target_absent(self):
        self.download()
        snapshot = self.base / 'snapshot'
        lifecycle.backup(self.private, snapshot)
        with patch.object(lifecycle, '_safety_settings', side_effect=OSError('synthetic settings failure')):
            with self.assertRaisesRegex(OSError, 'synthetic settings failure'):
                lifecycle.restore(snapshot, self.base / 'restored', 'beta', allow_test_root=True)
        self.assertFalse((self.base / 'restored').exists())
        self.assertFalse(list(self.base.glob('.restore-*')))
        lifecycle._verify_snapshot(snapshot)

    def test_restore_rechecks_copied_bytes_before_publication(self):
        (self.root / 'synthetic.txt').write_text('original synthetic bytes')
        snapshot = self.base / 'snapshot'
        lifecycle.backup(self.private, snapshot)
        copy = shutil.copyfile
        def corrupt(source, destination, *args, **kwargs):
            result = copy(source, destination, *args, **kwargs)
            if Path(destination).name == 'synthetic.txt':
                Path(destination).write_text('changed during restore')
            return result
        with patch.object(lifecycle.shutil, 'copyfile', side_effect=corrupt):
            with self.assertRaisesRegex(ValueError, 'hash_mismatch'):
                lifecycle.restore(snapshot, self.base / 'restored', 'beta', allow_test_root=True)
        self.assertFalse((self.base / 'restored').exists())

    def test_activation_receipt_failure_keeps_current_beta(self):
        self.download()
        config = json.loads(self.config.read_text())
        config['app_channel'] = 'beta'
        self.config.write_text(json.dumps(config))
        (self.private / 'channel.json').write_text(json.dumps({'version': 1, 'channel': 'beta'}))
        snapshot = self.base / 'snapshot'
        lifecycle.backup(self.private, snapshot)
        marker = self.root / 'current-only.txt'
        marker.write_text('preserve current beta')
        write = lifecycle._json
        def fail_receipt(path, value):
            if Path(path).name == 'ACTIVATION.json':
                raise OSError('synthetic activation receipt failure')
            return write(path, value)
        with patch('app_channels.channel_root', return_value=self.private), \
                patch.object(lifecycle, '_json', side_effect=fail_receipt):
            with self.assertRaisesRegex(OSError, 'synthetic activation receipt failure'):
                lifecycle.activate_restore(snapshot, 'beta', apply=True)
        self.assertEqual(marker.read_text(), 'preserve current beta')
        self.assertFalse((self.private / 'ACTIVATION.json').exists())

    def test_lifecycle_config_excludes_cookie_and_singular_credential(self):
        config = json.loads(self.config.read_text())
        config.update(cookie='SYNTHETIC_COOKIE', credential='SYNTHETIC_CREDENTIAL',
                      canvas_token='SYNTHETIC_TOKEN')
        self.config.write_text(json.dumps(config))
        snapshot = self.base / 'snapshot'
        lifecycle.backup(self.private, snapshot)
        for name in ('config.json', 'MANIFEST.json'):
            self.assertNotIn('SYNTHETIC_', (snapshot / name).read_text())


class LegacyRegressions(IsolatedData):
    def test_manual_import_conflict_and_undo_preserve_target_edits(self):
        source = self.base / 'old/data'
        source.mkdir(parents=True)
        schema = [('CREATE TABLE task_state(key TEXT PRIMARY KEY,body TEXT,updated REAL)', ()),
                  ('CREATE TABLE notes(lecture TEXT,segment TEXT,body TEXT,updated REAL,PRIMARY KEY(lecture,segment))', ())]
        key = 'manual/' + 'a' * 32
        before = {'title': 'Synthetic plan', 'course': 'TEST101', 'status': 'doing', 'note': 'current note'}
        incoming = dict(before, status='done', note='old note')
        self.database(self.root / 'workbench.sqlite3', schema + [
            ('INSERT INTO task_state VALUES(?,?,?)', (key, json.dumps(before), 1))])
        self.database(source / 'workbench.sqlite3', schema + [
            ('INSERT INTO task_state VALUES(?,?,?)', (key, json.dumps(incoming), 1))])
        with patch.object(legacy, '_home', return_value=self.base), \
                patch.object(legacy, 'SOURCE_SPECS', (('old', 'Synthetic old', 'old/data'),)):
            importer = legacy.LegacyImporter(self.root, [source])
            preview = importer.preview()
            row, = preview['records']
            self.assertEqual(row['status'], 'conflict')
            receipt = importer.apply(preview['snapshot_id'], {row['id']: 'use_source'})
            self.assertEqual(receipt['changed'], 1)
            with closing(sqlite3.connect(self.root / 'workbench.sqlite3')) as db:
                self.assertEqual(json.loads(db.execute('SELECT body FROM task_state').fetchone()[0]), incoming)
                db.execute('UPDATE task_state SET body=?', (json.dumps(dict(incoming, note='new edit')),))
                db.commit()
            with self.assertRaisesRegex(ValueError, 'undo_conflict'):
                importer.undo(receipt['receipt_id'])
            with closing(sqlite3.connect(self.root / 'workbench.sqlite3')) as db:
                self.assertEqual(json.loads(db.execute('SELECT body FROM task_state').fetchone()[0])['note'], 'new edit')
                db.execute('UPDATE task_state SET body=?,updated=?',
                           (receipt['changes'][0]['after']['body'], receipt['changes'][0]['after']['updated']))
                db.commit()
            self.assertEqual(importer.undo(receipt['receipt_id'])['status'], 'undone')
            with closing(sqlite3.connect(self.root / 'workbench.sqlite3')) as db:
                self.assertEqual(json.loads(db.execute('SELECT body FROM task_state').fetchone()[0]), before)

    def test_index_parent_symlink_cannot_read_unrecognized_directory(self):
        outside = self.base / 'outside'
        outside.mkdir()
        (outside / 'STUDY_INDEX.json').write_text(json.dumps({'items': [], 'decks': []}))
        (self.root / 'assistant_shared').symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            legacy._index(self.root)


if __name__ == '__main__':
    unittest.main()
