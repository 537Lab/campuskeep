"""Independent offline verifier: synthetic files and MockHTTP only."""
import dataclasses
import hashlib
import importlib.util
import json
import multiprocessing
import os
from unittest import mock
import pathlib
import pickle
import subprocess
import sys
import tempfile
import threading
import time
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))
import c1_preflight as gate


class Fixture:
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory(prefix='c1-independent-')
        self.root = pathlib.Path(self.temp.name)
        self.parent = self.root / 'isolation'
        self.parent.mkdir(mode=0o700)
        self.production = self.root / 'production'
        self.production.mkdir(mode=0o700)
        self.config = self.root / 'config.json'
        self.config.write_text(json.dumps({'config_id':'independent', 'canvas_url':'https://canvas.example.invalid', 'data_root':str(self.production)}))
        head = subprocess.check_output(['git','-C',str(REPO),'rev-parse','HEAD'], text=True).strip()
        required = {str(p.relative_to(REPO)) for p in (REPO/'src').rglob('*') if p.is_file() and '__pycache__' not in p.parts}
        required |= {'AGENTS.md','PROJECT_EXECUTION_CONTRACT.md','DATA_INVARIANTS.md','CANVAS_SYNC_SPEC.md','docs/migration/c1-canvas-20261012/bounded-acceptance.py'}
        self.manifest = self.root/'manifest.json'
        self.manifest.write_text(json.dumps({'repo':str(REPO),'head':head,'files':{p:gate.digest((REPO/p).read_bytes()) for p in sorted(required)}}))
        self.auth = gate.Authorization(repo=str(REPO),head=head,manifest=str(self.manifest),manifest_sha256=gate.digest(self.manifest.read_bytes()), config=str(self.config),config_sha256=gate.digest(self.config.read_bytes()),instance='https://canvas.example.invalid',config_id='independent',credential_service=gate.SERVICE,credential_account='independent',isolated_parent=str(self.parent),isolated_root=str(self.parent/'c1-private-test'),attempt_id='independent',expires_monotonic=time.monotonic()+60,protected_roots=(str(self.production),))
        self.binding = gate.CredentialBinding('independent','https://canvas.example.invalid',gate.SERVICE,'independent','MOCK_ONLY')
        self.transport = gate.MockHTTP()
    def session(self, **changes):
        return gate.Session(dataclasses.replace(self.auth, **changes), self.binding, self.transport)
    def close(self):
        try:
            assert not list(self.root.rglob('*.db')) and not list(self.root.rglob('*.sqlite*'))
            assert not list(self.production.iterdir()), 'formal data root changed'
        finally:
            self.temp.cleanup()


