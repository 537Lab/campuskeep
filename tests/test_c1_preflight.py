"""All C1 dispatches use the built-in mock; sockets are forbidden as a backstop."""
import dataclasses
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import pickle
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

REPO = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(REPO / 'src'))
from c1_preflight import Authorization, CredentialBinding, MockHTTP, Session, Rejected, PROFILE


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def fixture(root):
    # Disposable canonical identity; only the actual boundary is imported.
    # Its loaded-path check is remapped in tests, never in the real entry point.
    repo = root / 'repo'
    (repo / 'src').mkdir(parents=True)
    (repo / 'docs/migration/c1-canvas-20261012').mkdir(parents=True)
    for name in ('AGENTS.md', 'PROJECT_EXECUTION_CONTRACT.md', 'DATA_INVARIANTS.md', 'CANVAS_SYNC_SPEC.md'):
        (repo / name).write_text('offline fixture\n')
    (repo / 'src/c1_preflight.py').write_bytes((REPO / 'src/c1_preflight.py').read_bytes())
    (repo / 'src/candidate.py').write_text('VERSION = 1\n')
    (repo / 'docs/migration/c1-canvas-20261012/bounded-acceptance.py').write_bytes(
        (REPO / 'docs/migration/c1-canvas-20261012/bounded-acceptance.py').read_bytes())
    (repo / 'docs/migration/project-state.json').write_text(json.dumps({'project': {
        'name': 'CampusKeep', 'repo_path': str(repo), 'canonical_path': 'docs/migration/project-state.json'}}))
    for argv in (['git','init','-q',str(repo)], ['git','-C',str(repo),'add','.'],
                 ['git','-C',str(repo),'-c','user.name=Offline','-c','user.email=offline@example.invalid',
                  'commit','-qm','fixture']):
        subprocess.run(argv, check=True, capture_output=True)
    head = subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD']).decode().strip()
    parent = root / 'control'
    parent.mkdir(mode=0o700)
    formal = root / 'formal'
    formal.mkdir(mode=0o700)
    (formal / 'personal.txt').write_text('preserved')
    cfg = root / 'config.json'
    cfg.write_text(json.dumps({'canvas_url':'https://canvas.example.invalid','config_id':'offline-config',
                              'data_root':str(formal)}))
    manifest = root / 'manifest.json'
    required = [p for p in (repo/'src').rglob('*') if p.is_file()]
    required += [repo/p for p in ('AGENTS.md','PROJECT_EXECUTION_CONTRACT.md','DATA_INVARIANTS.md',
                                'CANVAS_SYNC_SPEC.md','docs/migration/c1-canvas-20261012/bounded-acceptance.py')]
    manifest.write_text(json.dumps({'repo':str(repo),'head':head,
        'files': {str(p.relative_to(repo)):sha(p.read_bytes()) for p in required}}))
    auth = Authorization(str(repo), head, str(manifest), sha(manifest.read_bytes()), str(cfg),
        sha(cfg.read_bytes()), 'https://canvas.example.invalid','offline-config',
        'io.github.537lab.campuskeep.canvas-token','offline-user',str(parent),
        str(parent/'c1-private-test'),'once',time.monotonic()+60,(str(formal),))
    binding = CredentialBinding(auth.config_id,auth.instance,auth.credential_service,
                                auth.credential_account,'MOCK_ONLY')
    return auth,binding


