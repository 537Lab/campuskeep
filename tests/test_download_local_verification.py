"""After-write local verification failures must not masquerade as Canvas errors.

Real DesktopDownload.run + Store and injected offline metadata/body. Only the
post-commit Catalog is made unavailable or missing; no native/Canvas claim.
"""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

R=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(R/'src'),str(R/'tests')]


class LocalVerificationFailure(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='ck-local-verification-')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()/'data';self.root.mkdir()
        config=self.root/'synthetic-config.json'
        config.write_text(json.dumps({'canvas_url':'https://canvas.example.invalid','data_root':str(self.root),'timezone':'Asia/Hong_Kong'}))
        env=patch.dict(os.environ,{'CAMPUSKEEP_CONFIG':str(config)})
        env.start();self.addCleanup(env.stop)
        from sync import Store
        from local_files import Catalog
        from desktop_files import DesktopDownload
        from test_rc41_workflows import Client,Transport
        self.Store,self.Catalog,self.Download,self.Client,self.Transport=Store,Catalog,DesktopDownload,Client,Transport
        self.body=b'%PDF-1234567'
        self.meta={'id':3,'course_id':1,'filename':'Lab.pdf','display_name':'Lab.pdf','size':len(self.body),'updated_at':'2026-10-22T00:00:00Z','url':'https://canvas.example.invalid/files/3/download'}
        s=Store(self.root);s.ingest('course_1','files',[self.meta],'synthetic-preflight');s.db.close()
        self.entry=Catalog(self.root,Client.origin).entries[0]
        wb=SimpleNamespace(root=self.root,lock=threading.RLock())
        desktop=SimpleNamespace(config={'canvas_url':Client.origin},state=lambda:{'course_scope':[1],'status':'idle'})
        self.download=DesktopDownload(wb,desktop,SimpleNamespace(state=lambda:{'status':'idle'}))
        self.download.save({'status':'running','key':self.entry['key'],'files':{self.entry['key']:{'status':'running'}}})

    def run_with_postcommit_catalog(self,kind):
        owner=self;verification_calls=[]
        class VerificationCatalog:
            def __init__(self,root,origin):
                actual=owner.Catalog(root,origin)
                owner.assertEqual(actual.entries[0]['status'],'AVAILABLE','fault occurs only after actual cache commit')
                self.status='UNAVAILABLE' if kind=='unavailable' else 'READY'
                self.entries=[] if kind=='unavailable' else [dict(actual.entries[0],scope='course_2',key='f'*64)] if kind=='missing' else actual.entries
                self.actual=actual
            def open_verified(self,key):
                verification_calls.append(key)
                if kind=='changed':raise ValueError('local_file_changed')
                return self.actual.open_verified(key)
        client=self.Client(self.meta);wire=self.Transport(self.body)
        with patch('local_files.Catalog',VerificationCatalog):
            self.download.run(self.entry,client,wire)
        self.assertTrue(client.closed)
        self.assertEqual(verification_calls,[self.entry['key']] if kind=='changed' else [],'never fall back to the same-name other-course sibling')
        self.assertEqual(len(wire.requests),1,'one offline transport, no retry')
        actual=self.Catalog(self.root,self.Client.origin)
        self.assertEqual(actual.entries[0]['status'],'AVAILABLE')
        with actual.open_verified(self.entry['key']) as f:self.assertEqual(f.stream.read(),self.body)
        state=self.download.state()
        self.assertEqual(state['status'],'failed','fail closed, never upgrade unverified attempt')
        self.assertNotIn('Canvas',state['message'])
        self.assertNotIn('网络',state['message'])
        self.assertIn('本机',state['message'])
        self.assertIn('保留',state['message'])
        self.assertEqual(state['files'][self.entry['key']]['status'],'failed')
        return state

    def test_unavailable_after_commit_reports_local_verification_and_retains_body(self):
        self.run_with_postcommit_catalog('unavailable')

    def test_missing_exact_key_after_commit_never_uses_sibling_or_reports_network(self):
        self.run_with_postcommit_catalog('missing')

    def test_local_binding_rejection_remains_fail_closed_without_network_advice(self):
        self.run_with_postcommit_catalog('changed')

    def test_good_postcommit_verification_still_succeeds(self):
        client=self.Client(self.meta);wire=self.Transport(self.body)
        self.download.run(self.entry,client,wire)
        self.assertEqual(self.download.state()['status'],'success')
        self.assertEqual(self.download.state()['file_key'],self.entry['key'])
        self.assertEqual(len(wire.requests),1)
        self.assertTrue(client.closed)

    def test_canvas_and_transport_errors_keep_distinct_existing_messages(self):
        self.assertIn('Canvas',self.Download.failure(ValueError('download_access_denied')))
        self.assertIn('文件传输不完整',self.Download.failure(ValueError('download_size_mismatch')))
        self.assertIn('超时',self.Download.failure(ValueError('download_expired')))


if __name__=='__main__':unittest.main()
