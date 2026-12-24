"""Offline regressions for cloud commands, assignment reviews and local history."""
import datetime as dt
import json
import os
from pathlib import Path
import shlex
import sqlite3
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import bridge_runtime
import change_feed
import rc_runtime
import study_reader
import sync
from workbench_store import Store


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.private = Path(temp.name).resolve() / 'private'
        root = self.private / 'data'
        self.wb = SimpleNamespace(root=root, store=Store(root), lock=threading.RLock(),
                                  action=None, overview=None, settings_overview=None)
        (self.private / 'config.json').write_text('{"canvas_url":"https://canvas.example.invalid"}')
        with patch('notifier.ReminderNotifier.start'):
            rc_runtime.configure(self.wb)

    def test_cloud_settings_validate_before_saving(self):
        body = dict(action='cloud_sync_settings', type='rclone', provider='google_drive')
        for remote in ('--config=x:folder', ' --log-file=x:folder', '-a:path', 'local', ':path', ''):
            with self.subTest(remote=remote), self.assertRaisesRegex(ValueError, 'cloud_remote_invalid'):
                self.wb.action(dict(body, remote=remote))
        body['remote'] = 'team_1.a-b:Course files'
        wrapper = self.private / 'tmp' / 'custom-rclone-wrapper'
        wrapper.parent.mkdir()
        wrapper.write_text('#!/bin/sh\nexit 0\n')
        wrapper.chmod(0o700)
        escape = wrapper.with_name('rclone')
        escape.symlink_to('/bin/sh')
        for binary in ('/bin/sh', str(escape), str(wrapper.parent)):
            with self.subTest(binary=binary), self.assertRaisesRegex(ValueError, 'cloud_rclone_bin_invalid'):
                self.wb.action(dict(body, rclone_bin=binary))
        self.assertIsNone(self.wb.store.setting('cloud_sync_config'))
        for binary in ('', '/usr/local/bin/rclone', str(wrapper)):
            saved = self.wb.action(dict(body, rclone_bin=binary))['cloud_sync']['config']
            self.assertEqual(saved.get('rclone_bin', ''), binary)
        self.assertTrue(self.wb.action(dict(body, auto_upload=False))['ok'])
        self.assertEqual(self.wb.store.setting('cloud_sync_config')['rclone_bin'], str(wrapper))

    def test_review_uses_projected_view_and_nullable_version(self):
        entry = dict(key='file', name='a.pdf', status='AVAILABLE', scope='course_1', file_id=1, version=None)
        task = dict(key='task', kind='canvas', local_files={'entries': [entry]})
        self.wb.overview = Mock(return_value={'tasks': [task]})
        doc = dict(file_key='file', content_hash='abc', groups=[], pages=[{'page': 1}], dates=[])
        with patch('assignment_intelligence.Catalog'), patch.object(self.wb.assignment_intelligence, 'document', return_value=doc):
            result = self.wb.action(dict(action='requirements_review', key='task', file_key='file',
                                         decision='confirmed', content_hash='abc', item_id='page-1'))
        self.assertTrue(result['ok'])
        self.wb.overview.assert_called_once_with()
        self.assertEqual(doc['fingerprint'], ':abc')
        self.assertEqual(self.wb.store.setting('assignment_requirement_reviews')['abc:page-1']['decision'], 'confirmed')

    def test_placeholder_cannot_be_reviewed_without_hash(self):
        docs = [{'file_key': 'file', 'status': 'SOURCE_UNAVAILABLE'}]
        view = {'tasks': [{'key': 'task', 'work_entry': {'intelligence': {'documents': docs}}}]}
        body = dict(key='task', file_key='file', decision='recheck')
        for extra in ({}, {'content_hash': ''}, {'content_hash': 1}):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, 'requirements_source_changed'):
                self.wb.assignment_intelligence.action(dict(body, **extra), view=view)


