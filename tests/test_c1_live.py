"""Offline actual-adapter dispatch probes. No credential/socket access."""
import dataclasses
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).absolute().parents[1]/'src'))
import c1_preflight as g
import c1_live as live

REPO = Path(__file__).absolute().parents[1]

class Response(io.BytesIO):
    status = 200
    headers = {}
    def __init__(self, url, data):
        super().__init__(json.dumps(data).encode()); self.url=url
    def geturl(self): return self.url

class Opener:
    def __init__(self): self.calls=[]; self.outcome=None
    def open(self, req, timeout):
        self.calls.append((req.get_method(), req.full_url))
        if self.outcome: raise self.outcome
        return Response(req.full_url, {'id':1})

class LiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='c1-live-offline-')
        self.root=Path(self.tmp.name).resolve(); self.parent=self.root/'private';self.parent.mkdir(mode=0o700)
        self.formal=self.root/'formal';self.formal.mkdir();(self.formal/'sentinel').write_text('preserved')
        cfg=self.root/'cfg.json';cfg.write_text(json.dumps({'canvas_url':'https://canvas.example.invalid','data_root':str(self.formal)}))
        self.manifest=self.root/'manifest.json'
        paths=[p for p in (REPO/'src').rglob('*') if p.is_file() and '__pycache__' not in p.parts]
        paths += [REPO/p for p in ('AGENTS.md','PROJECT_EXECUTION_CONTRACT.md','DATA_INVARIANTS.md','CANVAS_SYNC_SPEC.md','docs/migration/c1-canvas-20261012/bounded-acceptance.py')]
        self.manifest.write_text(json.dumps({'repo':str(REPO),'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=REPO).decode().strip(),'files':{str(p.relative_to(REPO)):g.digest(p.read_bytes()) for p in paths}}))
        self.a=g.Authorization(str(REPO),json.loads(self.manifest.read_text())['head'],str(self.manifest),g.digest(self.manifest.read_bytes()),str(cfg),g.digest(cfg.read_bytes()),'https://canvas.example.invalid',g.digest(cfg.read_bytes()),g.SERVICE,live.credentials.account_name(),str(self.parent),str(self.parent/'c1-private-test'),'test',time.monotonic()+60,(str(self.formal),),endpoints=(g.PROFILE,'/api/v1/courses?per_page=20'),mode='live')
        # Explicit execution identity for this linked checkout; preserve the
        # canonical project path and the real gate (no fixture path bypass).
        canonical=Path(json.loads(g.regular_bytes(REPO/'docs/migration/project-state.json'))['project']['repo_path'])
        if canonical != REPO:
            identity=g.ExecutionIdentity(str(canonical),
                subprocess.check_output(['git','-C',str(canonical),'rev-parse','HEAD']).decode().strip(),
                g.digest(g.regular_bytes(canonical/'docs/migration/project-state.json')),
                subprocess.check_output(['git','-C',str(REPO),'rev-parse','--path-format=absolute','--git-common-dir']).decode().strip())
            self.a=dataclasses.replace(self.a,execution_identity=identity)
        self.b=g.CredentialBinding(self.a.config_id,self.a.instance,g.SERVICE,self.a.credential_account,'KEYCHAIN')
        self.opener=Opener()
        self.patches=[patch.object(socket.socket,'connect',side_effect=AssertionError('external network forbidden')),patch.object(live,'build_opener',return_value=self.opener),patch.object(live.credentials,'inspect_credential',return_value={'status':'present','account':self.a.credential_account}),patch.object(live.credentials,'read',return_value='offline-sentinel')]
        for p in self.patches:p.start()
    def tearDown(self):
        self.assertEqual((self.formal/'sentinel').read_text(),'preserved');self.assertEqual(len(list(self.formal.iterdir())),1)
        self.assertFalse(list(self.root.rglob('*.sqlite*')))
        for p in reversed(self.patches):p.stop()
        self.tmp.cleanup()
    def session(self,budget=20):return live.LiveSession(self.a,self.b,budget=budget)
    def zero(self,s,**kwargs):
        with self.assertRaises(g.Rejected):s.request(**kwargs)
        self.assertEqual(self.opener.calls,[])
    def test_legal_actual_client_entry(self):
        s=self.session().admit();self.assertEqual(s.request()['data'],{'id':1});self.assertEqual(len(self.opener.calls),1)
        self.assertEqual(len(list(Path(self.a.isolated_root).iterdir())),1)
    def test_failed_admission(self):
        self.a=dataclasses.replace(self.a,config_sha256='0'*64);s=self.session()
        with self.assertRaises(g.Rejected):s.admit()
        self.zero(s)
    def test_source_mismatch(self):
        m=json.loads(self.manifest.read_text());m['files']['src/sync.py']='0'*64;self.manifest.write_text(json.dumps(m));self.a=dataclasses.replace(self.a,manifest_sha256=g.digest(self.manifest.read_bytes()));s=self.session()
        with self.assertRaises(g.Rejected):s.admit()
        self.zero(s)
    def test_config_drift(self):
        s=self.session().admit();Path(self.a.config).write_text('{}');self.zero(s)
    def test_manifest_drift(self):
        s=self.session().admit();self.manifest.write_text('{}');self.zero(s)
    def test_scope(self):self.zero(self.session().admit(),endpoint='/api/v1/courses/999/assignments?per_page=10')
    def test_nonget(self):self.zero(self.session().admit(),method='POST')
    def test_budget(self):
        s=self.session(1).admit();s.request()
        with self.assertRaises(g.Rejected):s.request('/api/v1/courses?per_page=20')
        self.assertEqual(len(self.opener.calls),1)
    def test_request_replacement(self):
        s=self.session().admit()
        with patch.object(live.canvas.API,'request',return_value=None):self.zero(s)
    def test_opener_replacement(self):
        s=self.session().admit();s._opener=Opener();self.zero(s)
    def test_redirect(self):
        from urllib.request import Request
        with self.assertRaises(g.Rejected):live.NoRedirect().redirect_request(Request(self.a.instance),None,302,'',{},'https://evil.invalid')
    def test_timeout_terminal(self):
        s=self.session().admit();self.opener.outcome=TimeoutError()
        with self.assertRaises(g.Rejected):s.request()
        with self.assertRaises(g.Rejected):s.request()
        self.assertEqual(len(self.opener.calls),1)
    def test_no_admission(self):self.zero(self.session())

if __name__=='__main__':unittest.main(verbosity=2)
