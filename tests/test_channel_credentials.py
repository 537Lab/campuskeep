"""Credential setup with mocked Security calls; no real key or network access."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import channel_credentials as credentials
from workbench_store import Store


class ChannelSetup(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.config={'app_channel':'beta','canvas_url':'https://canvas.example.invalid'}
        path=root/'config.json';path.write_text(json.dumps(self.config))
        self.wb=type('Workbench',(),{})();self.wb.lock=threading.RLock();self.wb.store=Store(root/'data')
        env=patch.dict(os.environ,{'CAMPUSKEEP_CONFIG':str(path)});env.start();self.addCleanup(env.stop)
        read=patch('keychain_setup.read',side_effect=AssertionError('unexpected credential read'));read.start();self.addCleanup(read.stop)

    def test_startup_snapshot_does_not_read_or_inherit_a_key(self):
        self.assertEqual(credentials.snapshot(self.wb,self.config)['status'],'not_configured')
        self.wb.store.set_setting(credentials.SETTING,{'status':'saved','origin':self.config['canvas_url'],
                                                    'service':'io.github.537lab.campuskeep.canvas-token'})
        self.assertEqual(credentials.snapshot(self.wb,self.config)['status'],'not_configured')

    def test_explicit_save_selects_only_beta_namespace_and_never_claims_authentication(self):
        with patch('keychain_setup.save') as save:
            result=credentials.save(self.wb,self.config,{'action':'canvas_credential','token':'synthetic-secret'})
        save.assert_called_once_with('synthetic-secret','io.github.537lab.campuskeep.beta.canvas-token')
        self.assertEqual(result['connection']['status'],'saved')
        self.assertEqual(result['connection']['authentication'],'unverified')
        self.assertEqual(result['network_requests'],0)
        self.assertNotIn('synthetic-secret',json.dumps(self.wb.store.setting(credentials.SETTING)))
        changed=dict(self.config,canvas_url='https://other.example.invalid')
        self.assertEqual(credentials.snapshot(self.wb,changed)['status'],'not_configured')

    def test_invalid_input_never_reaches_keychain(self):
        with patch('keychain_setup.save',side_effect=AssertionError('unexpected save')):
            for token in ('','has whitespace',None,'x'*8193):
                with self.subTest(token_type=type(token).__name__),self.assertRaisesRegex(ValueError,'invalid'):
                    credentials.save(self.wb,self.config,{'action':'canvas_credential','token':token})

    def test_explicit_existing_connection_reference_uses_metadata_only(self):
        with patch('keychain_setup.inspect_credential',return_value={'status':'present','origin':self.config['canvas_url']}) as inspect:
            with self.assertRaisesRegex(ValueError,'consent_required'):
                credentials.reuse(self.wb,self.config,{'action':'reuse_canvas_connection'})
            result=credentials.reuse(self.wb,self.config,{'action':'reuse_canvas_connection','confirm':True})
        inspect.assert_called_once_with(credentials.TOKEN_SERVICE)
        self.assertEqual(result['network_requests'],0)
        self.assertEqual(result['connection']['source'],'existing_campuskeep')
        self.assertEqual(credentials.read_service(self.wb,self.config),credentials.TOKEN_SERVICE)
        marker=self.wb.store.setting(credentials.SETTING)
        self.assertTrue(credentials.connection_ready(marker,self.config))
        self.assertFalse(credentials.connection_ready(marker,dict(self.config,canvas_url='https://wrong.invalid')))
        for service in ('other-app.key','io.github.537lab.campuskeep.app.canvas-token'):
            self.assertFalse(credentials.connection_ready(dict(marker,source_service=service),self.config))
        # Saving a channel credential explicitly replaces the reference.
        with patch('keychain_setup.save'):
            credentials.save(self.wb,self.config,{'action':'canvas_credential','token':'synthetic'})
        self.assertEqual(credentials.read_service(self.wb,self.config),'io.github.537lab.campuskeep.beta.canvas-token')

    def test_missing_existing_connection_preserves_previous_marker(self):
        before=self.wb.store.setting(credentials.SETTING,{})
        with patch('keychain_setup.inspect_credential',return_value={'status':'missing'}):
            with self.assertRaisesRegex(ValueError,'unavailable'):
                credentials.reuse(self.wb,self.config,{'action':'reuse_canvas_connection','confirm':True})
        self.assertEqual(self.wb.store.setting(credentials.SETTING,{}),before)

    def test_desktop_client_uses_selected_channel_key_without_implicit_fallback(self):
        from c1_live import DesktopReadClient
        client=DesktopReadClient(self.config['canvas_url'])
        self.assertEqual(client.credential_service,'io.github.537lab.campuskeep.beta.canvas-token')
        with patch('keychain_setup.read',side_effect=RuntimeError('locked')) as read:
            with self.assertRaisesRegex(ValueError,'credential_unavailable'):
                client.get('/api/v1/users/self/profile')
        read.assert_called_once_with('io.github.537lab.campuskeep.beta.canvas-token')
        with self.assertRaisesRegex(ValueError,'credential_source_invalid'):
            DesktopReadClient(self.config['canvas_url'],credential_service='unrelated-app')

    def test_failed_save_preserves_status_and_returns_no_secret(self):
        with patch('keychain_setup.save',side_effect=RuntimeError('synthetic-secret')):
            with self.assertRaisesRegex(ValueError,'^canvas_credential_save_failed$'):
                credentials.save(self.wb,self.config,{'action':'canvas_credential','token':'synthetic-secret'})
        self.assertEqual(credentials.snapshot(self.wb,self.config)['status'],'not_configured')


if __name__=='__main__':unittest.main()