class BridgeTests(unittest.TestCase):
    def test_reject_remote_options_before_launch(self):
        with patch('bridge_runtime.subprocess.Popen') as popen:
            for op in ('lsf', 'mkdir', 'copy', 'check', 'copyto'):
                args = [op] if op in ('lsf', 'mkdir') else [op, '/local']
                for remote in ('--config=file:dir', '--log-file=x', 'no-remote'):
                    with self.subTest(op=op, remote=remote), self.assertRaisesRegex(ValueError, 'cloud_remote_invalid'):
                        bridge_runtime.run(args + [remote, '--checksum'])
            popen.assert_not_called()

    def test_password_command_quotes_both_paths(self):
        executable = "/path with spaces/it's python"
        helper = "/app dir/it's here/rclone_password.py"
        cfg = {'cloud_adapter': {'encrypted_config': True}}
        with patch('bridge_runtime.settings.load_config', return_value=cfg), \
             patch('bridge_runtime.safe_http_proxies', return_value={'https': 'http://localhost'}), \
             patch.object(bridge_runtime, '__file__', str(Path(helper).with_name('bridge_runtime.py'))), \
             patch('sys.executable', executable):
            with patch('sys.platform', 'darwin'):
                self.assertEqual(shlex.split(bridge_runtime._environment()['RCLONE_PASSWORD_COMMAND']), [executable, helper])
            with patch('sys.platform', 'win32'):
                self.assertEqual(bridge_runtime._environment()['RCLONE_PASSWORD_COMMAND'],
                                 subprocess.list2cmdline([executable, helper]))


class HistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / ('data#%20' if os.name == 'nt' else 'data#?%20')
        self.db = sync.Store(self.root).db
        self.addCleanup(self.db.close)
        self.source = self.root / 'lecture!.p!df'
        self.source.write_bytes(b'lecture')

    def test_reader_escapes_database_and_link_components(self):
        self.db.execute("insert into objects(scope, kind, id, body) values ('account','known_courses','1',?)",
                        (json.dumps({'course_code': '..'}),))
        self.db.execute('insert into downloads values(?,?,?,?,?)',
                        ('course_1', '../id', r'v/..\part', str(self.source), 'digest'))
        self.db.commit()
        with patch('study_portal.build') as portal:
            out = study_reader.build(self.root)
        portal.assert_called_once_with(self.root)
        links = out / '课程文件'
        files = list(links.glob('*/*'))
        self.assertEqual(len(files), 1)
        link = files[0]
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), self.source)
        self.assertEqual(link.parent.resolve().parent, links)
        self.assertNotRegex(link.name, r'[!\\/]')
        for part in ('.', '..', ' .. ', '/', '\\'):
            self.assertNotIn(study_reader.safe(part), ('', '.', '..', '/', '\\'))

    def test_reader_skips_redirected_course_folder(self):
        outside = self.root / 'outside'
        outside.mkdir()
        links = self.root / '阅读中心' / '课程文件'
        links.mkdir(parents=True)
        (links / 'course_1').symlink_to(outside, target_is_directory=True)
        self.db.execute('insert into downloads values(?,?,?,?,?)',
                        ('course_1', '1', 'v1', str(self.source), 'digest'))
        self.db.commit()
        with patch('study_portal.build'):
            study_reader.build(self.root)
        self.assertEqual(list(outside.iterdir()), [])

    def test_reader_skips_windows_symlink_error_only(self):
        self.db.execute('insert into downloads values(?,?,?,?,?)',
                        ('course_1', '1', 'v1', str(self.source), 'digest'))
        self.db.commit()
        with patch('study_portal.build') as portal, patch.object(Path, 'symlink_to', side_effect=OSError(1314, 'privilege')):
            with patch('sys.platform', 'win32'):
                study_reader.build(self.root)
            portal.assert_called_once_with(self.root)
            with patch('sys.platform', 'darwin'), self.assertRaises(OSError):
                study_reader.build(self.root)

    def test_feed_explicit_empty_runs_and_connection_ownership(self):
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        self.db.execute('insert into changes values(?,?,?,?,?,?,?)',
                        (now, 'course_1', 'files', '7', 'created', None, '{"filename":"lecture"}'))
        self.db.commit()
        self.assertEqual(change_feed.feed(self.root, runs=[]), [])
        self.assertEqual(len(change_feed.feed(self.root, runs=[now], connection=self.db)), 1)
        self.assertEqual(self.db.execute('select 1').fetchone(), (1,))
        uri = (self.root / 'history.sqlite3').as_uri() + '?mode=ro'
        owned = sqlite3.connect(uri, uri=True)
        with patch('change_feed.sqlite3.connect', return_value=owned) as connect:
            self.assertEqual(len(change_feed.feed(self.root)), 1)
        connect.assert_called_once_with(uri, uri=True)
        with self.assertRaises(sqlite3.ProgrammingError):
            owned.execute('select 1')
