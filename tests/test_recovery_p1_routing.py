"""Exact one-selection route contract; all credentials here are synthetic labels."""
import importlib
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
import os,json,tempfile,subprocess

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
MODEL='gpt-6.1-sol'
ENDPOINT='https://chatgpt.com/backend-api/codex'


class RouteTests(unittest.TestCase):
    def module(self):
        self.assertTrue((ROOT/'tools/task_recovery/routing.py').is_file(),'P1 strict routing absent')
        return importlib.import_module('task_recovery.routing')

    def test_installed_official_pool_runtime_aux_and_usage_contracts_without_production(self):
        with tempfile.TemporaryDirectory(prefix='ck-p1-route-official-',dir=os.environ['TMPDIR']) as tmp:
            env={k:v for k,v in os.environ.items() if not any(x in k.upper() for x in ['TOKEN','SECRET','API_KEY','PASSWORD','AUTHORIZATION'])}
            env.update(HOME=tmp,HERMES_HOME=tmp,CAMPUSKEEP_RECOVERY_OFFLINE_TEST='1')
            python=env['CAMPUSKEEP_HERMES_PYTHON']
            run=subprocess.run([python,'-I','-B',str(ROOT/'tests/recovery_p1_official_probe.py')],
                               cwd=ROOT,env=env,capture_output=True,text=True,timeout=40)
            if run.returncode==78:
                stopped=json.loads(run.stdout)
                self.assertEqual(stopped.get('reason'),'OS_ISOLATION_NOT_ACCEPTED')
                self.assertIs(stopped.get('official_imports_executed'),False)
                self.skipTest('BLOCKED official imports: OS isolation not accepted;not a PASS')
            self.assertEqual(run.returncode,0,run.stderr)
            result=json.loads(run.stdout)
            self.assertEqual(result['status'],'PASS')
            self.assertEqual(result['mock_http_requests'],4)
            self.assertEqual(result['real_network_or_model_requests'],0)
            self.assertEqual(result['official_usage_dataclasses'],'PASS')
            print('OFFICIAL_P1_ROUTE '+json.dumps(result))

    def test_aux_checks_actual_shared_client_not_copied_wrapper_properties(self):
        m=self.module();sent=[]
        client=NS(api_key='SIMULATED_A',base_url=ENDPOINT)
        completion=NS(_client=client,create=lambda **kw:sent.append((client.api_key,client.base_url)))
        aux=NS(_real_client=client,api_key=client.api_key,base_url=client.base_url,chat=NS(completions=completion))
        bound=m.BoundRuntime({'provider':'openai-codex','model':MODEL,'endpoint':ENDPOINT},client,aux,'SIMULATED_A')
        for field,changed in [('api_key','SIMULATED_OTHER'),('base_url','https://wrong.invalid')]:
            original=getattr(client,field);setattr(client,field,changed)
            with self.assertRaises(ValueError):bound.send([],lane='aux')
            setattr(client,field,original)
        for holder,field in ((aux,'_real_client'),(completion,'_client')):
            setattr(holder,field,NS(api_key='SIMULATED_OTHER',base_url='https://wrong.invalid'))
            with self.assertRaises(ValueError):bound.send([],lane='aux')
            setattr(holder,field,client)
        self.assertEqual(sent,[])
        bound.send([],lane='aux')
        self.assertEqual(sent,[('SIMULATED_A',ENDPOINT)])

    def test_official_probe_audit_rejects_symlink_bytes_sqlite_and_process_bypasses(self):
        with tempfile.TemporaryDirectory(prefix='ck-p1-audit-controls-',dir=os.environ['TMPDIR']) as tmp:
            root=Path(tmp);home=root/'home';home.mkdir();out=root/'outside';out.mkdir()
            for path in [out/'auth.json',out/'private.txt',home/'owned.txt']:path.write_text('SYNTHETIC ONLY')
            (home/'escape').symlink_to(out,target_is_directory=True)
            env={k:v for k,v in os.environ.items() if not any(x in k.upper() for x in ['TOKEN','SECRET','API_KEY','PASSWORD','AUTHORIZATION'])}
            env.update(HOME=str(home),HERMES_HOME=str(home),TMPDIR=str(home),
                       CAMPUSKEEP_RECOVERY_OFFLINE_TEST='1',CAMPUSKEEP_RECOVERY_AUDIT_SELFTEST='1')
            run=subprocess.run([env['CAMPUSKEEP_HERMES_PYTHON'],'-I','-B',str(ROOT/'tests/recovery_p1_official_probe.py')],
                               cwd=home,env=env,capture_output=True,text=True,timeout=15)
            if run.returncode==78:
                stopped=json.loads(run.stdout)
                self.assertEqual(stopped.get('reason'),'OS_ISOLATION_NOT_ACCEPTED')
                self.assertIs(stopped.get('official_imports_executed'),False)
                self.skipTest('BLOCKED official imports: OS isolation not accepted;not a PASS')
            self.assertEqual(run.returncode,0,run.stderr)
            result=json.loads(run.stdout)
            self.assertTrue(all(result['rejected'].values()),result['rejected'])
            self.assertTrue(all(result['positive_controls'].values()),result['positive_controls'])

    def test_binding_cannot_be_mutated_to_send_a_different_model(self):
        m=self.module()
        c=NS(api_key='SIMULATED_A',base_url=ENDPOINT,responses=NS(create=lambda **kw:kw))
        b=m.BoundRuntime({'provider':'openai-codex','model':MODEL,'endpoint':ENDPOINT},c,c,'SIMULATED_A')
        with self.assertRaises(TypeError): b.binding['model']='different-model'
        self.assertEqual(b.send([],lane='main')['model'],MODEL)

    def test_no_eligible_pool_never_enters_runtime_or_aux_fallback(self):
        m=self.module(); calls=[]
        entry=NS(id='mock-A',provider='openai-codex',runtime_api_key='SIMULATED_A')
        pool=NS(entries=lambda:[entry],select=lambda **kw:None)
        request=m.RouteRequest('openai-codex',MODEL,'mock-A',{'mock-A':'principal-A'},False,(ENDPOINT,))
        with self.assertRaises(ValueError):
            m.resolve_exact(request,pool=pool,entry_to_runtime=lambda **k:calls.append('runtime'),
                            client_factory=lambda x:calls.append('client'),auxiliary_factory=lambda *x:calls.append('aux'))
        self.assertEqual(calls,[])

    def test_selected_account_and_endpoint_api_mode_must_match_without_silent_switch(self):
        m=self.module(); entry=NS(id='mock-A',provider='openai-codex',runtime_api_key='SIMULATED_A')
        pool=NS(entries=lambda:[entry],select=lambda **kw:entry)
        request=m.RouteRequest('openai-codex',MODEL,'mock-A',{'mock-A':'principal-A'},False,(ENDPOINT,))
        for changed in [{'api_key':'SIMULATED_SINGLETON_C'},{'base_url':'https://mirror.invalid'},
                        {'api_mode':'openai_codex_app_server'},{'provider':'auto'}]:
            with self.subTest(changed=sorted(changed)):
                def build(**k):return dict(dict(provider='openai-codex',api_mode='codex_responses',
                                               base_url=ENDPOINT,api_key='SIMULATED_A'),**changed)
                with self.assertRaises(ValueError):
                    m.resolve_exact(request,pool=pool,entry_to_runtime=build,
                                    client_factory=lambda x:self.fail('unbound client'),auxiliary_factory=lambda *x:None)

    def test_backup_selected_once_and_same_runtime_and_model_feed_main_and_aux(self):
        m=self.module(); calls=[]
        a=NS(id='mock-A',provider='openai-codex',runtime_api_key='SIMULATED_A')
        b=NS(id='mock-B',provider='openai-codex',runtime_api_key='SIMULATED_B')
        class Pool:
            def entries(self):return [a,b]
            def select(self,*,model):calls.append(('select',model));return b
        def build(**kw):
            calls.append(('builder',kw['entry'].id,kw['target_model']))
            return dict(provider='openai-codex',api_mode='codex_responses',base_url=ENDPOINT,
                        api_key=kw['entry'].runtime_api_key)
        def client_factory(runtime):
            return NS(api_key=runtime['api_key'],base_url=runtime['base_url'],
                responses=NS(create=lambda **kw:calls.append(('main',kw['model']))))
        def auxiliary(client,model):
            return NS(api_key=client.api_key,base_url=client.base_url,_real_client=client,
                chat=NS(completions=NS(_client=client,create=lambda **kw:calls.append(('aux',kw['model'])))))
        request=m.RouteRequest('openai-codex',MODEL,'mock-A',{'mock-A':'principal-A','mock-B':'principal-B'},True,(ENDPOINT,))
        bound=m.resolve_exact(request,pool=Pool(),entry_to_runtime=build,client_factory=client_factory,auxiliary_factory=auxiliary)
        bound.send([{'role':'user','content':'synthetic'}],lane='main')
        bound.send([{'role':'user','content':'synthetic'}],lane='aux')
        self.assertEqual(calls,[('select',MODEL),('builder','mock-B',MODEL),('main',MODEL),('aux',MODEL)])
        self.assertEqual(bound.binding,{'provider':'openai-codex','model':MODEL,'credential_id':'mock-B',
            'principal':'principal-B','endpoint':ENDPOINT,'api_mode':'codex_responses','backup_used':True})
        self.assertNotIn('SIMULATED_B',repr(bound))
        self.assertNotIn('api_key',bound.binding)


if __name__=='__main__':unittest.main(verbosity=2)
