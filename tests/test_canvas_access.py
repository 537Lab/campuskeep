"""Canvas first-use gating; synthetic Security functions, zero actual secrets/network."""
import ctypes,json,os,sys,tempfile,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import keychain_setup as keychain

class CanvasAccess(unittest.TestCase):
    def test_background_read_disables_ui_and_restores_previous_policy(self):
        events=[]
        def get(out): ctypes.cast(out,ctypes.POINTER(ctypes.c_ubyte))[0]=1;return 0
        def setui(value): events.append(bool(value));return 0
        def find(*args): events.append('read');return -25308
        lib=SimpleNamespace(SecKeychainGetUserInteractionAllowed=get,SecKeychainSetUserInteractionAllowed=setui,SecKeychainFindGenericPassword=find,SecKeychainItemFreeContent=lambda *a:None)
        with patch.object(keychain.ctypes,'CDLL',return_value=lib),patch.object(keychain,'lookup_keychain',return_value=None):
            with self.assertRaisesRegex(RuntimeError,'credential_authorization_required'):
                keychain.read_canvas('synthetic.canvas')
        self.assertEqual(events,[False,'read',True])

    def test_explicit_once_grant_is_shared_then_expires_without_reprompt(self):
        with patch.object(keychain,'read',return_value='synthetic-memory-only') as read,patch.object(keychain,'interaction') as ui,patch('time.monotonic',return_value=100):
            self.assertEqual(keychain.authorize_canvas('synthetic.once'),{'status':'ready','network_requests':0})
            self.assertEqual(keychain.read_canvas('synthetic.once'),'synthetic-memory-only')
            self.assertEqual(read.call_count,1)
            ui.assert_called_once_with(True)
        with patch('time.monotonic',return_value=701),patch.object(keychain,'interaction') as ui,patch.object(keychain,'read',side_effect=keychain.KeychainAccessError(-25308)):
            with self.assertRaisesRegex(RuntimeError,'authorization_required'):keychain.read_canvas('synthetic.once')
            ui.assert_called_once_with(False)

    def test_authorization_requires_explicit_consent_and_uses_selected_service(self):
        import channel_credentials as connection
        from workbench_store import Store
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);config={'app_channel':'beta','canvas_url':'https://canvas.invalid'}
            (root/'config.json').write_text(json.dumps(config))
            wb=SimpleNamespace(lock=threading.RLock(),store=Store(root/'data'))
            with patch.dict(os.environ,{'CAMPUSKEEP_CONFIG':str(root/'config.json')}),patch.object(keychain,'authorize_canvas',return_value={'status':'ready','network_requests':0}) as grant:
                with self.assertRaisesRegex(ValueError,'consent_required'):connection.authorize(wb,config,{'action':'authorize_canvas_access'})
                result=connection.authorize(wb,config,{'action':'authorize_canvas_access','confirm':True})
                grant.assert_called_once_with('io.github.537lab.campuskeep.beta.canvas-token')
                self.assertEqual(result['network_requests'],0)
                self.assertNotIn('synthetic-memory-only',json.dumps(result))

    def test_read_client_preserves_actionable_access_error_without_network(self):
        from c1_live import DesktopReadClient
        client=DesktopReadClient('https://canvas.invalid')
        with patch.object(keychain,'read_canvas',side_effect=keychain.KeychainAccessError(-25308)) as read,patch.object(client.opener,'open') as wire:
            with self.assertRaisesRegex(ValueError,'^credential_authorization_required$'):client.get('/api/v1/users/self/profile')
            wire.assert_not_called()
            self.assertTrue(client.terminal)
        client.close()

    def test_denial_clears_memory_and_next_background_attempt_never_reprompts(self):
        service='synthetic.denied'
        with patch.object(keychain,'interaction') as ui,patch.object(keychain,'read',side_effect=keychain.KeychainAccessError(-128)) as read:
            with self.assertRaisesRegex(RuntimeError,'credential_access_cancelled'):keychain.authorize_canvas(service)
            with self.assertRaisesRegex(RuntimeError,'credential_access_cancelled'):keychain.read_canvas(service)
            self.assertEqual([c.args[0] for c in ui.call_args_list],[True,False])
            self.assertNotIn(service,keychain._CANVAS_SESSION)
            self.assertEqual(keychain.canvas_access_status(service),'credential_access_cancelled')
    def test_pending_grant_rejects_duplicate_without_calling_security(self):
        keychain._CANVAS_LOCK.acquire()
        try:
            with patch.object(keychain,'read') as read:
                with self.assertRaisesRegex(RuntimeError,'credential_authorization_pending'):keychain.authorize_canvas('synthetic.pending')
                read.assert_not_called()
        finally:keychain._CANVAS_LOCK.release()

    def test_saving_a_replacement_connection_invalidates_granted_memory(self):
        import channel_credentials as connection
        from workbench_store import Store
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);config={'app_channel':'beta','canvas_url':'https://canvas.invalid'}
            (root/'config.json').write_text(json.dumps(config));wb=SimpleNamespace(lock=threading.RLock(),store=Store(root/'data'))
            service='io.github.537lab.campuskeep.beta.canvas-token'
            keychain._CANVAS_SESSION[service]=(999999999999,'synthetic-old')
            with patch.dict(os.environ,{'CAMPUSKEEP_CONFIG':str(root/'config.json')}),patch.object(keychain,'save'):
                connection.save(wb,config,{'action':'canvas_credential','token':'synthetic-new'})
                self.assertNotIn(service,keychain._CANVAS_SESSION)

if __name__=='__main__':unittest.main()
