"""P1 isolated configuration/HTTP safety; all Keychain/provider calls mocked."""
import copy
import http.client
import http.server
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import integration_settings as integration
from workbench_server import Handler

class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='campuskeep-p1-',dir='/private/tmp');self.root=Path(self.temp.name);self.root.chmod(0o700)
        self.config=self.root/'config.json';self.ai=self.root/'translation_config.json'
        self.record={'canvas_url':'https://canvas.example.edu','data_root':str(self.root/'data'),'recordings_root':str(self.root/'recordings'),'private_extension':'CANARY_UNRELATED','canvas_budget_seconds':5400}
        self.write(self.config,self.record);self.settings=integration.Settings(self.config,self.ai)
    def tearDown(self):self.temp.cleanup()
    def write(self,path,value):path.write_text(json.dumps(value));path.chmod(0o600)
    def payload(self,kind='canvas',**values):
        snap=self.settings.snapshot()[kind];return {'kind':kind,'revision':snap['revision'],'values':values or {'canvas_budget_seconds':600}}
    def ai_payload(self,**values):return self.payload('openai',**(integration.AI_DEFAULTS|{'model':'gpt-test'}|values))
    def test_allowlist_no_credential_access(self):
        with patch('keychain_setup.read',side_effect=AssertionError),patch('keychain_setup.inspect_credential',side_effect=AssertionError):result=self.settings.snapshot()
        self.assertNotIn('CANARY_UNRELATED',json.dumps(result));self.assertNotIn(str(self.root),json.dumps(result));self.assertEqual(result['credential_status'],'NOT_CHECKED')
    def test_canvas_fixed_origin_unknown_preserved_and_private(self):
        result=self.settings.save(self.payload());saved=json.loads(self.config.read_text())
        self.assertTrue(result['saved']);self.assertEqual(saved['private_extension'],'CANARY_UNRELATED');self.assertEqual(saved['canvas_url'],self.record['canvas_url']);self.assertEqual(stat.S_IMODE(self.config.stat().st_mode),0o600)
        with self.assertRaisesRegex(ValueError,'integration_invalid'):self.settings.save(self.payload(canvas_url='https://evil.example',canvas_budget_seconds=600))
    def test_revision_conflict_preserves_newer(self):
        payload=self.payload();self.write(self.config,self.record|{'canvas_budget_seconds':1200})
        with self.assertRaisesRegex(ValueError,'integration_conflict'):self.settings.save(payload)
        self.assertEqual(json.loads(self.config.read_text())['canvas_budget_seconds'],1200)
    def test_missing_main_config_does_not_create_authority(self):
        self.config.unlink();self.assertFalse(self.settings.snapshot()['canvas']['writable']);self.assertFalse(self.config.exists())
    def test_links_permissions_and_legacy_secret_fail_closed(self):
        for change in ['symlink','hardlink','public','legacy']:
            with self.subTest(change=change):
                self.write(self.config,self.record)
                if change=='symlink':self.config.unlink();self.config.symlink_to(self.root/'absent')
                if change=='hardlink':os.link(self.config,self.root/'other')
                if change=='public':self.config.chmod(0o644)
                if change=='legacy':self.write(self.config,self.record|{'api_key':'SECRET_CANARY'})
                self.assertFalse(self.settings.snapshot()['canvas']['writable'])
                if self.config.is_symlink():self.config.unlink()
                if (self.root/'other').exists():(self.root/'other').unlink()
    def test_symlink_parent_and_lock_rejected(self):
        link=self.root/'alias';link.symlink_to(self.root,target_is_directory=True)
        self.assertFalse(integration.Settings(link/'config.json').snapshot()['canvas']['writable'])
        (self.root/'config.json.settings.lock').symlink_to(self.config)
        before=self.config.read_bytes()
        with self.assertRaises(OSError):self.settings.save(self.payload())
        self.assertEqual(before,self.config.read_bytes())
    def test_busy_writer_is_bounded(self):
        import fcntl
        lease=self.root/'config.json.settings.lock';lease.touch(mode=0o600)
        with lease.open('rb') as handle:
            fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError,'integration_busy'):self.settings.save(self.payload())

    def test_openai_fields_consumed_by_worker_and_consent(self):
        from study_briefs import select_providers
        payload=self.ai_payload(enabled=True,consented=False)
        with self.assertRaisesRegex(ValueError,'integration_consent_required'):self.settings.save(payload)
        payload=self.ai_payload(enabled=True,consented=True,max_calls_per_day=7)
        self.settings.save(payload);saved=json.loads(self.ai.read_text());providers=select_providers(saved)
        self.assertTrue(saved['enabled']);self.assertEqual(providers[0]['max_calls_per_day'],7);self.assertEqual(providers[0]['base_url'],integration.AI_BASE);self.assertEqual(providers[0]['keychain_service'],integration.AI_SERVICE)
    def test_other_provider_preserved_and_activation_blocked(self):
        foreign={'id':'existing','adapter':'codex_exec','enabled':True,'consented':True,'extension':'KEEP'}
        original={'enabled':True,'providers':[foreign],'extension':'KEEP_GLOBAL'};self.write(self.ai,original)
        for enabled in (True,False):
            with self.assertRaisesRegex(ValueError,'manual_review'):self.settings.save(self.ai_payload(enabled=enabled,consented=True))
            self.assertEqual(json.loads(self.ai.read_text()),original)
    def test_inactive_other_provider_unknown_fields_preserved(self):
        foreign={'id':'existing','adapter':'chat','enabled':False,'consented':True,'extension':'KEEP'}
        self.write(self.ai,{'enabled':False,'providers':[foreign],'extension':'KEEP_GLOBAL'})
        self.settings.save(self.ai_payload());saved=json.loads(self.ai.read_text());self.assertEqual(saved['providers'][0],foreign);self.assertEqual(saved['extension'],'KEEP_GLOBAL')
    def test_committed_save_directory_flush_error_is_not_rollback(self):
        real=os.fsync
        def fsync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):raise OSError('synthetic_dir_flush')
            return real(fd)
        with patch('integration_settings.os.fsync',side_effect=fsync):result=self.settings.save(self.payload())
        self.assertTrue(result['saved']);self.assertEqual(result['durability'],'UNKNOWN');self.assertEqual(json.loads(self.config.read_text())['canvas_budget_seconds'],600)
    def test_credential_write_only_fixed_service_and_metadata_filtered(self):
        revision=self.settings.snapshot()['canvas']['revision']
        with patch('keychain_setup.save') as save,patch('keychain_setup.read',side_effect=AssertionError),patch('keychain_setup.inspect_credential',return_value={'status':'present','account':'PRIVATE_ACCOUNT','service':'PRIVATE_SERVICE'}):
            result=self.settings.credential({'kind':'canvas','operation':'save','revision':revision,'value':'SYNTHETIC_SECRET_CANARY'})
            save.assert_called_once_with('SYNTHETIC_SECRET_CANARY',integration.TOKEN_SERVICE)
            self.assertNotIn('CANARY',json.dumps(result));self.assertNotIn('CANARY',self.config.read_text().replace('CANARY_UNRELATED',''))
            result=self.settings.credential({'kind':'canvas','operation':'metadata','revision':revision});self.assertEqual(result,{'status':'present','connection_status':'UNVERIFIED'})
    def test_stale_credential_revision_and_error_are_sanitized(self):
        revision=self.settings.snapshot()['canvas']['revision'];self.write(self.config,self.record|{'canvas_budget_seconds':500})
        with patch('keychain_setup.save') as save:
            with self.assertRaisesRegex(ValueError,'integration_conflict'):self.settings.credential({'kind':'canvas','operation':'save','revision':revision,'value':'CANARY'})
            save.assert_not_called()
        revision=self.settings.snapshot()['canvas']['revision']
        with patch('keychain_setup.save',side_effect=RuntimeError('SECRET_EXCEPTION')):
            with self.assertRaisesRegex(ValueError,'^credential_save_failed$'):self.settings.credential({'kind':'canvas','operation':'save','revision':revision,'value':'CANARY'})
    def test_credential_cross_process_config_lease_blocks_then_releases(self):
        import subprocess
        lease=self.root/'config.json.settings.lock'
        code="import fcntl,sys,os;f=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT,0o600);fcntl.flock(f,fcntl.LOCK_EX);print('locked',flush=True);sys.stdin.readline()"
        child=subprocess.Popen([sys.executable,'-B','-c',code,str(lease)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(),'locked')
            revision=self.settings.snapshot()['canvas']['revision']
            with patch('keychain_setup.save') as save,patch('keychain_setup.inspect_credential') as metadata:
                for operation in ('metadata','save'):
                    payload={'kind':'canvas','operation':operation,'revision':revision}
                    if operation=='save':payload['value']='SYNTHETIC_ONLY'
                    with self.assertRaisesRegex(ValueError,'integration_busy'):self.settings.credential(payload)
                save.assert_not_called();metadata.assert_not_called()
                child.stdin.write('release\n');child.stdin.flush();child.wait(timeout=3)
                result=self.settings.credential({'kind':'canvas','operation':'save','revision':revision,'value':'SYNTHETIC_ONLY'})
                self.assertEqual(result['status'],'saved');save.assert_called_once()
        finally:
            if child.poll() is None:child.terminate();child.wait(timeout=3)
            child.stdin.close();child.stdout.close()

    def test_credential_lock_alias_rejected_and_missing_openai_valid(self):
        lease=self.root/'config.json.settings.lock';lease.symlink_to(self.config)
        revision=self.settings.snapshot()['canvas']['revision']
        with patch('keychain_setup.save') as save:
            with self.assertRaises(OSError):self.settings.credential({'kind':'canvas','operation':'save','revision':revision,'value':'SYNTHETIC_ONLY'})
            save.assert_not_called()
            result=self.settings.credential({'kind':'openai','operation':'save','revision':'missing','value':'SYNTHETIC_ONLY'})
            self.assertEqual(result['status'],'saved');save.assert_called_once_with('SYNTHETIC_ONLY',integration.AI_SERVICE)
            self.assertFalse(self.ai.exists())

    def test_http_boundaries_and_secret_non_echo(self):
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        server.wb=type('WB',(),{'token':'synthetic-nonce','integrations':self.settings})()
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        host='127.0.0.1:'+str(server.server_port);base={'Origin':'http://'+host,'X-Canvas-Study-Token':'synthetic-nonce','Content-Type':'application/json'}
        def post(path,payload,headers=None):
            c=http.client.HTTPConnection(host,timeout=3);c.request('POST',path,json.dumps(payload),base| (headers or {}));r=c.getresponse();result=r.status,json.loads(r.read());c.close();return result
        try:
            for h in ({'Origin':'https://foreign.example'},{'X-Canvas-Study-Token':'wrong'},{'Host':'foreign.example'},{'Content-Type':'text/plain'}):
                status,_=post('/api/integration-settings',self.payload(),h);self.assertIn(status,(400,403))
            status,result=post('/api/integration-settings',self.payload());self.assertEqual(status,200);self.assertTrue(result['saved'])
            with patch('keychain_setup.save') as save:
                status,result=post('/api/integration-credential',{'kind':'canvas','operation':'save','revision':self.settings.snapshot()['canvas']['revision'],'value':'HTTP_SECRET_CANARY'})
                self.assertEqual(status,200);self.assertNotIn('CANARY',json.dumps(result));save.assert_called_once()
                status,result=post('/api/integration-credential',{'kind':'canvas','operation':'save','revision':'missing','value':'A'*17000});self.assertEqual(status,400)
        finally:server.shutdown();server.server_close();thread.join()

if __name__=='__main__':unittest.main()
