"""Offline settings regressions with synthetic files and mocked credential I/O."""
import copy
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import channel_credentials as channels
import integration_settings as integrations
import keychain_setup as keys
import settings
import ui_preferences as prefs
from workbench_store import Store

ORIGINAL_KEY_SAVE = keys.save


class SettingsRegression(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir='/private/tmp')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = {'app_channel': 'beta', 'canvas_url': 'https://old.example.invalid',
                       'rc2_desktop': True, 'custom': {'keep': 1}}
        self.path = self.root / 'config.json'
        self.path.write_text(json.dumps(self.config))
        self.path.chmod(0o600)
        for context in (
            patch.dict(os.environ, {'HOME': str(self.root), 'CAMPUSKEEP_CONFIG': str(self.path),
                                    'CAMPUSKEEP_BASE_DIR': str(self.root)}),
            patch.object(settings, 'user_home', return_value=self.root),
            patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden')),
            patch.object(keys, 'read', side_effect=AssertionError('credential read forbidden')),
            patch.object(keys, 'save', side_effect=AssertionError('credential write forbidden')),
            patch.object(keys, 'inspect_credential', side_effect=AssertionError('credential inspect forbidden')),
        ):
            context.start()
            self.addCleanup(context.stop)
        self.wb = SimpleNamespace(root=self.root / 'data', lock=threading.RLock(),
                                  store=Store(self.root / 'data'))
        self.desktop = SimpleNamespace(guard=threading.Lock(), config=self.config,
                                       configured=True, state=lambda: {'status': 'idle'})
        self.api = integrations.Settings(self.path)

    def setup_origin(self, origin):
        return channels.setup(self.wb, self.desktop, {'action': 'setup_canvas', 'origin': origin,
                              'confirm': True, 'allow_edit_unverified': True})

    def test_failed_origin_migration_preserves_config_connection_discovery_and_cache(self):
        service = settings.canvas_token_service()
        marker = {'service': service, 'source_service': settings.TOKEN_SERVICE,
                  'origin': self.config['canvas_url'], 'status': 'saved'}
        discovery = {'courses': [{'id': 41}], 'complete': True}
        self.wb.store.set_setting(channels.SETTING, marker)
        self.wb.store.set_setting('desktop_discovery', discovery)
        before = self.path.read_bytes()
        with patch('sync.atomic', side_effect=OSError('synthetic disk failure')), \
             patch.object(keys, 'forget_canvas') as forget:
            with self.assertRaises(OSError):
                self.setup_origin('https://new.example.invalid')
            self.assertEqual(self.wb.store.setting(channels.SETTING), marker)
            self.assertEqual(self.wb.store.setting('desktop_discovery'), discovery)
            forget.assert_not_called()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.desktop.config, self.config)

    def test_successful_origin_migration_clears_old_binding_after_commit(self):
        self.wb.store.set_setting(channels.SETTING, {'status': 'saved'})
        self.wb.store.set_setting('desktop_discovery', {'courses': [{'id': 41}]})
        with patch.object(keys, 'forget_canvas') as forget:
            result = self.setup_origin('https://new.example.invalid')
        self.assertTrue(result['ok'])
        self.assertEqual(self.wb.store.setting(channels.SETTING), {})
        self.assertEqual(self.wb.store.setting('desktop_discovery'), {})
        self.assertEqual(json.loads(self.path.read_bytes()), self.desktop.config)
        self.assertEqual(self.desktop.config['custom'], {'keep': 1})
        self.assertEqual(forget.call_count, 2)

    def test_changed_origin_cannot_select_old_channel_credential_without_binding(self):
        service = settings.canvas_token_service()
        self.wb.store.set_setting(channels.SETTING, {'service': service,
            'origin': self.config['canvas_url'], 'status': 'saved'})
        with patch.object(keys, 'forget_canvas'):
            self.setup_origin('https://new.example.invalid')
        self.assertEqual(channels.snapshot(self.wb, self.desktop.config)['status'], 'not_configured')
        # DesktopSync.read_client passes this result directly to DesktopReadClient,
        # which lazily reads the selected service and sends it to the new origin.
        with self.assertRaisesRegex(ValueError, '^credential_missing$'):
            channels.read_service(self.wb, self.desktop.config)
        with patch.object(keys, 'save'):
            channels.save(self.wb, self.desktop.config,
                          {'action': 'canvas_credential', 'token': 'new-synthetic'})
        self.assertEqual(channels.read_service(self.wb, self.desktop.config), service)

    def test_setup_keeps_ipv6_origin_valid_and_existing_principal_bound(self):
        result = self.setup_origin('https://[2001:db8::1]:443/')
        self.assertEqual(result['origin'], 'https://[2001:db8::1]')
        self.assertEqual(settings.load_config()['canvas_url'], result['origin'])
        self.wb.store.set_setting('desktop_principal', {'id': 8, 'origin': result['origin']})
        self.assertTrue(self.setup_origin(result['origin'])['ok'])
        with self.assertRaisesRegex(ValueError, 'origin_locked'):
            self.setup_origin('https://new.example.invalid')

    def test_bound_workspace_cannot_change_origin_port(self):
        config = dict(self.config, canvas_url='https://old.example.invalid:8443')
        self.path.write_text(json.dumps(config))
        self.desktop.config = config
        self.wb.store.set_setting('desktop_principal', {'id': 8, 'origin': config['canvas_url']})
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'origin_locked'):
            self.setup_origin('https://old.example.invalid')
        self.assertEqual(self.path.read_bytes(), before)

    def test_integration_canvas_credential_replacement_invalidates_authorized_cache(self):
        service = settings.canvas_token_service()
        with patch.object(keys, '_CANVAS_SESSION', {service: (float('inf'), 'old-synthetic')}), \
             patch.object(keys, '_CANVAS_STATUS', {service: 'ready'}), \
             patch.object(keys, 'save') as save:
            result = self.api.credential({'kind': 'canvas', 'operation': 'save',
                        'revision': self.api.snapshot()['canvas']['revision'], 'value': 'new-synthetic'})
            save.assert_called_once_with('new-synthetic', service)
            self.assertEqual(result['status'], 'saved')
            self.assertNotIn(service, keys._CANVAS_SESSION)
            self.assertEqual(keys.canvas_access_status(service), 'not_checked')

    def test_integration_failed_credential_replacement_preserves_cache(self):
        service = settings.canvas_token_service()
        with patch.object(keys, '_CANVAS_SESSION', {service: (float('inf'), 'old-synthetic')}), \
             patch.object(keys, 'save', side_effect=RuntimeError('synthetic')):
            with self.assertRaisesRegex(ValueError, '^credential_save_failed$'):
                self.api.credential({'kind': 'canvas', 'operation': 'save',
                    'revision': self.api.snapshot()['canvas']['revision'], 'value': 'new-synthetic'})
            self.assertEqual(keys._CANVAS_SESSION[service][1], 'old-synthetic')

    def test_windows_preferences_replace_failure_cleans_temp_and_preserves_saved_bytes(self):
        with patch.object(prefs, 'base_dir', return_value=self.root), patch.object(prefs.sys, 'platform', 'win32'):
            saved = prefs.save({'values': copy.deepcopy(prefs.DEFAULTS), 'revision': 'missing'})
            path = self.root / prefs.FILE
            before = path.read_bytes()
            with patch.object(Path, 'replace', side_effect=OSError('synthetic disk failure')):
                with self.assertRaises((OSError, ValueError)):
                    prefs.save({'values': dict(prefs.DEFAULTS, news_initial_count=20),
                                'revision': saved['revision']})
            self.assertEqual(path.read_bytes(), before)
            self.assertFalse(any(p.name.startswith('.' + prefs.FILE) for p in self.root.iterdir()))

    def test_windows_preferences_reject_boolean_schema_without_overwriting(self):
        path = self.root / prefs.FILE
        raw = json.dumps({'schema_version': True, 'values': prefs.DEFAULTS})
        path.write_text(raw)
        with patch.object(prefs, 'base_dir', return_value=self.root), patch.object(prefs.sys, 'platform', 'win32'):
            self.assertEqual(prefs.snapshot()['status'], 'UNKNOWN')
            with self.assertRaises(ValueError):
                prefs.save({'values': prefs.DEFAULTS, 'revision': prefs.snapshot()['revision']})
        self.assertEqual(path.read_text(), raw)

    def test_dpapi_verification_failure_preserves_previous_credential(self):
        path = self.root / 'synthetic.dpapi'
        path.write_bytes(b'previous-synthetic-ciphertext')
        with patch.object(keys.sys, 'platform', 'win32'), \
             patch.object(keys, '_dpapi_path', return_value=path), \
             patch.object(keys, '_dpapi_protect', return_value=b'new-synthetic-ciphertext'), \
             patch.object(keys, '_dpapi_unprotect', return_value=b'wrong-synthetic'):
            with self.assertRaisesRegex(RuntimeError, 'dpapi_verify_mismatch'):
                ORIGINAL_KEY_SAVE('new-synthetic', 'synthetic-service')
        self.assertEqual(path.read_bytes(), b'previous-synthetic-ciphertext')
        self.assertFalse(any(p.name.endswith('.tmp') for p in self.root.iterdir()))

    def test_integration_saves_preserve_extensions_and_reject_stale_revisions(self):
        revision = self.api.snapshot()['canvas']['revision']
        payload = {'kind': 'canvas', 'revision': revision,
                   'values': {'canvas_budget_seconds': 600}}
        self.assertTrue(self.api.save(payload)['saved'])
        self.assertEqual(json.loads(self.path.read_bytes())['custom'], {'keep': 1})
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, '^integration_conflict$'):
            self.api.save(payload)
        self.assertEqual(self.path.read_bytes(), before)

    def test_windows_integration_save_and_credential_do_not_require_posix_descriptors(self):
        with patch.object(integrations.sys, 'platform', 'win32'), \
             patch.object(integrations.os, 'O_DIRECTORY', create=True):
            # Windows os has no POSIX directory descriptor flag or dir_fd support.
            del integrations.os.O_DIRECTORY
            revision = self.api.snapshot()['canvas']['revision']
            self.assertTrue(self.api.save({'kind': 'canvas', 'revision': revision,
                            'values': {'canvas_budget_seconds': 600}})['saved'])
            with patch.object(keys, 'save') as save:
                result = self.api.credential({'kind': 'canvas', 'operation': 'save',
                    'revision': self.api.snapshot()['canvas']['revision'], 'value': 'synthetic'})
            self.assertEqual(result['status'], 'saved')
            save.assert_called_once_with('synthetic', settings.canvas_token_service())

    def test_windows_integration_failed_replace_preserves_config_and_cleans_temporary(self):
        before = self.path.read_bytes()
        with patch.object(integrations.sys, 'platform', 'win32'), \
             patch('platform_compat.atomic_replace_with_retry', side_effect=OSError('synthetic')):
            with self.assertRaises(OSError):
                self.api.save({'kind': 'canvas', 'revision': self.api.snapshot()['canvas']['revision'],
                               'values': {'canvas_budget_seconds': 600}})
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(any(p.name.startswith('.config.json.') for p in self.root.iterdir()))

    def test_integration_busy_lock_rejects_save_on_both_platform_paths(self):
        for platform in ('darwin', 'win32'):
            with self.subTest(platform=platform), patch.object(integrations.sys, 'platform', platform), \
                 patch.object(integrations, 'lock_file', side_effect=BlockingIOError('synthetic')):
                before = self.path.read_bytes()
                with self.assertRaisesRegex(ValueError, '^integration_busy$'):
                    self.api.save({'kind': 'canvas', 'revision': self.api.snapshot()['canvas']['revision'],
                                   'values': {'canvas_budget_seconds': 600}})
                self.assertEqual(self.path.read_bytes(), before)

    def test_integration_write_failure_preserves_previous_config_and_cleans_temporary(self):
        payload = {'kind': 'canvas', 'revision': self.api.snapshot()['canvas']['revision'],
                   'values': {'canvas_budget_seconds': 600}}
        before = self.path.read_bytes()
        for operation in ('fsync', 'replace'):
            with self.subTest(operation=operation), \
                 patch.object(integrations.os, operation, side_effect=OSError('synthetic disk failure')):
                with self.assertRaises(OSError):
                    self.api.save(payload)
            self.assertEqual(self.path.read_bytes(), before)
            self.assertFalse(any(p.name.startswith('.config.json.') for p in self.root.iterdir()))

    def test_openai_initial_setup_and_legacy_secret_fail_closed(self):
        values = dict(integrations.AI_DEFAULTS, model='synthetic-model', enabled=True, consented=True)
        self.assertTrue(self.api.save({'kind': 'openai', 'revision': 'missing', 'values': values})['saved'])
        self.assertEqual(self.api.snapshot()['openai']['values'], values)
        translation = self.root / 'translation_config.json'
        legacy = {'enabled': True, 'api_key': 'synthetic-secret', 'providers': []}
        translation.write_text(json.dumps(legacy))
        before = translation.read_bytes()
        self.assertFalse(self.api.snapshot()['openai']['writable'])
        with self.assertRaisesRegex(ValueError, 'manual_migration'):
            self.api.save({'kind': 'openai', 'revision': 'missing', 'values': values})
        self.assertEqual(translation.read_bytes(), before)

    def test_dpapi_success_and_replace_failure(self):
        path = self.root / 'synthetic.dpapi'
        path.write_bytes(b'previous-synthetic-ciphertext')
        with patch.object(keys.sys, 'platform', 'win32'), \
             patch.object(keys, '_dpapi_path', return_value=path), \
             patch.object(keys, '_dpapi_protect', return_value=b'new-synthetic-ciphertext'), \
             patch.object(keys, '_dpapi_unprotect', return_value=b'new-synthetic'):
            with patch('platform_compat.atomic_replace_with_retry', side_effect=OSError('synthetic')):
                with self.assertRaises(OSError):
                    ORIGINAL_KEY_SAVE('new-synthetic', 'synthetic-service')
            self.assertEqual(path.read_bytes(), b'previous-synthetic-ciphertext')
            ORIGINAL_KEY_SAVE('new-synthetic', 'synthetic-service')
        self.assertEqual(path.read_bytes(), b'new-synthetic-ciphertext')
        self.assertFalse(any(p.name.endswith('.tmp') for p in self.root.iterdir()))


if __name__ == '__main__':
    unittest.main()
