"""Focused RC4.1 behavior: evidence, import baseline, and actual cache writes."""
import hashlib,json,sys,tempfile,threading,unittest
from pathlib import Path
from urllib.request import Request
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from assignment_workflow import actionable_requirements
from desktop_files import DesktopDownload
from local_files import Catalog
from sync import Store
from news_timeline import source_times

class Response:
    def __init__(self,body,status=200,location=None):
        self.body=body;self.status=status;self.headers={'Content-Type':'application/pdf'}
        if location:self.headers['Location']=location
    def __enter__(self):return self
    def __exit__(self,*a):pass
    def read(self,n):block,self.body=self.body[:n],self.body[n:];return block
class Transport:
    def __init__(self,body,redirect=False):self.body=body;self.redirect=redirect;self.requests=[]
    def open(self,req,timeout=10):
        self.requests.append(req)
        if self.redirect and len(self.requests)==1:return Response(b'',302,'https://cdn.example.invalid/document.pdf')
        return Response(self.body)
class Client:
    origin='https://canvas.example.invalid';budget=10
    def __init__(self,meta,changed=False):self.meta=meta;self.used=0;self.changed=changed;self.api=self;self.closed=False
    def get(self,path):
        self.used+=1
        return {'data':self.meta if '/files/' in path else {'id':2 if self.changed and self.used>2 else 1}}
    def request(self,url,boundary):return boundary(Request(url,headers={'Authorization':'Bearer TEST_ONLY'}))
    def close(self):self.closed=True

class RC41(unittest.TestCase):
    def test_explicit_submission_list_and_page_range(self):
        r=actionable_requirements('<p>Please zip the following and submit the zip file to Canvas:</p><ul><li>Computer program: Python recommended.</li><li>Report</li><li>Rank list: Two text files.</li></ul><p>Submit a report between 1 page and 6 pages.</p>')
        labels={x['label'] for x in r['outputs']}
        self.assertTrue({'ZIP','Code / 程序','Report','Rank list'}<=labels)
        self.assertTrue(any('1 page and 6 pages' in q for o in r['outputs'] for q in o['evidence']))
    def test_input_files_and_optional_or_negative_outputs_abstain(self):
        for source in ['<p>Download the notebook and data.zip to begin.</p>','<p>Do not submit a PDF.</p>',"<p>You don't need to submit code.</p>",'<p>If needed, submit a report.</p>','<p>You may upload a notebook.</p>','<p>We recommend you submit a PDF.</p>','<p>Use template.pdf to submit your answers.</p>']:
            self.assertEqual(actionable_requirements(source)['outputs'],[])
    def test_first_import_recent_publication_is_history_then_new_and_changed(self):
        with tempfile.TemporaryDirectory() as td:
            s=Store(Path(td))
            a={'id':1,'title':'First','message':'a','posted_at':'2026-10-22T00:00:00Z'}
            s.ingest('course_1','announcements',[a],'2026-10-22T01:00:00Z')
            self.assertEqual(source_times(s.db)['course_1/announcements/1']['activity_kind'],'history')
            s.ingest('course_1','announcements',[dict(a,message='changed'),dict(a,id=2,title='Second')],'2026-10-22T02:00:00Z')
            times=source_times(s.db)
            self.assertEqual(times['course_1/announcements/1']['activity_kind'],'updated')
            self.assertEqual(times['course_1/announcements/2']['activity_kind'],'new')
            self.assertEqual(times['course_1/announcements/1']['source_published_at'],a['posted_at']);s.db.close()
    def download_case(self,body,changed=False,redirect=True,linked=False,**flags):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)/'data';root.mkdir()
        meta={'id':3,'filename':'Lab.pdf','display_name':'Lab.pdf','size':12,'updated_at':'2026-10-22T00:00:00Z','url':'https://canvas.example.invalid/files/3/download','content-type':'application/pdf'}
        meta.update(flags)
        s=Store(root)
        if linked:s.ingest('course_1','assignments',[{'id':5,'description':'<a href="/courses/1/files/3">Lab.pdf</a>'}],'2026-10-22T01:00:00Z')
        else:s.ingest('course_1','files',[meta],'2026-10-22T01:00:00Z')
        s.db.close()
        class WB:pass
        class Desktop:
            config={'canvas_url':'https://canvas.example.invalid'}
            def state(self):return {'course_scope':[1],'status':'idle'}
        class Directories:
            def state(self):return {'status':'idle'}
        wb=WB();wb.root=root;wb.lock=threading.RLock()
        d=DesktopDownload(wb,Desktop(),Directories());e=Catalog(root,Client.origin).entries[0]
        d.save({'status':'running','files':{e['key']:{'status':'running'}}})
        c=Client(meta,changed);wire=Transport(body,redirect)
        d.run(e,c,wire)
        self.assertTrue(c.closed)
        return root,d,e,wire
    def test_download_redirect_has_no_credential_and_restart_opens_verified_offline(self):
        root,d,e,wire=self.download_case(b'%PDF-1234567')
        self.assertEqual(d.state()['status'],'success')
        self.assertTrue(wire.requests[0].has_header('Authorization'))
        self.assertFalse(wire.requests[1].has_header('Authorization'))
        c=Catalog(root,Client.origin)
        self.assertEqual(c.entries[0]['status'],'AVAILABLE')
        with c.open_verified(c.entries[0]['key']) as verified:self.assertEqual(verified.stream.read(),b'%PDF-1234567')
        for b in ({'action':'download_file','key':e['key']},{'action':'download_file','key':e['key'],'consent':False}):
            with self.assertRaises(ValueError):d.start(b)
    def test_truncated_and_wrong_type_not_available(self):
        for body in [b'%PDF-short',b'notPDF123456']:
            root,d,e,wire=self.download_case(body)
            self.assertEqual(d.state()['status'],'failed')
            self.assertNotEqual(Catalog(root,Client.origin).entries[0]['status'],'AVAILABLE')
            self.assertEqual(list(root.rglob('*.part-*')),[])
    def test_account_change_does_not_publish_file(self):
        root,d,e,wire=self.download_case(b'%PDF-1234567',changed=True)
        self.assertEqual(d.state()['status'],'failed')
        self.assertNotEqual(Catalog(root,Client.origin).entries[0]['status'],'AVAILABLE')
    def test_link_only_hidden_file_fetches_without_course_directory(self):
        root,d,e,wire=self.download_case(b'%PDF-1234567',linked=True,hidden_for_user=True,locked_for_user=False)
        self.assertEqual(e['metadata_status'],'SOURCE_LINK_ONLY');self.assertEqual(d.state()['status'],'success')
        c=Catalog(root,Client.origin);self.assertEqual(len(c.sources['course_1/assignments/5']['entries']),1)
        self.assertEqual(c.sources['course_1/assignments/5']['entries'][0]['status'],'AVAILABLE')
    def test_locked_link_and_unlinked_hidden_file_remain_denied(self):
        for linked,flags in [(True,{'locked_for_user':True}),(False,{'hidden_for_user':True})]:
            root,d,e,wire=self.download_case(b'%PDF-1234567',linked=linked,**flags)
            self.assertEqual(d.state()['status'],'failed');self.assertEqual(wire.requests,[])

if __name__=='__main__':unittest.main()
