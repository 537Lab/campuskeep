"""Offline lifecycle acceptance with live WAL and moved snapshots."""
import contextlib
import fcntl
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import data_lifecycle as life
from local_files import version


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / 'old'
        self.data = self.root / 'data'
        self.data.mkdir(parents=True)
        (self.root / 'config.json').write_text(json.dumps({'canvas_url': 'https://canvas.example', 'data_root': str(self.data), 'timezone': 'UTC', 'api_key': 'fake-secret-not-to-copy', 'cloud_adapter': {'type': 'disabled'}}))
        self.file = self.data / 'courses/course_1/files/2/lesson.pdf'
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b'%PDF synthetic cached file')
        meta = {'id': 2, 'filename': 'lesson.pdf', 'size': self.file.stat().st_size, 'updated_at': '2026-10-01T00:00:00Z'}
        body = json.dumps(meta)
        with sqlite3.connect(self.data / 'history.sqlite3') as c:
            c.executescript('PRAGMA journal_mode=WAL; PRAGMA user_version=1; CREATE TABLE objects(scope,kind,id,body,hash); CREATE TABLE downloads(scope,id,version,path,hash,PRIMARY KEY(scope,id,version));')
            c.execute('INSERT INTO objects VALUES(?,?,?,?,?)', ('course_1', 'files', '2', body, hashlib.sha256(body.encode()).hexdigest()))
            c.execute('INSERT INTO downloads VALUES(?,?,?,?,?)', ('course_1', '2', version(meta), str(self.file), life._hash(self.file)))
        c.close()
        with sqlite3.connect(self.data / 'workbench.sqlite3') as c:
            c.executescript('PRAGMA journal_mode=WAL; CREATE TABLE task_state(key PRIMARY KEY,body,updated); CREATE TABLE settings(key PRIMARY KEY,body); CREATE TABLE notes(lecture,segment,body,updated);')
            c.execute('INSERT INTO task_state VALUES(?,?,?)', ('task1', json.dumps({'note': 'personal note', 'status': 'done', 'personal_due': 123}), 1))
            c.execute('INSERT INTO notes VALUES(?,?,?,?)', ('lecture', 's1', 'original note', 1))
            for key, value in {'rc5_auto_sync': {'mode': 'periodic', 'courses': [1], 'interval': 120}, 'rc53_ai_settings': {'enabled': True, 'provider': 'compatible', 'model': 'model', 'credential_status': 'saved', 'connection': {'status': 'ready'}}, 'rc53_ai_cache': {'summary': 'cached mock'}, 'seen_news': ['one'], 'rc4_preferences': {'theme': 'dark'}}.items():
                c.execute('INSERT INTO settings VALUES(?,?)', (key, json.dumps(value)))
        c.close()
        for name in ('a/cache.sqlite3', 'b/cache.db'):
            p = self.data / name
            p.parent.mkdir(exist_ok=True)
            with sqlite3.connect(p) as c:
                c.executescript('CREATE TABLE cache(k PRIMARY KEY,v); INSERT INTO cache VALUES("one","preserved");')
            c.close()
        (self.data / '.workbench-writer.lock').touch(mode=0o600)

    def test_external_library_is_reported_and_never_silently_omitted(self):
        config = json.loads((self.root / 'config.json').read_text())
        config['recordings_root'] = str(self.base / 'external-recordings')
        (self.root / 'config.json').write_text(json.dumps(config))
        self.assertTrue(life.preflight(self.root)['external_libraries'])
        destination = self.base / 'incomplete-snapshot'
        with self.assertRaisesRegex(ValueError, 'external_library'):
            life.backup(self.root, destination)
        self.assertFalse(destination.exists())

    def test_closed_wal_backup_does_not_create_source_sidecars(self):
        path = self.data / 'workbench.sqlite3'
        connection = sqlite3.connect(path)
        connection.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        connection.close()
        self.assertFalse(Path(str(path)+'-wal').exists())
        before = life._signature(self.root)
        snapshot = self.base / 'closed-wal-snapshot'
        life.backup(self.root, snapshot)
        self.assertEqual(before, life._signature(self.root))
        self.assertFalse(Path(str(path)+'-wal').exists())
        self.assertFalse(Path(str(path)+'-shm').exists())
        with sqlite3.connect(snapshot/'data/workbench.sqlite3') as copied:
            self.assertEqual(copied.execute('SELECT count(*) FROM task_state').fetchone()[0], 1)

    def test_portable_backup_restore_wal_and_personal(self):
        live = sqlite3.connect(self.data / 'workbench.sqlite3')
        self.addCleanup(live.close)
        live.execute('PRAGMA journal_mode=WAL')
        live.execute('INSERT INTO task_state VALUES(?,?,?)', ('wal-only', '{"note":"in WAL"}', 2))
        live.commit()
        source_before = life._signature(self.root)
        snap = self.base / 'snapshot'
        result = life.backup(self.root, snap)
        self.assertEqual(len(result['databases']), 4)
        self.assertEqual(source_before, life._signature(self.root))
        self.assertFalse(any(p.name.endswith(('-wal', '-shm')) for p in snap.rglob('*')))
        self.assertNotIn('fake-secret-not-to-copy', (snap / 'config.json').read_text())
        live.close()
        relocated = self.base / 'moved-snapshot'
        snap.rename(relocated)
        shutil.rmtree(self.root)
        target = self.base / 'Beta'
        result = life.restore(relocated, target, 'beta', allow_test_root=True)
        self.assertEqual(result['downloads_rebased'], 1)
        self.assertEqual(result['schema_migrations'], {'workbench': {'from': 0, 'to': 1}})
        with sqlite3.connect(target / 'data/workbench.sqlite3') as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0], 1)
            self.assertEqual(c.execute('SELECT count(*) FROM task_state').fetchone()[0], 2)
            self.assertEqual(c.execute('SELECT body FROM notes').fetchone()[0], 'original note')
            settings = {k: json.loads(v) for k, v in c.execute('SELECT * FROM settings')}
            self.assertEqual(settings['rc5_auto_sync']['mode'], 'manual')
            self.assertFalse(settings['rc53_ai_settings']['enabled'])
            self.assertEqual(settings['rc53_ai_settings']['connection']['status'], 'untested')
            self.assertEqual(settings['rc4_preferences'], {'theme': 'dark'})
            self.assertEqual(settings['rc53_ai_cache'], {'summary': 'cached mock'})
        with sqlite3.connect(target / 'data/history.sqlite3') as c:
            path = Path(c.execute('SELECT path FROM downloads').fetchone()[0])
            self.assertTrue(path.is_relative_to(target))
            self.assertTrue(path.is_file())
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0], 1)
        self.assertEqual(json.loads((target / 'channel.json').read_text()), {'version': 1, 'channel': 'beta'})
        self.assertEqual(life.migrate_schema(target), {})

    def test_existing_target_and_wrong_channel_refused(self):
        life.backup(self.root, self.base / 'snapshot')
        with self.assertRaisesRegex(ValueError, 'explicit_channel'):
            life.restore(self.base / 'snapshot', self.base / 'target', 'beta')
        target = self.base / 'target'
        target.mkdir()
        with self.assertRaisesRegex(ValueError, 'target_exists'):
            life.restore(self.base / 'snapshot', target, 'beta', allow_test_root=True)
        self.assertEqual(list(target.iterdir()), [])

    def test_future_schema_guard_before_writes(self):
        path = self.data / 'workbench.sqlite3'
        with sqlite3.connect(path) as c:
            c.execute('PRAGMA user_version=99')
        before = life._hash(path)
        with self.assertRaisesRegex(RuntimeError, 'newer_version'):
            life.migrate_schema(self.root)
        self.assertEqual(life._hash(path), before)
        self.assertEqual(list(self.root.glob('pre-migration-backup-*')), [])

    def test_busy_source_and_change_detection(self):
        with (self.data / '.workbench-writer.lock').open('rb') as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(life.preflight(self.root)['writer'], 'busy')
            with self.assertRaisesRegex(RuntimeError, 'source_busy'):
                life.backup(self.root, self.base / 'refused')
            life.backup(self.root, self.base / 'running', allow_running=True)
        self.assertFalse((self.base / 'refused').exists())
        original = life._signature
        calls = [0]
        def altered(root):
            value = original(root)
            calls[0] += 1
            if calls[0] == 2: value['synthetic-change'] = []
            return value
        with patch.object(life, '_signature', altered):
            with self.assertRaisesRegex(RuntimeError, 'source_changed'):
                life.backup(self.root, self.base / 'changed')
        self.assertFalse((self.base / 'changed').exists())

    def test_corrupt_snapshot_refused_before_target_creation(self):
        snap = self.base / 'snapshot'
        life.backup(self.root, snap)
        (snap / 'data/courses/course_1/files/2/lesson.pdf').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'hash_mismatch'):
            life.restore(snap, self.base / 'target', 'beta', allow_test_root=True)
        self.assertFalse((self.base / 'target').exists())

    def test_schema_failure_rolls_back(self):
        original = life.guard_database
        calls = [0]
        def fail_second(connection, kind):
            result = original(connection, kind)
            calls[0] += 1
            if calls[0] >= 3: raise RuntimeError('injected migration failure')
            return result
        before = life._counts(self.data / 'workbench.sqlite3')
        with patch.object(life, 'guard_database', fail_second):
            with self.assertRaisesRegex(RuntimeError, 'injected'):
                life.migrate_schema(self.root)
        self.assertEqual(before, life._counts(self.data / 'workbench.sqlite3'))
        self.assertEqual(len(list(self.root.glob('pre-migration-backup-*/workbench.sqlite3'))), 1)

    def test_unverifiable_download_unavailable_without_source_dependency(self):
        self.file.write_bytes(b'bad cached bytes')
        life.backup(self.root, self.base / 'snapshot')
        result = life.restore(self.base / 'snapshot', self.base / 'target', 'beta', allow_test_root=True)
        self.assertEqual(result['downloads_unavailable'], 1)
        with sqlite3.connect(self.base / 'target/data/history.sqlite3') as c:
            self.assertEqual(c.execute('SELECT path FROM downloads').fetchone()[0], str(self.file))

    def test_migrate_retains_snapshot(self):
        result = life.migrate(self.root, self.base / 'target', 'beta', allow_test_root=True)
        self.assertTrue(Path(result['snapshot']).is_dir())
        self.assertTrue(self.root.exists())
        self.assertEqual(life._counts(self.data / 'workbench.sqlite3')['user_version'], 0)

    def test_activate_restore_fixed_beta_preserves_old_and_restarts(self):
        snapshot = self.base / 'snapshot'
        life.backup(self.root, snapshot)
        beta = self.base / 'Beta'
        life.restore(snapshot, beta, 'beta', allow_test_root=True)
        with sqlite3.connect(beta / 'data/workbench.sqlite3') as c:
            c.execute('INSERT INTO task_state VALUES(?,?,?)', ('newer', '{}', 99))
        with patch('app_channels.channel_root', return_value=beta):
            plan = life.activate_restore(snapshot)
            self.assertFalse(plan['applied'])
            result = life.activate_restore(snapshot, apply=True)
        self.assertTrue(Path(result['previous_private']).is_dir())
        self.assertTrue(Path(result['pre_restore_backup']).is_dir())
        self.assertEqual(life._counts(beta / 'data/workbench.sqlite3')['tables']['task_state']['count'], 1)
        self.assertEqual(life._counts(Path(result['previous_private']) / 'data/workbench.sqlite3')['tables']['task_state']['count'], 2)
        with sqlite3.connect(beta / 'data/history.sqlite3') as c:
            location = Path(c.execute('SELECT path FROM downloads').fetchone()[0])
            self.assertTrue(location.is_file())
            self.assertTrue(location.is_relative_to(beta))

    def test_activate_restore_busy_and_stable_refusal(self):
        snapshot = self.base / 'snapshot'
        life.backup(self.root, snapshot)
        beta = self.base / 'Beta'
        life.restore(snapshot, beta, 'beta', allow_test_root=True)
        native_lock = beta / 'data/.native-application.lock'
        native_lock.touch(mode=0o600)
        with native_lock.open('rb') as lock, patch('app_channels.channel_root', return_value=beta):
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(RuntimeError, 'in_use'):
                life.activate_restore(snapshot, apply=True)
            self.assertFalse(life.activate_restore(snapshot, 'stable')['applied'])
            with self.assertRaisesRegex(ValueError, 'stable_activation'):
                life.activate_restore(snapshot, 'stable', apply=True)
        self.assertEqual(list(self.base.glob('Beta-before-restore-*')), [])

    def test_activate_restore_rename_failure_restores_authority(self):
        snapshot = self.base / 'snapshot'
        life.backup(self.root, snapshot)
        beta = self.base / 'Beta'
        life.restore(snapshot, beta, 'beta', allow_test_root=True)
        old = life._counts(beta / 'data/workbench.sqlite3')
        rename = Path.rename
        def fail_switch(path, target):
            if path.name.startswith('.Beta-restored-') and target == beta:
                raise OSError('injected swap failure')
            return rename(path, target)
        with patch('app_channels.channel_root', return_value=beta), patch.object(Path, 'rename', fail_switch):
            with self.assertRaisesRegex(OSError, 'injected'):
                life.activate_restore(snapshot, apply=True)
        self.assertTrue((beta / 'channel.json').is_file())
        self.assertEqual(life._counts(beta / 'data/workbench.sqlite3'), old)
        self.assertEqual(list(self.base.glob('.Beta-restored-*')), [])

    def test_activate_restore_fixed_lock_blocks_native_start_race(self):
        snapshot = self.base / 'snapshot'
        life.backup(self.root, snapshot)
        beta = self.base / 'Beta'
        life.restore(snapshot, beta, 'beta', allow_test_root=True)
        fixed = self.base / '.Beta.channel.lock'
        fixed.touch(mode=0o600)
        with fixed.open('rb') as lock, patch('app_channels.channel_root', return_value=beta):
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(RuntimeError, 'in_use'):
                life.activate_restore(snapshot, apply=True)
        self.assertEqual(list(self.base.glob('Beta-before-restore-*')), [])
        original_json = life._json
        checked = []
        def assert_fixed_lock_held(path, value):
            if path.name == 'ACTIVATION.json':
                with fixed.open('rb') as probe:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                checked.append(True)
            return original_json(path, value)
        with patch('app_channels.channel_root', return_value=beta), patch.object(life, '_json', assert_fixed_lock_held):
            life.activate_restore(snapshot, apply=True)
        self.assertEqual(checked, [True])


if __name__ == '__main__':
    unittest.main()
