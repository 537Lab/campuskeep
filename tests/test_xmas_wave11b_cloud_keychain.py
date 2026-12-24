"""Offline regressions for Canvas credential reuse and cloud reauthorization."""
import ctypes
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import channel_credentials as credentials
import cloud_oauth
import keychain_setup
from workbench_store import Store


class CanvasReuse(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.config = {'app_channel': 'beta', 'canvas_url': 'https://b.example.edu'}
        path = root / 'config.json'
        path.write_text(json.dumps(self.config))
        env = patch.dict(os.environ, {'CAMPUSKEEP_CONFIG': str(path)})
        env.start()
        self.addCleanup(env.stop)
        self.wb = SimpleNamespace(lock=threading.RLock(), store=Store(root / 'data'))
        self.body = {'action': 'reuse_canvas_connection', 'confirm': True}

    def test_missing_or_foreign_origin_preserves_connection(self):
        previous = {'status': 'saved', 'service': credentials.canvas_token_service(),
                    'origin': self.config['canvas_url']}
        self.wb.store.set_setting(credentials.SETTING, previous)
        for metadata in ({}, {'origin': 'https://a.example.edu'}, {'origin': 'https://b.example.edu:444'}):
            with self.subTest(metadata=metadata), patch.object(
                    keychain_setup, 'inspect_credential', return_value=dict(metadata, status='present')), \
                    patch.object(keychain_setup, 'credential_origin', return_value=None):
                with self.assertRaisesRegex(ValueError, 'unavailable'):
                    credentials.reuse(self.wb, self.config, self.body)
                self.assertEqual(self.wb.store.setting(credentials.SETTING), previous)

    def test_same_origin_reuses_only_metadata(self):
        metadata = {'status': 'present', 'origin': 'https://B.example.edu:443/'}
        with patch.object(keychain_setup, 'inspect_credential', return_value=metadata), \
                patch.object(keychain_setup, 'read') as read:
            result = credentials.reuse(self.wb, self.config, self.body)
            self.assertEqual(result['connection']['source'], 'existing_campuskeep')
            self.assertEqual(credentials.read_service(self.wb, self.config), credentials.TOKEN_SERVICE)
            read.assert_not_called()

    def test_pre_fix_marker_does_not_prove_origin(self):
        self.wb.store.set_setting(credentials.SETTING, {
            'service': credentials.canvas_token_service(), 'status': 'saved',
            'origin': self.config['canvas_url'], 'source_service': credentials.TOKEN_SERVICE})
        with self.assertRaisesRegex(ValueError, 'credential_missing'):
            credentials.read_service(self.wb, self.config)

    def test_keychain_binds_origin_and_inspects_without_password(self):
        lib = Mock()
        lib.SecKeychainFindGenericPassword.side_effect = [-25300, 0, 0, 0]
        lib.SecKeychainItemCreateFromContent.return_value = 0
        lib.SecKeychainItemModifyAttributesAndData.return_value = 0
        service = credentials.TOKEN_SERVICE
        with patch.object(keychain_setup.sys, 'platform', 'darwin'), \
                patch.object(ctypes, 'CDLL', return_value=lib), \
                patch.object(keychain_setup, 'lookup_keychain', return_value=None):
            keychain_setup.save('synthetic', service)
            attrs = lib.SecKeychainItemCreateFromContent.call_args.args[1]._obj
            values = {a.tag.to_bytes(4, 'big'): ctypes.string_at(a.data, a.length)
                      for a in (attrs.attr[i] for i in range(attrs.count))}
            self.assertEqual(values[b'gena'], self.config['canvas_url'].encode())
            keychain_setup.save('replacement', service)
            updated = lib.SecKeychainItemModifyAttributesAndData.call_args.args[1]._obj.attr[0]
            self.assertEqual(ctypes.string_at(updated.data, updated.length), values[b'gena'])

            def metadata(item, kind, attributes, length, data):
                self.assertIsNone(length)
                self.assertIsNone(data)
                attr = attributes._obj.attr[0]
                attr.length = len(values[b'gena'])
                attr.data = ctypes.cast(values[b'gena'], ctypes.c_void_p)
                return 0

            lib.SecKeychainItemCopyContent.side_effect = metadata
            result = credentials.reuse(self.wb, self.config, self.body)
            self.assertEqual(result['connection']['status'], 'saved')

    def test_changed_origin_cannot_use_cached_or_replaced_token(self):
        service = credentials.TOKEN_SERVICE
        self.addCleanup(keychain_setup.forget_canvas, service)
        path = self.wb.store.root.parent / 'test.dpapi'
        with patch.object(keychain_setup.sys, 'platform', 'win32'), \
                patch.object(keychain_setup, '_dpapi_path', return_value=path), \
                patch('platform_compat.verify_safe_tree_windows'), \
                patch.object(keychain_setup, '_dpapi_protect', side_effect=bytes), \
                patch.object(keychain_setup, '_dpapi_unprotect', side_effect=bytes):
            keychain_setup.save('synthetic-b', service)
            credentials.reuse(self.wb, self.config, self.body)
            keychain_setup.authorize_canvas(service)
            with patch.object(keychain_setup, 'load_config',
                              return_value=dict(self.config, canvas_url='https://a.example.edu')):
                with self.assertRaisesRegex(RuntimeError, 'credential_missing'):
                    keychain_setup.read_canvas(service)
                keychain_setup.save('synthetic-a', service)
            with self.assertRaisesRegex(RuntimeError, 'credential_missing'):
                keychain_setup.read_canvas(service)


class CloudReauthorization(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.live = cloud_oauth.managed_rclone_config(root)
        self.original = (b'[campuskeep_gdrive]\ntype = drive\ntoken = A\n'
                         b'[campuskeep_box]\ntype = box\ntoken = unrelated\n')
        self.updated = self.original.replace(b'token = A', b'token = B')
        self.live.write_bytes(self.original)
        self.remote = 'campuskeep_gdrive:CampusKeep'
        self.connected = Mock()
        self.finished = threading.Event()
        with patch('atexit.register'):
            self.quick = cloud_oauth.CloudQuickConnect(
                SimpleNamespace(root=root / 'data'), nullcontext,
                lambda binary: self.finished.set() if binary is None else None, self.connected)

    def run_auth(self, outcome):
        observed = []

        def authorize(cmd, env, **kwargs):
            self.stage = Path(cmd[cmd.index('--config') + 1])
            observed.append((env['RCLONE_CONFIG'], cmd[5]))
            self.stage.write_bytes(self.stage.read_bytes().replace(b'token = A', b'token = B'))
            if outcome == 'cancel':
                self.quick.cancel()
            return SimpleNamespace(stdin=io.StringIO(), stdout=io.StringIO(),
                                   poll=lambda: 0, wait=lambda timeout: 0)

        def mkdir(cmd, env, **kwargs):
            observed.append((env['RCLONE_CONFIG'], cmd[2], cmd[-1], self.live.read_bytes(),
                             self.stage.read_bytes(), self.connected.call_count))
            if outcome == 'cancel_mkdir':
                self.quick.cancel()
            return SimpleNamespace(returncode=int(outcome == 'fail'))

        with patch('bridge_runtime._environment', return_value={}), \
                patch.object(cloud_oauth, 'ensure_rclone_binary', return_value='synthetic-rclone'), \
                patch.object(cloud_oauth.subprocess, 'Popen', side_effect=authorize), \
                patch.object(cloud_oauth.subprocess, 'run', side_effect=mkdir):
            self.quick.start('google_drive', consent=True)
            self.assertTrue(self.finished.wait(3))
        self.assertNotEqual(self.stage, self.live)
        expected = [(str(self.stage), 'campuskeep_gdrive')]
        if outcome != 'cancel':
            expected.append((str(self.stage), str(self.stage), self.remote, self.original, self.updated, 0))
        self.assertEqual(observed, expected)
        self.assertEqual(list(self.live.parent.iterdir()), [self.live])
        return self.quick.snapshot()['status']

    def test_cancel_authorization_keeps_a(self):
        self.assertEqual(self.run_auth('cancel'), 'cancelled')
        self.assertEqual(self.live.read_bytes(), self.original)
        self.connected.assert_not_called()

    def test_cancel_after_mkdir_keeps_a(self):
        self.assertEqual(self.run_auth('cancel_mkdir'), 'cancelled')
        self.assertEqual(self.live.read_bytes(), self.original)
        self.connected.assert_not_called()

    def test_mkdir_failure_keeps_a(self):
        self.assertEqual(self.run_auth('fail'), 'failed')
        self.assertEqual(self.live.read_bytes(), self.original)
        self.connected.assert_not_called()

    def test_replace_failure_keeps_a(self):
        with patch.object(os, 'replace', side_effect=OSError('synthetic')):
            self.assertEqual(self.run_auth('replace_fail'), 'failed')
        self.assertEqual(self.live.read_bytes(), self.original)
        self.connected.assert_not_called()

    def test_success_replaces_a_before_publishing(self):
        published = []
        self.connected.side_effect = lambda cfg: published.append(
            (cfg['rclone_config'], cfg['remote'], self.live.read_bytes()))
        with patch.object(os, 'replace', wraps=os.replace) as replace:
            self.assertEqual(self.run_auth('success'), 'success')
        replace.assert_called_once_with(self.stage, self.live)
        self.assertEqual(published, [(str(self.live), self.remote, self.updated)])
