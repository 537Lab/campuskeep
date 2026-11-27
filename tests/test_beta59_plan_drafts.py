"""Actual DesktopHost/WKWebView and product JS; synthetic loopback state/save only."""
import copy,http.server,json,mimetypes,os
from pathlib import Path
import subprocess,tempfile,threading,unittest
ROOT=Path(__file__).resolve().parents[1]
class PlanDrafts(unittest.TestCase):
    def test_native_plan_revision_safety(self):
        state={'token':'synthetic','application':{'channel':'beta','notifications':'disabled_for_channel'},'courses':[{'scope':'course_1','code':'ART1001'}],
            'tasks':[{'key':'course_1/assignments/1','kind':'canvas','title':'Synthetic reading plan','course':'ART1001','status':'todo','inbox_group':'needs','action_class':'actionable','note':'saved note','source':'https://canvas.invalid/courses/1/assignments/1','source_due_at':'2026-12-01T15:59:00Z','canvas_status':{'state':'unsubmitted','label':'未提交','current':True},'work_entry':{'original_text':'Submit report.pdf.'}}],
            'activities':[],'workspace_preferences':{'theme':'system'},'desktop_sync':{'status':'idle','origin':'https://canvas.invalid','course_catalog':[],'connection':{'status':'saved'}},'auto_sync':{'mode':'manual'},'ai_settings':{'enabled':False},'file_sync':{'status':'idle'},'file_download':{'status':'idle'}}
        web=Path(os.environ.get('CAMPUSKEEP_TEST_WEB_ROOT',ROOT/'src/web'));actions=[]
        class Fixture(http.server.BaseHTTPRequestHandler):
            def send(self,data,kind='application/json'):
                self.send_response(200);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_GET(self):
                if self.path=='/api/state':return self.send(json.dumps(copy.deepcopy(state)).encode())
                f=web/('index.html' if self.path=='/' else self.path.lstrip('/'))
                if f.parent!=web or not f.is_file():return self.send_error(404)
                self.send(f.read_bytes(),mimetypes.guess_type(f.name)[0] or 'application/octet-stream')
            def do_POST(self):
                import hashlib, uuid
                p=json.loads(self.rfile.read(int(self.headers['Content-Length'])));actions.append(p['action'])
                if self.path!='/api/action' or p['action']!='task' or p['key']!=state['tasks'][0]['key']:return self.send_error(400)
                state['tasks'][0].update(p['patch'])
                rev=hashlib.sha256(json.dumps(state['tasks'][0].get('note','')).encode()).hexdigest()
                state['tasks'][0]['personal_revision']=rev
                receipt={'ok':True,'status':'committed','operation_id':p.get('operation_id','op'),'key':p['key'],'undo_id':uuid.uuid4().hex,'personal_revision':rev}
                state['undo_batch']={'id':receipt['undo_id'],'before':{p['key']:{'note':'saved note'}},'after':{p['key']:{'note':state['tasks'][0].get('note','')}},'at':1}
                self.send(json.dumps(receipt).encode())
            def log_message(self,format,*args):pass
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Fixture);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix='native-plan-') as tmp:
                tmp=Path(tmp);(tmp/'main.swift').write_bytes((ROOT/'tests/native_beta59_plan_drafts.swift').read_bytes())
                build=subprocess.run(['xcrun','swiftc','-module-cache-path',str(tmp/'modules'),str(ROOT/'macos/DesktopHost.swift'),str(ROOT/'macos/NativeNotifications.swift'),str(tmp/'main.swift'),'-o',str(tmp/'check')],capture_output=True,text=True)
                self.assertEqual(build.returncode,0,build.stderr)
                args=[str(tmp/'check'),str(server.server_port)]
                if os.environ.get('CAMPUSKEEP_PLAN_SCREENSHOT'):args.append(os.environ['CAMPUSKEEP_PLAN_SCREENSHOT'])
                run=subprocess.run(args,cwd=tmp,capture_output=True,text=True,timeout=60);self.assertEqual(run.returncode,0,run.stdout+run.stderr);self.assertNotIn('JS_ERROR',run.stdout)
                self.assertEqual(actions,['task','task','task']);self.assertEqual(state['tasks'][0]['canvas_status']['state'],'unsubmitted');print(run.stdout)
        finally:server.shutdown();server.server_close();thread.join(5)
if __name__=='__main__':unittest.main()
