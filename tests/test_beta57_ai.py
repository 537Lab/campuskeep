"""One-use preview consent and local HTTP provider contract, synthetic material only."""
import http.server
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import ai_organizer as ai
from sync import Store as SourceStore
from workbench_store import Store

class PreviewConsent(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.wb=type('WB',(),{})();self.wb.root=self.root;self.wb.lock=threading.RLock();self.wb.store=Store(self.root)
        self.source=SourceStore(self.root);self.key='course_1/assignments/3'
        self.raw={'id':3,'name':'Synthetic assignment','description':'<p>Submit synthetic-report.pdf.</p>'}
        self.source.ingest('course_1','assignments',[self.raw],'synthetic-beta57')
        self.organizer=ai.Organizer(self.wb)
        self.organizer.save(dict(action='ai_settings',enabled=True,provider='mock',base_url='https://api.example.invalid/v1',model='offline-extractive'))
    def tearDown(self):
        self.source.db.close();self.tmp.cleanup()
    def preview(self):return self.organizer.preview(dict(action='ai_preview',key=self.key,pdfs=[]))['ai_preview']
    def call(self,**kw):return self.organizer.summarize(dict(action='ai_summarize',key=self.key,consent=True,**kw))
    def test_body_only_cannot_skip_actual_preview(self):
        with self.assertRaisesRegex(ValueError,'^ai_preview_expired$'):self.call()
    def test_preview_is_one_use_even_for_retry_and_cache_hit(self):
        p=self.preview();self.assertTrue(self.call(preview_id=p['id'])['ok'])
        with self.assertRaisesRegex(ValueError,'^ai_preview_expired$'):self.call(preview_id=p['id'],retry=True)
        p=self.preview();self.assertTrue(self.call(preview_id=p['id'])['cache_hit'])
    def test_cancelled_preview_does_not_authorize_different_source_or_settings(self):
        p=self.preview();self.raw['description']+='<p>Changed synthetic requirement.</p>'
        self.source.ingest('course_1','assignments',[self.raw],'synthetic-beta57-change')
        with self.assertRaisesRegex(ValueError,'^ai_preview_changed$'):self.call(preview_id=p['id'])
    def test_previous_version_cache_is_signalled_without_reusing_old_result(self):
        p=self.preview();self.call(preview_id=p['id'])
        self.raw['description']+='<p>Version two.</p>';self.source.ingest('course_1','assignments',[self.raw],'synthetic-v2')
        cached=self.organizer.cached(self.key)
        self.assertEqual(cached['status'],'stale')
        self.assertNotIn('result',cached)
    def test_expired_preview_never_reads_key_or_network(self):
        with patch.object(ai.time,'monotonic',return_value=100):p=self.preview()
        with patch.object(ai.time,'monotonic',return_value=1000),patch('keychain_setup.read',side_effect=AssertionError('secret read')),patch.object(ai,'request_json',side_effect=AssertionError('network')):
            with self.assertRaisesRegex(ValueError,'^ai_preview_expired$'):self.call(preview_id=p['id'])

    def test_local_http_provider_uses_real_transport_and_cached_result(self):
        calls=[]
        result={k:[] for k in ai.SECTIONS['assignments']}
        result.update(summary=[{'text':'提交合成报告','quote':'Submit synthetic-report.pdf.','source':'canvas'}],uncertain=[])
        class Provider(http.server.BaseHTTPRequestHandler):
            def log_message(self,format,*args):pass
            def send_json(self,value):
                self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(json.dumps(value).encode())
            def do_GET(self):
                calls.append(('GET',self.path,None));self.send_json({'data':[{'id':'synthetic-model'}]})
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                calls.append(('POST',self.path,body));self.send_json({'choices':[{'finish_reason':'stop','message':{'content':json.dumps(result)}}]})
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Provider)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            self.organizer.save(dict(action='ai_settings',enabled=True,provider='compatible',base_url='http://127.0.0.1:'+str(server.server_port)+'/v1',model='synthetic-model'))
            with patch('keychain_setup.read',return_value='synthetic-not-a-real-key'):
                self.assertTrue(self.organizer.test(dict(action='ai_test',consent=True))['ok'])
                p=self.preview();first=self.call(preview_id=p['id'])
                self.assertTrue(first['ok']);self.assertFalse(first['ai_summary']['simulation'])
                self.assertEqual(first['ai_summary']['result']['summary'][0]['text'],'提交合成报告')
                p=self.preview();self.assertTrue(self.call(preview_id=p['id'])['cache_hit'])
            self.assertEqual([(x[0],x[1]) for x in calls],[('GET','/v1/models'),('POST','/v1/chat/completions')])
            self.assertNotIn('个人备注',json.dumps(calls[-1][2]))
        finally:
            server.shutdown();server.server_close();thread.join(5)

if __name__=='__main__':unittest.main()
