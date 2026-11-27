"""Worker identity boundary; real Catalog/run, injected offline client/transport."""
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests')]
OUT=None


class ExactDownloadIdentity(unittest.TestCase):
    def case(self,linked=False,remote_changes=None):
        from sync import Store
        from local_files import Catalog
        from desktop_files import DesktopDownload
        from test_rc41_workflows import Client,Transport
        assert OUT is not None, 'isolated output root must be established before execution'
        index=getattr(self,'case_no',0);self.case_no=index+1
        root=OUT/(self._testMethodName+'-'+str(index));root.mkdir(mode=0o700)
        body=b'%PDF-1234567'
        meta={'id':9099,'course_id':4,'filename':'same.pdf','display_name':'【合成】同名资料.pdf',
              'size':len(body),'updated_at':'2026-11-01T00:00:00Z','url':Client.origin+'/courses/4/files/9099/download','content-type':'application/pdf'}
        raw=Store(root)
        raw.ingest('course_4','assignments',[{'id':1002,'name':'【合成】引用',
            'description':'<a href="/courses/4/files/9099">【合成】同名资料.pdf</a>'}],
            'synthetic-link',observed_at='2026-11-01T00:00:00Z',complete=False)
        if not linked:raw.ingest('course_4','files',[meta],'synthetic-files',observed_at='2026-11-01T00:00:00Z',complete=False)
        before=list(raw.db.execute('SELECT scope,kind,id,body,hash,last_seen,state FROM objects ORDER BY kind'));raw.db.close()
        entry=next(e for e in Catalog(root,Client.origin).entries if e['file_id']=='9099')
        wb=SimpleNamespace(root=root,lock=threading.RLock());desktop=SimpleNamespace(config={'canvas_url':Client.origin},state=lambda:{'course_scope':[4],'status':'idle'})
        d=DesktopDownload(wb,desktop,SimpleNamespace(state=lambda:{'status':'idle'}))
        d.save({'status':'running','key':entry['key'],'files':{entry['key']:{'status':'running'}}})
        c=Client(dict(meta,**(remote_changes or {})));wire=Transport(body)
        d.run(entry,c,wire)
        self.assertTrue(c.closed)
        return root,entry,d,wire,before

    def test_known_version_changed_after_confirmation_is_rejected_before_body(self):
        from sync import Store
        root,entry,d,wire,before=self.case(remote_changes={'updated_at':'2026-11-02T00:00:00Z'})
        self.assertEqual(d.state()['status'],'failed','A known version must not silently upgrade under old consent')
        self.assertEqual(wire.requests,[],'no file body request on version mismatch')
        raw=Store(root)
        self.assertEqual(list(raw.db.execute('SELECT scope,kind,id,body,hash,last_seen,state FROM objects ORDER BY kind')),before)
        self.assertEqual(raw.db.execute('SELECT count(*) FROM downloads').fetchone()[0],0)
        raw.db.close()


    def test_source_link_upgrades_only_to_same_id_metadata_and_new_key(self):
        from local_files import Catalog
        root,entry,d,wire,_=self.case(linked=True)
        current=next(e for e in Catalog(root,'https://canvas.example.invalid').entries if e['file_id']=='9099')
        self.assertEqual(entry['metadata_status'],'SOURCE_LINK_ONLY')
        self.assertIsNone(entry['version']);self.assertNotEqual(entry['key'],current['key'])
        self.assertEqual(current['scope'],entry['scope']);self.assertEqual(current['file_id'],entry['file_id'])
        self.assertEqual(current['status'],'AVAILABLE');self.assertEqual(d.state()['file_key'],current['key'])
        self.assertEqual(d.state()['files'][entry['key']]['file_key'],current['key'])
        with Catalog(root,'https://canvas.example.invalid').open_verified(current['key']) as f:self.assertEqual(f.stream.read(),b'%PDF-1234567')

    def test_known_unchanged_version_downloads_same_key(self):
        root,entry,d,wire,_=self.case()
        self.assertEqual(d.state()['status'],'success');self.assertEqual(d.state()['file_key'],entry['key'])

    def test_same_name_different_id_or_scope_is_rejected(self):
        for changes in ({'id':9100},{'course_id':5}):
            with self.subTest(changes=changes):
                root,entry,d,wire,before=self.case(remote_changes=changes)
                self.assertEqual(d.state()['status'],'failed');self.assertEqual(wire.requests,[])


if __name__=='__main__':
    OUT=Path(os.environ['CAMPUSKEEP_QA_ROOT']).resolve();OUT.parent.mkdir(parents=True,exist_ok=True);OUT.mkdir(mode=0o700)
    config=OUT/'synthetic-config.json';config.write_text(json.dumps({'canvas_url':'https://canvas.example.invalid','timezone':'Asia/Hong_Kong','data_root':str(OUT)}));os.environ['CAMPUSKEEP_CONFIG']=str(config)
    names=['src/desktop_files.py','src/local_files.py','tests/test_exact_download_identity.py'];sha=lambda:{n:hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in names}
    before=sha();stream=io.StringIO();suite=unittest.defaultTestLoader.loadTestsFromTestCase(ExactDownloadIdentity)
    result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite);value={'status':'PASS' if result.wasSuccessful() and sha()==before else 'FAIL','tests_run':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'stdout':stream.getvalue(),'source_hashes_start':before,'source_hashes_end':sha(),'scope':'Actual worker/Catalog with injected offline client/body,syntheticmetadata;not normal consent/native/Canvas transfer'}
    (OUT/'result.json').write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n');print(json.dumps({k:v for k,v in value.items() if k not in ('stdout',)},indent=2));print(stream.getvalue());raise SystemExit(0 if value['status']=='PASS' else 1)
