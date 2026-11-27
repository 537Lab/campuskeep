import unittest,tempfile,json,threading,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from desktop_files import DesktopFiles
from sync import Store
class Client:
    def __init__(self,fail=None,account_change=False):self.used=0;self.terminal=False;self.progress=None;self.fail=fail;self.account_change=account_change;self.closed=False
    def get(self,path):
        self.used+=1
        return {'data':{'id':2 if self.account_change and self.used>1 else 1}}
    def list(self,path):
        self.used+=1
        if self.fail and self.fail in path:raise ValueError('canvas_permission_failed')
        if '/folders?' in path:return [{'id':10,'name':'course files','parent_folder_id':None,'context_type':'Course','context_id':70588}]
        return [{'id':20,'filename':'Lecture.pdf','display_name':'Lecture.pdf','folder_id':10,'size':10,'updated_at':'2026-10-22T00:00:00Z'}]
    def close(self):self.closed=True
class FilesTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();root=Path(self.tmp.name)/'data';root.mkdir()
        class WB:pass
        class Desktop:
            config={'canvas_url':'https://canvas.example.invalid'}
            def label(self,cid):return str(cid)
            def check_principal(self,principal):pass
            def state(self):return {'course_scope':[70588],'status':'idle'}
        self.wb=WB();self.wb.root=root;self.wb.lock=threading.RLock();self.files=DesktopFiles(self.wb,Desktop())
        self.files.save({'status':'running','course_results':{}})
    def tearDown(self):self.tmp.cleanup()
    def count(self):
        s=Store(self.wb.root)
        try:return s.db.execute("SELECT count(*) FROM objects WHERE kind IN ('folders','files')").fetchone()[0]
        finally:s.db.close()
    def test_complete_folders_files_share_existing_store_and_catalog(self):
        c=Client();self.files.run([70588],c)
        self.assertEqual(self.count(),2)
        from local_files import Catalog
        v=Catalog(self.wb.root,'https://canvas.example.invalid').view()
        self.assertEqual(v['folders'][0]['status'],'VERIFIED')
        self.assertEqual(v['entries'][0]['folder_status'],'VERIFIED')
        self.assertTrue(c.closed)
        self.assertEqual(self.files.state()['course_results']['70588']['status'],'success')
    def test_partial_family_keeps_previous_complete_pair(self):
        self.files.run([70588],Client());before=self.count()
        self.files.run([70588],Client(fail='/files?'))
        self.assertEqual(self.count(),before)
        self.assertEqual(self.files.state()['course_results']['70588']['status'],'forbidden')
    def test_principal_change_does_not_save_collected_metadata(self):
        self.files.run([70588],Client(account_change=True));self.assertEqual(self.count(),0)
        self.assertEqual(self.files.state()['status'],'failed')
    def test_explicit_consent_and_exact_course_scope_required(self):
        for body in ({'courses':[70588]}, {'consent':True,'courses':[1]}, {'consent':True,'courses':[True]}):
            with self.assertRaises(ValueError):self.files.start(body)
if __name__=='__main__':unittest.main()