class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='c1-offline-')
        self.root = Path(self.tmp.name).resolve()
        self.auth, self.binding = fixture(self.root)
        self.http = MockHTTP()
        # Git identity and fixture path are synthetic; preserve real loaded-code test
        # in independent canonical checks. compile filenames must match captured code.
        import c1_preflight
        self.path_patch = patch.object(c1_preflight, '__file__', str(Path(self.auth.repo)/'src/c1_preflight.py'))
        self.path_patch.start()
        self.code_patch = patch.object(c1_preflight, '_LOADED_CODE', compile(
            (Path(self.auth.repo)/'src/c1_preflight.py').read_bytes(),
            str(Path(self.auth.repo)/'src/c1_preflight.py'), 'exec', dont_inherit=True))
        self.code_patch.start()
        self.socket_patch = patch.object(socket.socket,'connect',side_effect=AssertionError('network forbidden'))
        self.socket_patch.start()
        self.before = {str(p.relative_to(self.root/'formal')):p.read_bytes()
                       for p in (self.root/'formal').rglob('*') if p.is_file()}

    def tearDown(self):
        after = {str(p.relative_to(self.root/'formal')):p.read_bytes()
                 for p in (self.root/'formal').rglob('*') if p.is_file()}
        self.assertEqual(self.before,after)
        self.assertFalse(Path(self.auth.isolated_root).exists())
        self.assertFalse(list(self.root.rglob('*.sqlite*')))
        self.socket_patch.stop(); self.code_patch.stop(); self.path_patch.stop()
        self.tmp.cleanup()

    def session(self):
        return Session(self.auth,self.binding,self.http)

    def rejected(self, mutate=None, after=False):
        session = self.session()
        if after:
            session.admit()
        if mutate:
            mutate()
        with self.assertRaises(Rejected):
            session.request() if after else session.admit()
        with self.assertRaises(Rejected):
            session.request()
        self.assertEqual(self.http.calls,[])

    def test_hash_match_next_gate(self):
        self.assertEqual(self.session().admit().request()['status'],'COMPLETE_OFFLINE')
        self.assertEqual(len(self.http.calls),1)

    def test_hash_mismatch_zero(self):
        (Path(self.auth.repo)/'src/candidate.py').write_text('VERSION = 2\n')
        self.rejected()

    def test_manifest_missing_zero(self):
        Path(self.auth.manifest).unlink(); self.rejected()

    def test_manifest_hash_mismatch_zero(self):
        Path(self.auth.manifest).write_text('{}'); self.rejected()

    def test_config_identity_changed_zero(self):
        cfg=json.loads(Path(self.auth.config).read_text()); cfg['config_id']='different'
        Path(self.auth.config).write_text(json.dumps(cfg)); self.rejected()

    def test_instance_mismatch_zero(self):
        self.auth=dataclasses.replace(self.auth,instance='https://other.example.invalid'); self.rejected()

    def test_binding_mismatch_zero(self):
        self.binding=dataclasses.replace(self.binding,config_id='other'); self.rejected()

    def test_isolation_overlap_zero(self):
        self.auth=dataclasses.replace(self.auth,isolated_parent=str(self.root/'formal'),
                                     isolated_root=str(self.root/'formal/c1-private-test'))
        self.rejected()

    def test_isolation_permissions_zero(self):
        Path(self.auth.isolated_parent).chmod(0o755); self.rejected()

    def test_isolation_symlink_zero(self):
        link=self.root/'control-alias'; link.symlink_to(self.auth.isolated_parent)
        self.auth=dataclasses.replace(self.auth,isolated_parent=str(link),isolated_root=str(link/'c1-private-test'))
        self.rejected()

    def test_isolation_existing_zero(self):
        Path(self.auth.isolated_root).mkdir(); session=self.session()
        with self.assertRaises(Rejected): session.admit()
        self.assertEqual(self.http.calls,[]); Path(self.auth.isolated_root).rmdir()

    def test_401_terminal_no_courses(self):
        self.http.outcome=401; s=self.session().admit()
        with self.assertRaises(Rejected): s.request()
        with self.assertRaises(Rejected): s.request('/api/v1/courses')
        with self.assertRaises(Rejected): s.request()
        self.assertEqual(len(self.http.calls),1)

    def test_timeout_terminal_no_retry(self):
        self.http.outcome='timeout'; s=self.session().admit()
        with self.assertRaises(Rejected): s.request()
        with self.assertRaises(Rejected): s.request()
        self.assertEqual(len(self.http.calls),1)

    def test_request_requires_admission(self):
        with self.assertRaises(Rejected): self.session().request()
        self.assertEqual(self.http.calls,[])

    def test_after_admission_source_drift(self):
        self.rejected(lambda:(Path(self.auth.repo)/'src/candidate.py').write_text('drift'),True)

    def test_after_admission_config_drift(self):
        self.rejected(lambda:Path(self.auth.config).write_text('{}'),True)

    def test_after_admission_manifest_drift(self):
        self.rejected(lambda:Path(self.auth.manifest).write_text('{}'),True)

    def test_after_admission_state_drift(self):
        p=Path(self.auth.repo)/'docs/migration/project-state.json'
        self.rejected(lambda:p.write_text(p.read_text()+'\n'),True)

    def test_after_admission_head_drift(self):
        def mutate():
            subprocess.run(['git','-C',self.auth.repo,'-c','user.name=Offline',
                '-c','user.email=offline@example.invalid','commit','--allow-empty','-qm','drift'],check=True)
        self.rejected(mutate,True)

    def test_scope_post_rejected(self):
        s=self.session().admit()
        with self.assertRaises(Rejected): s.request(method='POST')
        with self.assertRaises(Rejected): s.request()
        self.assertEqual(self.http.calls,[])

    def test_course_scope_rejected(self):
        with self.assertRaises(Rejected): self.session().admit().request('/api/v1/courses')
        self.assertEqual(self.http.calls,[])

    def test_formal_write_authorization_rejected(self):
        self.auth=dataclasses.replace(self.auth,formal_writes=True); self.rejected()

    def test_live_mode_rejected(self):
        self.auth=dataclasses.replace(self.auth,mode='live'); self.rejected()

    def test_expiry_zero(self):
        self.auth=dataclasses.replace(self.auth,expires_monotonic=time.monotonic()-1); self.rejected()

    def test_loaded_code_drift_zero(self):
        import c1_preflight
        with patch.object(c1_preflight,'_LOADED_CODE',b'obsolete'):
            self.rejected()

    def test_failed_attempt_parallel_replay_zero(self):
        p=Path(self.auth.repo)/'src/candidate.py'; original=p.read_bytes(); p.write_text('drift')
        self.rejected(); p.write_bytes(original)
        self.rejected()

    def test_thread_dispatch_once(self):
        s=self.session().admit(); outcomes=[]
        def request():
            try: outcomes.append(s.request())
            except Rejected: outcomes.append('rejected')
        threads=[threading.Thread(target=request) for _ in range(8)]
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertEqual(len(self.http.calls),1)
        self.assertEqual(outcomes.count('rejected'),7)

    def test_parallel_admit_once(self):
        sessions=[self.session() for _ in range(8)]; outcomes=[]
        def request(s):
            try: outcomes.append(s.admit().request())
            except Rejected: outcomes.append('rejected')
        threads=[threading.Thread(target=request,args=(s,)) for s in sessions]
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertEqual(len(self.http.calls),1)
        self.assertEqual(outcomes.count('rejected'),7)

    def test_pid_reuse_rejected(self):
        s=self.session().admit(); s._pid=-1
        with self.assertRaises(Rejected):s.request()
        self.assertEqual(self.http.calls,[])

    def test_permit_not_serializable(self):
        with self.assertRaises(Rejected):pickle.dumps(self.session().admit())

    def test_credentials_never_logged(self):
        from contextlib import redirect_stdout,redirect_stderr
        import io
        self.binding=dataclasses.replace(self.binding,secret='sensitive-sentinel')
        out=io.StringIO(); err=io.StringIO()
        with redirect_stdout(out),redirect_stderr(err):
            try:self.session().admit()
            except Rejected as e:self.assertNotIn('sensitive-sentinel',str(e))
        self.assertEqual(out.getvalue()+err.getvalue(),'')
        self.assertNotIn('sensitive-sentinel',repr(self.binding))
        self.assertEqual(self.http.calls,[])

    def test_retired_entry_cannot_execute_flag(self):
        result=subprocess.run([sys.executable,'-B',str(REPO/'docs/migration/c1-canvas-20261012/bounded-acceptance.py'),
            '--execute-reviewed','--expected-profile','not-a-file','--root-name','c1-private-test'],
            capture_output=True,text=True,timeout=5)
        self.assertEqual(result.returncode,1)
        self.assertEqual(json.loads(result.stdout)['transport_count'],0)


if __name__=='__main__':
    unittest.main(verbosity=2)