class Independent(unittest.TestCase):
    def setUp(self): self.f = Fixture()
    def tearDown(self): self.f.close()
    def rejected(self, action):
        with self.assertRaises(gate.Rejected) as caught: action()
        self.assertNotIn('MOCK_ONLY', str(caught.exception))
    def test_match(self):
        self.f.session().admit().request()
        self.assertEqual(len(self.f.transport.calls),1)
    def test_bad_hash(self):
        self.rejected(lambda:self.f.session(manifest_sha256='0'*64).admit())
        self.assertEqual(self.f.transport.calls,[])
    def test_source_hash_mismatch(self):
        m=json.loads(self.f.manifest.read_text())
        m['files']['src/c1_preflight.py']='0'*64
        self.f.manifest.write_text(json.dumps(m))
        self.rejected(lambda:self.f.session(manifest_sha256=gate.digest(self.f.manifest.read_bytes())).admit())
        self.assertEqual(self.f.transport.calls,[])
    def test_missing_manifest(self):
        self.f.manifest.unlink()
        self.rejected(lambda:self.f.session().admit())
        self.assertEqual(self.f.transport.calls,[])
    def test_config_drift(self):
        s=self.f.session().admit()
        self.f.config.write_text('{}')
        self.rejected(s.request)
        self.assertEqual(self.f.transport.calls,[])
    def test_instance(self):
        self.rejected(lambda:self.f.session(instance='https://other.example.invalid').admit())
        self.assertEqual(self.f.transport.calls,[])
    def test_unsafe_directory(self):
        self.f.parent.chmod(0o755)
        self.rejected(lambda:self.f.session().admit())
        self.assertEqual(self.f.transport.calls,[])
    def test_401(self):
        self.f.transport.outcome=401
        s=self.f.session().admit()
        self.rejected(s.request)
        self.rejected(s.request)
        self.assertEqual(len(self.f.transport.calls),1)
    def test_timeout(self):
        self.f.transport.outcome='timeout'
        s=self.f.session().admit()
        self.rejected(s.request)
        self.rejected(s.request)
        self.assertEqual(len(self.f.transport.calls),1)
    def test_same_attempt_terminal(self):
        self.rejected(lambda:self.f.session(manifest_sha256='0'*64).admit())
        self.rejected(lambda:self.f.session().admit())
        self.assertEqual(self.f.transport.calls,[])
    def test_thread_dispatch_single(self):
        s=self.f.session().admit()
        results=[]
        def run():
            try: s.request(); results.append('ok')
            except gate.Rejected: results.append('stop')
        ts=[threading.Thread(target=run) for _ in range(8)]
        for t in ts:t.start()
        for t in ts:t.join()
        self.assertEqual(results.count('ok'),1)
        self.assertEqual(len(self.f.transport.calls),1)
    def test_process_nontransferable(self):
        s=self.f.session().admit()
        ctx=multiprocessing.get_context('fork'); q=ctx.Queue()
        def run():
            try:s.request();q.put('bad')
            except gate.Rejected:q.put(len(self.f.transport.calls))
        p=ctx.Process(target=run);p.start();p.join(10)
        self.assertFalse(p.is_alive());self.assertEqual(q.get(timeout=2),0)
        self.assertEqual(self.f.transport.calls,[])
        self.rejected(lambda:pickle.dumps(s))
    def test_expiry(self):
        s=self.f.session(expires_monotonic=time.monotonic()+0.1).admit()
        time.sleep(0.12)
        self.rejected(s.request)
        self.assertEqual(self.f.transport.calls,[])
    def test_scope_change(self):
        s=self.f.session().admit()
        self.rejected(lambda:s.request(endpoint='/api/v1/courses'))
        self.assertEqual(self.f.transport.calls,[])
    def test_missing_protected_binding_no_side_effect(self):
        other=self.f.root/'other';other.mkdir()
        self.rejected(lambda:self.f.session(protected_roots=(str(other),),isolated_parent=str(self.f.production),isolated_root=str(self.f.production/'c1-private-test')).admit())
        self.assertEqual(self.f.transport.calls,[])
        self.assertEqual(list(self.f.production.iterdir()),[])
    def test_manifest_drift_after_admission(self):
        s=self.f.session().admit()
        self.f.manifest.write_text('{}')
        self.rejected(s.request)
        self.assertEqual(self.f.transport.calls,[])
    def test_version_changed(self):
        self.rejected(lambda:self.f.session(head='0'*40).admit())
        self.assertEqual(self.f.transport.calls,[])
    def test_two_sessions_same_attempt(self):
        results=[]
        def run():
            try:self.f.session().admit().request();results.append('ok')
            except gate.Rejected:results.append('stop')
        ts=[threading.Thread(target=run) for _ in range(2)]
        for t in ts:t.start()
        for t in ts:t.join()
        self.assertEqual(sorted(results),['ok','stop'])
        self.assertEqual(len(self.f.transport.calls),1)
    def test_process_same_attempt_race(self):
        ctx=multiprocessing.get_context('fork');q=ctx.Queue();start=ctx.Event()
        def run():
            start.wait(5)
            try:self.f.session().admit().request();q.put(('ok',len(self.f.transport.calls)))
            except gate.Rejected:q.put(('stop',len(self.f.transport.calls)))
        processes=[ctx.Process(target=run) for _ in range(2)]
        for p in processes:p.start()
        start.set()
        for p in processes:p.join(10);self.assertFalse(p.is_alive())
        results=[q.get(timeout=2) for _ in processes]
        self.assertEqual(sorted(results),[('ok',1),('stop',0)])
        self.assertEqual(self.f.transport.calls,[])
    def test_parent_swap_at_reservation_no_formal_write(self):
        original_open=os.open
        swapped=[]
        def swapping_open(path,flags,*args,**kwargs):
            if flags & os.O_CREAT and not swapped:
                self.f.parent.rename(self.f.root/'moved-parent')
                self.f.parent.symlink_to(self.f.production,target_is_directory=True)
                swapped.append(True)
            return original_open(path,flags,*args,**kwargs)
        with mock.patch.object(gate.os,'open',side_effect=swapping_open):
            self.rejected(lambda:self.f.session().admit())
        self.assertTrue(swapped)
        self.assertEqual(self.f.transport.calls,[])
        self.assertEqual(list(self.f.production.iterdir()),[])
    def test_credential_repr(self):
        binding=dataclasses.replace(self.f.binding,secret='SYNTHETIC_SECRET_DO_NOT_LOG')
        self.assertNotIn(binding.secret,repr(binding))
        self.rejected(lambda:gate.Session(self.f.auth,binding,self.f.transport).admit())
        self.assertEqual(self.f.transport.calls,[])

if __name__=='__main__':unittest.main()
