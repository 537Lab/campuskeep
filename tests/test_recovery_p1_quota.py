"""P1 trusted-reader contract tests, using explicit synthetic account-usage records."""
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
BINDINGS = {'mock-A': 'codex:synthetic-A:subject-A', 'mock-B': 'codex:synthetic-B:subject-B'}
MODEL = 'gpt-6.1-sol'


def snapshot(identity, used, fetched=1000):
    return NS(provider='openai-codex', source='usage_api', identity=identity,
              raw={'rate_limit': {'allowed': used < 100, 'limit_reached': used >= 100}},
              fetched_at=datetime.fromtimestamp(fetched, timezone.utc), unavailable_reason=None,
              windows=(NS(label='Session', used_percent=used, scope='account',
                          reset_at=datetime.fromtimestamp(900, timezone.utc)),))


class QuotaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ck-p1-quota-', dir=os.environ['TMPDIR'])
        self.root = Path(self.tmp.name).resolve()
    def tearDown(self):
        self.tmp.cleanup()
    def observer(self, m, read, **kwargs):
        return m.QuotaObserver(read, BINDINGS, journal=self.root/'observations.sqlite3', clock=lambda:1000, **kwargs)
    def module(self):
        self.assertTrue((ROOT / 'tools/task_recovery/quota.py').is_file(), 'P1 quota observer absent')
        return importlib.import_module('task_recovery.quota')

    def test_old_available_record_cannot_override_newer_exhaustion_after_restart(self):
        m = self.module(); state = {'stamp':1000, 'used':100}
        def read(cid, model, nonce):
            return m.FetchedUsage(nonce, cid, model, True, 200,
                snapshot(BINDINGS[cid], state['used'], state['stamp']), origin='https://chatgpt.com')
        observer = self.observer(m, read)
        self.assertEqual(observer.observe('openai-codex', MODEL)['decision'], 'WAITING_QUOTA')
        state.update(stamp=990, used=20)
        observer = self.observer(m, read)
        result = observer.observe('openai-codex', MODEL)
        self.assertFalse(any(e['allowed'] for e in result['entries']))
        self.assertEqual(result['decision'], 'REVIEW_REQUIRED')
        self.assertTrue(all(e['limit_category']=='OBSERVATION_REPLAY' for e in result['entries']))

    def test_model_limits_need_explicit_mapping_and_do_not_poison_other_models(self):
        m = self.module()
        def read(cid, model, nonce):
            s = snapshot(BINDINGS[cid], 20)
            s.raw['additional_rate_limits']=[{'limit_name':'known-limited-family','rate_limit':{
                'limit_reached':True,'primary_window':{'used_percent':100,'reset_at':1500}}}]
            return m.FetchedUsage(nonce,cid,model,True,200,s,origin='https://chatgpt.com')
        result=self.observer(m,read,limit_models={'known-limited-family':('gpt-5.5',)}).observe('openai-codex',MODEL)
        self.assertEqual(result['decision'],'READY')
        self.assertTrue(all(e['model_cooldowns']=={'gpt-5.5':1500} for e in result['entries']))
        # Same timestamp but different model: a distinct observation key, not a global account outage.
        old=self.observer(m,read,limit_models={'known-limited-family':('gpt-5.5',)}).observe('openai-codex','gpt-5.5')
        self.assertEqual(old['decision'],'WAITING_QUOTA')
        self.assertTrue(all(e['limit_category']=='MODEL_USAGE' for e in old['entries']))

    def test_invalid_mapping_or_nonfinite_reset_cannot_grant_quota(self):
        m=self.module()
        with self.assertRaises(ValueError):self.observer(m,lambda *a:None,limit_models={'limit':MODEL})
        def read(cid,model,nonce):
            s=snapshot(BINDINGS[cid],20)
            s.windows[0].reset_at=NS(timestamp=lambda:float('inf'))
            return m.FetchedUsage(nonce,cid,model,True,200,s,origin='https://chatgpt.com')
        result=self.observer(m,read).observe('openai-codex',MODEL)
        self.assertFalse(any(e['allowed'] for e in result['entries']))

    def test_expired_future_wrong_identity_nonce_auth_and_transient_are_distinct(self):
        m=self.module()
        for mode,expected in [('stale','UNKNOWN'),('future','UNKNOWN'),('identity','UNKNOWN'),
                              ('nonce','UNKNOWN'),('auth','AUTH_FAILED'),('transient','TEMPORARY_UNAVAILABLE')]:
            with self.subTest(mode=mode):
                def read(cid,model,nonce):
                    s=snapshot(BINDINGS[cid],20,900 if mode=='stale' else 1100 if mode=='future' else 1000)
                    if mode=='identity':s.identity='unrelated-account'
                    return m.FetchedUsage('oldnonce' if mode=='nonce' else nonce,cid,model,
                        mode!='auth',401 if mode=='auth' else 503 if mode=='transient' else 200,
                        s,origin='https://chatgpt.com')
                result=m.QuotaObserver(read,BINDINGS,journal=self.root/(mode+'.sqlite3'),clock=lambda:1000).observe('openai-codex',MODEL)
                self.assertTrue(all(e['status']==expected and not e['allowed'] for e in result['entries']))

    def test_unverified_transport_is_unknown_not_dead_and_model_is_literal(self):
        m=self.module()
        def read(cid,model,nonce):
            return m.FetchedUsage(nonce,cid,model,False,200,snapshot(BINDINGS[cid],20),origin='https://chatgpt.com')
        result=self.observer(m,read).observe('openai-codex',MODEL)
        self.assertTrue(all(e['status']=='UNKNOWN' and e['auth']=='UNKNOWN' for e in result['entries']))
        with self.assertRaises(ValueError):self.observer(m,read).observe('openai-codex',' '+MODEL)

    def test_newer_auth_failure_revokes_cached_available_evidence_after_restart(self):
        m=self.module();state={'now':1000,'auth':True}
        def read(cid,model,nonce):
            if not state['auth']:return m.FetchedUsage(nonce,cid,model,True,401,None,origin='https://chatgpt.com')
            return m.FetchedUsage(nonce,cid,model,True,200,snapshot(BINDINGS[cid],20,1000),origin='https://chatgpt.com')
        observer=self.observer(m,read);observer.clock=lambda:state['now']
        self.assertEqual(observer.observe('openai-codex',MODEL)['decision'],'READY')
        state.update(now=1005,auth=False)
        self.assertEqual(observer.observe('openai-codex',MODEL)['decision'],'WAITING_AUTH')
        state['auth']=True
        fresh=self.observer(m,read);fresh.clock=lambda:state['now']
        self.assertEqual(fresh.observe('openai-codex',MODEL)['decision'],'REVIEW_REQUIRED')

    def test_official_usage_bridge_passes_exact_bound_token_endpoint_and_read_only(self):
        m=self.module();self.assertTrue(hasattr(m,'BoundUsageReader'),'official usage bridge absent')
        calls=[]
        bound=NS(binding={'provider':'openai-codex','model':MODEL,'credential_id':'mock-A',
            'principal':BINDINGS['mock-A'],'endpoint':'https://chatgpt.com/backend-api/codex'},_key='SIMULATED_A')
        def fetch(provider,**kwargs):
            calls.append((provider,kwargs))
            return snapshot(BINDINGS['mock-A'],20)
        read=m.BoundUsageReader({'mock-A':bound},fetch)
        r=read('mock-A',MODEL,'nonce')
        self.assertTrue(r.authenticated);self.assertEqual(r.origin,'https://chatgpt.com')
        self.assertEqual(calls,[('openai-codex',{'base_url':bound.binding['endpoint'],
            'api_key':'SIMULATED_A','read_only':True,'identity_id':BINDINGS['mock-A']})])
        with self.assertRaises(ValueError):read('mock-A','wrong-model','nonce')
        self.assertEqual(len(calls),1)
        unknown=m.BoundUsageReader({'mock-A':bound},lambda *a,**kw:None)('mock-A',MODEL,'nonce')
        self.assertFalse(unknown.authenticated)

    def test_only_complete_official_evidence_can_grant_available(self):
        m = self.module()
        for mode in ['no-positive-flags', 'unknown-extra-model-limit', 'untrusted-origin']:
            with self.subTest(mode=mode):
                def read(cid, model, nonce):
                    s = snapshot(BINDINGS[cid], 20)
                    origin = 'https://chatgpt.com'
                    if mode == 'no-positive-flags': s.raw = {'rate_limit': {}}
                    if mode == 'unknown-extra-model-limit':
                        s.raw['additional_rate_limits'] = [{'limit_name':'not-trustworthily-mapped',
                            'rate_limit': {'limit_reached':True}}]
                    if mode == 'untrusted-origin': origin = 'https://synthetic-mirror.invalid'
                    return m.FetchedUsage(nonce, cid, model, True, 200, s, origin=origin)
                result = self.observer(m, read).observe('openai-codex', MODEL)
                self.assertFalse(any(e['allowed'] for e in result['entries']))
                self.assertEqual(result['decision'], 'REVIEW_REQUIRED')

    def test_primary_exhausted_backup_available_uses_account_bound_exact_model_evidence(self):
        m = self.module(); calls = []
        def read(credential_id, model, nonce):
            calls.append((credential_id, model))
            return m.FetchedUsage(nonce, credential_id, model, True, 200,
                                 snapshot(BINDINGS[credential_id], 100 if credential_id == 'mock-A' else 20),
                                 origin='https://chatgpt.com')
        observer = self.observer(m, read)
        result = observer.observe('openai-codex', MODEL)
        self.assertEqual([e['status'] for e in result['entries']], ['EXHAUSTED', 'AVAILABLE'])
        self.assertEqual([e['allowed'] for e in result['entries']], [False, True])
        self.assertEqual(calls, [('mock-A', MODEL), ('mock-B', MODEL)])
        self.assertEqual(result['model'], MODEL)
        self.assertEqual(result['entries'][0]['limit_category'], 'ACCOUNT_USAGE')
        self.assertFalse(result['entries'][0]['allowed'], 'past reset is not evidence of recovered quota')


if __name__ == '__main__':
    unittest.main(verbosity=2)
